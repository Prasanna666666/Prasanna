"""Blocker 3 (review 6011238976): the model engine runs in a separate process whose network access the OS refuses, proven by what that process can actually do."""

from __future__ import annotations

import atexit
import base64
import ctypes
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest
from conftest import CORPUS, T0, grant, labels, passage
from test_models import entry_dict, signed

from atlas_core import confinement, sandbox
from atlas_core.gate import ContextBuilder
from atlas_core.intelligence import Gateway, Router, RuntimeFailure, Signals
from atlas_core.isolated import IsolatedEngine
from atlas_core.mlx_runtime import MlxRuntime
from atlas_core.models import ModelStore
from atlas_core.policy import InMemoryGrants, PolicyEngine

pytestmark = pytest.mark.skipif(sys.platform not in ("linux", "darwin"), reason="network confinement exists for Linux (seccomp) and macOS (sandbox-exec) only")
MECHANISM = "launcher" if sys.platform == "darwin" else "seccomp"  # macOS confines the worker from the outside with sandbox-exec; Linux filters inside it


def test_model_worker_never_captures_stderr_without_synthetic_opt_in(monkeypatch):
    calls = []

    def spawn(command, **kwargs):
        calls.append((command, kwargs))
        return "process"

    monkeypatch.setattr(subprocess, "Popen", spawn)
    worker = IsolatedEngine()
    command = ["confined-launcher", "python3"]
    assert worker._spawn(command) == "process"
    assert worker._spawn(command, capture_diagnostic_stderr=True) == "process"
    assert calls[0][0] == calls[1][0] == command
    before, after = calls[0][1].copy(), calls[1][1].copy()
    assert before.pop("stderr") == subprocess.DEVNULL
    assert after.pop("stderr") == subprocess.PIPE
    assert before == after


def test_write_probe_is_exclusive_and_cleans_up_its_own_control_file(tmp_path):
    existing = tmp_path / ".atlas-sandbox-probe"
    existing.write_text("owner file")
    assert not confinement._refused(lambda: confinement._try_write(str(tmp_path)))
    assert existing.read_text() == "owner file"
    assert list(tmp_path.iterdir()) == [existing]


class Target(str):
    """host:port, plus the UDP receiver bound to that port, so a test can see whether anything arrived."""

    def __new__(cls, address: str, datagrams: socket.socket):
        self = super().__new__(cls, address)
        self.datagrams = datagrams
        return self

    def received(self) -> bytes | None:
        try:
            return self.datagrams.recv(100)
        except TimeoutError:
            return None


@pytest.fixture
def listener():
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(5)
    port = server.getsockname()[1]
    datagrams = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)  # a UDP receiver on the same port number: what a leak would arrive at
    datagrams.bind(("127.0.0.1", port))
    datagrams.settimeout(0.5)
    yield Target(f"127.0.0.1:{port}", datagrams)
    datagrams.close()
    server.close()


def _room() -> tuple[str, sandbox.WorkerReadScope | None]:
    """A folder the worker may be given. On a Mac only a staged model folder of Atlas's own state may be, exactly as in the app."""
    if sys.platform != "darwin":
        return "/tmp", None
    base = os.path.realpath(tempfile.mkdtemp(dir="/private/var/tmp"))
    atexit.register(shutil.rmtree, base, ignore_errors=True)
    staged = os.path.join(base, "models", ".load", "m")
    os.makedirs(staged)
    return staged, sandbox.WorkerReadScope(base)


ROOM, SCOPE = _room()


def engine(name: str, **kw) -> IsolatedEngine:
    if sys.platform == "darwin":  # the allow-by-default profile is refused there, so the tests use the strict one
        kw = {"owner_scope": SCOPE, "strict_cpu_candidate": True} | kw
    return IsolatedEngine(f"worker_engines:{name}", allow_custom_engine=True, **kw)


def probe(e: IsolatedEngine, target: str) -> dict:
    e.load(ROOM)
    return json.loads("".join(e.stream(target, 10)))


def test_without_isolation_the_same_code_can_open_a_network_connection(listener):
    """The control: the probe is meaningful because it succeeds when nothing stops it."""
    host, _, port = listener.partition(":")
    s = socket.socket()
    s.connect((host, int(port)))
    s.close()
    u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    u.sendto(b"exfiltrated", (host, int(port)))
    u.close()
    assert listener.received() == b"exfiltrated"  # the receiver does see a leak when nothing stops it


def test_inside_the_worker_no_network_socket_can_be_opened_but_unix_sockets_and_pipes_work(listener):
    e = engine("ProbeEngine")
    try:
        result = probe(e, listener)
        assert e.network_denied == MECHANISM
        assert result["tcp"].startswith("blocked:") and result["unix"] == "ok"
        assert result["udp"].startswith("blocked:")  # no datagram could be sent either (Linux refuses the socket; macOS refuses the send)
        assert listener.received() is None  # and nothing arrived at the receiver
    finally:
        e.close()


@pytest.mark.skipif(
    sys.platform != "darwin", reason="the macOS profile denies file writes; the Linux filter confines the network only (documented in MODEL_RUNTIME.md)"
)
def test_on_macos_the_worker_cannot_write_files_outside_dev_null(listener):
    e = engine("ProbeEngine")
    try:
        result = probe(e, listener)
        assert result["write_tmp"].startswith("blocked:") and result["write_home"].startswith("blocked:")
    finally:
        e.close()


def test_the_worker_gets_a_clean_environment_with_no_secrets(listener, monkeypatch):
    monkeypatch.setenv("ATLAS_TEST_SECRET", "hunter2")
    monkeypatch.setenv("PYTHONNOUSERSITE", "caller-value")
    e = engine("ProbeEngine")
    try:
        result = probe(e, listener)
        assert result["secret_in_env"] is False and set(result["env_keys"]) <= {
            "PATH",
            "HOME",
            "LANG",
            "TMPDIR",
            "PYTHONPATH",
            "PYTHONNOUSERSITE",  # worker-owned Python isolation setting
            "LC_CTYPE",
            "__CF_USER_TEXT_ENCODING",
        }  # the last is added by macOS itself to every process
        assert result["python_usersite_disabled"] is True
    finally:
        e.close()


