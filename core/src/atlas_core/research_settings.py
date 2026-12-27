"""Private configuration for explicit public web research. Saving a template does not contact it."""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .egress import EgressGateway, PublicRequestBudget, public_search_template
from .errors import CoreError
from .fetch_worker import IsolatedTransport
from .identity import write_durably
from .service import ResearchGate


class ResearchSettings:
    """Owner-controlled research settings, saved to a file: whether web research is enabled and its template."""

    def __init__(
        self,
        path: Path,
        initial: ResearchGate,
        make: Callable[[str], EgressGateway] | None = None,
        *,
        budget: PublicRequestBudget | None = None,
    ) -> None:
        self._path, self._lock = path, threading.RLock()
        shared = budget or (initial.gateway.request_budget if initial.gateway is not None else PublicRequestBudget())
        self._make = make or (lambda template: EgressGateway(IsolatedTransport(), search_url=template, lock_search_host=True, budget=shared))
        self._template: str | None = None
        self._gate = initial
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
            self._template, self._gate = self._configured(value)
        except FileNotFoundError:
            pass  # the optional existing host configuration still works
        except (OSError, ValueError):
            self._gate = ResearchGate()  # damaged state never enables network

    def _configured(self, value: Any) -> tuple[str | None, ResearchGate]:
        if value is None:
            return None, ResearchGate()
        if not isinstance(value, str):
            raise ValueError("invalid public search template")
        template = public_search_template(value)
        return template, ResearchGate(self._make(template), True)

    def snapshot(self) -> ResearchGate:
        """Return a snapshot of the current research gate."""
        with self._lock:
            return self._gate

    def status(self) -> dict[str, str | bool | None]:
        """Return whether research is enabled and the current template, as a status dictionary."""
        with self._lock:
            return {"enabled": self._gate.enabled and self._gate.gateway is not None, "template": self._template}

    def set(self, value: str | None) -> dict[str, str | bool | None]:
        """Set the research template from the value, validate it, save the settings and return the new status."""
        try:
            template, gate = self._configured(value)
        except ValueError:
            raise CoreError("invalid_request") from None
        with self._lock:
            try:
                write_durably(self._path, json.dumps(template) + "\n")
            except OSError:
                if value is None:
                    self._gate, self._template = ResearchGate(), None  # fail closed even when the durable change was not confirmed
                raise CoreError("internal_error") from None
            self._template, self._gate = template, gate
            return self.status()
