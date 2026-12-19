"""Provider-limited desktop PKCE; synthetic callback and tokens, no browser or network."""

import base64
import hashlib
import json
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

from atlas_core.provider_mail_oauth import DesktopMailOAuth

_CLIENT = {"gmail": "synthetic.apps.googleusercontent.com", "outlook": "00000000-0000-0000-0000-000000000001"}
_SCOPE = {"gmail": "https://www.googleapis.com/auth/gmail.readonly", "outlook": "Mail.Read"}
_PORT = 17530


@pytest.mark.parametrize("provider", ["gmail", "outlook"])
def test_pkce_uses_the_fixed_provider_and_consumes_one_exact_callback(provider):
    requests = []
    params = {}
    holder = {}

    def fake(method, endpoint, headers, body, *, require_public, before_send):
        assert require_public and before_send() and method == "POST"
        assert headers == {"Content-Type": "application/x-www-form-urlencoded"}
        assert urlsplit(endpoint).hostname == ("oauth2.googleapis.com" if provider == "gmail" else "login.microsoftonline.com")
        fields = parse_qs(body.decode())
        challenge = base64.urlsafe_b64encode(hashlib.sha256(fields["code_verifier"][0].encode()).digest()).decode().rstrip("=")
        assert [challenge] == params["code_challenge"] and fields["redirect_uri"] == params["redirect_uri"]
        assert fields["client_id"] == [_CLIENT[provider]] and fields["code"] == ["synthetic-auth-code"]
        with pytest.raises(OSError, match="mail_sign_in_unavailable"):
            oauth.finish("owner", holder["callback"], current=lambda: True)
        requests.append(endpoint)
        granted = _SCOPE[provider] + (" offline_access" if provider == "outlook" else "")
        return 200, json.dumps(
            {"scope": granted, "access_token": "privateFixtureToken", "refresh_token": "privateFixtureRefresh", "expires_in": 1800, "token_type": "Bearer"}
        ).encode()

    oauth = DesktopMailOAuth(transport=fake, clock=lambda: 0.0)
    url = urlsplit(oauth.begin("owner", provider, _CLIENT[provider], _PORT, current=lambda: True))
    assert url.hostname == ("accounts.google.com" if provider == "gmail" else "login.microsoftonline.com")
    params.update(parse_qs(url.query))
    assert params["code_challenge_method"] == ["S256"] and "code_verifier" not in params
    assert params["redirect_uri"] == [f"http://127.0.0.1:{_PORT}/atlas/mail/callback"]
    callback = params["redirect_uri"][0] + "?" + urlencode({"state": params["state"][0], "code": "synthetic-auth-code"})
    holder["callback"] = callback
    with pytest.raises(OSError, match="mail_sign_in_unavailable"):
        oauth.finish("not-owner", callback, current=lambda: True)
    with pytest.raises(OSError, match="mail_sign_in_callback_invalid"):
        oauth.finish("owner", callback.replace("127.0.0.1", "localhost"), current=lambda: True)
    with pytest.raises(OSError, match="mail_sign_in_callback_invalid"):
        oauth.finish("owner", callback.replace(params["state"][0], "%C2%AA"), current=lambda: True)
    with pytest.raises(OSError, match="mail_sign_in_callback_invalid"):
        oauth.finish("owner", callback + "&state=extra", current=lambda: True)
    assert not requests
    credential = oauth.finish("owner", callback, current=lambda: True)
    assert credential.scope == _SCOPE[provider] and credential.valid_until == 1800 and credential.refresh_token is None
    assert "privateFixture" not in repr(credential) and len(requests) == 1


@pytest.mark.parametrize("failure", ["expired", "denied", "write_scope", "cancel_during_exchange"])
def test_no_credentials_escape_a_denied_stale_or_overprivileged_callback(failure):
    now = [0.0]
    requests = []

    def fixture(method, url, headers, body, *, require_public, before_send):
        assert before_send() and require_public
        requests.append(url)
        if failure == "cancel_during_exchange":
            oauth.cancel("owner")
        return 200, json.dumps({"scope": "Mail.Read Mail.ReadWrite", "access_token": "mustNotEscape", "expires_in": 1800, "token_type": "Bearer"}).encode()

    oauth = DesktopMailOAuth(transport=fixture, clock=lambda: now[0])
    url = oauth.begin("owner", "outlook", _CLIENT["outlook"], _PORT, current=lambda: True)
    params = parse_qs(urlsplit(url).query)
    request = {"state": params["state"][0]}
    if failure == "denied":
        request["error"] = "access_denied"
    else:
        request["code"] = "synthetic-code"
    if failure == "expired":
        now[0] = 400
    callback = params["redirect_uri"][0] + "?" + urlencode(request)
    expected = {"denied": "mail_sign_in_declined", "write_scope": "mail_sign_in_scope_mismatch"}
    with pytest.raises(OSError, match=expected.get(failure, "mail_sign_in_unavailable")):
        oauth.finish("owner", callback, current=lambda: True)
    assert bool(requests) == (failure in {"write_scope", "cancel_during_exchange"})
