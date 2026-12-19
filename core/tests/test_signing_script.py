"""Stage 7: the signing and notarisation script cannot run without an Apple Developer ID, refuses a wrong identity, never takes a secret, and its dry run shows the exact order of steps."""

from __future__ import annotations

import os
import plistlib
import subprocess
import sys
from hashlib import sha256
from pathlib import Path

import pytest

pytestmark = pytest.mark.criterion(15)
SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "sign_and_notarize.sh"
ENV = {"PATH": os.environ["PATH"]}


def run(*args, **env):
    return subprocess.run(["bash", str(SCRIPT), *args], capture_output=True, text=True, env={**ENV, **env}, check=False, timeout=30)


def test_without_a_developer_id_or_a_notary_profile_it_refuses_with_its_own_code():
    assert run("Atlas.app").returncode == 2 and "DEVELOPER_ID" in run("Atlas.app").stderr
    assert run("Atlas.app", DEVELOPER_ID="Developer ID Application: Test (ABCDE12345)").returncode == 2
    assert run().returncode == 64


def test_only_a_developer_id_application_identity_is_accepted():
    done = run("Atlas.app", "--dry-run", DEVELOPER_ID="Apple Development: Test (ABCDE12345)", NOTARY_PROFILE="p")
    assert done.returncode == 2 and "Developer ID Application" in done.stderr


def test_read_only_prerequisite_check_lists_multiple_missing_inputs_without_printing_values():
    done = run("--check-prerequisites", DEVELOPER_ID="wrong synthetic identity", ATLAS_MODEL_KEY_SHA256="private invalid fingerprint")
    assert done.returncode == 2
    assert "missing: Developer ID Application identity configuration" in done.stdout
    assert "missing: notarization profile configuration" in done.stdout
    assert "missing: approved offline model pack directory" in done.stdout
    assert "missing: approved model signing fingerprint configuration" in done.stdout
    assert "wrong synthetic identity" not in done.stdout and "private invalid fingerprint" not in done.stdout
    assert "notarytool submit" not in done.stdout


def test_read_only_prerequisite_check_distinguishes_an_intel_mac_for_offline_verification(tmp_path):
    uname = tmp_path / "uname"
    uname.write_text('#!/bin/sh\ncase "$1" in -s) echo Darwin;; -m) echo x86_64;; esac\n')
    uname.chmod(0o700)
    done = run("--check-prerequisites", PATH=f"{tmp_path}:{ENV['PATH']}")
    assert done.returncode == 2
    assert "missing: Apple silicon for production offline inference verification" in done.stdout
    assert "missing: macOS release host" not in done.stdout


