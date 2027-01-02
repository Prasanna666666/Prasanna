"""Opt-in local text runtime for an approved single GGUF inside the isolated worker."""

from __future__ import annotations

import importlib
from collections.abc import Callable, Iterator
from types import ModuleType
from typing import Any

from .gate import ModelAnswer, ModelContext
from .intelligence import DEFAULT_CONTEXT, ModelRuntime, RuntimeFailure
from .isolated import IsolatedEngine
from .mlx_runtime import MlxRuntime, local_model_directory
from .models import VerifiedModel
from .sandbox import WorkerReadScope

_TEMPLATE_TOKENS = 64  # room for the turn markers a chat template adds around the prompt


class GgufEngine:
    """Open only the signed data file staged by the parent. Never download or use a server."""

    def __init__(self, importer: Callable[[str], ModuleType] = importlib.import_module) -> None:
        self._import = importer
        self._model: Any = None
        self._context = 0
        self.last_usage: dict[str, float] = {}

    def load(self, path: str, context_tokens: int = DEFAULT_CONTEXT) -> None:
        """Load a GGUF model file with a context size, unloading any model already loaded."""
        if type(context_tokens) is not int or not 1 <= context_tokens <= DEFAULT_CONTEXT:
            raise RuntimeFailure("context_too_large")
        self.unload()
        try:
            files = [asset for asset in local_model_directory(path).rglob("*") if asset.suffix.lower() == ".gguf"]
            if len(files) != 1 or files[0].is_symlink() or not files[0].is_file():
                raise RuntimeFailure("load_failed")
            library = self._import("llama_cpp")
            self._model = library.Llama(model_path=str(files[0]), n_ctx=context_tokens, n_gpu_layers=0, verbose=False)
            self._context = context_tokens
        except Exception:  # noqa: BLE001  (library details may contain local paths)
            raise RuntimeFailure("load_failed") from None

    def unload(self) -> None:
        """Unload the model and clear its context size and usage."""
        model, self._model = self._model, None
        self._context = 0
        if model is not None:
            model.close()

    def _chunks(self, model: Any, prompt: str, tokens: list[int], limit: int) -> Iterator[Any]:
        """The reply's text pieces. A model that carries its own chat template is spoken to in it: outside it an instruction-tuned model rambles and never stops."""
        if (getattr(model, "metadata", None) or {}).get("tokenizer.chat_template"):
            spare = max(1, min(limit, self._context - len(tokens) - _TEMPLATE_TOKENS))
            for chunk in model.create_chat_completion(messages=[{"role": "user", "content": prompt}], max_tokens=spare, temperature=0.0, stream=True):
                yield chunk["choices"][0]["delta"].get("content") or ""
            return
        for chunk in model.create_completion(tokens, max_tokens=limit, temperature=0.0, stream=True):
            yield chunk["choices"][0]["text"]

    def stream(self, prompt: str, max_tokens: int) -> Iterator[str]:
        """Stream the tokens generated for a prompt, up to a maximum number of tokens."""
        model = self._model
        self.last_usage = {}
        if model is None:
            raise RuntimeFailure("not_loaded")
        try:
            tokens = model.tokenize(prompt.encode("utf-8"), add_bos=True, special=False)
            limit = min(max_tokens, self._context - len(tokens))
            if not tokens or limit <= 0:
                raise RuntimeFailure("context_too_large")
            model.reset()
            self.last_usage = {"input_tokens": len(tokens)}  # counted by the loaded model's tokenizer; its stream reports no output count
            for chunk in self._chunks(model, prompt, tokens, limit):
                value = chunk
                if not isinstance(value, str):
                    raise RuntimeFailure("inference_failed")
                if value:
                    yield value
        except RuntimeFailure:
            raise
        except Exception:  # noqa: BLE001  (never return text from a library exception)
            raise RuntimeFailure("inference_failed") from None


class GgufRuntime(MlxRuntime):
    """Reuse the same prompt framing, citation parser, and cancellation logic as MLX."""

    def __init__(self, *, owner_scope: WorkerReadScope | None = None) -> None:
        self._isolated = IsolatedEngine("llama_cpp", owner_scope=owner_scope)
        super().__init__(self._isolated)

    def load(self, verified: VerifiedModel, context_tokens: int = DEFAULT_CONTEXT) -> None:
        """Load a verified llama.cpp model with a context size limited to the model's own maximum."""
        if verified.entry.runtime != "llama_cpp":
            raise RuntimeFailure("wrong_runtime")
        self._isolated.load_with_context(str(verified.root), min(context_tokens, verified.entry.context_tokens))
        self._loaded = {verified.entry.model_id}

    def unload(self, model_id: str) -> None:
        """Unload a model by its ID if it is loaded."""
        if model_id in self._loaded:
            self._isolated.close()
            self._loaded.discard(model_id)


class LocalModelRuntimes:
    """Signed local runtime suite for comparisons and an explicitly configured owner-managed host."""

    def __init__(self, mlx: ModelRuntime | None = None, gguf: GgufRuntime | None = None) -> None:
        self._mlx = mlx if mlx is not None else MlxRuntime(IsolatedEngine("mlx"))
        self._gguf = gguf if gguf is not None else GgufRuntime()
        self._active: ModelRuntime | None = None

    def load(self, verified: VerifiedModel) -> None:
        """Load a verified model with the default context size."""
        self.load_with_context(verified, DEFAULT_CONTEXT)

    def load_with_context(self, verified: VerifiedModel, context_tokens: int) -> None:
        """Load a verified model with a given context size, rejecting runtimes other than MLX and llama.cpp."""
        if verified.entry.runtime not in {"mlx", "llama_cpp"}:
            raise RuntimeFailure("wrong_runtime")
        active, self._active = self._active, None
        if active is not None:
            for model_id in active.loaded():
                active.unload(model_id)
        adapter = self._mlx if verified.entry.runtime == "mlx" else self._gguf
        if adapter is self._gguf:
            self._gguf.load(verified, context_tokens)
        else:
            adapter.load(verified)
        self._active = adapter

    def loaded(self) -> frozenset[str]:
        """Return the IDs of the models currently loaded."""
        return self._active.loaded() if self._active is not None else frozenset()

    def unload(self, model_id: str) -> None:
        """Unload the active model when it matches the given ID."""
        if self._active is not None:
            self._active.unload(model_id)

    def complete(
        self, model_id: str, context: ModelContext, max_context: int, should_stop: Callable[[], bool] = lambda: False, max_new_tokens: int | None = None
    ) -> ModelAnswer:
        """Complete a prompt with the active model, raising an error when none is loaded."""
        if self._active is None:
            raise RuntimeFailure("not_loaded")
        if max_new_tokens is None:
            return self._active.complete(model_id, context, max_context, should_stop)
        return self._active.complete(model_id, context, max_context, should_stop, max_new_tokens=max_new_tokens)
