"""Reading a web page the owner chose, in an isolated browser (Stage 6; PRD 4.5): the owner's allowed hosts, one page at a time, as untrusted text.

The production path retrieves inert text with pinned, public HTTPS through the egress gateway. It loads no subresources and executes no page code.
The owner keeps a short list of hosts Atlas may open (stored in the Core's own folder, mode 0600). Reading a page opens it in the isolated browser worker (`browser_engine`), which can reach only those hosts, over https,
and follows no redirect off the list. What comes back is the page's visible text with its provenance, marked untrusted with no authority; a page that talks like an instruction is flagged and never obeyed
(`browser.py`). Nothing the page says can add a host, change a setting or start an action. The host must also resolve only to public addresses, so a name that points inside the owner's network is refused; the browser worker is then given THAT address and connects to it itself (TLS still verified against the host's name), so nothing resolves the name a second time and the check cannot be bypassed by changing the DNS answer between check and use.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic
from typing import Any
from urllib.parse import urlsplit

from .actions import ActionGateway
from .browser import Browser, run_browser_workflow
from .browser_engine import BrowserBlocked
from .egress import Denied, EgressGateway, _resolve, public_result, resolve_public_addresses
from .errors import CoreError
from .public_parser import ParserUnavailable, parse_feed
from .state_file import save_json_state
from .wikipedia_workflow import WikipediaWorkflow

HOST = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+\Z")
MAX_HOSTS = 50
MAX_TEXT = 200_000
DNS_TIMEOUT = 4.0
EngineFactory = Callable[[frozenset[str], dict[str, str]], Browser]  # (the allowed hosts, each host's checked public address)


class WebReader:
    """Reads public web pages for the owner, with a host allow list and access checks, from the data folder."""

    def __init__(
        self,
        data_dir: Path,
        engine: EngineFactory | None,
        gateway: ActionGateway | None,
        resolve: Callable[[str], Iterable[str]] | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        *,
        text_egress: EgressGateway | None = None,
    ) -> None:
        self._path, self._engine, self._gateway, self._clock = data_dir / "web-hosts.json", engine, gateway, clock
        self._text_egress = text_egress
        self._wikipedia = WikipediaWorkflow(gateway) if gateway is not None and text_egress is not None else None
        self._resolve: Callable[[str], Iterable[str]] = resolve or self._lookup  # looked up when used, so a resolver can be swapped in tests
        self._lock = threading.Lock()
        self._access_generation = 0

    def stop_wikipedia(self, owner: str, key: str) -> dict[str, bool]:
        """Stop a Wikipedia workflow for the owner by its key."""
        if self._wikipedia is None:
            raise CoreError("not_found")
        return self._wikipedia.stop(owner, key)

    def search_wikipedia(self, owner: str, key: str, query: str, authorized: Callable[[], bool]) -> tuple[dict[str, object], Callable[[], bool]]:
        """Search Wikipedia for the query under the key, if the authorisation still holds."""
        if self._wikipedia is None:
            raise CoreError("not_found")
        return self._wikipedia.start(owner, key, query, lambda url, current: self.read(url, request_active=current), authorized)

    @staticmethod
    def _lookup(host: str) -> Iterable[str]:
        return _resolve(host)

    def _public_addresses(self, host: str) -> list[str]:
        """The host's addresses if it resolves ONLY to public ones, else none."""
        try:
            return resolve_public_addresses(host, self._resolve, monotonic() + DNS_TIMEOUT)
        except Denied as error:
            raise CoreError(error.code) from None

    # -- the owner's list ---------------------------------------------------------------------------------------------------------------------------
    def hosts(self) -> dict[str, Any]:
        """Return the allowed hosts, or an empty list when the host file cannot be read."""
        try:
            data = json.loads(self._path.read_text())
        except (OSError, ValueError):
            return {"hosts": []}
        saved = data.get("hosts") if isinstance(data, dict) else None
        listed = [h for h in saved if isinstance(h, str) and HOST.fullmatch(h)] if isinstance(saved, list) else []
        out: dict[str, Any] = {"hosts": sorted(set(listed))[:MAX_HOSTS]}
        if len(set(listed)) > MAX_HOSTS:
            out["left_out"] = len(set(listed)) - MAX_HOSTS  # a list over the limit (only a damaged file can hold one): counted, never silent
        return out

    def _save(self, hosts: list[str]) -> None:
        # A failed disk sync may follow replacement. Never let a stale request
        # infer authority from a save whose durability was not confirmed.
        self._access_generation += 1
        try:
            save_json_state(self._path, {"hosts": sorted(set(hosts))}, durable=True)
        except OSError:
            raise CoreError("internal_error") from None

    def permission_generation(self) -> int:
        """Return the generation number of the web access permissions."""
        with self._lock:
            return self._access_generation

    @staticmethod
    def _active(request_active: Callable[[], bool] | None) -> None:
        if request_active is not None and not request_active():
            raise CoreError("forbidden")

    def add(self, host: str, *, owner_active: Callable[[], bool] | None = None) -> dict[str, list[str]]:
        """Add a host to the allowed hosts, if the owner is still active, and return the list."""
        name = host.strip().lower()
        self._active(owner_active)
        if not HOST.match(name) or not self._public_addresses(name):
            raise CoreError("invalid_request")  # a name that does not exist, or points inside the owner's network, is never listed
        with self._lock:
            self._active(owner_active)
            current = self.hosts()["hosts"]
            if name not in current:
                if len(current) >= MAX_HOSTS:
                    raise CoreError("conflict")
                self._save([*current, name])
        return self.hosts()

    def remove(self, host: str, *, owner_active: Callable[[], bool] | None = None) -> dict[str, list[str]]:
        """Remove a host from the allowed hosts, if the owner is still active, and return the list."""
        with self._lock:
            self._active(owner_active)
            current = self.hosts()["hosts"]
            remaining = [h for h in current if h != host.strip().lower()]
            if remaining != current:
                self._save(remaining)
        return self.hosts()

    # -- reading ----------------------------------------------------------------------------------------------------------------------------------
    def read_feed(self, url: str, *, request_active: Callable[[], bool] | None = None) -> dict[str, object]:
        """Read a feed URL as a feed and return its content."""
        return self.read(url, as_feed=True, request_active=request_active)

    def read(self, url: str, *, as_feed: bool = False, outline: bool = False, request_active: Callable[[], bool] | None = None) -> dict[str, object]:
        """Read a URL, optionally as a feed or an outline, while the request is still active."""
        self._active(request_active)
        try:
            parts = urlsplit(url)
            host = (parts.hostname or "").lower()
            port = parts.port
        except ValueError:
            raise CoreError("forbidden") from None
        with self._lock:
            if (
                parts.scheme != "https"
                or host not in self.hosts()["hosts"]
                or parts.username is not None
                or parts.password is not None
                or port not in (None, 443)
                or (as_feed and (parts.query or parts.fragment))
            ):
                raise CoreError("forbidden")  # only a listed host, over https, with no credentials in the address
            binding = self._access_generation

        def current() -> None:
            self._active(request_active)
            self._still_allowed(host, binding)

        addresses = self._public_addresses(host)
        if not addresses:
            raise CoreError("forbidden")
        current()
        if as_feed:
            return self._read_public_feed(url, host, addresses[0], current)
        if self._text_egress is not None:
            return self._read_public_text(url, host, addresses[0], current, outline=outline)
        return self._read_confined_page(url, host, addresses[0], current)

    def _read_confined_page(self, url: str, host: str, address: str, current: Callable[[], None]) -> dict[str, object]:
        engine, gateway = self._engine, self._gateway
        if engine is None or gateway is None:
            raise CoreError("not_found")
        browser: Browser | None = None
        try:
            browser = engine(frozenset({host}), {host: address})  # the browser is told this address and does no lookup of its own
            result = run_browser_workflow(browser, [("open", url)], allowed_hosts=frozenset({host}), gateway=gateway, checkpoint=current)
        except BrowserBlocked as blocked:
            raise CoreError("timeout" if blocked.code in ("worker_stopped", "navigation_failed") else "forbidden") from None
        finally:
            close = getattr(browser, "close", None) if browser is not None else None
            if callable(close):
                close()
        if result.status != "completed" or not result.pages:
            raise CoreError("forbidden" if result.status == "blocked" else "timeout")
        current()
        page = result.pages[0]
        text = page.text[:MAX_TEXT]
        return {
            "url": page.url,
            "domain": host,
            "retrieved_at": self._clock().isoformat(),
            "content_hash": hashlib.sha256(page.text.encode()).hexdigest(),
            "text": text,
            "truncated": len(page.text) > MAX_TEXT,
            "injection_flags": ["instruction_like_text"] if page.instruction_like else [],
            "trust": page.trust,
            "authority": page.authority,
        }

    def _read_public_feed(self, url: str, host: str, address: str, current: Callable[[], None]) -> dict[str, object]:
        fetch = self._text_egress
        if fetch is None:
            raise CoreError("not_found")
        try:
            xml = fetch.fetch_feed_on_allowed_host(url, host, address, lambda: self._egress_authority(current))
            preview = parse_feed(xml, self._clock())
        except ParserUnavailable:
            raise CoreError("internal_error") from None
        except Denied as blocked:
            raise self._web_error(blocked) from None
        except ValueError:
            raise CoreError("invalid_request") from None
        current()
        return preview

    def _read_public_text(self, url: str, host: str, address: str, current: Callable[[], None], *, outline: bool = False) -> dict[str, object]:
        fetch = self._text_egress
        if fetch is None:
            raise CoreError("not_found")
        try:
            page = fetch.fetch_on_allowed_host(url, host, address, lambda: self._egress_authority(current), outline=outline)
        except Denied as blocked:
            raise self._web_error(blocked) from None
        current()
        return public_result(page)

    @staticmethod
    def _egress_authority(current: Callable[[], None]) -> None:
        # Revocation in a TLS callback is policy denial, not a network outage.
        try:
            current()
        except CoreError:
            raise Denied("request_authorization_ended") from None

    @staticmethod
    def _web_error(blocked: Denied) -> CoreError:
        code = {"unavailable": "network_unavailable", "network_busy": "network_busy"}.get(blocked.code, "forbidden")
        return CoreError(code)

    def _still_allowed(self, host: str, binding: int) -> None:
        with self._lock:
            if binding != self._access_generation or host not in self.hosts()["hosts"]:
                raise CoreError("forbidden")
