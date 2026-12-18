"""Authentication and voice-safety tests (no model calls). Run: python -m pytest tests -q"""
import os
import sys
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.pop("LLM_MOCK", None)

from fastapi.testclient import TestClient  # noqa: E402

import app as app_module  # noqa: E402
import auth  # noqa: E402
import config  # noqa: E402

EXEC = {"id": "ST-003", "role": "claims_executive"}
Q = "Work out the payable amount on claim CL-26-0004802 under the policy terms."
PW = "demo-pass-123"


@pytest.fixture(scope="module")
def client():
    with TestClient(app_module.app) as c:
        yield c


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("AUTH_SECRET", "test-secret-" + "x" * 32)
    monkeypatch.setenv("AUTH_DEMO_PASSWORD", PW)
    monkeypatch.setenv("AUTH_MODE", "contract")
    monkeypatch.setenv("VOICE_ENABLED", "0")
    auth.reset_secret()
    auth.reset_limits()
    yield
    auth.reset_secret()


def login(client, uid, pw=PW):
    return client.post("/auth/login", json={"user_id": uid, "password": pw})


def bearer(client, uid):
    return {"Authorization": "Bearer " + login(client, uid).json()["access_token"]}


def test_login_success_and_me(client):
    r = login(client, "ST-003")
    assert r.status_code == 200
    d = r.json()
    assert d["token_type"] == "bearer" and d["user"]["role"] == "claims_executive"
    me = client.get("/auth/me", headers={"Authorization": "Bearer " + d["access_token"]}).json()
    assert me["id"] == "ST-003"
    assert login(client, "ST-036").json()["user"]["role"] == "claims_manager"  # head_of_claims


def test_login_failures_are_generic(client):
    a = login(client, "ST-003", "wrong")
    b = login(client, "ST-999", "wrong")
    c = login(client, "ST-019")  # surveyor cannot sign in
    assert a.status_code == b.status_code == c.status_code == 401
    assert a.json() == b.json() == c.json()


def test_login_disabled_without_password(client, monkeypatch):
    monkeypatch.delenv("AUTH_DEMO_PASSWORD")
    assert login(client, "ST-003").status_code == 503


def test_stored_password_overrides_demo(client):
    auth.set_password("ST-004", "own-secret")
    assert login(client, "ST-004").status_code == 401
    assert login(client, "ST-004", "own-secret").status_code == 200


def test_rate_limit(client):
    for _ in range(5):
        assert login(client, "ST-005", "bad").status_code == 401
    assert login(client, "ST-005", "bad").status_code == 429
    assert login(client, "ST-005").status_code == 429  # even the right password is locked out


def test_token_expiry_and_tampering(client):
    user = auth.lookup_user("ST-003")
    expired = auth.issue_token(user, ttl_s=-10)
    assert client.get("/auth/me", headers={"Authorization": "Bearer " + expired}).status_code == 401
    good = auth.issue_token(user)
    bad = good[:-3] + ("AAA" if good[-3:] != "AAA" else "BBB")
    assert client.get("/auth/me", headers={"Authorization": "Bearer " + bad}).status_code == 401
    # role changed in the token (signed with another key) is refused
    import jwt
    forged = jwt.encode({"sub": "ST-003", "role": "claims_manager", "iat": int(time.time()), "exp": int(time.time()) + 99}, "other", algorithm="HS256")
    assert client.get("/auth/me", headers={"Authorization": "Bearer " + forged}).status_code == 401
    assert client.post("/ask", json={"question": Q, "user": EXEC}, headers={"Authorization": "Bearer " + bad}).status_code == 401


def test_logout_denies_token(client):
    h = bearer(client, "ST-003")
    assert client.post("/auth/logout", headers=h).status_code == 200
    assert client.get("/auth/me", headers=h).status_code == 401


def test_contract_mode_no_token(client):
    r = client.post("/ask", json={"question": Q, "user": EXEC, "conversation_id": None})
    assert r.status_code == 200 and r.json()["value"] == 35970


