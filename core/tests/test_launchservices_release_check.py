"""Check the release's launch path and process identity without starting a Mac application."""

import os
import runpy
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check_packaged_mac.py"


def test_release_uses_launchservices_for_the_whole_verified_bundle(tmp_path):
    check = runpy.run_path(str(SCRIPT))
    bundle = tmp_path / "Atlas Test.app"
    binary = bundle / "Contents/MacOS/Atlas"
    assert check["launch_command"](binary, launchservices=True) == ["/usr/bin/open", "-n", "-W", str(bundle)]
    assert check["launch_command"](binary, launchservices=False) == [str(binary)]


def test_only_the_exact_extracted_app_parent_is_accepted_for_the_core(monkeypatch, tmp_path):
    check = runpy.run_path(str(SCRIPT))
    delivered = tmp_path / "Atlas Test.app/Contents/MacOS/Atlas"
    generic = tmp_path / "Other.app/Contents/MacOS/Atlas"
    uid = os.getuid()
    result = SimpleNamespace(stdout=f"200 1 {uid} {generic}\n300 1 {uid} {delivered}\n301 300 {uid} /bin/python\n201 200 {uid} /bin/python\n")
    monkeypatch.setattr("subprocess.run", lambda *args, **kwargs: result)
    assert check["app_process"](delivered, 301) == 300
    assert check["app_process"](delivered, 201) is None
    assert check["app_process"](generic, 301) is None


def test_clean_release_launch_rejects_an_existing_profile_or_owner_keychain(monkeypatch, tmp_path):
    script = runpy.run_path(str(SCRIPT))
    clean = script["clean_launchservices_profile"]
    monkeypatch.setitem(clean.__globals__, "sys", SimpleNamespace(platform="darwin"))
    calls = []

    def run(command, **_kwargs):
        calls.append(command)
        return SimpleNamespace(returncode=44)

    monkeypatch.setattr("subprocess.run", run)
    existing = tmp_path / "existing"
    existing.mkdir()
    with pytest.raises(script["LaunchCheckError"], match="clean, disposable"):
        clean(existing)
    assert calls == []
    clean(tmp_path / "clean")
    assert [command[-1] for command in calls] == ["atlas-owner-client", "atlas-owner-client-id"]
    monkeypatch.setattr("subprocess.run", lambda *_args, **_kwargs: SimpleNamespace(returncode=0))
    with pytest.raises(script["LaunchCheckError"], match="no Atlas owner identity"):
        clean(tmp_path / "clean")


def test_release_launch_refuses_a_missing_different_or_linked_active_model(tmp_path):
    check = runpy.run_path(str(SCRIPT))["installed_release_generation"]
    bundle, support = tmp_path / "Atlas.app", tmp_path / "disposable"
    included, active = bundle / "Contents/Resources/AtlasModel/OfflinePack", support / "core/models"
    included.mkdir(parents=True)
    active.mkdir(parents=True)
    (included / "manifest.json").write_bytes(b"signed generation")
    (included / "manifest.sig").write_bytes(b"s" * 64)
    assert not check(support, bundle)
    (active / "manifest.json").write_bytes(b"previous model")
    (active / "manifest.sig").write_bytes(b"s" * 64)
    assert not check(support, bundle)
    (active / "manifest.json").write_bytes(b"signed generation")
    assert check(support, bundle)
    (active / "manifest.sig").unlink()
    (active / "manifest.sig").symlink_to(included / "manifest.sig")
    assert not check(support, bundle)