def test_a_worker_that_cannot_confine_itself_is_never_used(monkeypatch):
    monkeypatch.setattr(sandbox, "launch_prefix", lambda *_, **_kw: (_ for _ in ()).throw(sandbox.SandboxUnavailable("platform")))
    with pytest.raises(RuntimeFailure, match="isolation_unavailable"):
        engine("EchoEngine").load(ROOM)


def test_a_worker_whose_own_sandbox_fails_reports_it_and_the_parent_refuses(monkeypatch):
    e = engine("EchoEngine")
    monkeypatch.setattr(e, "_command", lambda: [sys.executable, "-c", "import json,sys; print(json.dumps({'hello': False}))"])
    with pytest.raises(RuntimeFailure, match="isolation_unavailable"):
        e.load(ROOM)


def test_only_the_builtin_engine_may_be_named_unless_the_parent_allows_a_custom_one():
    e = IsolatedEngine("worker_engines:EchoEngine")  # custom engine without the explicit allowance
    with pytest.raises(RuntimeFailure):
        e.load(ROOM)


def test_a_consumer_that_stops_early_cancels_the_worker_and_the_next_request_still_works():
    e = engine("SlowEngine")
    try:
        e.load(ROOM)
        stream = e.stream("x", 10)
        assert next(stream).startswith("p0")
        began = time.monotonic()
        stream.close()  # stopping early cancels the worker's generation
        assert time.monotonic() - began < 5
        again = "".join(e.stream("y", 10))
        assert again.startswith("p0") and "p199" in again  # the pipe stayed in step
    finally:
        e.close()


def test_a_crashed_worker_is_a_failure_not_a_hang_and_a_new_one_starts_for_the_next_load():
    e = engine("CrashEngine")
    try:
        e.load(ROOM)
        with pytest.raises(RuntimeFailure):
            list(e.stream("x", 10))
        assert e._proc is None
    finally:
        e.close()
    again = engine("EchoEngine")
    try:
        again.load(ROOM)
        assert "".join(again.stream("x", 10)).startswith("{")
    finally:
        again.close()


def test_a_silent_worker_is_cut_off_after_the_silence_limit():
    e = engine("SilentEngine", silence_limit=0.5)
    try:
        e.load(ROOM)
        began = time.monotonic()
        with pytest.raises(RuntimeFailure, match="worker_silent"):
            list(e.stream("x", 10))
        assert time.monotonic() - began < 10 and e._proc is None
    finally:
        e.close()


def test_an_oversized_worker_frame_is_refused_not_buffered():
    e = engine("OversizeEngine")
    try:
        e.load(ROOM)
        began = time.monotonic()
        with pytest.raises(RuntimeFailure, match="worker_confused"):
            list(e.stream("x", 10))
        assert time.monotonic() - began < 30 and e._proc is None and len(e._buffer) <= 1_048_576 + 65536
    finally:
        e.close()


def test_a_load_error_in_the_worker_is_a_content_free_failure():
    e = engine("EchoEngine")
    try:
        with pytest.raises(RuntimeFailure, match="load_failed"):
            e.load(ROOM + "-absent")
    finally:
        e.close()


def test_the_whole_path_runs_through_the_isolated_worker_with_the_verified_staged_folder(tmp_path):
    models = tmp_path / "models"
    d = models / "primary-1"
    d.mkdir(parents=True)
    (d / "w.safetensors").write_bytes(b"w")
    (d / "extra_unmanifested.json").write_bytes(b"{}")
    manifest = signed([entry_dict("primary-1", {"w.safetensors": b"w"}, runtime="mlx")])
    store = ModelStore(models, manifest, b"k" * 32)
    store.import_model("primary-1")
    iso = engine("EchoEngine", owner_scope=sandbox.WorkerReadScope(str(tmp_path)))
    try:
        gateway = Gateway(store, Router(manifest.entries()), MlxRuntime(iso), signals=Signals)
        _, token = PolicyEngine(InMemoryGrants([grant("documents")])).decide(["documents"], T0)
        context = ContextBuilder(labels()).build(token, "What is due?", [passage(CORPUS[0], 0, 40)], T0)
        answer = gateway.generate(context)
        assert answer.identity == ("primary-1", "primary", "mlx") and answer.text == "Due 1250.50" and answer.citations[0]["quote"] == "1250.50"
        assert iso.network_denied == MECHANISM
        staged = next((models / ".load").iterdir())
        assert sorted(p.name for p in staged.iterdir()) == ["w.safetensors"]  # the worker was shown only the manifest's file
    finally:
        iso.close()