def test_the_dry_run_lists_every_step_in_order_and_prints_no_secret():
    done = run("Atlas.app", "--dry-run", DEVELOPER_ID="Developer ID Application: Test (ABCDE12345)", NOTARY_PROFILE="atlas-notary")
    lines = done.stdout.splitlines()
    assert done.returncode == 0
    order = [
        "python3 " + str(SCRIPT.parent / "check_packaged_mac.py") + " --bundle-links Atlas.app",
        "python3 " + str(SCRIPT.parent / "check_packaged_mac.py") + " --release-ocr Atlas.app",
        "ditto Atlas.app ./.atlas-notary-preview/Atlas.app",
        "./.atlas-notary-preview/Atlas.app/Contents/Resources/python/bin/python3 -I -B -m atlas_core.maintenance stage-release-model-pack",
        "./.atlas-notary-preview/Atlas.app/Contents/Resources/python/bin/python3 -I -B -m atlas_core.maintenance verify-release-model-pack",
        "python3 " + str(SCRIPT.parent / "check_packaged_mac.py") + " --stage-strict-local-model ./.atlas-notary-preview/Atlas.app",
        "./.atlas-notary-preview/Atlas.app/Contents/Resources/python/bin/python3 -I -B -m atlas_core.maintenance check-release-strict-inference",
        "find ./.atlas-notary-preview/Atlas.app/Contents",
        "codesign --force --options runtime --timestamp --sign",
        "codesign --verify --deep --strict",
        "ditto -c -k --keepParent",
        "xcrun notarytool submit",
        "python3 " + str(SCRIPT.parent / "check_packaged_mac.py") + " --accepted-notary-receipt",
        "xcrun stapler staple",
        "xcrun stapler validate",
        "spctl --assess",
        "ditto -c -k --keepParent ./.atlas-notary-preview/Atlas.app ./.atlas-notary-preview/distribution.zip",
        "shasum -a 256 ./.atlas-notary-preview/distribution.zip",
        "wc -c ./.atlas-notary-preview/distribution.zip",
        "ditto -x -k ./.atlas-notary-preview/distribution.zip ./.atlas-notary-preview/round-trip",
        "codesign --verify --deep --strict --verbose=2 ./.atlas-notary-preview/round-trip/Atlas.app",
        "xcrun stapler validate ./.atlas-notary-preview/round-trip/Atlas.app",
        "spctl --assess --type execute --verbose=2 ./.atlas-notary-preview/round-trip/Atlas.app",
        "python3 " + str(SCRIPT.parent / "check_packaged_mac.py") + " --release-ocr ./.atlas-notary-preview/round-trip/Atlas.app",
        "./.atlas-notary-preview/round-trip/Atlas.app/Contents/Resources/python/bin/python3 -I -B -m atlas_core.maintenance verify-release-model-pack",
        "python3 " + str(SCRIPT.parent / "check_packaged_mac.py") + " --require-strict-local-model ./.atlas-notary-preview/round-trip/Atlas.app",
        "./.atlas-notary-preview/round-trip/Atlas.app/Contents/Resources/python/bin/python3 -I -B -m atlas_core.maintenance check-release-strict-inference",
        "python3 " + str(SCRIPT.parent / "check_packaged_mac.py") + " --publish-verified-archive",
    ]
    positions = [next(i for i, line in enumerate(lines) if line.startswith(step)) for step in order]
    assert positions == sorted(positions) and len(set(positions)) == len(order)  # nested code is signed before the app, and notarisation comes before stapling
    assert "check_packaged_mac.py --launchservices" in done.stderr
    assert "--keychain-profile atlas-notary" in done.stdout and "password" not in done.stdout.lower() and "--options runtime" in done.stdout


def test_existing_xpc_service_is_refused_before_any_dry_run_signing_step(tmp_path):
    app = tmp_path / "Atlas test.app"
    (app / "Contents" / "XPCServices" / "Synthetic private helper.XPC").mkdir(parents=True)
    done = run(str(app), "--dry-run", DEVELOPER_ID="Developer ID Application: Test (ABCDE12345)", NOTARY_PROFILE="atlas-notary")
    assert done.returncode == 2 and done.stdout == ""
    assert "XPC services require a separate reviewed signing profile" in done.stderr
    assert "Synthetic private helper" not in done.stderr


