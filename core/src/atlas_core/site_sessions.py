"""Per-site sign-in passes for the browser, so the owner signs in once and the app stays signed in until they sign out.

The app never sees or stores a password: the owner types it into a visible browser window, and only the site's session
pass (cookies and local storage that the site handed back) is kept. Each pass is one encrypted file per site, in a folder
the app owns, readable only by the owner's account. The encryption key is a random 256-bit key held in the macOS Keychain
(`macos.KeychainItems`), never written to disk. The encrypted file is bound to its site name, so one site's file cannot
be copied under another name. `sign_out` deletes that file. A pass is sensitive: anyone with the key and the file can use
the account until the pass expires or the owner signs out. No pass or key is ever written to a payload, approval, receipt,
log or result.

Where there is no Keychain (no `security` tool) signing in and reading refuse with `keychain_unavailable`; there is no
plain-text fallback, and signing out still deletes the file.

`SignedSites` is what the website calls (`tools/atlas_compare_web.py`, the Signed-in sites page)."""

from __future__ import annotations

import contextlib
import html
import json
import os
import re
import secrets
import tempfile
import threading
from collections.abc import Callable, Iterable
from functools import partial
from pathlib import Path
from time import monotonic
from typing import Any
from urllib.parse import urljoin, urlsplit

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .browser_engine import REDIRECTS, BrowserBlocked, WorkerBrowser, pinned_fetch, with_cookies
from .egress import Denied, _resolve, resolve_public_addresses
from .site_profiles import ProfileError, SiteProfile, any_page_on, load_profiles
from .state_file import save_json_state
from .url_policy import allowed

SITE = re.compile(r"[a-z0-9-]+(\.[a-z0-9-]+)*\Z")
MAX_SITE = 253
SIGN_IN_WAIT_MS = 10 * 60 * 1000  # the owner has ten minutes to finish signing in before the window is refused
KEY_SERVICE = "browser-session-key"  # the Keychain item name for the key that protects every pass
MAGIC = b"ATLS1"  # the file format: magic, a 12-byte nonce, then the sealed JSON
NONCE_BYTES = 12
KEY_BYTES = 32
LOCAL_HOSTS = ("127.0.0.1", "localhost")  # a test site on this computer (the only place a profile may use http)
DNS_TIMEOUT = 4.0
MAX_SHOWN = 20_000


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


def _window_fetch(route: Any, context: Any, url: str, address: str | None) -> tuple[int, dict[str, str], bytes]:
    """One request of the sign-in window, never following a redirect; with `address`, sent to that address and nowhere else."""
    if address is None:
        reply = route.fetch(max_redirects=0)
        return reply.status, dict(reply.headers), reply.body()
    sent = with_cookies(dict(route.request.headers), context, url)
    return pinned_fetch(url, address, route.request.method, sent, route.request.post_data_buffer)


def _window_gate(route: Any, *, context: Any, permitted: Callable[[str], bool], address: str | None) -> None:
    """Every request of the sign-in window, and every redirect's next address, must be permitted."""
    request = route.request
    url = request.url
    if url.startswith("data:"):
        return route.continue_()
    if not permitted(url):
        return route.abort()
    try:  # redirects are not followed unseen: each next address comes back through this gate
        status, headers, data = _window_fetch(route, context, url, address)
        location = next((v for k, v in headers.items() if k.lower() == "location"), None)
        if status not in REDIRECTS or not location:
            return route.fulfill(status=status, headers=headers, body=data)
        target = urljoin(url, location)
        # 307 and 308 would have to send the typed form again; a redirected image or script is dropped
        if not request.is_navigation_request() or (request.method != "GET" and status in (307, 308)) or not permitted(target):
            return route.abort()
        kept = {k: v for k, v in headers.items() if k.lower() == "set-cookie"}
        onward = f'<meta http-equiv="refresh" content="0;url={html.escape(target, quote=True)}">'
        route.fulfill(status=200, headers={**kept, "content-type": "text/html; charset=utf-8"}, body=onward)
    except Exception:  # noqa: BLE001  (a failed request is dropped; its text could carry what was typed)
        route.abort()


def refuse_web_socket(socket: Any) -> None:
    """No WebSocket is opened: the request gate cannot see or pin one, so it would escape the profile's limits."""
    socket.close()


def _held(state: Any) -> str:
    """What the site has given the browser (cookie and local storage values), to tell whether signing in changed it."""
    cookies = sorted((c.get("domain"), c.get("path"), c.get("name"), c.get("value")) for c in state.get("cookies") or [])
    return json.dumps([cookies, state.get("origins") or []], sort_keys=True)


