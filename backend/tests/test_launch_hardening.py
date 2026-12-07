import base64
import json
import time

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from app.security_http import allowed_origins
from app.services import telnyx_signature

client = TestClient(app)


@pytest.fixture()
def signing(monkeypatch):
    private = Ed25519PrivateKey.generate()
    public = base64.b64encode(private.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
    monkeypatch.setattr(settings, "TELNYX_PUBLIC_KEY", public)

    def sign(body: bytes, timestamp=None):
        ts = str(int(time.time()) if timestamp is None else timestamp)
        sig = base64.b64encode(private.sign(ts.encode() + b"|" + body)).decode()
        return {"telnyx-signature-ed25519": sig, "telnyx-timestamp": ts,
                "content-type": "application/json"}
    return sign


BODY = json.dumps({"data": {"event_type": "message.received", "payload": {}}}).encode()


def test_unsigned_webhook_allowed_until_key_is_set(monkeypatch):
    monkeypatch.setattr(settings, "TELNYX_PUBLIC_KEY", "")
    assert client.post("/telnyx/webhooks/messaging", content=BODY).status_code == 200


def test_valid_signature_is_accepted(signing):
    r = client.post("/telnyx/webhooks/messaging", content=BODY, headers=signing(BODY))
    assert r.status_code == 200


def test_missing_signature_is_rejected(signing):
    assert client.post("/telnyx/webhooks/messaging", content=BODY).status_code == 401


def test_tampered_body_is_rejected(signing):
    headers = signing(BODY)
    assert client.post("/telnyx/webhooks/messaging", content=BODY + b" ", headers=headers).status_code == 401


def test_old_timestamp_is_rejected(signing):
    headers = signing(BODY, timestamp=int(time.time()) - 3600)
    assert client.post("/telnyx/webhooks/messaging", content=BODY, headers=headers).status_code == 401


def test_screening_webhook_requires_signature(signing):
    assert client.post("/telnyx/rootcall/webhook", content=BODY).status_code == 401
    ok = client.post("/telnyx/rootcall/webhook", content=BODY, headers=signing(BODY))
    assert ok.status_code != 401


def test_garbage_key_or_signature_never_raises():
    assert telnyx_signature.verify("!!", str(int(time.time())), b"x", key="not-base64") is False
    assert telnyx_signature.verify("", "", b"x", key="AAAA") is False


def test_docs_and_openapi_are_hidden():
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404


def test_security_headers_present():
    r = client.get("/health")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert "max-age" in r.headers["strict-transport-security"]
    assert r.headers["referrer-policy"]


def test_cors_allows_own_site_only():
    own = client.options("/health", headers={
        "Origin": "https://www.rootcaller.com", "Access-Control-Request-Method": "GET"})
    assert own.headers.get("access-control-allow-origin") == "https://www.rootcaller.com"
    other = client.options("/health", headers={
        "Origin": "https://evil.example", "Access-Control-Request-Method": "GET"})
    assert "access-control-allow-origin" not in other.headers


def test_allowed_origins_never_wildcard(monkeypatch):
    monkeypatch.setenv("CORS_ORIGINS", "*, https://app.example.com/")
    origins = allowed_origins("https://www.rootcaller.com")
    assert "*" not in origins and "https://app.example.com" in origins