@pytest.mark.parametrize(
    "gatekeeper",
    [
        "accept",
        "reject",
        "reject_extracted",
        "reject_key",
        "reject_pack",
        "reject_extracted_pack",
        "reject_inference",
        "reject_presigning_inference",
        "reject_strict_marker",
        "reject_launch",
        "missing_pack",
        "reject_notary",
        "invalid_notary",
        "archive_changed",
        "reject_source_link",
        "reject_extracted_link",
        "reject_source_ocr",
        "reject_staged_xpc",
        "reject_extracted_ocr",
        "reject_source_mail",
        "reject_extracted_mail",
        "reject_egress",
    ],
)
def test_distribution_archive_is_replaced_only_after_the_ticket_passes_gatekeeper(tmp_path, gatekeeper):
    app = tmp_path / "Atlas test.app"
    contents = app / "Contents"
    contents.mkdir(parents=True)
    plist = contents / "Info.plist"
    gmail = "synthetic.apps.googleusercontent.com"
    mail_client = "wrong.apps.googleusercontent.com" if gatekeeper == "reject_source_mail" else gmail
    original_plist = plistlib.dumps({"AtlasRequiresBundledCore": True, "Fixture": "unchanged", "AtlasGmailDesktopClientID": mail_client})
    plist.write_bytes(original_plist)
    key = contents / "Resources/AtlasModel/manifest.pub"
    key.parent.mkdir(parents=True)
    key.write_bytes(b"x" * 32)
    pack = tmp_path / "Approved pack"
    if gatekeeper != "missing_pack":
        pack.mkdir()
    bundled_python = contents / "Resources/python/bin/python3"
    bundled_python.parent.mkdir(parents=True)
    bundled_python.write_text("""#!/bin/bash
set -euo pipefail
if [ "${4:-}" = atlas_core.release_egress ]; then
  [[ "$0" = */round-trip/* ]]
  [ "$ATLAS_TEST_GATEKEEPER" != reject_egress ]
  exit
fi
set -- "${@:5}"
resources="${0%/python/bin/python3}/AtlasModel"
if [ "$1" = stage-release-model-pack ]; then
  test "$2" = "$ATLAS_MODEL_PACK"
  test "$3" = "$resources/manifest.pub"
  test "$4" = "$resources/OfflinePack"
  if [ "$ATLAS_TEST_GATEKEEPER" = reject_pack ]; then exit 1; fi
  mkdir "$4"
  printf %s "verified weights" > "$4/asset"
else
  if [ "$1" = check-release-strict-inference ]; then
    if [[ "$0" = */round-trip/* ]]; then
      [ "$ATLAS_TEST_GATEKEEPER" != reject_inference ] || exit 1
    else
      [ "$ATLAS_TEST_GATEKEEPER" != reject_presigning_inference ] || exit 1
    fi
  else
    test "$1" = verify-release-model-pack
  fi
  test "$2" = "$resources/OfflinePack"
  test "$3" = "$resources/manifest.pub"
  test "$(cat "$2/asset")" = "verified weights"
fi
""")
    bundled_python.chmod(0o755)
    ticket = contents / "ticket"
    ticket.write_text("unsigned")
    if gatekeeper == "reject_source_link":
        (contents / "external-runtime").symlink_to(tmp_path / "outside")
    output = tmp_path / "Atlas test-notarize.zip"
    output.write_text("previous distribution")

    commands = tmp_path / "bin"
    commands.mkdir()
    shim = commands / "codesign"
    shim.write_text("""#!/bin/bash
set -euo pipefail
case "${0##*/}" in
  ditto)
    if [ "$#" = 2 ]; then
      cp -pR "$1" "$2"
      if [ "$ATLAS_TEST_GATEKEEPER" = reject_staged_xpc ]; then
        mkdir -p "$2/Contents/XPCServices/Synthetic helper.xpc"
      fi
    elif [ "$1" = -c ]; then
      cp "$4/Contents/ticket" "$5"
    else
      ATLAS_TEST_STAGING="$(dirname "$3")"
      target="$4/Atlas test.app/Contents"
      mkdir -p "$target"
      cp "$3" "$target/ticket"
      cp "$ATLAS_TEST_STAGING/Atlas test.app/Contents/Info.plist" "$target/Info.plist"
      if [ "$ATLAS_TEST_GATEKEEPER" = reject_extracted_mail ]; then
        "$ATLAS_TEST_REAL_PYTHON" -c 'import sys, plistlib; p=sys.argv[1]; d=plistlib.load(open(p, "rb")); d.pop("AtlasGmailDesktopClientID"); plistlib.dump(d, open(p, "wb"))' "$target/Info.plist"
      fi
      if [ "$ATLAS_TEST_GATEKEEPER" = reject_strict_marker ]; then
        rm "$target/Info.plist"
      fi
      mkdir -p "$target/Resources/AtlasModel" "$target/Resources/python/bin"
      cp -p "$ATLAS_TEST_PYTHON" "$target/Resources/python/bin/python3"
      cp -R "$ATLAS_TEST_STAGING/Atlas test.app/Contents/Resources/AtlasModel/OfflinePack" "$target/Resources/AtlasModel/"
      if [ "$ATLAS_TEST_GATEKEEPER" = reject_extracted_pack ]; then
        rm "$target/Resources/AtlasModel/OfflinePack/asset"
      fi
      if [ "$ATLAS_TEST_GATEKEEPER" = reject_extracted_link ]; then
        ln -s ../../../../outside "$target/Resources/external-runtime"
      fi
      if [ "$ATLAS_TEST_GATEKEEPER" = reject_key ]; then
        printf %032d 0 > "$target/Resources/AtlasModel/manifest.pub"
      else
        cp "$ATLAS_TEST_MODEL_KEY" "$target/Resources/AtlasModel/manifest.pub"
      fi
    fi
    ;;
  xcrun)
    case "$1 $2" in
      "notarytool submit")
        test "$(cat "$3")" = unsigned
        test "${@: -2:1}" = --output-format
        test "${@: -1}" = json
        status=Accepted
        if [ "$ATLAS_TEST_GATEKEEPER" = reject_notary ]; then status=Invalid; fi
        if [ "$ATLAS_TEST_GATEKEEPER" = invalid_notary ]; then printf %s invalid; exit 0; fi
        printf '{"id":"00000000-0000-0000-0000-0123456789ab","status":"%s"}' "$status"
        ;;
      "stapler staple") printf %s stapled > "$3/Contents/ticket" ;;
      "stapler validate") test "$(cat "$3/Contents/ticket")" = stapled ;;
    esac ;;
  spctl)
    if [ "$ATLAS_TEST_GATEKEEPER" = reject ]; then exit 1; fi
    if [ "$ATLAS_TEST_GATEKEEPER" = reject_extracted ] && [[ "$5" = */round-trip/* ]]; then exit 1; fi
    ;;
  python3)
    if [ "$2" = --require-clean-profile ]; then exit 0; fi
    if [ "$2" = --release-ocr ]; then
      if [[ "$3" = */round-trip/* ]]; then
        [ "$ATLAS_TEST_GATEKEEPER" != reject_extracted_ocr ]
      else
        [ "$ATLAS_TEST_GATEKEEPER" != reject_source_ocr ]
      fi
      exit
    fi
    if [ "$2" = --accepted-notary-receipt ] || [ "$2" = --publish-verified-archive ] || [ "$2" = --bundle-links ] || [ "$2" = --stage-strict-local-model ] ||
       [ "$2" = --require-strict-local-model ] || [ "$2" = --require-mail-clients ]; then exec "$ATLAS_TEST_REAL_PYTHON" "$@"; fi
    if [ "$ATLAS_TEST_GATEKEEPER" = archive_changed ]; then
      printf %s changed > "$(dirname "$(dirname "$3")")/distribution.zip"
    fi
    [[ "$1" = */check_packaged_mac.py && "$2" = --launchservices && "$3" = */round-trip/*.app ]]
    test "$(cat "$3/Contents/ticket")" = stapled
    [ "$ATLAS_TEST_GATEKEEPER" != reject_launch ]
    ;;
esac
""")
    shim.chmod(0o755)
    for name in ("ditto", "xcrun", "spctl", "python3"):
        (commands / name).symlink_to(shim)
    result = run(
        str(app),
        DEVELOPER_ID="Developer ID Application: Test (ABCDE12345)",
        NOTARY_PROFILE="atlas-notary",
        ATLAS_TEST_GATEKEEPER=gatekeeper,
        ATLAS_TEST_MODEL_KEY=str(key),
        ATLAS_TEST_PYTHON=str(bundled_python),
        ATLAS_TEST_REAL_PYTHON=sys.executable,
        ATLAS_MODEL_PACK=str(pack),
        ATLAS_MODEL_KEY_SHA256=sha256(key.read_bytes()).hexdigest(),
        ATLAS_GMAIL_DESKTOP_CLIENT_ID=gmail,
        ATLAS_OUTLOOK_DESKTOP_CLIENT_ID="",
        PATH=f"{commands}:{ENV['PATH']}",
    )
    if gatekeeper == "accept":
        assert result.returncode == 0 and output.read_text() == "stapled"
        assert result.stdout.strip() == f"atlas-release: sha256={sha256(output.read_bytes()).hexdigest()} bytes={output.stat().st_size}"
    else:
        assert result.returncode != 0 and output.read_text() == "previous distribution"
        assert "atlas-release:" not in result.stdout
    if gatekeeper == "reject_staged_xpc":
        assert "XPC services require a separate reviewed signing profile" in result.stderr
        assert "Synthetic helper" not in result.stderr
        assert not (contents / "XPCServices").exists()
    assert ticket.read_text() == "unsigned" and plist.read_bytes() == original_plist
    assert key.read_bytes() == b"x" * 32 and not (key.parent / "OfflinePack").exists()
    assert not list(tmp_path.glob(".atlas-notary.*"))