class _SignIn:
    """Watches the window. Signed in means: a password box was shown, the last page seen has none, and the site's pass
    is no longer the one held while the box was shown. A cookie the sign-in page set by itself is not a pass."""

    def __init__(self) -> None:
        self.before: str | None = None
        self.finished = False

    def observe(self, context: Any, page: Any) -> None:
        """Record the page's state for the context, ignoring a page that is loading or has closed."""
        with contextlib.suppress(Exception):  # a page that is loading or closed: the last answer stands
            asking = page.locator("input[type=password]:visible").count() > 0
            held = _held(context.storage_state())
            if asking:
                self.before, self.finished = held, False
            else:
                page.wait_for_load_state()
                self.finished = self.before is not None and held != self.before


def sign_in_interactively(  # noqa: PLR0913  (each is a separate owner-facing choice)
    root: Path,
    site: str,
    login_url: str,
    hosts: Iterable[str],
    key: bytes,
    schemes: Iterable[str] = ("https",),
    executable: str | None = None,
    *,
    headless: bool = False,
    no_sandbox: bool = False,
    done: Callable[[Any], None] | None = None,
    port: int | None = None,
    paths: Iterable[str] | None = None,
    address: str | None = None,
) -> bool:
    """Open a visible browser at the site's sign-in page and keep the pass the owner gets.

    The owner types the password into the window. When they close it, the pass is encrypted and saved. `done(page)`
    replaces the wait for the owner (tests use it to act as the owner). Only the allowed hosts, schemes, port and paths can be
    reached from this window, redirects included; with `address` (the host's checked address) every connection goes there.
    The password is typed by the owner and is never read or stored by the app."""
    from playwright.sync_api import sync_playwright

    _file(root, site)  # refuse a bad name before opening anything
    _check_key(key)
    allowed_hosts, allowed_schemes = frozenset(hosts), frozenset(schemes)
    limits = None if paths is None else tuple(paths)
    if not allowed(login_url, allowed_hosts, allowed_schemes, port, limits):
        raise SessionError("destination_not_allowed")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=headless, executable_path=executable, args=["--no-sandbox"] if no_sandbox else [])
        try:
            context = browser.new_context(service_workers="block", accept_downloads=False, permissions=[])

            permitted = lambda url: allowed(url, allowed_hosts, allowed_schemes, port, limits)  # noqa: E731
            gate = partial(_window_gate, context=context, permitted=permitted, address=address)
            context.route("**/*", gate)
            context.route_web_socket("**/*", refuse_web_socket)
            page = context.new_page()
            page.goto(login_url)
            watch = _SignIn()
            watch.observe(context, page)
            if done is not None:
                done(page)
                watch.observe(context, page)
            else:
                deadline = monotonic() + SIGN_IN_WAIT_MS / 1000
                while not page.is_closed():
                    if monotonic() > deadline:
                        raise SessionError("sign_in_not_finished")
                    watch.observe(context, page)
                    with contextlib.suppress(Exception):  # the owner closed the window during the wait
                        page.wait_for_timeout(300)
            try:
                state = context.storage_state()
            except Exception:  # noqa: BLE001  (the owner closed the browser before the pass could be read: nothing is saved)
                raise SessionError("sign_in_not_finished") from None
            if not watch.finished or not (state.get("cookies") or state.get("origins")):
                return False
            save(root, site, dict(state), key)
            return True
        finally:
            with contextlib.suppress(Exception):
                browser.close()


