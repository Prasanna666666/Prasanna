import runpy
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]


def test_hosted_startup_diagnostic_reports_fixed_milestones_not_worker_output():
    script = runpy.run_path(str(ROOT / "tools" / "hosted_apple_startup.py"))
    summarize = script["startup_result"]
    assert summarize(b"private-path\n", -6) == {"phase": "before interpreter", "exit": -6}
    assert summarize(b"interpreter\nimports\nprivate-path\n", 1) == {"phase": "imports", "exit": 1}
    assert summarize(b"interpreter\nimports\nattested\n", 0) == {"phase": "attested", "exit": 0}


def test_synthetic_model_probe_captures_diagnostic_stderr_only_when_supported():
    script = runpy.run_path(str(ROOT / "tools" / "hosted_apple_startup.py"))
    command = ["confined-launcher", "python3", "-c", script["SENTINEL"]]
    sent = []

    def old_spawn(argv):
        sent.append((argv, False))
        return "old"

    def new_spawn(argv, *, capture_diagnostic_stderr=False):
        sent.append((argv, capture_diagnostic_stderr))
        return "new"

    assert script["synthetic_spawn"](SimpleNamespace(_spawn=old_spawn), command) == "old"
    assert script["synthetic_spawn"](SimpleNamespace(_spawn=new_spawn), command) == "new"
    assert sent == [(command, False), (command, True)]


def test_local_startup_probes_classify_stderr_without_opening_logs(monkeypatch):
    script = runpy.run_path(str(ROOT / "tools" / "hosted_apple_startup.py"))

    def forbidden(*args, **kwargs):
        raise AssertionError("diagnostic report access is forbidden in local mode")

    monkeypatch.setattr(Path, "home", forbidden)
    monkeypatch.setitem(sys.modules, "native_crash_summary", SimpleNamespace(recent_startup_denials=forbidden, recent_termination=forbidden))
    child = SimpleNamespace(pid=4321, returncode=-6, communicate=lambda **_: (b"", b"dyld[4321]: /synthetic/path"))
    assert script["finish"](child, 123.0, collect_system_logs=False) == {
        "phase": "before interpreter",
        "exit": -6,
        "stderr_category": "dynamic loader",
    }


def test_gathering_boot_diagnostics_never_replaces_the_existing_policy():
    script = runpy.run_path(str(ROOT / "tools" / "hosted_apple_startup.py"))
    baseline = '(deny network*)(deny file-write*)(allow process-exec* (literal "synthetic-python"))'
    checked = script["paired_policies"](
        baseline,
        '(deny file-read-data)(allow file-read-data (literal "public-runtime"))(deny process-exec*)',
        '(allow sysctl-read (sysctl-name "hw.ncpu"))(allow mach-lookup)',
    )
    assert checked["compatibility_control"] == baseline
    assert all(value.startswith(baseline) for value in checked.values())
    assert checked["plus_document_read_boundary"][len(baseline) :] == ('(deny file-read-data)(allow file-read-data (literal "public-runtime"))')
    assert checked["plus_no_mach_lookup"][len(baseline) :] == "(deny mach-lookup)"
    assert checked["plus_cpu_system_read_boundary"][len(baseline) :] == '(deny sysctl-read)(allow sysctl-read (sysctl-name "hw.ncpu"))'


def test_document_control_variants_only_read_public_system_or_the_running_runtime(monkeypatch, tmp_path):
    script = runpy.run_path(str(ROOT / "tools" / "hosted_apple_startup.py"))
    controls = script["document_public_startup_controls"]
    calls = []

    def record(*, exact_files=(), public_roots=()):
        calls.append((exact_files, public_roots))
        return {"phase": "before interpreter", "exit": -6}

    monkeypatch.setitem(controls.__globals__, "document_startup", record)
    monkeypatch.setattr(controls.__globals__["sys"], "prefix", str(tmp_path / "synthetic-runtime"))
    monkeypatch.setattr(controls.__globals__["sys"], "base_prefix", str(tmp_path / "synthetic-runtime"))
    evidence = controls()
    expected_controls = 4
    assert len(evidence) == len(calls) == expected_controls
    assert calls[2] == ((), (str(tmp_path / "synthetic-runtime"),))
    assert set(calls[3][0]) == {"/dev/random", "/dev/urandom"}
    assert set(calls[3][1]) == set(calls[0][1] + calls[1][1] + calls[2][1])
    assert all("/" not in paths for _, paths in calls)


def test_early_signal_reports_only_sanitized_synthetic_child_diagnostics(monkeypatch, tmp_path):
    script = runpy.run_path(str(ROOT / "tools" / "hosted_apple_startup.py"))
    seen = []

    def result(root, pid, started, *, include_module):
        assert include_module is True
        seen.append((root, pid, started))
        return "DYLD/5"

    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setitem(
        sys.modules,
        "native_crash_summary",
        SimpleNamespace(
            recent_startup_denials=lambda pid: "file-read-data",
            recent_termination=result,
            recent_exact_loader_denials=lambda pid, start, end: "target redacted",
        ),
    )
    child = SimpleNamespace(pid=4321, returncode=-6, communicate=lambda **_: (b"", b"dyld[4321]: /synthetic/path"))
    assert script["finish"](child, 123.0) == {
        "phase": "before interpreter",
        "exit": -6,
        "stderr_category": "dynamic loader",
        "public_denial_summary": "file-read-data",
        "termination_category": "DYLD/5",
    }
    assert seen == [(tmp_path / "Library" / "Logs" / "DiagnosticReports", 4321, 123.0)]
    child.communicate = lambda **_: (b"interpreter\n", b"private text")
    assert script["finish"](child, 123.0)["stderr_category"] == "unclassified stderr"
    assert len(seen) == 1
    child.communicate = lambda **_: (b"", b"dyld[4321]: /synthetic/path")
    assert script["finish"](child, 123.0, exact_native_sentinel=True)["exact_loader_denial"] == "target redacted"


