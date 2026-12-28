"""Portable alternate runtime, signed manifest and fallback tests with no model or vendor contact."""

from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar

import pytest
from test_mlx_runtime import FakeMlx, ctx, runtime
from test_models import KEY, RECORD_KEY, entry_dict, reason, signed

from atlas_core.gguf_runtime import GgufEngine, GgufRuntime, LocalModelRuntimes
from atlas_core.intelligence import Gateway, Router, RuntimeFailure, Signals
from atlas_core.models import ModelStore, canonical
from atlas_core.worker import _engine, _handle


class LocalLibrary:
    def __init__(self):
        self.opened = []
        self.generated = []
        self.encoded = []
        self.resets = self.closes = 0

    def open(self, **config):
        self.opened.append(config)
        return self

    def tokenize(self, text, *, add_bos, special):
        self.encoded.append((text, add_bos, special))
        return list(text[:100])

    def reset(self):
        self.resets += 1

    def close(self):
        self.closes += 1

    def create_completion(self, tokens, **settings):
        self.generated.append((tokens, settings))
        yield {"choices": [{"text": '{"answer":"Due 1250.50","citations":[{"passage":1}]}'}]}


class WorkerDouble:
    """Same load and stream boundaries with an injectable local test library."""

    def __init__(self, backend):
        self.backend = backend
        self.roots = []
        self.closures = 0

    def load_with_context(self, root, limit):
        self.roots.append((root, limit, tuple(f.name for f in Path(root).iterdir())))
        self.backend.load(root, limit)

    def close(self):
        self.closures += 1
        self.backend.unload()

    def stream(self, prompt, max_tokens):
        return self.backend.stream(prompt, max_tokens)


def backend(library):
    def importer(name):
        assert name == "llama_cpp"
        return SimpleNamespace(Llama=library.open)

    return GgufEngine(importer)


def gguf_entry(files=None, **options):
    return entry_dict(
        "alternate",
        {"local.gguf": b"approved bytes"} if files is None else files,
        **({"runtime": "llama_cpp", "role": "text_fallback", "capabilities": ["text"]} | options),
    )


@pytest.mark.parametrize(
    "over", [{"role": "primary"}, {"capabilities": ["text", "image"]}, {"files": {"a.gguf": b"one", "b.gguf": b"two"}}, {"files": {"a.safetensors": b"a"}}]
)
def test_manifest_refuses_unsupported_gguf_roles_formats_and_capabilities(over):
    assert reason(lambda: signed([gguf_entry(**over)])) == "bad_format"


def test_optional_backend_rejects_an_indirect_stage_before_opening_any_model(tmp_path):
    stage = tmp_path / "stage"
    stage.mkdir()
    (stage / "signed.gguf").write_bytes(b"synthetic")
    indirect = tmp_path / "indirect"
    indirect.symlink_to(stage, target_is_directory=True)
    lib = LocalLibrary()
    with pytest.raises(RuntimeFailure, match="load_failed"):
        backend(lib).load(str(indirect), 12)
    assert lib.opened == []


def test_optional_backend_uses_local_file_and_refuses_oversized_prompt_without_truncating(tmp_path):
    asset = tmp_path / "chosen.gguf"
    asset.write_bytes(b"fixture")
    lib = LocalLibrary()
    engine = backend(lib)
    engine.load(str(tmp_path), 12)
    assert lib.opened == [{"model_path": str(asset), "n_ctx": 12, "n_gpu_layers": 0, "verbose": False}]
    with pytest.raises(RuntimeFailure, match="context_too_large"):
        list(engine.stream("x" * 13, 30))
    assert not lib.generated
    list(engine.stream("abcdef", 30))
    assert lib.generated == [(list(b"abcdef"), {"max_tokens": 6, "temperature": 0.0, "stream": True})]
    assert lib.encoded == [(b"x" * 13, True, False), (b"abcdef", True, False)]
    engine.unload()
    assert lib.resets == lib.closes == 1
    with pytest.raises(RuntimeFailure, match="not_loaded"):
        list(engine.stream("word", 2))


