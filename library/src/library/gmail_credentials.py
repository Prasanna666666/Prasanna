"""macOS Keychain storage for the Gmail OAuth refresh token."""

from __future__ import annotations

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
    if "macOS" not in type(backend).__name__ and "Keychain" not in type(backend).__name__:
        raise CredentialStoreUnavailable("The active credential backend is not macOS Keychain")
    return keyring


def save_refresh_token(token: str) -> None:
    if not token:
        raise ValueError("refresh token is required")
    _keyring().set_password(SERVICE, ACCOUNT, token)


def load_refresh_token() -> str | None:
    return _keyring().get_password(SERVICE, ACCOUNT)


def delete_refresh_token() -> None:
    keyring = _keyring()
    try:
        keyring.delete_password(SERVICE, ACCOUNT)
    except keyring.errors.PasswordDeleteError:
        pass
