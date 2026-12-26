from __future__ import annotations

import os
import subprocess
import sys

import pytest

from atlas_core import document_worker
from atlas_core.document_formats import ExtractionError


def test_parser_transport_cuts_off_a_stalled_process_even_while_sending_input():
    command = [sys.executable, "-c", "import time; time.sleep(30)"]
    with pytest.raises(ExtractionError, match=r"^timeout$"):
        document_worker._exchange(command, b"x" * 200_000, timeout=0.25)


def test_parser_transport_caps_the_output_and_omits_the_core_environment(monkeypatch):
    monkeypatch.setenv("ATLAS_SYNTHETIC_PRIVATE_ENV", "do not inherit")
    clean = [sys.executable, "-c", "import os; print('ATLAS_SYNTHETIC_PRIVATE_ENV' in os.environ)"]
    assert document_worker._exchange(clean, b"") == b"False\n"

    monkeypatch.setattr(document_worker, "_MAX_REPLY", 64)
    verbose = [sys.executable, "-c", "print('x' * 4096)"]
    with pytest.raises(ExtractionError, match=r"^oversized$"):
        document_worker._exchange(verbose, b"")


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux socket denial uses seccomp")
def test_parser_filter_refuses_unix_and_ip_sockets():
    script = """
import errno
import socket
from atlas_core.sandbox import install_network_deny

install_network_deny(allow_unix=False)
for domain in (socket.AF_UNIX, socket.AF_INET, socket.AF_INET6):
    try:
        socket.socket(domain)
    except OSError as error:
        assert error.errno == errno.EPERM, error
    else:
        raise AssertionError(domain)
print('blocked')
"""
    assert document_worker._exchange([sys.executable, "-c", script], b"") == b"blocked\n"


@pytest.mark.parametrize(
    "reply",
    [b'{"text":"abc","blocks":[[0,4]],"pages":[]}', b'{"text":"abc","blocks":[[0,3]],"pages":[1]}', b'{"text":"\\ud800","blocks":[[0,1]],"pages":[]}'],
)
def test_parser_transport_refuses_invalid_passage_offsets_and_text(reply):
    with pytest.raises(ExtractionError, match=r"^unreadable$"):
        document_worker._decode(reply)


def test_parser_worker_refuses_text_for_a_page_marked_unreadable():
    payload = b'{"text":"actual content","blocks":[[0,14]],"pages":[0],"review_pages":[1]}'
    with pytest.raises(ExtractionError, match="unreadable"):
        document_worker._decode(payload)


def test_parser_worker_refuses_a_passage_that_crosses_a_pdf_page_boundary():
    payload = b'{"text":"One\\n\\nTwo","blocks":[[0,8]],"pages":[0,5]}'
    with pytest.raises(ExtractionError, match="unreadable"):
        document_worker._decode(payload)


def test_mac_parser_profile_does_not_allow_whole_user_or_virtual_environment_directories(tmp_path):
    from atlas_core.sandbox import mac_document_profile

    parser = tmp_path / "site-packages" / "atlas_core"
    trusted = tmp_path / "parser-library.dylib"
    binary = tmp_path / "bin" / "python"
    profile = mac_document_profile([str(parser)], [str(trusted)], str(binary))
    assert "(allow default)" in profile and '(subpath "/Users")' in profile and "(allow file-read-data " in profile
    assert "(deny file-read-data)(allow" not in profile  # the deny-all-reads form is killed by the loader on macOS 26.7.3
    assert f'(subpath "{parser}")' in profile
    assert f'(subpath "{parser.parent}")' not in profile
    assert f'(subpath "{tmp_path}")' not in profile
    assert f'(literal "{trusted}")' in profile
    assert "(deny network*)(deny mach-lookup)" in profile
    assert "(deny file-write*)" in profile


def test_mac_parser_allows_only_the_exact_framework_launcher_and_linked_image(tmp_path, monkeypatch):
    from atlas_core import sandbox

    root = tmp_path / "Python.framework" / "Versions" / "3.13"
    python = root / "bin" / "python3.13"
    launcher = root / "Resources" / "Python.app" / "Contents" / "MacOS" / "Python"
    image = root / "Python"
    sibling = root / "unrelated-tool"
    for path in (python, launcher, image, sibling):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    monkeypatch.setattr(sandbox.sys, "prefix", str(root))
    monkeypatch.setattr(sandbox.sys, "base_prefix", str(root))
    monkeypatch.setattr(sandbox.sys, "executable", str(python))
    profile = sandbox.mac_document_profile([], [], str(python))
    read_only, exec_only = profile.split("(deny process-exec*)", 1)
    assert str(launcher) in read_only and str(image) in read_only
    assert str(python) in exec_only and str(launcher) in exec_only
    assert str(image) not in exec_only and "(subpath " not in exec_only
    assert str(sibling) not in profile and f'(subpath "{root}")' not in profile
    assert "(deny network*)(deny mach-lookup)" in profile

    native_helper = sandbox.mac_document_profile([], [], str(sibling))
    assert str(launcher) not in native_helper and str(image) not in native_helper and str(python) not in native_helper
    launcher.unlink()
    launcher.symlink_to(sibling)
    image.unlink()
    image.symlink_to(sibling)
    changed = sandbox.mac_document_profile([], [], str(python))
    assert str(launcher) not in changed and str(image) not in changed and str(sibling) not in changed