def test_native_startup_control_reuses_document_boundary_without_any_input_path(monkeypatch, tmp_path):
    script = runpy.run_path(str(ROOT / "tools" / "hosted_apple_startup.py"))
    run = script["native_document_startup"]
    globals_ = run.__globals__
    binary = str(tmp_path / "native-startup")
    observed = []

    def build(argv, *, input, **options):
        observed.append("compile")
        assert argv[0] == "/usr/bin/clang" and argv[-2:] == ["-o", binary]
        assert b"native-main\\n" in input and b"STDOUT_FILENO" in input
        assert options["check"] is False
        return SimpleNamespace(returncode=0)

    def profile(roots, files, executable):
        observed.append("profile")
        assert (roots, files, executable) == ((), (), binary)
        return ["sandbox-runner", "-p", "unchanged-rules"]

    class Child:
        returncode = 0

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return None

        def communicate(self, *, timeout):
            assert timeout > 0
            return b"native-main\n", b""

    def start(argv, **kwargs):
        observed.append("launch")
        assert argv == ["sandbox-runner", "-p", "unchanged-rules", binary]
        assert kwargs["cwd"] == "/" and set(kwargs["env"]) == {"PYTHONPATH", "PYTHONNOUSERSITE", "PYTHONDONTWRITEBYTECODE"}
        return Child()

    monkeypatch.setattr(globals_["subprocess"], "run", build)
    monkeypatch.setattr(globals_["subprocess"], "Popen", start)
    monkeypatch.setattr(globals_["sandbox"], "document_launch_prefix", profile)
    monkeypatch.setattr(globals_["document_worker"], "_runtime_paths", lambda: (["not granted"], ["not granted"], []))
    assert run(tmp_path) == {"phase": "native-main", "exit": 0}
    assert observed == ["compile", "profile", "launch"]

    monkeypatch.setattr(globals_["subprocess"], "run", lambda *_, **__: SimpleNamespace(returncode=1))
    assert run(tmp_path) == {"phase": "native probe build failed", "exit": 1}
    assert observed == ["compile", "profile", "launch"]


def test_boundary_fixture_is_compile_only_and_has_only_the_app_sandbox_entitlement(monkeypatch, tmp_path):
    script = runpy.run_path(str(ROOT / "tools" / "hosted_apple_startup.py"))
    compile_ = script["compile_boundary_fixture"]
    expected = ROOT / "tools" / "fixtures" / "parser_boundary" / "BoundaryProbe.swift"
    commands = []

    def build(argv, *, check, **kwargs):
        assert check is False
        assert argv[:3] == ["/usr/bin/xcrun", "swiftc", "-parse-as-library"]
        assert argv[-3] == str(expected)
        assert kwargs["stdout"] == kwargs["stderr"] == compile_.__globals__["subprocess"].DEVNULL
        assert "static func main() {}" in expected.read_text(encoding="utf-8")
        commands.append(argv)
        return SimpleNamespace(returncode=0 if len(commands) == 1 else 1)

    monkeypatch.setattr(compile_.__globals__["subprocess"], "run", build)
    assert compile_(tmp_path) == {"host": "compiled only", "service": "compile failed"}
    assert [Path(command[-1]).name for command in commands] == ["FixtureHost", "FixtureService"]
    assert commands[1][5:7] == ["-D", "FIXTURE_SERVICE"]
    assert all(str(tmp_path) in command[-1] for command in commands)


def test_sterile_model_probe_preserves_policy_and_trusted_imports(monkeypatch, tmp_path):
    script = runpy.run_path(str(ROOT / "tools" / "hosted_apple_startup.py"))
    probe = script["model_startup_without_ambient_paths"]
    env = probe.__globals__
    trusted = str(tmp_path / "trusted")
    monkeypatch.setenv("HOME", str(tmp_path / "private-home"))
    monkeypatch.setenv("TMPDIR", str(tmp_path / "private-temp"))
    monkeypatch.setenv("PYTHONPATH", str(tmp_path / "untrusted-imports"))
    policy = "(version 1)(deny default)(deny network*)"
    original = ["/usr/bin/sandbox-exec", "-p", policy, "trusted-python", "-P", "-B", "-m", "atlas_core.worker", "--engine", "mlx"]

    class Child:
        returncode = 0

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return None

        def communicate(self, *, timeout):
            assert timeout > 0
            return b"interpreter\nimports\nattested\n", b""

    def start(argv, **kwargs):
        assert argv == [*original[:6], "-c", script["SENTINEL"]]
        assert kwargs["env"] == {"PATH": "/usr/bin:/bin", "LANG": "C", "PYTHONPATH": trusted, "PYTHONNOUSERSITE": "1"}
        assert kwargs["stdin"] == env["subprocess"].DEVNULL and kwargs["cwd"] == "/"
        return Child()

    monkeypatch.setattr(env["subprocess"], "Popen", start)
    assert probe(SimpleNamespace(_command=lambda: original, _module_roots=lambda: (trusted,))) == {"phase": "attested", "exit": 0}
