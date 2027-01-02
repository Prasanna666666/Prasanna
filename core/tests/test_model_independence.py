"""PRD-P08: no single model family, runtime or vendor defines the product.

The answer path depends only on the ModelRuntime protocol and the signed model manifest. More than one runtime is supported, the engine
libraries are imported only by their own adapters and the worker that hosts them, and the same answer path runs on any runtime that meets
the protocol (the whole suite already runs on a scripted runtime)."""

from __future__ import annotations

import ast
import inspect
from pathlib import Path

from atlas_core import intelligence, models
from atlas_core.gguf_runtime import GgufRuntime
from atlas_core.intelligence import ModelRuntime
from atlas_core.mlx_runtime import MlxRuntime

SRC = Path(__file__).resolve().parents[1] / "src" / "atlas_core"
ENGINE_LIBRARIES = ("mlx", "mlx_lm", "llama_cpp")
ENGINE_HOSTS = {"mlx_runtime.py", "gguf_runtime.py", "worker.py", "host.py", "isolated.py"}


def _imported(path: Path) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            names |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            names.add((node.module or "").split(".")[0])
        elif isinstance(node, ast.Call) and getattr(node.func, "attr", "") in {"import_module", "find_spec"} and node.args:
            arg = node.args[0]
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                names.add(arg.value.split(".")[0])
    return names


def test_more_than_one_runtime_is_supported_by_the_manifest():
    real = [r for r in models.RUNTIMES if r != "stub"]
    assert len(real) >= 2 and {"mlx", "llama_cpp"} <= set(real)


def test_engine_libraries_are_imported_only_by_their_adapters_and_hosts():
    for path in SRC.glob("*.py"):
        if path.name in ENGINE_HOSTS:
            continue
        assert not (_imported(path) & set(ENGINE_LIBRARIES)), path.name


def test_the_answer_path_knows_only_the_runtime_protocol():
    source = inspect.getsource(intelligence)
    for engine in ENGINE_LIBRARIES:
        assert f"import {engine}" not in source and f'"{engine}"' not in source


def test_both_bundled_runtimes_meet_the_same_protocol():
    wanted = {name for name, value in vars(ModelRuntime).items() if callable(value) and not name.startswith("_")}
    assert wanted == {"load", "unload", "loaded", "complete"}
    for runtime in (MlxRuntime, GgufRuntime):
        assert wanted <= set(dir(runtime)), runtime.__name__


def test_the_manifest_names_the_developer_and_runtime_of_each_model_not_the_code():
    assert {"runtime", "developer"} <= set(models.ManifestEntry.__dataclass_fields__)