def test_the_script_takes_no_password_or_key_argument():
    text = SCRIPT.read_text()
    assert "--password" not in text and "--apple-id" not in text and "--key " not in text and "set -euo pipefail" in text


@pytest.mark.parametrize("key_kind", ["missing", "short", "wrong", "link", "linked_folder", "no_pin"])
def test_a_fresh_install_without_the_approved_pinned_model_key_is_not_signed(tmp_path, key_kind):
    app = tmp_path / "Atlas.app"
    key = app / "Contents/Resources/AtlasModel/manifest.pub"
    key.parent.mkdir(parents=True)
    expected = b"x" * 32
    if key_kind == "link":
        elsewhere = tmp_path / "approved.pub"
        elsewhere.write_bytes(expected)
        key.symlink_to(elsewhere)
    elif key_kind == "linked_folder":
        elsewhere = tmp_path / "external-model-resources"
        elsewhere.mkdir()
        (elsewhere / key.name).write_bytes(expected)
        key.parent.rmdir()
        key.parent.symlink_to(elsewhere, target_is_directory=True)
    elif key_kind != "missing":
        key.write_bytes({"short": b"x", "wrong": b"y" * 32}.get(key_kind, expected))
    previous = tmp_path / "Atlas-notarize.zip"
    previous.write_text("previous distribution")
    result = run(
        str(app),
        DEVELOPER_ID="Developer ID Application: Test (ABCDE12345)",
        NOTARY_PROFILE="atlas-notary",
        ATLAS_MODEL_KEY_SHA256="" if key_kind == "no_pin" else sha256(expected).hexdigest(),
    )
    assert result.returncode == 2
    assert "model key" in result.stderr or "public key fingerprint" in result.stderr
    assert previous.read_text() == "previous distribution" and not list(tmp_path.glob(".atlas-notary.*"))


