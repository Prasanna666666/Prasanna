from __future__ import annotations

from library import gmail_credentials


def test_connector_reads_refresh_token_from_mounted_docker_secret(tmp_path, monkeypatch):
    secret = tmp_path / "gmail-token"
    secret.write_text("owner-approved-refresh-token", encoding="utf-8")
    monkeypatch.setenv("ATLAS_GMAIL_REFRESH_TOKEN_FILE", str(secret))
    monkeypatch.setattr(gmail_credentials, "_keyring", lambda: (_ for _ in ()).throw(AssertionError("must not access Keychain in container")))

    assert gmail_credentials.load_refresh_token() == "owner-approved-refresh-token"


def test_empty_mounted_secret_means_gmail_is_not_connected(tmp_path, monkeypatch):
    secret = tmp_path / "gmail-token"
    secret.write_text("", encoding="utf-8")
    monkeypatch.setenv("ATLAS_GMAIL_REFRESH_TOKEN_FILE", str(secret))

    assert gmail_credentials.load_refresh_token() is None
