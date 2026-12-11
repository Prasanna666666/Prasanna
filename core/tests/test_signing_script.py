"""Stage 7: the signing and notarisation script cannot run without an Apple Developer ID, refuses a wrong identity, never takes a secret, and its dry run shows the exact order of steps."""

from __future__ import annotations

import os
import subprocess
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


def test_the_dry_run_lists_every_step_in_order_and_prints_no_secret():
    done = run("Atlas.app", "--dry-run", DEVELOPER_ID="Developer ID Application: Test (ABCDE12345)", NOTARY_PROFILE="atlas-notary")
    lines = done.stdout.splitlines()
    assert done.returncode == 0
    order = [
        "find Atlas.app/Contents",
        "codesign --force --options runtime --timestamp --sign",
        "codesign --verify --deep --strict",
        "ditto -c -k --keepParent",
        "xcrun notarytool submit",
        "xcrun stapler staple",
        "xcrun stapler validate",
        "spctl --assess",
        "ditto -c -k --keepParent Atlas.app ./.atlas-notary-preview/distribution.zip",
        "mv -f --",
    ]
    positions = [next(i for i, line in enumerate(lines) if line.startswith(step)) for step in order]
    assert positions == sorted(positions) and len(set(positions)) == len(order)  # nested code is signed before the app, and notarisation comes before stapling
    assert "--keychain-profile atlas-notary" in done.stdout and "password" not in done.stdout.lower() and "--options runtime" in done.stdout


@pytest.mark.parametrize("gatekeeper", ["accept", "reject"])
def test_distribution_archive_is_replaced_only_after_the_ticket_passes_gatekeeper(tmp_path, gatekeeper):
    app = tmp_path / "Atlas test.app"
    contents = app / "Contents"
    contents.mkdir(parents=True)
    ticket = contents / "ticket"
    ticket.write_text("unsigned")
    output = tmp_path / "Atlas test-notarize.zip"
    output.write_text("previous distribution")

    commands = tmp_path / "bin"
    commands.mkdir()
    shim = commands / "codesign"
    shim.write_text("""#!/bin/bash
set -euo pipefail
case "${0##*/}" in
  ditto) cp "$4/Contents/ticket" "$5" ;;
  xcrun)
    case "$1 $2" in
      "notarytool submit") test "$(cat "$3")" = unsigned ;;
      "stapler staple") printf %s stapled > "$3/Contents/ticket" ;;
      "stapler validate") test "$(cat "$3/Contents/ticket")" = stapled ;;
    esac ;;
  spctl) test "$ATLAS_TEST_GATEKEEPER" = accept ;;
esac
""")
    shim.chmod(0o755)
    for name in ("ditto", "xcrun", "spctl"):
        (commands / name).symlink_to(shim)
    result = run(
        str(app),
        DEVELOPER_ID="Developer ID Application: Test (ABCDE12345)",
        NOTARY_PROFILE="atlas-notary",
        ATLAS_TEST_GATEKEEPER=gatekeeper,
        PATH=f"{commands}:{ENV['PATH']}",
    )
    if gatekeeper == "accept":
        assert result.returncode == 0 and output.read_text() == "stapled"
    else:
        assert result.returncode != 0 and output.read_text() == "previous distribution"
    assert not list(tmp_path.glob(".atlas-notary.*"))


def test_the_script_takes_no_password_or_key_argument():
    text = SCRIPT.read_text()
    assert "--password" not in text and "--apple-id" not in text and "--key " not in text and "set -euo pipefail" in text