@pytest.mark.parametrize("kind", ["directory", "symlink", "regular"])
def test_checked_zip_is_published_only_to_the_exact_output_file(tmp_path, kind):
    archive = tmp_path / "verified.zip"
    archive.write_bytes(b"checked bytes")
    output = tmp_path / "release.zip"
    protected = tmp_path / "protected"
    if kind == "directory":
        output.mkdir()
    elif kind == "symlink":
        protected.mkdir()
        output.symlink_to(protected, target_is_directory=True)
    else:
        output.write_bytes(b"previous release")
    command = [
        sys.executable,
        str(SCRIPT.parent / "check_packaged_mac.py"),
        "--publish-verified-archive",
        str(archive),
        str(output),
        sha256(archive.read_bytes()).hexdigest(),
        str(archive.stat().st_size),
    ]
    result = subprocess.run(command, capture_output=True, check=False, timeout=5)
    if kind == "regular":
        assert result.returncode == 0 and output.read_bytes() == b"checked bytes" and not archive.exists()
    else:
        assert result.returncode != 0 and archive.read_bytes() == b"checked bytes" and not list(output.iterdir())


def test_release_output_fsync_failure_before_placement_keeps_the_earlier_archive(tmp_path, monkeypatch):
    import hashlib
    import runpy
    import stat

    namespace = runpy.run_path(str(SCRIPT.with_name("check_packaged_mac.py")))
    publish, error = namespace["publish_verified_archive"], namespace["LaunchCheckError"]
    source, destination = tmp_path / "checked.zip", tmp_path / "release.zip"
    payload = b"checked synthetic archive"
    source.write_bytes(payload)
    destination.write_bytes(b"earlier distribution")
    real = os.fsync

    def refuse_folder(fd):
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            raise OSError("fixture: disk sync refused")
        return real(fd)

    monkeypatch.setattr(os, "fsync", refuse_folder)
    with pytest.raises(error, match="previous output was left unchanged"):
        publish(source, destination, hashlib.sha256(payload).hexdigest(), len(payload))
    assert source.read_bytes() == payload and destination.read_bytes() == b"earlier distribution"