def test_approved_gguf_fallback_retains_model_identity_and_current_source_evidence(tmp_path):
    for entry, name, data in [("primary-1", "w.safetensors", b"prim"), ("alternate", "local.gguf", b"approved bytes")]:
        directory = tmp_path / entry
        directory.mkdir()
        (directory / name).write_bytes(data)
        (directory / "not-in-manifest.txt").write_text("private")
    manifest = signed([entry_dict("primary-1", {"w.safetensors": b"prim"}, runtime="mlx"), gguf_entry(context_tokens=4096)])
    store = ModelStore(tmp_path, manifest, RECORD_KEY)
    for entry in manifest.entries():
        store.import_model(entry.model_id)
    local = LocalLibrary()
    worker = WorkerDouble(backend(local))
    alternate = GgufRuntime()
    alternate._engine = alternate._isolated = worker
    stack = LocalModelRuntimes(runtime(FakeMlx(fail="load")), alternate)
    gateway = Gateway(store, Router(manifest.entries()), stack, signals=Signals)
    context = ctx()
    result = gateway.generate(context)
    assert result.route_reason == "fallback_model" and result.identity == ("alternate", "text_fallback", "llama_cpp")
    assert result.text == "Due 1250.50" and result.citations == ({"evidence": context.passages[0]["evidence"]},)
    assert worker.roots[0][1:] == (4096, ("local.gguf",))
    stack.unload("alternate")
    assert worker.closures == 1 and not stack.loaded()


def test_builtin_engine_and_context_are_available_only_through_the_worker_path(tmp_path):
    assert isinstance(_engine("llama_cpp", False), GgufEngine)
    lib = LocalLibrary()
    (tmp_path / "w.gguf").write_bytes(b"fixture")
    messages = []
    assert _handle(backend(lib), SimpleNamespace(send=messages.append), {"op": "load", "path": str(tmp_path), "context_tokens": 128}, None)
    assert messages == [{"ok": True}] and lib.opened[0]["n_ctx"] == 128
    with pytest.raises(SystemExit):
        _engine("foreign.engine:Factory", False)


def test_absent_optional_library_does_not_leak_local_path_or_leave_engine_loaded(tmp_path):
    (tmp_path / "w.gguf").write_bytes(b"fixture")

    def unavailable(_):
        raise ImportError(str(tmp_path))

    engine = GgufEngine(unavailable)
    with pytest.raises(RuntimeFailure, match=r"^load_failed$"):
        engine.load(str(tmp_path))
    with pytest.raises(RuntimeFailure, match=r"^not_loaded$"):
        list(engine.stream("question", 40))


@pytest.mark.parametrize(
    ("explicit", "key_present", "package", "available", "signed_valid", "expected"),
    [
        (False, True, False, True, True, ("mlx",)),
        (False, True, True, True, True, ("mlx",)),
        (True, True, False, True, True, ("mlx", "llama_cpp")),
        (True, False, False, True, True, "owner-managed host"),
        (True, True, True, True, True, "owner-managed host"),
        (True, True, False, False, True, "not installed"),
        (True, True, False, True, False, "no signed alternate"),
    ],
)
def test_live_host_admits_only_supported_signed_local_runtimes(tmp_path, monkeypatch, explicit, key_present, package, available, signed_valid, expected):
    from atlas_core import host
    from atlas_core.mlx_runtime import MlxRuntime

    source = tmp_path / "models"
    source.mkdir()
    raw = canonical(
        {
            "manifest_version": 1,
            "entries": [
                entry_dict("primary", {"w.safetensors": b"signed mlx"}, runtime="mlx"),
                gguf_entry(),
            ],
        }
    )
    (source / "manifest.json").write_bytes(raw)
    (source / "manifest.sig").write_bytes(KEY.sign(raw) if signed_valid else b"0" * 64)
    public = tmp_path / "public"
    public.write_bytes(KEY.public_key().public_bytes_raw())
    monkeypatch.setattr(host.importlib.util, "find_spec", lambda _: object() if available else None)
    options = host.HostOptions(
        manifest_pubkey=public if key_present else None, allow_signed_gguf=explicit, running_release_version="1.0.0" if package else None
    )
    if isinstance(expected, str):
        with pytest.raises(host.HostUnavailable, match=expected):
            host._model_configuration(tmp_path, options, host.HostEnv("darwin"))
        return
    manifest, runtime = host._model_configuration(tmp_path, options, host.HostEnv("darwin"))
    assert {model.runtime for model in manifest.entries()} == set(expected)
    assert isinstance(runtime, LocalModelRuntimes if explicit else MlxRuntime)
    assert not runtime.loaded()  # selection doesn't import remote code or start an inference


