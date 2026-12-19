"""A reversible, device-wide source hold during an Apple account review; no account identifier is stored."""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path

from .errors import CoreError
from .identity import write_durably


class AccountReview:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = threading.RLock()
        try:
            self._pending = path.read_text(encoding="ascii").strip() != "clear"
        except FileNotFoundError:
            self._pending = False
        except (OSError, UnicodeError):
            self._pending = True  # damaged or unreadable state grants no access

    def pending(self) -> bool:
        with self._lock:
            return self._pending

    def change(self, hold: bool | None, can_clear: Callable[[], bool]) -> dict[str, bool]:
        with self._lock:
            if hold is None:
                return {"pending": self._pending}
            if not hold and not can_clear():
                raise CoreError("conflict")  # do not silently restore source grants from an earlier account
            # Apply a hold in this process even if its durable write cannot be confirmed; never clear on a failed write.
            if hold:
                self._pending = True
            try:
                write_durably(self._path, "held\n" if hold else "clear\n")
            except OSError:
                raise CoreError("internal_error") from None
            self._pending = hold
            return {"pending": self._pending}
