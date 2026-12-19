import plistlib
import runpy
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tools" / "hosted_apple_boundary.py"
DIGEST = "1" * 40
PORT = 43210
REPORT = b"fixture marker; read=refused write=refused tcp=refused udp=refused own-temp-write=admitted\n"


def command_result(returncode=0, stdout=b"", stderr=b""):
    return SimpleNamespace(returncode=returncode, stdout=stdout, stderr=stderr)


@pytest.mark.parametrize(
    ("case", "stage", "denied", "refused"),
    [
        ("expected", "limited synthetic runtime passed", True, True),
        ("missed_file_denial", "launch or external denial not established", False, False),
        ("write_created", "launch or external denial not established", False, False),
        ("unexpected_pin_failure", "wrong service pin not proven refused", True, False),
    ],
)
def test_signed_runtime_requires_marker_denials_and_exact_negative_pin(monkeypatch, tmp_path, case, stage, denied, refused):
    script = runpy.run_path(str(SCRIPT))
    checks = script["_checks"]
    host = tmp_path / "FixtureHost"
    invocations = []

    def run(*argv):
        invocations.append(argv)
        if argv[-1] == "positive":
            assert argv == (str(host), DIGEST, str(PORT), "positive")
            if case == "write_created":
                (tmp_path / "outside-write").touch()
            if case == "missed_file_denial":
                return command_result(stdout=b"service started but not denied\n")
            return command_result(stdout=REPORT)
        assert argv == (str(host), "0" * 40, str(PORT), "wrong-pin")
        if case == "unexpected_pin_failure":
            return command_result(returncode=1, stderr=b"private unrelated failure")
        return command_result(stdout=b"wrong exact service pin refused\n")

    monkeypatch.setitem(checks.__globals__, "_run", run)
    monkeypatch.setattr(checks.__globals__["select"], "select", lambda *_: ([], [], []))
    result = checks(host, DIGEST, tmp_path, PORT, (object(), object()))
    assert result == {
        "stage": stage,
        "external_filesystem_denial": denied,
        "wrong_service_pin_refused": refused,
        "production_attestation": False,
    } | ({"loopback_tcp": "refused", "loopback_udp": "refused", "witnesses_received_no_traffic": True,
          "loopback_denial": True, "own_temp_write": "admitted"} if denied else {})
    assert len(invocations) == (2 if denied else 1)


@pytest.mark.parametrize(("tcp", "traffic", "proven"), [(b"refused", False, True), (b"unavailable", False, False),
                                                        (b"admitted", False, False), (b"refused", True, False)])
def test_network_denial_needs_two_policy_refusals_and_clean_live_witnesses(monkeypatch, tmp_path, tcp, traffic, proven):
    checks = runpy.run_path(str(SCRIPT))["_checks"]
    monkeypatch.setitem(checks.__globals__, "_run", lambda *a: command_result(
        stdout=REPORT.replace(b"tcp=refused", b"tcp=" + tcp) if a[-1] == "positive" else b"wrong exact service pin refused\n"))
    monkeypatch.setattr(checks.__globals__["select"], "select", lambda *_: ([object()] if traffic else [], [], []))
    result = checks(tmp_path / "host", DIGEST, tmp_path, PORT, (object(), object()))
    assert result["loopback_denial"] is proven
    assert result["own_temp_write"] == "admitted"
    assert result["production_attestation"] is False


@pytest.mark.parametrize("permitted", [True, False])
def test_service_is_signed_before_host_and_rejects_any_extra_entitlement(monkeypatch, tmp_path, permitted):
    script = runpy.run_path(str(SCRIPT))
    sign = script["_sign_and_pin"]
    host = tmp_path / "Synthetic.app"
    service = host / "Contents" / "XPCServices" / "FixtureProbe.xpc"
    policy = {"com.apple.security.app-sandbox": True}
    if not permitted:
        policy["com.apple.security.network.client"] = True
    commands = []

    def run(*argv):
        commands.append(argv)
        if argv[1:5] == ("--display", "--entitlements", "-", "--xml"):
            return command_result(stdout=plistlib.dumps(policy) if argv[-1] == str(service) else b"")
        return command_result()

    monkeypatch.setitem(sign.__globals__, "_run", run)
    monkeypatch.setitem(sign.__globals__, "_verified_hash", lambda xpc: DIGEST if xpc == service else None)
    if permitted:
        assert sign(host, service) == DIGEST
    else:
        with pytest.raises(script["BoundaryFixtureError"], match="fixture effective entitlements mismatched"):
            sign(host, service)
    assert commands[0][-1] == str(service) and "--entitlements" in commands[0]
    assert commands[1][-1] == str(host) and "--entitlements" not in commands[1]
    assert "--deep" not in commands[0] + commands[1] and "--deep" in commands[2]


@pytest.mark.parametrize("negative_exit", [0, 1, 3])
def test_wrong_code_directory_hash_must_fail_static_identity_check(monkeypatch, tmp_path, negative_exit):
    script = runpy.run_path(str(SCRIPT))
    verified = script["_verified_hash"]
    bundle = tmp_path / "FixtureProbe.xpc"
    invoked = []

    def run(*argv):
        invoked.append(argv)
        if argv[1] == "-d":
            return command_result(stderr=b"CDHash=" + DIGEST.encode() + b"\n")
        requirement = argv[-2]
        assert requirement.startswith('=cdhash H"')  # CLI literal, not a path
        return command_result(returncode=negative_exit if requirement == '=cdhash H"' + "0" * 40 + '"' else 0)

    monkeypatch.setitem(verified.__globals__, "_run", run)
    if negative_exit == 3:
        assert verified(bundle) == DIGEST
    else:
        with pytest.raises(script["BoundaryFixtureError"], match="wrong static service pin was not specifically refused"):
            verified(bundle)
    assert invoked[-1][-2] == '=cdhash H"' + "0" * 40 + '"'


def test_self_hosted_mac_never_attempts_the_signing_fixture(monkeypatch, tmp_path):
    script = runpy.run_path(str(SCRIPT))
    run = script["qualify_fixture"]
    globals_ = run.__globals__
    monkeypatch.setattr(globals_["sys"], "platform", "darwin")
    monkeypatch.setattr(globals_["platform"], "machine", lambda: "arm64")
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("RUNNER_ENVIRONMENT", "self-hosted")
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    assert run() == {
        "stage": "hosted Apple fixture only",
        "external_filesystem_denial": False,
        "wrong_service_pin_refused": False,
        "production_attestation": False,
    }
    assert not list(tmp_path.iterdir())
