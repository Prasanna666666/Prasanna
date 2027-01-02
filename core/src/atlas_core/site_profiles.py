"""Site profiles for the browser: one short definition per website.

A profile says which host Atlas may visit, the sign-in page, the sign-in box names, and the path prefixes that may be
visited. Atlas never visits a host or path a profile does not name. Sign-in is done by the owner in the visible window
(see site_sessions); the profile only tells Atlas which page is the sign-in page and which pages are allowed afterwards.
Profiles are data: nothing in a page can add one.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

HOST = re.compile(r"[a-z0-9-]+(\.[a-z0-9-]+)*\Z")
NAME = re.compile(r"[a-z0-9-]{1,40}\Z")
MAX_PATHS = 50
MAX_HOST = 253
MAX_PORT = 65535


class ProfileError(Exception):
    """Error raised for a site profile problem, carrying a short machine-readable code."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class SiteProfile:
    """A site profile: its name, its host and its login address."""

    name: str
    host: str
    login_url: str
    login_fields: dict[str, str]  # {"username": selector, "password": selector, "submit": selector}
    allowed_paths: tuple[str, ...]
    schemes: frozenset[str] = frozenset({"https"})
    port: int | None = None  # None means the scheme's standard port

    def permits(self, url: str) -> bool:
        """True only for an allowed scheme, this exact host (no port), and a path under an allowed prefix. A port that cannot be parsed is refused."""
        try:
            parts = urlsplit(url)
            port = parts.port
        except ValueError:
            return False
        expected = self.port or _default_port(parts.scheme)
        if parts.scheme not in self.schemes or parts.hostname != self.host or port not in (None, expected):
            return False
        return any(parts.path == p or parts.path.startswith(p.rstrip("/") + "/") or p == "/" for p in self.allowed_paths)

    def refusal_for(self, url: str) -> str | None:
        """Return the reason a URL is refused for this profile, or None when the URL is permitted."""
        return None if self.permits(url) else "destination_not_allowed"


def _default_port(scheme: str) -> int | None:
    return {"https": 443, "http": 80}.get(scheme)


def _url_port(url: str) -> int | None:
    """The port named in a profile's own address; a port that cannot be parsed is a refusal with a code, not an exception."""
    try:
        return urlsplit(url).port
    except ValueError:
        raise ProfileError("bad_port") from None


def _check_host(host: Any) -> None:
    """A profile host is a string of the allowed shape and length, or the profile is refused."""
    if not isinstance(host, str) or not HOST.match(host) or len(host) > MAX_HOST:
        raise ProfileError("bad_host")


def _check_scheme(host: str, schemes: frozenset[str], login_url: str) -> None:
    """One scheme only, plain http only for a local test host, and the sign-in address must use an allowed scheme."""
    if not schemes <= {"https", "http"} or ("http" in schemes and "https" in schemes):
        raise ProfileError("bad_scheme")
    if "http" in schemes and host not in ("127.0.0.1", "localhost"):
        raise ProfileError("http_only_for_local_test")
    if urlsplit(login_url).scheme not in schemes:
        raise ProfileError("login_url_scheme")


def _check_login_fields(fields: Any) -> None:
    """The sign-in form names exactly a username, a password and a submit control, each a non-empty string."""
    if not isinstance(fields, dict) or set(fields) != {"username", "password", "submit"} or not all(isinstance(v, str) and v for v in fields.values()):
        raise ProfileError("bad_login_fields")


def _check_paths(paths: Any) -> None:
    """Allowed paths are a short non-empty list of absolute paths."""
    if not isinstance(paths, list) or not paths or len(paths) > MAX_PATHS or not all(isinstance(p, str) and p.startswith("/") for p in paths):
        raise ProfileError("bad_allowed_paths")


def _check_port(port: Any, login_port: int | None) -> None:
    """An optional port must be a real port number, and the sign-in address must be on it."""
    if port is not None and (not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= MAX_PORT):
        raise ProfileError("bad_port")
    if port is not None and login_port != port:
        raise ProfileError("login_url_not_on_port")


def profile_from(data: dict[str, Any]) -> SiteProfile:
    """Build one profile from its definition. Anything missing or malformed is refused with a code."""
    name, host, login_url = data.get("name"), data.get("host"), data.get("login_url")
    fields, paths = data.get("login_fields") or {}, data.get("allowed_paths") or []
    schemes = frozenset(data.get("schemes") or ["https"])
    if not isinstance(name, str) or not NAME.match(name):
        raise ProfileError("bad_name")
    _check_host(host)
    host = str(host)
    if not isinstance(login_url, str) or urlsplit(login_url).hostname != host:
        raise ProfileError("login_url_not_on_host")
    _check_scheme(host, schemes, login_url)
    _check_login_fields(fields)
    _check_paths(paths)
    port = data.get("port")
    _check_port(port, _url_port(login_url))
    return SiteProfile(name, host, login_url, dict(fields), tuple(paths), schemes, port)


def load_profiles(items: list[dict[str, Any]]) -> dict[str, SiteProfile]:
    """Build the site profiles keyed by name from a list of profile entries."""
    profiles: dict[str, SiteProfile] = {}
    for item in items:
        profile = profile_from(item)
        if profile.name in profiles:
            raise ProfileError("duplicate_name")
        profiles[profile.name] = profile
    return profiles


def any_page_on(host: str) -> SiteProfile:
    """A profile for a site the owner has signed in to: every page on that one host over https, and nothing else.
    Used instead of a per-page list. Sign-in is done by the owner in the visible window, so no sign-in boxes are needed.
    Anything that changes something on the site still needs the owner's approval for that action."""
    _check_host(host)
    return SiteProfile(host, host, f"https://{host}/", {}, ("/",), frozenset({"https"}))


def public_secure_site(url: str, resolve: Callable[[str], Iterable[str]]) -> bool:
    """True for any https address on the public internet: https on port 443, and a name that resolves ONLY to public addresses
    (private, loopback, link-local and similar addresses are refused). This is the check the browser uses in place of the
    host list. It is NOT enabled by default: public web access is behind the two off-by-default gates in CoreConfig
    (`egress` and `live_network`). Turning them on is the owner's decision."""
    from .egress import public_address

    parts = urlsplit(url)
    if parts.scheme != "https" or parts.port not in (None, 443) or not parts.hostname:
        return False
    return public_address(parts.hostname, resolve)