def test_the_model_store_key_never_reaches_the_worker_environment_or_command_line(monkeypatch, tmp_path):
    key = bytes(range(32))  # the ModelStore record key (synthetic)
    markers = (key.hex(), base64.b64encode(key).decode())
    manifest = signed([entry_dict("primary-1", {"w.safetensors": b"w"}, runtime="mlx")])
    store = ModelStore(tmp_path, manifest, key)
    (tmp_path / "primary-1").mkdir()
    (tmp_path / "primary-1" / "w.safetensors").write_bytes(b"w")
    store.import_model("primary-1")
    for name in ("ATLAS_MODEL_RECORD_KEY", "ATLAS_DB_KEY", "ATLAS_DB_KEY_FILE"):  # the parent holds the key in several places a careless spawn would copy
        monkeypatch.setenv(name, markers[0])
    spawned: list[tuple[list[str], dict[str, str]]] = []
    real_popen = subprocess.Popen

    def recording(command, **kwargs):
        spawned.append((list(command), dict(kwargs.get("env") or {})))
        return real_popen(command, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", recording)
    staged = tmp_path / "models" / ".load" / "primary-1"
    staged.mkdir(parents=True)
    iso = engine("EnvProbeEngine", owner_scope=sandbox.WorkerReadScope(str(tmp_path)))
    try:
        iso.load(str(staged))
        report = json.loads("".join(iso.stream(markers[0], 10)))
        assert report == {"env_hits": [], "cmdline_hit": False, "environ_hit": False}  # what the worker itself can see
        for marker in markers:
            assert all(marker not in k and marker not in v for _, env in spawned for k, v in env.items())  # the spawn environment
            assert all(marker not in part for command, _ in spawned for part in command)  # the command line
    finally:
        iso.close()
    assert spawned and all(set(env) <= {"PATH", "HOME", "LANG", "TMPDIR", "PYTHONPATH", "PYTHONNOUSERSITE"} for _, env in spawned)


LANDLOCK = pytest.mark.skipif(
    not sys.platform.startswith("linux") or sandbox.landlock_abi() < 1,
    reason="Landlock filesystem confinement is a Linux kernel feature (ABI 1 or later)",
)


@LANDLOCK
def test_the_linux_worker_reads_only_its_runtime_and_the_staged_model_folder_and_writes_only_dev_null(tmp_path):
    model, owner = tmp_path / "model", tmp_path / "owner"
    model.mkdir()
    owner.mkdir()
    (model / "weights.bin").write_bytes(b"w")
    (owner / "store.db").write_bytes(b"private")
    e = engine("FileProbeEngine")
    try:
        e.load(str(model))
        assert e.filesystem_confined == "landlock"

        def probe(read: str, write: str) -> dict:
            return json.loads("".join(e.stream(json.dumps({"read": read, "write": write}), 10)))

        assert probe(str(model / "weights.bin"), "/dev/null") == {"read": "READ", "write": "WROTE"}  # the staged folder and /dev/null
        denied = probe(str(owner / "store.db"), str(tmp_path / "escape.txt"))
        assert denied["read"] == "blocked:13" and denied["write"] == "blocked:13"  # the owner's store and a write outside /dev/null (EACCES)
        assert not (tmp_path / "escape.txt").exists()
        assert probe(f"/proc/{os.getpid()}/environ", "/dev/null")["read"] == "blocked:13"  # another process's environment (the test runner's)
        assert probe("/tmp", str(model / "new.txt"))["write"] == "blocked:13"  # a model folder is read-only
    finally:
        e.close()


@LANDLOCK
def test_the_linux_worker_runs_under_core_file_size_and_descriptor_bounds(tmp_path):
    e = engine("LimitProbeEngine")
    try:
        e.load(str(tmp_path))
        assert e.filesystem_confined == "landlock"
        limits = json.loads("".join(e.stream("limits", 10)))
        assert limits == {
            "RLIMIT_CORE": 0,
            "RLIMIT_FSIZE": 0,
            "RLIMIT_NOFILE": sandbox.RESOURCE_BOUNDS["RLIMIT_NOFILE"],
        }  # no core dump, no file growth, bounded descriptors
    finally:
        e.close()


def test_resource_bounds_are_only_ever_lowered_and_never_raised(monkeypatch):
    import resource

    calls = []
    monkeypatch.setattr(sandbox.sys, "platform", "linux")
    monkeypatch.setattr(resource, "getrlimit", lambda kind: (1000, 500) if kind == resource.RLIMIT_NOFILE else (5, 5))
    monkeypatch.setattr(resource, "setrlimit", lambda kind, value: calls.append((kind, value)))
    applied = sandbox.install_resource_bounds()
    assert applied["RLIMIT_NOFILE"] == 256 and dict(calls)[resource.RLIMIT_NOFILE] == (256, 256)
    assert applied["RLIMIT_CORE"] == 0 and all(v[1] <= 256 for _, v in calls)  # hard ceilings are respected, nothing is raised above them


def test_resource_bounds_fail_closed_off_linux(monkeypatch):
    monkeypatch.setattr(sandbox.sys, "platform", "darwin")
    with pytest.raises(sandbox.SandboxUnavailable, match="platform"):
        sandbox.install_resource_bounds()


@LANDLOCK
def test_a_linux_worker_without_the_landlock_confirmation_is_refused(monkeypatch):
    e = engine("EchoEngine")
    monkeypatch.setattr(e, "_command", lambda: [sys.executable, "-c", "import json; print(json.dumps({'hello': True, 'network_denied': 'seccomp'}))"])
    with pytest.raises(RuntimeFailure, match="isolation_unavailable"):
        e.load(ROOM)


@LANDLOCK
def test_the_landlock_rules_are_exact_and_the_path_structure_matches_the_kernel(tmp_path):
    assert ctypes.sizeof(sandbox._LandlockPathBeneath) == 12  # the kernel's struct is packed
    model = tmp_path / "model"
    model.mkdir()
    rules = sandbox.filesystem_rules([str(model)], [str(tmp_path / "modules")])
    granted = {path for path, _ in rules}
    assert str(model) in granted and not granted & {"/", "/home", "/root", "/tmp", "/Users"}  # no home, root or temporary folder is ever granted
    assert dict(rules)[str(model)] == sandbox.LANDLOCK_READ_RIGHTS  # read only
    assert dict(rules)["/dev/null"] == sandbox.LANDLOCK_WRITE_RIGHTS


# ---- the mechanism itself ------------------------------------------------------------------------------------------------------------------------------------------------
def test_the_filter_program_fails_closed_on_an_unknown_architecture_and_names_the_two_it_knows(monkeypatch):
    monkeypatch.setattr("atlas_core.sandbox.platform.machine", lambda: "riscv64")
    with pytest.raises(sandbox.SandboxUnavailable):
        sandbox.install_network_deny()
    assert set(sandbox.ARCHES) == {"x86_64", "aarch64"} and len(sandbox.filter_program(*sandbox.ARCHES["x86_64"])) == 12 * 8


def test_the_macos_launch_prefix_denies_network_and_says_where_it_is_verified(monkeypatch):
    monkeypatch.setattr("atlas_core.sandbox.sys.platform", "darwin")
    monkeypatch.setattr("atlas_core.sandbox.os.access", lambda *a: True)
    with pytest.raises(sandbox.SandboxUnavailable, match="macos_profile_not_verified"):  # fail closed (22 Dec 2026): the default profile is never launched
        sandbox.launch_prefix()
    assert "hosted macOS CI is not a gate" in (sandbox.__doc__ or "")  # audit finding 9 (21 Dec): the docstring no longer cites hosted macOS CI as proof


def test_the_macos_profile_denies_private_places_except_the_model_folder_and_the_python_runtime(tmp_path):
    model, home_like = tmp_path / "models" / "m1", tmp_path / "home"
    model.mkdir(parents=True)
    home_like.mkdir()
    profile = sandbox.mac_profile([str(model)])
    allow_at = profile.index("(allow file-read-data")
    for private in sandbox.PRIVATE_READ_ROOTS:
        assert f'(subpath "{private}")' in profile[: profile.index("(allow file-read-data")]  # every private place is denied first
    assert str(model.resolve()) in profile[allow_at:]  # the staged model folder is the exception
    assert f"(subpath {json.dumps(str(Path.home()))})" not in profile[allow_at:] and str(home_like.resolve()) not in profile  # the home folder itself never is
    exec_rule = profile[profile.index("(deny process-exec*)") : profile.index("(deny mach-lookup")]
    assert f"(literal {json.dumps(os.path.realpath(sys.executable))})" in exec_rule
    assert "(subpath " not in exec_rule and "/bin/sh" not in exec_rule and "/usr/bin/curl" not in exec_rule
    assert "(deny mach-lookup)(allow mach-lookup" in profile and not set(sandbox.NETWORK_SERVICES) & set(
        sandbox.MACH_ALLOWED
    )  # every lookup denied except a measured list with no network service
    assert profile.count("(allow mach-lookup") == 1 and all(f'"{name}"' in profile for name in sandbox.MACH_ALLOWED)
    assert sandbox.mac_profile([]) != profile  # the model folder is the only thing that varies per worker


def test_a_changed_model_folder_gets_a_new_worker_confined_to_it(monkeypatch, tmp_path):
    seen: list[tuple[str, ...]] = []
    real = sandbox.launch_prefix
    monkeypatch.setattr(
        sandbox, "launch_prefix", lambda roots=(), **kw: (seen.append(tuple(roots)), real(roots, **kw))[1]
    )  # records the roots, then builds the real prefix for this platform
    first, other = (tmp_path / "models" / ".load" / name for name in ("first", "other"))
    first.mkdir(parents=True)
    other.mkdir()
    e = engine("EchoEngine", owner_scope=sandbox.WorkerReadScope(str(tmp_path)))
    try:
        e.load(str(first))
        e.load(str(other))
    finally:
        e.close()
    assert seen == [(str(first),), (str(other),)]


@pytest.mark.skipif(sys.platform != "darwin", reason="the read, exec and DNS confinement is the macOS profile's")
def test_on_macos_the_worker_cannot_read_a_home_folder_file_run_another_program_or_resolve_names(tmp_path):
    import os
    import uuid
    from pathlib import Path

    model = tmp_path / "models" / ".load" / "model"
    model.mkdir(parents=True)
    (model / "weights.txt").write_text("MODEL-FILE")
    sentinel_home = Path.home() / f".atlas-sentinel-{uuid.uuid4().hex}"
    sentinel_home.write_text("HOME-SENTINEL-8841")
    sentinel_tmp = Path("/tmp") / f"atlas-sentinel-{uuid.uuid4().hex}"
    sentinel_tmp.write_text("TMP-SENTINEL-8841")
    e = engine("ReadProbe", owner_scope=sandbox.WorkerReadScope(str(tmp_path)))
    try:
        e.load(str(model))
        request = {
            "read": [str(model / "weights.txt"), str(sentinel_home), str(sentinel_tmp), os.path.expanduser("~/Library"), "/etc/hosts"],
            "exec": ["/bin/echo", "/usr/bin/curl", "/bin/sh"],
            "resolve": "example.com",
        }
        result = json.loads("".join(e.stream(json.dumps(request), 10)))
    finally:
        e.close()
        sentinel_home.unlink()
        sentinel_tmp.unlink()
    reads = result["read"]
    assert reads[str(model / "weights.txt")] == "READ:MODEL-FILE"  # the staged model folder is readable
    assert reads[str(sentinel_home)].startswith("blocked:") and reads[str(sentinel_tmp)].startswith("blocked:")  # no private file outside it is
    assert reads[os.path.expanduser("~/Library")].startswith("blocked:")
    assert all(v.startswith("blocked:") for v in result["exec"].values())  # no other program can be started
    assert result["resolve"].startswith(
        "blocked:"
    )  # (a refusal either way: this does not prove the DNS service is unreachable, only that no answer comes back)
    assert "SENTINEL" not in json.dumps(result)


def test_the_launcher_verification_trusts_only_what_the_os_refuses():
    refuse = lambda: (_ for _ in ()).throw(PermissionError(1, "denied"))  # noqa: E731
    allow = lambda: None  # noqa: E731
    other_error = lambda: (_ for _ in ()).throw(ConnectionRefusedError(61, "refused"))  # noqa: E731  (what an UNCONFINED connect to a closed port gives)
    assert sandbox.verify_launcher_sandbox({"a": refuse, "b": refuse}) == "launcher"
    for failing in (allow, other_error):
        with pytest.raises(sandbox.SandboxUnavailable):
            sandbox.verify_launcher_sandbox({"a": refuse, "b": failing})
    with pytest.raises(sandbox.SandboxUnavailable):
        sandbox.verify_launcher_sandbox(
            {"a": refuse, "b": lambda: (_ for _ in ()).throw(FileNotFoundError(2, "gone"))}
        )  # a probe that cannot be made fails closed


def test_the_worker_has_no_flag_that_skips_its_confinement():
    import subprocess

    env = {"PATH": os.environ["PATH"], "PYTHONPATH": os.pathsep.join(p for p in sys.path if p)}
    done = subprocess.run(
        [sys.executable, "-m", "atlas_core.worker", "--engine", "mlx", "--skip-self-sandbox"],
        input=b"",
        capture_output=True,
        timeout=30,
        check=False,
        cwd="/",
        env=env,
    )
    assert done.returncode == 2 and b"hello" not in done.stdout and b"unrecognized arguments" in done.stderr  # argparse refuses an unknown flag: nothing runs


@pytest.mark.skipif(sys.platform != "darwin", reason="on macOS the worker's confinement comes from sandbox-exec, which a direct start does not have")
def test_on_macos_a_worker_started_directly_without_the_sandbox_refuses_to_run():
    import subprocess

    env = {"PATH": os.environ["PATH"], "PYTHONPATH": os.pathsep.join(p for p in sys.path if p)}
    done = subprocess.run(
        [sys.executable, "-m", "atlas_core.worker", "--engine", "EchoEngine", "--allow-custom-engine"],
        input=b"",
        capture_output=True,
        timeout=60,
        check=False,
        env=env,
        cwd="/",
    )
    assert done.returncode == 2 and b'"hello": false' in done.stdout  # it asked the OS, found it unconfined, and said so


def test_model_worker_disables_bytecode_writes_inside_the_signed_runtime(monkeypatch):
    monkeypatch.setattr(sandbox, "launch_prefix", lambda _roots, **_kw: ["sandbox-launcher"])
    engine = IsolatedEngine(python="/signed/Atlas.app/Contents/Resources/python/bin/python3")
    assert engine._command() == ["sandbox-launcher", engine._python, "-P", "-B", "-m", "atlas_core.worker", "--engine", "mlx"]


def test_production_worker_does_not_inherit_extra_python_import_roots(tmp_path, monkeypatch):
    untrusted = tmp_path / "not-the-runtime"
    untrusted.mkdir()
    monkeypatch.setattr(sys, "path", [*sys.path, str(untrusted), "/"])
    production = IsolatedEngine()
    assert str(untrusted) not in production._module_roots() and "/" not in production._module_roots()
    kit_src = os.path.realpath(os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(production._module_roots()[0]))), "kit", "src"))
    assert os.path.isdir(kit_src) and kit_src in production._module_roots()  # the worker imports kit from this checkout
    profile = sandbox.mac_profile(module_roots=production._module_roots())
    assert str(untrusted) not in profile and '(subpath "/")' not in profile
    explicitly_custom = IsolatedEngine(allow_custom_engine=True)
    assert str(untrusted) in explicitly_custom._module_roots()


