"""Portable checks of the opt-in candidate staging plan, not an Xcode build."""

import plistlib
import runpy
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts/stage_document_reader_candidate.py"
NATIVE = ROOT / "app/NativeCandidates/AtlasDocumentReaderService"


def _runtime(tmp_path):
    root = tmp_path / "source"
    for name in (
        "include/python3.13/Python.h",
        "lib/libpython3.13.dylib",
        "lib/python3.13/site-packages/atlas_core/document_service.py",
    ):
        fake = root / name
        fake.parent.mkdir(parents=True, exist_ok=True)
        fake.write_text("synthetic")
    return root


def _fake_build_host(monkeypatch, context):
    monkeypatch.setattr(context["sys"], "platform", "darwin")
    monkeypatch.setattr(context["platform"], "machine", lambda: "arm64")


def test_staging_assembles_an_inactive_candidate_without_touching_input(tmp_path, monkeypatch):
    context = runpy.run_path(str(SCRIPT))["stage"].__globals__
    _fake_build_host(monkeypatch, context)
    calls = []

    def build(command, **kwargs):
        assert command[0] == "/usr/bin/xcrun"
        assert kwargs["env"] == {"PATH": "/usr/bin:/bin"}
        calls.append(command[1])
        Path(command[-1]).touch()

    monkeypatch.setattr(subprocess, "run", build)
    source = _runtime(tmp_path)
    output = tmp_path / "candidate.xpc"
    context["stage"](source, output)
    with (output / "Contents/Info.plist").open("rb") as stream:
        info = plistlib.load(stream)
    assert info["AtlasDocumentReaderQualified"] is False
    assert "AtlasReaderTeamID" not in info and "AtlasReaderWorkerCDHash" not in info
    assert calls == ["swiftc", "clang"]
    assert (output / "Contents/Helpers/AtlasReaderWorker").is_file()
    assert (output / "Contents/MacOS/AtlasDocumentReaderService").is_file()
    assert (source / "lib/libpython3.13.dylib").read_text() == "synthetic"
    with pytest.raises(FileExistsError):
        context["stage"](source, output)
    assert (output / "Contents/Helpers/AtlasReaderWorker").is_file()


def test_external_runtime_links_are_not_copied(tmp_path, monkeypatch):
    context = runpy.run_path(str(SCRIPT))["stage"].__globals__
    _fake_build_host(monkeypatch, context)
    source = _runtime(tmp_path)
    (source / "external").symlink_to(tmp_path / "never-copy")
    (tmp_path / "never-copy").touch()
    output = tmp_path / "candidate.xpc"
    with pytest.raises(context["StageError"], match="non-relocatable"):
        context["stage"](source, output)
    assert not output.exists()


def test_failed_native_build_leaves_no_candidate_bundle(tmp_path, monkeypatch):
    context = runpy.run_path(str(SCRIPT))["stage"].__globals__
    _fake_build_host(monkeypatch, context)

    def fail(*args, **kwargs):
        raise subprocess.CalledProcessError(1, ["clang"])

    monkeypatch.setattr(subprocess, "run", fail)
    output = tmp_path / "candidate.xpc"
    with pytest.raises(subprocess.CalledProcessError):
        context["stage"](_runtime(tmp_path), output)
    assert not output.exists()


def test_worker_uses_isolated_bundled_python_and_minimal_entitlements():
    worker = (NATIVE / "reader_boot.c").read_text()
    assert "PyConfig_InitIsolatedConfig(&config)" in worker and "config.site_import = 0" in worker
    assert 'L"atlas_core.document_service"' in worker
    assert "argv[" not in worker and "getenv(" not in worker
    service = plistlib.loads((NATIVE / "service.entitlements").read_bytes())
    child = plistlib.loads((NATIVE / "worker.entitlements").read_bytes())
    assert service == {"com.apple.security.app-sandbox": True}
    assert child == {"com.apple.security.app-sandbox": True, "com.apple.security.inherit": True}