class SignedSites:
    """The sites the owner may sign in to, and what the website does with them: sign in, read one page, sign out.

    A site is either one the owner added by name ("any page on this site", https on 443) or one of the owner's own profiles in
    `profiles.json` (`site_profiles.load_profiles`: host, scheme, port and path limits). Off unless `enabled`: the visible
    sign-in window and the reading of a real site are the owner's decision. Passes are kept in `passes/`, one per host."""

    def __init__(  # noqa: PLR0913  (each is a separate launch choice the caller sets)
        self,
        root: Path,
        *,
        enabled: bool = False,
        key: Callable[[], bytes] = default_key,
        resolve: Callable[[str], Iterable[str]] = _resolve,
        executable: str | None = None,
        headless: bool = False,
        no_sandbox: bool = False,
        done: Callable[[Any], None] | None = None,
    ) -> None:
        self.root, self.enabled, self._key, self._resolve = Path(root), enabled, key, resolve
        self._executable, self._headless, self._no_sandbox, self._done = executable, headless, no_sandbox, done
        self._lock = threading.Lock()
        self.window: threading.Thread | None = None  # the one sign-in window that is open
        self.last: tuple[str, str] | None = None  # (host, code) of the latest sign-in

    def _added(self) -> list[str]:
        try:
            data = json.loads((self.root / "sites.json").read_text())
        except (OSError, ValueError):
            return []
        return [h for h in data.get("hosts", []) if isinstance(h, str)] if isinstance(data, dict) else []

    def profiles(self) -> dict[str, SiteProfile]:
        """By host. A broken profiles file refuses with a code; it never widens into "any page"."""
        try:
            text = (self.root / "profiles.json").read_text()
        except FileNotFoundError:
            text = "[]"
        try:
            own = load_profiles(json.loads(text)).values()
        except (ProfileError, ValueError, TypeError, AttributeError):
            raise SessionError("bad_profiles") from None
        found: dict[str, SiteProfile] = {}
        for host in self._added():
            with contextlib.suppress(ProfileError):
                found[host] = any_page_on(host)
        for profile in own:
            if any(p.host == profile.host for p in own if p is not profile):
                raise SessionError("bad_profiles")  # two sets of limits for one host: neither is chosen
            found[profile.host] = profile  # the owner's narrower profile wins over "any page"
        return found

    def _address(self, profile: SiteProfile) -> str:
        """The one address to connect to. A real site must resolve only to public addresses."""
        if profile.host in LOCAL_HOSTS:
            return "127.0.0.1"
        try:
            found = resolve_public_addresses(profile.host, self._resolve, monotonic() + DNS_TIMEOUT)
        except (Denied, OSError):
            raise SessionError("destination_not_allowed") from None
        if not found:
            raise SessionError("destination_not_allowed")
        return found[0]

    def _profile(self, host: str) -> SiteProfile:
        if not self.enabled:
            raise SessionError("turned_off")
        profile = self.profiles().get(host)
        if profile is None:
            raise SessionError("unknown_site")
        return profile

    def add(self, host: str) -> None:
        """Add a host to the signed-in sites, refusing when the feature is turned off."""
        if not self.enabled:
            raise SessionError("turned_off")
        name = host.strip().lower()
        try:
            self._address(any_page_on(name))
        except ProfileError:
            raise SessionError("bad_site") from None
        save_json_state(self.root / "sites.json", {"hosts": sorted({*self._added(), name})}, durable=True)

    def signed_in(self) -> list[str]:
        """Return the hosts that have a saved sign-in in the passes folder."""
        return signed_in(self.root / "passes")

    def sign_in(self, host: str) -> None:
        """Open the visible window for one site. Refused before it opens when there is no Keychain: nothing would be saved."""
        profile = self._profile(host)
        key, address = self._key(), self._address(profile)
        _check_key(key)
        port = profile.port or (443 if "https" in profile.schemes else 80)
        paths = (*profile.allowed_paths, urlsplit(profile.login_url).path or "/")

        def run() -> None:
            try:
                saved = sign_in_interactively(
                    self.root / "passes",
                    host,
                    profile.login_url,
                    [host],
                    key,
                    profile.schemes,
                    self._executable,
                    headless=self._headless,
                    no_sandbox=self._no_sandbox,
                    done=self._done,
                    port=port,
                    paths=paths,
                    address=address,
                )
                self.last = (host, "signed_in" if saved else "sign_in_not_finished")
            except SessionError as refused:
                self.last = (host, refused.code)
            except Exception:  # noqa: BLE001  (no browser on this computer, or it failed: a code, never the text)
                self.last = (host, "browser_unavailable")

        with self._lock:
            if self.window is not None and self.window.is_alive():
                raise SessionError("sign_in_already_open")
            self.last = None
            self.window = threading.Thread(target=run, daemon=True)
            self.window.start()

    def sign_out(self, host: str) -> bool:
        """Delete the pass. Works with the feature off and without the Keychain."""
        with self._lock:
            return sign_out(self.root / "passes", host)

    def _keep(self, host: str, used: dict[str, Any], now: dict[str, Any], key: bytes) -> None:
        """Save what the site changed during a read. Never brings back a pass signed out or replaced meanwhile."""
        with self._lock:
            root = self.root / "passes"
            if _held(now) == _held(used) or load(root, host, key) != used:
                return
            if now.get("cookies") or now.get("origins"):
                save(root, host, now, key)
            else:
                sign_out(root, host)  # the site took its pass back

    def read(self, url: str) -> tuple[str, str]:
        """One page of a signed-in site, inside its profile's host, scheme, port and paths. Reading only: nothing is sent."""
        try:
            host = urlsplit(url).hostname or ""
        except ValueError:
            raise SessionError("destination_not_allowed") from None
        profile = self._profile(host)
        port = profile.port or (443 if "https" in profile.schemes else 80)
        if not allowed(url, frozenset({host}), profile.schemes, port, profile.allowed_paths):
            raise SessionError("destination_not_allowed")
        key = self._key()
        state = load(self.root / "passes", host, key)
        if state is None:
            raise SessionError("not_signed_in")
        browser = None
        try:
            browser = WorkerBrowser(
                [host],
                profile.schemes,
                no_sandbox=self._no_sandbox,
                executable=self._executable,
                pins={host: self._address(profile)},
                session_state=state,
                port=port,
                paths=profile.allowed_paths,
            )
            final, text = browser.open(url)
            self._keep(host, state, browser.state(), key)
        except BrowserBlocked as blocked:
            raise SessionError(blocked.code) from None
        except OSError:
            raise SessionError("browser_unavailable") from None
        finally:
            if browser is not None:
                browser.close()
        return final, text[:MAX_SHOWN]