def test_production_linux_filter_refuses_unix_as_well_as_internet_sockets():
    # The socket branch returns EPERM immediately; it never consults the address family.
    machine = sandbox.ARCHES["x86_64"]
    frame = sandbox.filter_program(*machine, allow_unix=False)
    assert frame[8 * 8 : 9 * 8] == sandbox._ins(6, 0, 0, sandbox.SECCOMP_RET_ERRNO | sandbox.EPERM)
    assert frame != sandbox.filter_program(*machine, allow_unix=True)


def test_worker_establishes_confinement_before_creating_the_reader_thread_or_engine(monkeypatch, capsys):
    from atlas_core import worker

    events = []

    class Channel:
        def __init__(self):
            assert events == ["confinement"]
            events.append("reader")

        def send(self, message):
            assert events == ["confinement", "reader", "engine"]
            expected = {"hello": True, "network_denied": "fixture"}
            if sys.platform.startswith("linux"):
                expected["filesystem"] = "fixture"  # Linux also reports its Landlock allow-list (stubbed here: applying it would confine the test runner)
            assert message == expected
            events.append("ready")

        def next(self):
            return {"op": "quit"}, None

    def confined(allow_unix):
        assert allow_unix is False
        events.append("confinement")
        return "fixture"

    def initialize(spec, allow_custom):
        assert (spec, allow_custom) == ("mlx", False)
        assert events == ["confinement", "reader"]
        events.append("engine")
        return object()

    monkeypatch.setattr(worker, "_Channel", Channel)
    monkeypatch.setattr(worker, "_engine", initialize)
    monkeypatch.setattr(worker.sandbox, "install_network_deny", confined)
    monkeypatch.setattr(worker.sandbox, "install_filesystem_deny", lambda **_kw: "fixture")
    bounds = []  # also stubbed: the real limits would cap the test runner's own file writes
    monkeypatch.setattr(worker.sandbox, "install_resource_bounds", lambda: bounds.append(True))
    assert worker.main([]) == 0 and events == ["confinement", "reader", "engine", "ready"]
    assert bounds == ([True] if sys.platform.startswith("linux") else [])

    def denied(**_kwargs):
        raise sandbox.SandboxUnavailable("fixture")

    events.clear()
    monkeypatch.setattr(worker.sandbox, "install_network_deny", denied)
    assert worker.main([]) == 2 and events == []
    assert json.loads(capsys.readouterr().out) == {"hello": False}


