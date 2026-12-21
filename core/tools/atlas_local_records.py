"""The website's own read of the owner's Health, Finance and Travel records on this computer (owner decision 21 Dec 2026, amended: the Core route is dropped for the website; nothing leaves this computer).

It calls the same summary functions the Core's API calls, through the same paths, and returns the same JSON. When no open service is available, the site stays "not connected" exactly as before.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

FETCH = {"/v1/health/summary": "health_summary", "/v1/finance/summary": "finance_summary"}
POST = {"/v1/travel/compare": "compare_trips"}
REFUSED = (OSError, ValueError, KeyError, TypeError, RuntimeError)


class LocalRecords:
    def __init__(self, service: object) -> None:
        self._service = service

    def fetch(self, path: str) -> dict[str, Any] | None:
        if path not in FETCH:
            return None
        try:
            value = self._service.health_summary(None) if path == "/v1/health/summary" else self._service.finance_summary()  # type: ignore[attr-defined]
        except REFUSED:
            return None
        return value if isinstance(value, dict) else None

    def post(self, path: str, body: dict[str, Any]) -> dict[str, Any] | None:
        if path not in POST:
            return None
        try:
            value = self._service.compare_trips(json.dumps(body).encode())  # type: ignore[attr-defined]
        except REFUSED:
            return None
        return value if isinstance(value, dict) else None


def open_service(data_dir: Path) -> object | None:
    """The owner's open service on this computer, or None.

    The Core's store opens only on macOS, with the store keys from the Keychain. That path is not built or verified here, so this returns None
    and the pages say "not connected". Build it on the Mac, then test it there with synthetic data.
    """
    return None