def test_explicit_host_runs_signed_ask_through_local_fallback_with_verified_citation(tmp_path, monkeypatch):
    import json

    from conftest import request
    from test_domains import DomainWorld

    from atlas_core import host
    from atlas_core.api import Request
    from atlas_core.identity import sign_request

    world = DomainWorld(tmp_path)
    for file in world.docs.iterdir():
        file.unlink()
    fact = "The total Due for the service is 1250.50."
    (world.docs / "quote.txt").write_text(fact)
    models = tmp_path / "core" / "models"
    alternative = models / "alternate"
    alternative.mkdir()
    (alternative / "local.gguf").write_bytes(b"approved bytes")
    raw = canonical(
        {
            "manifest_version": 1,
            "entries": [
                entry_dict("primary-1", {"w.safetensors": b"w"}, runtime="mlx"),
                gguf_entry(context_tokens=4096),
            ],
        }
    )
    (models / "manifest.json").write_bytes(raw)
    (models / "manifest.sig").write_bytes(KEY.sign(raw))
    public = tmp_path / "public"
    public.write_bytes(KEY.public_key().public_bytes_raw())
    monkeypatch.setattr(host.importlib.util, "find_spec", lambda _: object())
    local = LocalLibrary()
    worker = WorkerDouble(backend(local))
    alternate = GgufRuntime()
    alternate._engine = alternate._isolated = worker
    monkeypatch.setattr(host, "LocalModelRuntimes", lambda *_ports: LocalModelRuntimes(runtime(FakeMlx(fail="load")), alternate))

    try:
        world.manifest, world.runtime = host._model_configuration(
            tmp_path / "core", host.HostOptions(manifest_pubkey=public, allow_signed_gguf=True), host.HostEnv("darwin")
        )
        store = ModelStore(models, world.manifest, RECORD_KEY)
        for model in world.manifest.entries():
            store.import_model(model.model_id)
        core = world.build()
        world.enable(core, "documents")
        core.indexes["documents"].scan()
        core.indexes["documents"].run(10)

        def ask(method, path, body=b""):
            headers = sign_request(world.key, "client-mac-0001", method, path, body, world.clock(), version="1.1")
            return core.api.handle(Request(method, path, headers, body))

        submit = ask("POST", "/v1/tasks", json.dumps(request(["documents"], objective="What is the total Due?")).encode())
        assert submit.status in (200, 201, 202)
        ident = json.loads(submit.body)["task_id"]
        core.service.run(ident)
        result = ask("GET", f"/v1/tasks/{ident}/answer")
        assert result.status == 200
        envelope = json.loads(result.body)
        assert envelope["model"] == {
            "model_id": "alternate",
            "role": "text_fallback",
            "runtime": "llama_cpp",
            "route_reason": "fallback_model",
            "version": "r1",
        }  # PRD-4-06: the manifest revision that ran
        assert envelope["verification"]["status"] == "verified"
        assert envelope["answer"] == "Due 1250.50"
        assert envelope["citations"] and worker.roots[0][1:] == (4096, ("local.gguf",))
    finally:
        world.close()


def test_a_model_with_its_own_chat_template_is_spoken_to_in_it():
    from atlas_core.gguf_runtime import GgufEngine

    class Chatty:
        metadata: ClassVar = {"tokenizer.chat_template": "synthetic"}
        asked = None

        def tokenize(self, text, *, add_bos, special):
            return [1, 2, 3]

        def reset(self):
            return None

        def create_chat_completion(self, *, messages, **settings):
            self.asked = (messages, settings["max_tokens"])
            yield {"choices": [{"delta": {"role": "assistant"}}]}
            yield {"choices": [{"delta": {"content": "Hello"}}]}

    engine, model = GgufEngine(), Chatty()
    engine._model, engine._context = model, 512
    assert list(engine.stream("Say hello", 100)) == ["Hello"]
    assert model.asked == ([{"role": "user", "content": "Say hello"}], 100)