def test_unconfirmed_worker_is_reaped_before_any_later_start_and_never_reused(monkeypatch):
    from io import BytesIO

    e = IsolatedEngine()

    class FakeProcess:
        def __init__(self):
            self.stdin, self.stdout = BytesIO(), BytesIO()
            self.live = True
            self.waited = False

        def poll(self):
            return None if self.live else 0

        def kill(self):
            self.live = False

        def wait(self, _timeout):
            self.waited = True

    first, second = FakeProcess(), FakeProcess()
    started = iter((first, second))
    monkeypatch.setattr(e, "_command", lambda: ["fake-worker"])
    monkeypatch.setattr(e, "_spawn", lambda _: next(started))

    def hello(_timeout):
        if e._proc is first:
            raise OSError("synthetic transport error")
        return {"hello": True, "network_denied": MECHANISM, **({"filesystem": "landlock"} if sys.platform.startswith("linux") else {})}

    monkeypatch.setattr(e, "_read", hello)
    with pytest.raises(RuntimeFailure, match="isolation_unavailable"):
        e._start()
    assert first.waited and first.stdin.closed and first.stdout.closed and e.network_denied is None
    assert e._start() is second and e.network_denied == MECHANISM
    assert e._start() is second
    e.close()
    assert second.waited and e.network_denied is None