def test_release_output_fsync_failure_after_placement_returns_no_success_receipt(tmp_path, monkeypatch):
    import runpy
    import stat

    namespace = runpy.run_path(str(SCRIPT.with_name("check_packaged_mac.py")))
    source, destination = tmp_path / "checked.zip", tmp_path / "release.zip"
    payload = b"checked synthetic archive"
    source.write_bytes(payload)
    destination.write_bytes(b"earlier distribution")
    calls = 0
    real = os.fsync

    def refuse_final_folder_flush(fd):
        nonlocal calls
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            calls += 1
            if calls == 2:
                raise OSError("fixture: final directory sync refused")
        return real(fd)

    monkeypatch.setattr(os, "fsync", refuse_final_folder_flush)
    with pytest.raises(namespace["LaunchCheckError"], match="final disk sync was not confirmed"):
        namespace["publish_verified_archive"](source, destination, sha256(payload).hexdigest(), len(payload))
    assert calls == 2 and destination.read_bytes() == payload


@pytest.mark.parametrize("changed", ["candidate", "previous-output", "new-output"])
def test_late_archive_path_changes_do_not_replace_the_visible_release(tmp_path, monkeypatch, changed):
    import runpy
    import stat

    namespace = runpy.run_path(str(SCRIPT.with_name("check_packaged_mac.py")))
    publish, error = namespace["publish_verified_archive"], namespace["LaunchCheckError"]
    candidate, output = tmp_path / "distribution.zip", tmp_path / "Atlas-notarize.zip"
    payload = b"exact synthetic verified bytes"
    candidate.write_bytes(payload)
    if changed != "new-output":
        output.write_bytes(b"earlier release")
    replacement = tmp_path / "replacement.zip"
    replacement.write_bytes(b"replacement to leave unchanged")
    real = os.fsync
    swapped = False

    def change_after_bytes_checked(fd):
        nonlocal swapped
        if stat.S_ISDIR(os.fstat(fd).st_mode) and not swapped:
            swapped = True
            replacement.replace(candidate if changed == "candidate" else output)
        return real(fd)

    monkeypatch.setattr(os, "fsync", change_after_bytes_checked)
    with pytest.raises(error, match="before placement"):
        publish(candidate, output, sha256(payload).hexdigest(), len(payload))
    assert output.read_bytes() == (b"earlier release" if changed == "candidate" else b"replacement to leave unchanged")
    assert candidate.read_bytes() == (b"replacement to leave unchanged" if changed == "candidate" else payload)