def test_token_overrides_spoofed_body(client, monkeypatch):
    seen = {}
    monkeypatch.setattr(app_module.pipeline, "answer", lambda q, u, c: seen.update(u=u) or {"answer": "x", "sources": []})
    h = bearer(client, "CU-10001")
    r = client.post("/ask", json={"question": Q, "user": {"id": "ST-031", "role": "claims_manager"}}, headers=h)
    assert r.status_code == 200 and seen["u"] == {"id": "CU-10001", "role": "customer"}


def test_enforced_requires_token(client, monkeypatch):
    monkeypatch.setenv("AUTH_MODE", "enforced")
    assert client.post("/ask", json={"question": Q, "user": EXEC}).status_code == 401
    assert client.get("/users").status_code == 401
    r = client.post("/ask", json={"question": Q, "user": {"id": "CU-10001", "role": "customer"}}, headers=bearer(client, "ST-003"))
    assert r.status_code == 200 and r.json()["value"] == 35970  # acts as ST-003, body ignored
    assert client.get("/health").json()["auth_mode"] == "enforced"


def test_role_mismatch_is_corrected(client, monkeypatch):
    seen = {}
    monkeypatch.setattr(app_module.pipeline, "answer", lambda q, u, c: seen.update(u=u) or {"answer": "x", "sources": []})
    for body, want in [({"id": "CU-10001", "role": "claims_manager"}, "customer"),
                       ({"id": "ST-003", "role": "claims_manager"}, "claims_executive"),
                       ({"id": "ST-036", "role": "head_of_claims"}, "claims_manager"),
                       ({"id": "ZZ-1", "role": "claims_manager"}, "customer")]:
        assert client.post("/ask", json={"question": "hi", "user": body}).status_code == 200
        assert seen["u"]["role"] == want, body


def test_users_and_health_leak_nothing(client):
    d = client.get("/users").json()
    flat = str(d)
    assert "@" not in flat and "phone" not in flat and "name" not in flat
    h = client.get("/health").json()
    assert "secret" not in str(h).lower() and h["voice_enabled"] is False


def test_voice_disabled(client):
    r = client.post("/voice", files={"audio": ("q.webm", b"abc", "audio/webm")}, data={"user_id": "ST-003", "role": "claims_executive"})
    assert r.status_code == 503 and r.json() == {"detail": "Voice is disabled in this deployment"}


def test_voice_timeout_graceful(client, monkeypatch):
    monkeypatch.setenv("VOICE_ENABLED", "1")
    monkeypatch.setenv("VOICE_TIMEOUT_S", "1")
    monkeypatch.setattr(app_module, "_transcribe_sync", lambda data, suffix: time.sleep(5) or "[0.0] hello")
    t = time.time()
    r = client.post("/voice", files={"audio": ("q.webm", b"abc", "audio/webm")}, data={"user_id": "ST-003", "role": "claims_executive"})
    assert r.status_code == 200 and "took too long" in r.json()["answer"] and time.time() - t < 4


def test_voice_slow_answer_returns_transcript(client, monkeypatch):
    monkeypatch.setenv("VOICE_ENABLED", "1")
    monkeypatch.setenv("VOICE_TIMEOUT_S", "1")
    monkeypatch.setattr(app_module, "_transcribe_sync", lambda data, suffix: "[0.0] hello there")
    monkeypatch.setattr(app_module.pipeline, "answer", lambda *a: time.sleep(5) or {})
    r = client.post("/voice", files={"audio": ("q.webm", b"abc", "audio/webm")}, data={"user_id": "ST-003", "role": "claims_executive"})
    assert r.status_code == 200 and r.json()["transcript"] == "hello there" and "took too long" in r.json()["answer"]


def test_voice_rejects_non_audio_and_big(client, monkeypatch):
    monkeypatch.setenv("VOICE_ENABLED", "1")
    d = {"user_id": "ST-003", "role": "claims_executive"}
    assert client.post("/voice", files={"audio": ("a.txt", b"x", "text/plain")}, data=d).status_code == 415
    big = b"0" * (10 * 1024 * 1024 + 10)
    assert client.post("/voice", files={"audio": ("a.webm", big, "audio/webm")}, data=d).status_code == 413