def test_queued_cancel_never_starts_that_model_request_or_cancels_the_next():
    from types import SimpleNamespace

    from atlas_core import worker

    inbox = worker._Inbox()
    first = {"op": "stream", "prompt": "Synthetic first", "max_tokens": 1}
    second = {**first, "prompt": "Synthetic second"}
    inbox.put(first)
    inbox.put({"op": "cancel"})
    inbox.put(second)
    called: list[str] = []
    replies: list[dict] = []

    def stream(prompt, _tokens):
        called.append(prompt)
        yield "synthetic"

    engine = SimpleNamespace(stream=stream)
    channel = SimpleNamespace(send=replies.append)
    assert worker._handle(engine, channel, *inbox.take())
    assert called == [] and replies == [{"done": True, "cancelled": True, "resources": {}}]
    assert worker._handle(engine, channel, *inbox.take())
    assert called == ["Synthetic second"] and replies[-1]["cancelled"] is False


def test_cancel_drains_to_one_absolute_deadline_not_one_deadline_per_chunk(monkeypatch):
    from io import BytesIO
    from types import SimpleNamespace

    from atlas_core import isolated

    e = IsolatedEngine()
    stream = BytesIO()
    e._proc = SimpleNamespace(stdin=stream)
    times = iter((0.0, 0.1, 2.0, 6.0))
    budgets = []
    stopped = []
    monkeypatch.setattr(isolated.time, "monotonic", lambda: next(times))
    monkeypatch.setattr(e, "_read", lambda seconds: (budgets.append(seconds), {"chunk": "synthetic"})[1])
    monkeypatch.setattr(e, "close", lambda: stopped.append(True))
    e._cancel()
    assert budgets == [4.9, 3.0] and stopped == [True]
    assert json.loads(stream.getvalue()) == {"op": "cancel"}


def test_mac_model_profile_does_not_read_configured_owner_stores_or_source_roots_even_outside_home(tmp_path):
    state = tmp_path / "atlas"
    source = tmp_path / "custom-private-documents"
    stage = state / "models" / ".load" / "verified-model-abcd"
    stage.mkdir(parents=True)
    source.mkdir()
    scope = sandbox.WorkerReadScope(str(state), (str(source),))
    profile = sandbox.mac_profile([str(stage)], module_roots=[str(tmp_path)], owner_scope=scope)
    protected = "".join(f"(subpath {json.dumps(str(folder.resolve()))})" for folder in (state, source))
    assert f"(deny file-map-executable {protected})(deny file-read-data {protected})" in profile
    assert "(allow file-map-executable " not in profile
    end = profile[profile.rindex("(deny file-read-data") :]
    assert f"(subpath {json.dumps(str(state.resolve()))})" in end
    assert f"(subpath {json.dumps(str(source.resolve()))})" in end
    assert end.endswith("(allow file-read-data " + f"(subpath {json.dumps(str(stage.resolve()))}))")
    assert str(tmp_path.resolve()) not in end[end.index("(allow file-read-data") :].replace(str(stage.resolve()), "")
    with pytest.raises(sandbox.SandboxUnavailable, match="model_staging_path_untrusted"):
        sandbox.mac_profile([str(source)], owner_scope=scope)
    with pytest.raises(sandbox.SandboxUnavailable, match="model_staging_source_overlap"):
        sandbox.mac_profile([str(stage)], owner_scope=sandbox.WorkerReadScope(str(state), (str(stage.parent),)))


def test_mac_model_profile_refuses_symlinked_staging_root_even_if_signed_files_exist(tmp_path):
    state = tmp_path / "atlas"
    outside = tmp_path / "other"
    (outside / "model").mkdir(parents=True)
    (state / "models").mkdir(parents=True)
    (state / "models" / ".load").symlink_to(outside, target_is_directory=True)
    scope = sandbox.WorkerReadScope(str(state))
    with pytest.raises(sandbox.SandboxUnavailable, match="model_staging_path_untrusted"):
        sandbox.mac_profile([str(state / "models" / ".load" / "model")], owner_scope=scope)


@pytest.mark.skipif(sys.platform != "darwin", reason="the native profile needs the Mac sandbox launcher")
def test_native_worker_reads_exact_model_but_not_sibling_owner_data_or_explicitly_configured_source():
    import tempfile

    with tempfile.TemporaryDirectory(dir="/private/var/tmp") as local:
        base = Path(local)
        state, source = base / "atlas", base / "explicit-source"
        stage = state / "models" / ".load" / "exact"
        stage.mkdir(parents=True)
        source.mkdir()
        weights, owner, personal = stage / "weights.txt", state / "task-like-private-file", source / "private.txt"
        weights.write_text("synthetic staged bytes")
        owner.write_text("synthetic owner storage")
        personal.write_text("synthetic selected source")
        worker = engine("ReadProbe", owner_scope=sandbox.WorkerReadScope(str(state), (str(source),)))
        try:
            worker.load(str(stage))
            spec = {"read": [str(weights), str(owner), str(personal)], "exec": []}
            result = json.loads("".join(worker.stream(json.dumps(spec), 10)))
            assert result["read"][str(weights)] == "READ:synthetic staged bytes"
            assert result["read"][str(owner)] in {"blocked:1", "blocked:13"}
            assert result["read"][str(personal)] in {"blocked:1", "blocked:13"}
        finally:
            worker.close()