def test_release_hashes_the_installed_model_files_with_the_exact_bundled_key(monkeypatch, tmp_path):
    script = runpy.run_path(str(SCRIPT))
    verify = script["verify_installed_release_pack"]
    bundle, support = tmp_path / "Atlas.app", tmp_path / "profile"
    resources, active = bundle / "Contents/Resources", support / "core/models"
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        assert kwargs["check"] is True and kwargs["stdin"] == subprocess.DEVNULL

    monkeypatch.setitem(verify.__globals__, "_release_generation_snapshot", lambda *_: ((1, 2),))
    monkeypatch.setattr("subprocess.run", run)
    verify(support, bundle)
    assert calls == [
        [
            str(resources / "python/bin/python3"),
            "-I",
            "-B",
            "-m",
            "atlas_core.maintenance",
            "verify-release-model-pack",
            str(active),
            str(resources / "AtlasModel/manifest.pub"),
        ]
    ]

    def failed(command, **_kwargs):
        raise subprocess.CalledProcessError(1, command)

    monkeypatch.setattr("subprocess.run", failed)
    with pytest.raises(script["LaunchCheckError"], match="installed model files failed"):
        verify(support, bundle)


def test_read_back_rejects_an_installed_store_replaced_with_identical_headers(monkeypatch, tmp_path):
    script = runpy.run_path(str(SCRIPT))
    bundle, support = tmp_path / "Atlas.app", tmp_path / "profile"
    included, active = bundle / "Contents/Resources/AtlasModel/OfflinePack", support / "core/models"
    included.mkdir(parents=True)
    active.parent.mkdir(parents=True)
    (included / "manifest.json").write_bytes(b"signed manifest")
    (included / "manifest.sig").write_bytes(b"s" * 64)
    shutil.copytree(included, active)
    (active / "weights").write_bytes(b"synthetic weights")

    def exchange_after_read_back(*_args, **_kwargs):
        active.rename(active.with_name("previous"))
        shutil.copytree(included, active)
        (active / "weights").write_bytes(b"unverified replacement")

    monkeypatch.setattr("subprocess.run", exchange_after_read_back)
    assert script["installed_release_generation"](support, bundle)
    with pytest.raises(script["LaunchCheckError"], match="changed during read-back"):
        script["verify_installed_release_pack"](support, bundle)


def test_release_never_accepts_a_different_core_after_the_model_readback(monkeypatch, tmp_path):
    script = runpy.run_path(str(SCRIPT))
    verify = script["_verify_started"]
    app = object()
    executable = tmp_path / "Atlas.app/Contents/MacOS/Atlas"
    support = tmp_path / "disposable-owner"
    initial = (301, 123.0)
    observed = iter((initial, (302, 124.0)))
    calls = []

    def await_condition(check, _message, process, **_kwargs):
        assert process is app
        return check()

    monkeypatch.setitem(verify.__globals__, "wait_for", await_condition)
    monkeypatch.setitem(verify.__globals__, "confirmed_activation", lambda *_: next(observed))
    monkeypatch.setitem(verify.__globals__, "signed_requests", lambda *_args, **_kwargs: {"owner:after-activation"})
    monkeypatch.setitem(verify.__globals__, "verify_installed_release_pack", lambda data, bundle: calls.append((data, bundle)))
    with pytest.raises(script["LaunchCheckError"], match="process or model changed"):
        verify(app, executable, support, "owner", set(), 300, 299)
    assert calls == [(support, executable.parents[2])]


def test_release_launch_counts_only_complete_nonces_for_the_current_owner_after_start(tmp_path):
    check = runpy.run_path(str(SCRIPT))["signed_requests"]
    ledger = tmp_path / "ledger"
    ledger.write_text("1.2 owner:old\n2.1 owner:new\n2.3 other:nonce\ninf owner:bad\n2.9 owner:partial")
    assert check(ledger, "owner", after=2.0) == {"owner:new"}


