"""Per-site sign-in passes for the browser, so the owner signs in once and the app stays signed in until they sign out.

The app never sees or stores a password: the owner types it into a visible browser window, and only the site's session
pass (cookies and local storage that the site handed back) is kept. Each pass is one encrypted file per site, in a folder
the app owns, readable only by the owner's account. The encryption key is a random 256-bit key held in the macOS Keychain
(`macos.KeychainItems`), never written to disk. The encrypted file is bound to its site name, so one site's file cannot
be copied under another name. `sign_out` deletes that file. A pass is sensitive: anyone with the key and the file can use
the account until the pass expires or the owner signs out. No pass or key is ever written to a payload, approval, receipt,
log or result.

Not verified: the Keychain step runs only where the `security` tool exists (the owner's Mac); on other systems every
operation refuses with `keychain_unavailable` rather than falling back to plain text (see docs/BROWSER_ACTIONS.md)."""

from __future__ import annotations

import contextlib
import json
import os
import re
import secrets
import tempfile
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .browser_engine import allowed

SITE = re.compile(r"[a-z0-9-]+(\.[a-z0-9-]+)*\Z")
MAX_SITE = 253
SIGN_IN_WAIT_MS = 10 * 60 * 1000  # the owner has ten minutes to finish signing in before the window is refused
KEY_SERVICE = "browser-session-key"  # the Keychain item name for the key that protects every pass
MAGIC = b"ATLS1"  # the file format: magic, a 12-byte nonce, then the sealed JSON
NONCE_BYTES = 12
KEY_BYTES = 32


class SessionError(Exception):
    """A refusal with a code only; never the content of a pass or a key."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def default_key() -> bytes:
    """The 256-bit pass key from the macOS Keychain, created on first use. Refuses where there is no Keychain."""
    from .macos import KeychainError, KeychainItems

    try:
        hex_key = KeychainItems().secret(KEY_SERVICE)
        key = bytes.fromhex(hex_key)
    except (KeychainError, OSError, ValueError):
        raise SessionError("keychain_unavailable") from None
    if len(key) != KEY_BYTES:
        raise SessionError("keychain_unavailable")
    return key


def _file(root: Path, site: str) -> Path:
    if not isinstance(site, str) or len(site) > MAX_SITE or not SITE.match(site):
        raise SessionError("bad_site")
    return Path(root) / f"{site}.json"


def _check_key(key: bytes) -> None:
    if not isinstance(key, bytes) or len(key) != KEY_BYTES:
        raise SessionError("keychain_unavailable")


def save(root: Path, site: str, state: dict[str, Any], key: bytes) -> None:
    """Encrypt and write one site's pass with owner-only permissions. Replaces any earlier pass for that site."""
    path = _file(root, site)
    _check_key(key)
    nonce = secrets.token_bytes(NONCE_BYTES)
    sealed = AESGCM(key).encrypt(nonce, json.dumps(state).encode("utf-8"), site.encode("ascii"))
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".pass-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(MAGIC + nonce + sealed)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def load(root: Path, site: str, key: bytes) -> dict[str, Any] | None:
    """The saved pass for a site, or None when the owner is not signed in there (or the file cannot be opened with the key)."""
    path = _file(root, site)
    _check_key(key)
    if not path.is_file():
        return None
    try:
        blob = path.read_bytes()
    except OSError:
        return None
    if not blob.startswith(MAGIC) or len(blob) < len(MAGIC) + NONCE_BYTES:
        return None
    nonce = blob[len(MAGIC) : len(MAGIC) + NONCE_BYTES]
    try:
        plain = AESGCM(key).decrypt(nonce, blob[len(MAGIC) + NONCE_BYTES :], site.encode("ascii"))
        data = json.loads(plain.decode("utf-8"))
    except (InvalidTag, ValueError):
        return None
    return data if isinstance(data, dict) else None


def sign_out(root: Path, site: str) -> bool:
    """Delete the site's pass. True when one was removed."""
    path = _file(root, site)
    try:
        path.unlink()
    except FileNotFoundError:
        return False
    return True


def signed_in(root: Path) -> list[str]:
    """The sites the owner is currently signed in to (names only)."""
    folder = Path(root)
    if not folder.is_dir():
        return []
    return sorted(p.stem for p in folder.glob("*.json") if SITE.match(p.stem))


def merged_state(root: Path, sites: Iterable[str], key: bytes) -> dict[str, Any] | None:
    """One Playwright storage state holding the passes of the given sites, or None when there are none."""
    cookies: list[Any] = []
    origins: list[Any] = []
    for site in sites:
        state = load(root, site, key)
        if state:
            cookies.extend(state.get("cookies") or [])
            origins.extend(state.get("origins") or [])
    return {"cookies": cookies, "origins": origins} if (cookies or origins) else None


def sign_in_interactively(  # noqa: PLR0913, PLR0917  (each is a separate owner-facing choice)
    root: Path,
    site: str,
    login_url: str,
    hosts: Iterable[str],
    key: bytes,
    schemes: Iterable[str] = ("https",),
    executable: str | None = None,
    headless: bool = False,
    no_sandbox: bool = False,
    done: Callable[[Any], None] | None = None,
) -> bool:
    """Open a visible browser at the site's sign-in page and keep the pass the owner gets.

    The owner types the password into the window. When they close it, the pass is encrypted and saved. `done(page)`
    replaces the wait for the owner (tests use it to act as the owner). Only the allowed hosts can be reached from this
    window; the password is typed by the owner and is never read by the app."""
    from playwright.sync_api import sync_playwright

    _file(root, site)  # refuse a bad name before opening anything
    _check_key(key)
    allowed_hosts, allowed_schemes = frozenset(hosts), frozenset(schemes)
    if not allowed(login_url, allowed_hosts, allowed_schemes) or urlsplit(login_url).hostname not in allowed_hosts:
        raise SessionError("destination_not_allowed")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=headless, executable_path=executable, args=["--no-sandbox"] if no_sandbox else [])
        try:
            context = browser.new_context(service_workers="block", accept_downloads=False, permissions=[])

            def gate(route: Any) -> None:
                url = route.request.url
                if allowed(url, allowed_hosts, allowed_schemes) or url.startswith("data:"):
                    route.continue_()
                else:
                    route.abort()

            context.route("**/*", gate)
            page = context.new_page()
            page.goto(login_url)
            if done is not None:
                done(page)
            else:
                page.wait_for_event("close", timeout=SIGN_IN_WAIT_MS)
            try:
                state = context.storage_state()
            except Exception:  # noqa: BLE001  (the owner closed the browser before the pass could be read: nothing is saved)
                raise SessionError("sign_in_not_finished") from None
            if not state.get("cookies") and not state.get("origins"):
                return False
            save(root, site, state, key)
            return True
        finally:
            with contextlib.suppress(Exception):
                browser.close()