def test_packaged_host_passes_exact_state_and_source_boundaries_into_the_model_worker(tmp_path):
    from atlas_core import host

    data = tmp_path / "atlas"
    docs, mail = tmp_path / "designated-documents", tmp_path / "designated-mail"
    _, runtime = host._model_configuration(data, host.HostOptions(("documents", docs), ("mail", mail)), host.HostEnv("darwin"))
    assert isinstance(runtime, MlxRuntime)
    assert runtime._engine._owner_scope == sandbox.WorkerReadScope(str(data), (str(docs), str(mail)))


def test_mac_model_profile_executes_only_exact_runtime_python_and_unaliased_framework_launcher(monkeypatch, tmp_path):
    runtime = tmp_path / "runtime"
    interpreter = runtime / "bin/python3"
    interpreter.parent.mkdir(parents=True)
    interpreter.touch()
    sibling = interpreter.with_name("unrelated-tool")
    sibling.touch()
    wrapper = runtime / "Resources/Python.app/Contents/MacOS/Python"
    wrapper.parent.mkdir(parents=True)
    wrapper.touch()
    monkeypatch.setattr(sandbox.sys, "prefix", str(runtime))
    monkeypatch.setattr(sandbox.sys, "base_prefix", str(runtime))
    profile = sandbox.mac_profile(python=str(interpreter))
    exec_only = profile.split("(deny process-exec*)", 1)[1].split("(deny mach-lookup)", 1)[0]
    assert set(exec_only.split("(literal ")[1:])  # exact allow rules, not a directory
    assert f"(literal {json.dumps(str(interpreter))})" in exec_only
    assert f"(literal {json.dumps(str(wrapper))})" in exec_only
    assert "(subpath " not in exec_only and str(sibling) not in exec_only
    wrapper.unlink()
    wrapper.symlink_to(sibling)
    changed = sandbox.mac_profile(python=str(interpreter)).split("(deny process-exec*)", 1)[1].split("(deny mach-lookup)", 1)[0]
    assert str(wrapper) not in changed and str(sibling) not in changed


def test_cpu_candidate_denies_by_default_and_never_uses_gpu_or_allows_staged_data_as_executable(tmp_path):
    state = tmp_path / "atlas"
    source = tmp_path / "private-documents"
    model = state / "models" / ".load" / "exact"
    model.mkdir(parents=True)
    source.mkdir()
    scope = sandbox.WorkerReadScope(str(state), (str(source),))
    candidate = sandbox.mac_cpu_candidate_profile([str(model)], module_roots=(), owner_scope=scope, python=sys.executable)
    assert candidate.startswith("(version 1)(deny default)(deny network*)")
    assert "(allow default)" not in candidate and "com.apple.MTLCompilerService" not in candidate
    exec_rule = candidate.split("(allow file-map-executable ", 1)[1].split("(deny file-map-executable ", 1)[0]
    assert str(model) not in exec_rule
    deny_and_allow = candidate[candidate.rindex("(deny file-read-data") :]
    assert str(state) in deny_and_allow and str(source) in deny_and_allow
    assert deny_and_allow.endswith(f"(allow file-read-data (subpath {json.dumps(str(model))}))")
    with pytest.raises(sandbox.SandboxUnavailable, match="unbounded_cpu_worker_scope"):
        sandbox.mac_cpu_candidate_profile([str(model)], module_roots=("/",), owner_scope=scope, python=sys.executable)


def test_cpu_candidate_cannot_be_a_silent_fallback_for_the_builtin_gpu_worker():
    with pytest.raises(sandbox.SandboxUnavailable, match="strict_cpu_candidate_requires_cpu"):
        IsolatedEngine("mlx", strict_cpu_candidate=True)
    assert not IsolatedEngine("llama_cpp")._strict_cpu_candidate


def test_strict_worker_profiles_allow_only_the_named_public_boot_system_reads(tmp_path):
    scope = sandbox.WorkerReadScope(str(tmp_path))
    for build in (sandbox.mac_cpu_candidate_profile, sandbox.mac_mlx_candidate_profile):
        candidate = build((), module_roots=(), owner_scope=scope, python=sys.executable)
        assert candidate.startswith("(version 1)(deny default)(deny network*)")
        for name in ("hw.machine", "kern.osproductversion", "kern.osvariant_status"):
            assert f'(sysctl-name "{name}")' in candidate
        assert "(allow sysctl-read)" not in candidate
        assert "kern.proc" not in candidate


@pytest.mark.skipif(
    sys.platform != "darwin",
    reason="the strict profile needs the Mac sandbox launcher",
)
def test_native_cpu_candidate_protects_owner_bytes_while_serving_one_exact_staged_asset():
    import tempfile

    with tempfile.TemporaryDirectory(dir="/private/var/tmp") as local:
        base = Path(local)
        state, source = base / "atlas", base / "private"
        stage = state / "models" / ".load" / "exact"
        stage.mkdir(parents=True)
        source.mkdir()
        weights, owner = stage / "weights.txt", source / "fixture.txt"
        weights.write_text("visible model fixture")
        owner.write_text("private fixture stays private")
        scope = sandbox.WorkerReadScope(str(state), (str(source),))
        worker = engine("ReadProbe", owner_scope=scope, strict_cpu_candidate=True)
        try:
            worker.load(str(stage))
            spec = {"read": [str(weights), str(owner)], "exec": []}
            result = json.loads("".join(worker.stream(json.dumps(spec), 10)))
            assert result["read"][str(weights)] == "READ:visible model fixture"
            assert result["read"][str(owner)] in {"blocked:1", "blocked:13"}
        finally:
            worker.close()


