"""macOS Keychain storage for the Gmail OAuth refresh token."""

from __future__ import annotations

import contextlib
import sys

SERVICE = "com.atlas.gmail"
ACCOUNT = "refresh-token"


class CredentialStoreUnavailable(RuntimeError):
    """The platform credential store is not available."""


def _keyring():
    if sys.platform != "darwin":
        raise CredentialStoreUnavailable("Gmail credentials must be stored in macOS Keychain")
    try:
        import keyring
    except ImportError as exc:
        raise CredentialStoreUnavailable("Install the optional Gmail Keychain support") from exc
    backend = keyring.get_keyring()
    if "macos" not in type(backend).__module__.lower():
        raise CredentialStoreUnavailable("The active credential backend is not macOS Keychain")
    return keyring


def save_refresh_token(token: str) -> None:
    if not token:
        raise ValueError("refresh token is required")
    _keyring().set_password(SERVICE, ACCOUNT, token)


def load_refresh_token() -> str | None:
    """Read the Keychain token on macOS, or the Docker secret mounted by the host launcher."""
    secret_file = __import__("os").environ.get("ATLAS_GMAIL_REFRESH_TOKEN_FILE", "")
    if secret_file:
        try:
            value = __import__("pathlib").Path(secret_file).read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise CredentialStoreUnavailable("The Gmail Keychain secret is unavailable to the connector") from exc
        return value or None
    return _keyring().get_password(SERVICE, ACCOUNT)


def delete_refresh_token() -> None:
    keyring = _keyring()
    with contextlib.suppress(keyring.errors.PasswordDeleteError):
        keyring.delete_password(SERVICE, ACCOUNT)