def test_release_activation_uses_only_core_that_started_after_the_exact_model_was_written(monkeypatch, tmp_path):
    check = runpy.run_path(str(SCRIPT))["confirmed_activation"]
    bundle, support = tmp_path / "Atlas.app", tmp_path / "profile"
    executable = bundle / "Contents/MacOS/Atlas"
    included, active = bundle / "Contents/Resources/AtlasModel/OfflinePack", support / "core/models"
    included.mkdir(parents=True)
    active.mkdir(parents=True)
    record = support / "run/core.pid"
    record.parent.mkdir()
    record.touch()
    for path in (included, active):
        (path / "manifest.json").write_bytes(b"synthetic release manifest")
        (path / "manifest.sig").write_bytes(b"s" * 64)
    os.utime(record, ns=(1_000_000_000, 1_000_000_000))
    for name in ("manifest.json", "manifest.sig"):
        os.utime(active / name, ns=(2_000_000_000, 2_000_000_000))
    monkeypatch.setitem(check.__globals__, "core_pid", lambda _: 301)
    monkeypatch.setitem(check.__globals__, "app_process", lambda binary, pid: 300 if binary == executable and pid == 301 else None)
    assert check(support, bundle, executable, 300) is None  # matching files alone do not prove the old process loaded them
    os.utime(record, ns=(3_000_000_000, 3_000_000_000))
    assert check(support, bundle, executable, 300) == (301, 3.0)
    assert check(support, bundle, executable, 999) is None
    assert check(support, bundle, executable, None) is None

    def change_during_lookup(*_):
        os.utime(record, ns=(4_000_000_000, 4_000_000_000))
        return 300

    monkeypatch.setitem(check.__globals__, "app_process", change_during_lookup)
    assert check(support, bundle, executable, 300) is None


def test_relative_framework_links_work_after_relocation(tmp_path):
    check = runpy.run_path(str(SCRIPT))
    bundle = tmp_path / "Atlas.app"
    library = bundle / "Contents" / "Frameworks" / "A.framework"
    version = library / "Versions" / "A"
    version.mkdir(parents=True)
    (version / "A").write_bytes(b"fixture")
    (library / "Versions" / "Current").symlink_to("A")
    (library / "A").symlink_to("Versions/Current/A")
    check["check_bundle_links"](bundle)
    elsewhere = tmp_path / "new-place"
    elsewhere.mkdir()
    delivery = elsewhere / bundle.name
    shutil.copytree(bundle, delivery, symlinks=True)
    check["check_bundle_links"](delivery)


@pytest.mark.parametrize("problem", ["escape", "absolute", "cycle", "dangling", "non_file", "ancestor"])
def test_unusable_package_links_are_refused_without_reading_the_destination(tmp_path, problem):
    check = runpy.run_path(str(SCRIPT))
    bundle = tmp_path / "Atlas.app"
    resources = bundle / "Contents" / "Resources"
    resources.mkdir(parents=True)
    outside = tmp_path / "unrelated.txt"
    outside.write_bytes(b"synthetic outside data")
    link = resources / "python"
    if problem == "escape":
        link.symlink_to("../../../unrelated.txt")
    elif problem == "absolute":
        link.symlink_to(outside)
    elif problem == "cycle":
        link.symlink_to("other")
        (resources / "other").symlink_to("python")
    elif problem == "dangling":
        link.symlink_to("missing")
    elif problem == "ancestor":
        link.symlink_to("..")
    else:
        os.mkfifo(link)
    with pytest.raises(check["LaunchCheckError"]):
        check["check_bundle_links"](bundle)
    assert outside.read_bytes() == b"synthetic outside data"


def test_packaging_refuses_a_file_with_an_alias_outside_the_app(tmp_path):
    check = runpy.run_path(str(SCRIPT))
    bundle = tmp_path / "Atlas.app"
    bundle.mkdir()
    original = tmp_path / "outside.txt"
    original.write_text("synthetic outside data", encoding="utf-8")
    alias = bundle / "contents"
    os.link(original, alias)
    with pytest.raises(check["LaunchCheckError"], match="location outside"):
        check["check_bundle_links"](bundle)
    assert original.read_text(encoding="utf-8") == "synthetic outside data"


def test_repeated_internal_file_inodes_are_ordinary_bundle_resources(tmp_path):
    check = runpy.run_path(str(SCRIPT))
    bundle = tmp_path / "Atlas.app"
    bundle.mkdir()
    original = bundle / "candidate.model"
    original.write_text("synthetic signed model", encoding="utf-8")
    os.link(original, bundle / "copy.model")
    check["check_bundle_links"](bundle)