def test_mlx_candidate_is_default_deny_and_grants_only_specific_metal_operations(tmp_path):
    state = tmp_path / "atlas"
    source = tmp_path / "protected-documents"
    model = state / "models" / ".load" / "exact"
    model.mkdir(parents=True)
    scope = sandbox.WorkerReadScope(str(state), (str(source),))
    candidate = sandbox.mac_mlx_candidate_profile([str(model)], module_roots=(), owner_scope=scope, python=sys.executable)
    assert candidate.startswith("(version 1)(deny default)(deny network*)")
    assert "(allow default)" not in candidate
    assert "(allow iokit-open)" not in candidate and "AGXDeviceUserClient" in candidate
    assert 'xpc-service-name "com.apple.MTLCompilerService"' in candidate
    assert "cfprefsd" not in candidate and all(service not in candidate for service in sandbox.NETWORK_SERVICES)
    assert "(allow file-issue-extension" not in candidate
    assert candidate.count("(allow file-write") == 1
    assert str(model) not in candidate.split("(allow file-map-executable ", 1)[1].split("(deny file-map-executable ", 1)[0]
    assert candidate.endswith(f"(allow file-read-data (subpath {json.dumps(str(model))}))")
    with pytest.raises(sandbox.SandboxUnavailable, match="model_staging_path_untrusted"):
        sandbox.mac_mlx_candidate_profile([str(source)], module_roots=(), owner_scope=scope, python=sys.executable)


def test_mlx_candidate_cannot_retry_with_the_broader_profile(monkeypatch, tmp_path):
    paths = sandbox.WorkerReadScope(str(tmp_path))
    sandbox_exec = "/usr/bin/sandbox-exec"
    monkeypatch.setattr(sandbox.sys, "platform", "darwin")
    monkeypatch.setattr(sandbox.os, "access", lambda p, _mode: p == sandbox_exec)
    with pytest.raises(sandbox.SandboxUnavailable, match="unbounded_strict_worker_scope"):
        IsolatedEngine("mlx", strict_mlx_candidate=True)._command()
    with pytest.raises(sandbox.SandboxUnavailable, match="strict_mlx_candidate_requires_builtin_mlx"):
        IsolatedEngine("llama_cpp", strict_mlx_candidate=True)
    with pytest.raises(sandbox.SandboxUnavailable, match="strict_mlx_candidate_requires_builtin_mlx"):
        IsolatedEngine("mlx", strict_mlx_candidate=True, allow_custom_engine=True)
    with pytest.raises(sandbox.SandboxUnavailable, match="conflicting_model_sandbox_profiles"):
        IsolatedEngine("mlx", strict_mlx_candidate=True, strict_cpu_candidate=True)
    worker = IsolatedEngine("mlx", owner_scope=paths, strict_mlx_candidate=True)
    commands = []

    def refuse(command):
        commands.append(command)
        raise PermissionError("test: sandbox process refused")

    monkeypatch.setattr(worker, "_spawn", refuse)
    with pytest.raises(RuntimeFailure, match="isolation_unavailable"):
        worker._start()
    assert len(commands) == 1
    assert commands[0][0] == sandbox_exec
    assert "(deny default)" in commands[0][2]
    assert "(allow default)" not in commands[0][2]


def test_on_macos_the_default_worker_and_document_launch_fail_closed(monkeypatch):
    """PR #8 sandbox threads (owner decision, 22 Dec 2026): the allow-by-default macOS profiles are refused until a least-privilege profile is verified on a Mac."""
    from atlas_core import sandbox

    monkeypatch.setattr(sandbox.sys, "platform", "darwin")
    monkeypatch.setattr(sandbox.os, "access", lambda path, mode: True)
    with pytest.raises(sandbox.SandboxUnavailable, match="macos_profile_not_verified"):
        sandbox.launch_prefix()
    with pytest.raises(sandbox.SandboxUnavailable, match="macos_document_profile_not_verified"):
        sandbox.document_launch_prefix([], [], "/bin/sh")  # a helper that is not this Python has no strict profile


@pytest.mark.parametrize("answer", ["allowed", "crash", "nonsense", "refused"])
def test_on_macos_documents_open_only_after_the_strict_profile_refused_everything_on_this_machine(monkeypatch, answer):
    import json
    import subprocess

    from atlas_core import sandbox

    sandbox._document_profile_proved.cache_clear()
    monkeypatch.setattr(sandbox.sys, "platform", "darwin")
    monkeypatch.setattr(sandbox.os, "access", lambda path, mode: True)
    asked = []

    def run(command, **_):
        asked.append(command)
        if answer == "crash":
            raise subprocess.CalledProcessError(134, command)
        found = dict(sandbox._DOCUMENT_REFUSALS, read=answer)
        return subprocess.CompletedProcess(command, 0, b"?" if answer == "nonsense" else json.dumps(found).encode(), b"")

    monkeypatch.setattr(sandbox.subprocess, "run", run)
    if answer != "refused":
        for _ in range(2):  # a failure is never remembered as a pass
            with pytest.raises(sandbox.SandboxUnavailable, match="macos_document_profile_not_verified"):
                sandbox.document_launch_prefix([], [], sys.executable)
        assert len(asked) == 2
        return
    first = sandbox.document_launch_prefix([], [], sys.executable)
    assert first == sandbox.document_launch_prefix([], [], sys.executable) and len(asked) == 1  # proved once
    assert first[2].startswith("(version 1)(deny default)(deny network*)") and "allow default" not in first[2] and asked[0][2] == first[2]


def test_a_question_that_interrupts_background_reading_finds_the_model_still_loaded():
    """Reloading a large model takes far longer than a reply, so stopping background work must never drop it."""
    from atlas_core.intelligence import Preempted

    e = engine("LongReadEngine")
    try:
        e.load(ROOM)
        worker = e._proc.pid
        asked = time.monotonic() + 0.3
        with pytest.raises(Preempted):
            list(e.stream_interruptible("long", 10, lambda: time.monotonic() > asked))
        assert time.monotonic() - asked < 2 and e.resident()
        assert "".join(e.stream("Hi", 10)) == "loads=1" and e._proc.pid == worker
    finally:
        e.close()
