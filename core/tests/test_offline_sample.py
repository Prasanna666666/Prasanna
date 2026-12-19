import json

import pytest
from core_factory import build_config
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from test_client import RunScripted

from atlas_core.api import Request
from atlas_core.app import Core
from atlas_core.identity import ClientRegistry, sign_request
from atlas_core.relay import RelayRefused, _declared


def test_fresh_core_answers_the_included_offline_sample_without_owner_sources(tmp_path):
    owner, phone = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    c = build_config(tmp_path / "atlas", tmp_path / "core.sock", None)
    c.clients = ClientRegistry()
    c.clients.register("desktop-owner", owner.public_key(), owner=True)
    c.clients.register("paired-phone", phone.public_key(), owner=False)
    c.runtime = RunScripted(
        {
            "invoice": {"mode": "honest_all", "lang": "en", "answer": "The Maple Lantern invoice total is 14.27 EUR.", "quotes": ["14.27 EUR"]},
            "unresponsive": {"mode": "honest_all", "lang": "en", "answer": "Maple Lantern", "quotes": ["Maple Lantern"]},
        }
    )
    c.runtime.current = "invoice"
    core = Core(c)
    path = "/v1/ask/offline-sample"

    def post(data=b"{}", signer=owner, ident="desktop-owner"):
        headers = sign_request(signer, ident, "POST", path, data, c.clock(), version="1.1")
        return core.api.handle(Request("POST", path, headers, data)).for_delivery()

    try:
        assert core.indexes == {} and core.access.grant_id("documents") is None
        assert post(signer=phone, ident="paired-phone").status == 403
        assert post(b'{"question":"private prompt"}').status == 400
        assert post().status == 503
        model_dir = c.data_dir / "models" / "primary-1"
        model_dir.mkdir(parents=True)
        (model_dir / "w.safetensors").write_bytes(b"w")
        core.models.import_model("primary-1")
        response = post(b"{ }")
        assert response.status == 200 and json.loads(response.body) == {
            "status": "verified_quotes",
            "question": "What is the Maple Lantern invoice total in EUR?",
            "sample": "The Maple Lantern invoice total is 14.27 EUR.",
            "quotes": ["14.27 EUR"],
        }
        c.runtime.current = "unresponsive"
        wrong = json.loads(post().body)
        assert wrong["status"] == "not_verified" and wrong["quotes"] == []
        assert not core.tasks.ids_in(("queued", "running", "completed"))
        assert core.indexes == {} and not list(c.data_dir.glob("documents.db*"))
        with pytest.raises(RelayRefused, match="path_not_forwarded"):
            _declared(b"POST /v1/ask/offline-sample HTTP/1.1\r\nHost: phone\r\nContent-Length: 2")
    finally:
        assert core.close()
