"""SCR-01: where the owner left Home (the open conversation and the unsent words), kept while the website runs and, when the website's cache key is
available, sealed on disk (SEC-06) so it survives a restart. Nothing is written without the key; a temporary chat is never kept."""

from __future__ import annotations

import re
import threading
from contextlib import suppress
from pathlib import Path

import atlas_cache_box as cache_box

FILE = (".atlas", "home.sealed")
NAME = "home"
MAX_DRAFT = 2000
TASK = re.compile(r"[A-Za-z0-9_-]{8,64}")


class Kept:
    """Store the home page's kept task and draft in a file in the given folder."""

    def __init__(self, folder: Path) -> None:
        self._path = Path(folder).joinpath(*FILE)
        self._lock = threading.Lock()
        self._state: dict[str, str] | None = None  # read on first use: the cache key is activated after the site is built
        self.attached = ""  # the file waiting on the question: its bytes are held in memory only, so its place is too

    def _usable(self) -> bool:
        return not cache_box.locked() and not self._path.is_symlink() and not self._path.parent.is_symlink() and self._path.parent.parent.is_dir()

    def get(self) -> dict[str, str]:
        """Return the kept task and draft, loading them from the file the first time."""
        with self._lock:
            if self._state is None:
                saved = cache_box.load_json(self._path, NAME) if self._usable() else None
                self._state = {k: v for k, v in saved.items() if k in ("task", "draft") and isinstance(v, str)} if isinstance(saved, dict) else {}
            return dict(self._state)

    def keep(self, *, task: str | None = None, draft: str | None = None) -> None:
        """Change only what is given; an empty value forgets it."""
        state = self.get()
        if task is not None:
            state["task"] = task if TASK.fullmatch(task) else ""
        if draft is not None:
            state["draft"] = draft[:MAX_DRAFT]
        state = {k: v for k, v in state.items() if v}
        with self._lock:
            changed, self._state = state != self._state, state
            if changed and self._usable():
                with suppress(OSError):  # still kept while the website runs
                    cache_box.save_json(self._path, NAME, state)

    def clear(self) -> None:
        """Clear the attached item and the kept task and draft."""
        self.attached = ""
        self.keep(task="", draft="")