def test_runtime_paths_scope_third_party_dependencies_to_their_own_packages():
    roots, files, imports = document_worker._runtime_paths()
    assert any(root.endswith("/atlas_core") for root in roots)
    assert any(root.endswith("/defusedxml") for root in roots)
    assert not set(roots) & set(imports)
    assert all(not root.endswith(("/site-packages", "/dist-packages")) for root in roots)
    assert any(path.endswith("/os.py") for path in files)


def test_relocated_parser_runtime_admits_the_matching_local_image_only(tmp_path, monkeypatch):
    runtime = tmp_path / "Relocated Atlas" / "python"
    original = tmp_path / "build-prefix"
    name = "libpython3.13.dylib"
    local = runtime / "lib" / name
    old = original / "lib" / name
    for path in (local, old, local.with_name("unrelated.dylib")):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    monkeypatch.setattr(document_worker.sys, "prefix", str(runtime))
    monkeypatch.setattr(document_worker.sys, "base_prefix", str(runtime))
    monkeypatch.setattr(document_worker.sys, "platform", "darwin")
    values = {"LIBDIR": str(old.parent), "LDLIBRARY": name, "INSTSONAME": name}
    monkeypatch.setattr(document_worker.sysconfig, "get_config_var", values.get)
    assert document_worker._shared_runtime_files() == [str(local)]
    local.unlink()
    local.symlink_to(old)
    assert document_worker._shared_runtime_files() == []


@pytest.mark.skipif(sys.platform != "darwin", reason="shipping macOS parser profile only")
def test_mac_parser_rejects_a_readable_synthetic_file_outside_its_runtime(tmp_path):
    from native_crash_summary import recent_startup_denials

    canary = tmp_path / "synthetic-not-a-document.txt"
    canary.write_text("only a test fixture", encoding="utf-8")
    script = """
import sys
from pathlib import Path
from atlas_core.sandbox import install_network_deny
install_network_deny(allow_unix=False)
try:
    Path(sys.argv[1]).read_bytes()
except PermissionError:
    print('refused')
else:
    raise AssertionError('parser read a file it was not given')
"""
    roots, files, imports = document_worker._runtime_paths()
    prefix = document_worker.sandbox.document_launch_prefix(roots, files, sys.executable)
    command = [*prefix, sys.executable, "-P", "-S", "-c", script, str(canary)]
    try:
        assert document_worker._exchange(command, b"", import_paths=imports) == b"refused\n"
    except ExtractionError:
        if os.environ.get("GITHUB_ACTIONS") != "true":
            raise
        # Test-only startup probe, same profile and no document argument.
        sentinel = (
            "print('interpreter', flush=True); from atlas_core import document_worker; "
            "print('imports', flush=True); document_worker.sandbox.install_network_deny(allow_unix=False); print('attested', flush=True)"
        )
        with subprocess.Popen(
            [*prefix, sys.executable, "-P", "-S", "-c", sentinel],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={"PYTHONPATH": os.pathsep.join(imports), "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1"},
            cwd="/",
        ) as process:
            try:
                stdout, _ = process.communicate(timeout=8)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()
                pytest.fail("Document parser startup probe timed out.", pytrace=False)
            phase = next((name for name in ("attested", "imports", "interpreter") if name.encode() in stdout.splitlines()), "before interpreter")
            denial = recent_startup_denials(process.pid)
        pytest.fail(f"Document parser unavailable: startup probe {phase}; exit {process.returncode}; denials: {denial}.", pytrace=False)


def test_mixed_pdf_page_can_keep_its_text_only_when_also_marked_for_review():
    from atlas_core.document_worker import _decode

    good = b'{"text":"actual content","blocks":[[0,14]],"pages":[0],"review_pages":[1],"review_text_pages":[1]}'
    assert _decode(good).review_pages == (1,)
    for bad in (
        good.replace(b'"review_pages":[1]', b'"review_pages":[]'),
        good.replace(b'"review_text_pages":[1]', b'"review_text_pages":[]'),
        good.replace(b'"actual content"', b'"              "'),
    ):
        with pytest.raises(ExtractionError, match="unreadable"):
            _decode(bad)