def test_full_release_ocr_requires_manifest_and_reexecutes_the_exact_bundled_helper(monkeypatch, tmp_path):
    import plistlib
    import subprocess

    check = runpy.run_path(str(SCRIPT))
    bundle = tmp_path / "Atlas.app"
    contents = bundle / "Contents"
    helper = contents / "MacOS/AtlasDocumentOCR"
    runtime = contents / "Resources/python/bin/python3"
    for path in (helper, runtime):
        path.parent.mkdir(parents=True)
        path.write_text("synthetic-executable")
        path.chmod(0o700)
    info = contents / "Info.plist"
    calls = []
    monkeypatch.setattr("subprocess.run", lambda command, **kwargs: calls.append((command, kwargs)))
    info.write_bytes(plistlib.dumps({"AtlasDocumentOCRQualified": 1}))
    with pytest.raises(check["LaunchCheckError"], match="not qualified"):
        check["check_release_ocr"](bundle)
    assert not calls
    info.write_bytes(plistlib.dumps({"AtlasDocumentOCRQualified": True}))
    check["check_release_ocr"](bundle)
    [call] = calls
    assert call[0][0] == runtime and call[0][-1] == helper
    assert "NativeDocumentOCR" in call[0][-2] and call[1]["timeout"] == 35

    def refuse(*_args, **_kwargs):
        raise subprocess.CalledProcessError(1, ["synthetic"])

    monkeypatch.setattr("subprocess.run", refuse)
    with pytest.raises(check["LaunchCheckError"], match="own sandbox"):
        check["check_release_ocr"](bundle)
    helper.unlink()
    helper.symlink_to(runtime)
    with pytest.raises(check["LaunchCheckError"], match="missing its bundled"):
        check["check_release_ocr"](bundle)


def test_full_release_accepts_only_the_exact_approved_public_mail_clients(tmp_path):
    import plistlib

    check = runpy.run_path(str(SCRIPT))
    bundle = tmp_path / "Atlas.app"
    plist = bundle / "Contents/Info.plist"
    plist.parent.mkdir(parents=True)
    gmail = "synthetic.apps.googleusercontent.com"
    outlook = "00000000-0000-0000-0000-000000000001"
    with pytest.raises(check["LaunchCheckError"]):
        check["check_release_mail_clients"](bundle, {})
    plist.write_bytes(plistlib.dumps({}))
    with pytest.raises(check["LaunchCheckError"], match="requires at least one"):
        check["check_release_mail_clients"](bundle, {})
    plist.write_bytes(plistlib.dumps({"AtlasGmailDesktopClientID": gmail}))
    check["check_release_mail_clients"](bundle, {"ATLAS_GMAIL_DESKTOP_CLIENT_ID": gmail})
    with pytest.raises(check["LaunchCheckError"], match="does not match"):
        check["check_release_mail_clients"](bundle, {"ATLAS_GMAIL_DESKTOP_CLIENT_ID": "different.apps.googleusercontent.com"})
    plist.write_bytes(plistlib.dumps({"AtlasGmailDesktopClientID": gmail, "AtlasOutlookDesktopClientID": outlook}))
    with pytest.raises(check["LaunchCheckError"], match="does not match"):
        check["check_release_mail_clients"](bundle, {"ATLAS_GMAIL_DESKTOP_CLIENT_ID": gmail})
    check["check_release_mail_clients"](bundle, {"ATLAS_GMAIL_DESKTOP_CLIENT_ID": gmail, "ATLAS_OUTLOOK_DESKTOP_CLIENT_ID": outlook})
    signing = (SCRIPT.parent / "sign_and_notarize.sh").read_text()
    assert signing.index('--require-mail-clients "$app"') < signing.index("run xcrun notarytool submit")
    assert signing.index('--require-mail-clients "$delivered"') < signing.index('--publish-verified-archive "$distribution"')