def test_native_document_ocr_candidate_cannot_substitute_a_page_or_return_invalid_geometry():
    import hashlib
    import json

    from atlas_core.document_worker import _ocr_lines

    pdf = b"synthetic version-bound PDF bytes"
    digest = hashlib.sha256(pdf).hexdigest()
    line = {"text": "Draft text", "confidence": 0.96, "region": [0.1, 0.1, 0.5, 0.15]}

    def report(line_info=None, **extra):
        value = {"sha256": digest, "page": 2, "lines": [line if line_info is None else line_info]} | extra
        return json.dumps(value).encode()

    assert _ocr_lines(report(), pdf, 2) == [line]
    for bad in (
        report(page=3),
        report(sha256="0" * 64),
        report(line | {"confidence": float("nan")}),
        report(line | {"region": [0.8, 0.1, 0.5, 0.15]}),
        report(line | {"text": "bad\u202eorder"}),
    ):
        with pytest.raises(ExtractionError, match=r"^unreadable$"):
            _ocr_lines(bad, pdf, 2)


def test_native_document_ocr_qualification_uses_the_same_sandbox_for_a_fixed_fixture(monkeypatch, tmp_path):
    import hashlib
    import json

    from atlas_core import sandbox

    helper = tmp_path / "AtlasDocumentOCR"
    helper.write_text("synthetic binary placeholder", encoding="utf-8")
    helper.chmod(0o700)
    fixture = b"%PDF-1.7 synthetic raster fixture"
    expected_text = "ATLAS OCR 4729"
    attempts = []

    def launch(read_roots, read_files, executable):
        assert read_roots == [] and read_files == [] and executable == str(helper)
        return ["fixture-sandbox"]

    def exchange(command, payload, **_):
        assert command[0] == "fixture-sandbox" and command[1] == str(helper)
        attempts.append(command[2])
        if command[2] == "--fixed-qualification-pdf":
            assert payload == b""
            return fixture
        assert payload == fixture and command[2] == "1"
        return json.dumps(
            {
                "sha256": hashlib.sha256(fixture).hexdigest(),
                "page": 1,
                "lines": [{"text": expected_text, "confidence": 0.92, "region": [0, 0, 1, 1]}],
            }
        ).encode()

    monkeypatch.setattr(document_worker.sys, "platform", "darwin")
    monkeypatch.setattr(sandbox, "document_launch_prefix", launch)
    monkeypatch.setattr(document_worker, "_exchange", exchange)
    adapter = document_worker.NativeDocumentOCR(helper)
    adapter.qualify()
    assert attempts == ["--fixed-qualification-pdf", "1"]
    expected_text = "WRONG OCR"
    with pytest.raises(document_worker.OCRQualificationError, match=r"^unreadable$") as caught:
        adapter.qualify()
    assert caught.value.stage == "recognition-threshold"


@pytest.mark.parametrize(
    ("case", "stage"),
    [
        ("missing-helper", "helper-preflight"),
        ("fixture-failed", "fixture-invocation"),
        ("bad-pdf", "fixture-shape"),
        ("bad-vision-reply", "vision-or-reply"),
    ],
)
def test_native_ocr_qualification_reports_only_a_fixed_failure_stage(monkeypatch, tmp_path, case, stage):
    helper = tmp_path / "AtlasDocumentOCR"
    if case != "missing-helper":
        helper.write_text("synthetic executable", encoding="utf-8")
        helper.chmod(0o700)

    def launch(read_roots, read_files, executable):
        assert read_roots == [] and read_files == [] and executable == str(helper)
        return ["fixture-sandbox"]

    def exchange(command, payload, **_):
        if command[2] == "--fixed-qualification-pdf":
            assert payload == b""
            if case == "fixture-failed":
                raise OSError("private diagnostic detail not retained")
            return b"not a PDF" if case == "bad-pdf" else b"%PDF-1.7 synthetic"
        return b"invalid Vision reply"

    monkeypatch.setattr(document_worker.sys, "platform", "darwin")
    monkeypatch.setattr(document_worker.sandbox, "document_launch_prefix", launch)
    monkeypatch.setattr(document_worker, "_exchange", exchange)
    with pytest.raises(document_worker.OCRQualificationError, match=r"^unreadable$") as caught:
        document_worker.NativeDocumentOCR(helper).qualify()
    assert caught.value.stage == stage
