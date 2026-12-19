"""Sarvam speech-to-text with Gemini fallback. HTTP and model calls are mocked."""
import io
import os
import sys
import wave

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import llm  # noqa: E402


def _wav(path, seconds, rate=16000):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * int(rate * seconds))
    return str(path)


class Resp:
    def __init__(self, status=200, body=None):
        self.status, self.body = status, body or {"transcript": "hello claim CLM-1001"}

    def raise_for_status(self):
        if self.status >= 400:
            import httpx
            raise httpx.HTTPStatusError("boom", request=None, response=None)

    def json(self):
        return self.body


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("SARVAM_API_KEY", "sk-secret-test")
    monkeypatch.setenv("STT_PROVIDER", "sarvam,gemini")
    monkeypatch.setenv("STT_CHAIN", "http://x|m|GKEY")
    monkeypatch.setenv("GKEY", "g")
    monkeypatch.delenv("SARVAM_TRANSLATE", raising=False)


def test_sarvam_success(env, monkeypatch, tmp_path):
    seen = {}

    def post(url, **kw):
        seen.update(url=url, **kw)
        return Resp()
    monkeypatch.setattr("httpx.post", post)
    monkeypatch.setattr(llm, "_gemini_stt", lambda *a, **k: pytest.fail("gemini must not run"))
    text, prov = llm.transcribe_live(_wav(tmp_path / "a.wav", 2))
    assert (text, prov) == ("hello claim CLM-1001", "sarvam")
    assert seen["headers"] == {"api-subscription-key": "sk-secret-test"}
    assert seen["data"]["language_code"] == "unknown" and "mode" not in seen["data"]


@pytest.mark.parametrize("failure", ["timeout", 429, 500])
def test_sarvam_failure_falls_back(env, monkeypatch, tmp_path, failure):
    import httpx

    def post(url, **kw):
        if failure == "timeout":
            raise httpx.ReadTimeout("slow")
        return Resp(failure)
    monkeypatch.setattr("httpx.post", post)
    monkeypatch.setattr(llm, "_gemini_stt", lambda p, timeout=0: "[00:00] from gemini transcript")
    assert llm.transcribe_live(_wav(tmp_path / "a.wav", 2)) == ("[00:00] from gemini transcript", "gemini")


def test_no_key_uses_gemini_only(env, monkeypatch, tmp_path):
    monkeypatch.delenv("SARVAM_API_KEY")
    monkeypatch.setattr("httpx.post", lambda *a, **k: pytest.fail("sarvam must not be called"))
    monkeypatch.setattr(llm, "_gemini_stt", lambda p, timeout=0: "gemini text here")
    assert llm.stt_providers() == ["gemini"]
    assert llm.transcribe_live(_wav(tmp_path / "a.wav", 1)) == ("gemini text here", "gemini")


def test_long_wav_is_chunked(env, monkeypatch, tmp_path):
    sizes = []

    def post(url, **kw):
        data = kw["files"]["file"][1]
        with wave.open(io.BytesIO(data)) as w:
            sizes.append(w.getnframes() / w.getframerate())
        return Resp(body={"transcript": f"part{len(sizes)}"})
    monkeypatch.setattr("httpx.post", post)
    text, prov = llm.transcribe_live(_wav(tmp_path / "long.wav", 55))
    assert len(sizes) == 3 and max(sizes) <= 25 and abs(sum(sizes) - 55) < 0.01
    assert prov == "sarvam" and set(text.split()) == {"part1", "part2", "part3"}


def test_key_never_logged(env, monkeypatch, tmp_path, capsys, caplog):
    import httpx

    def post(url, **kw):
        raise httpx.ConnectError("down")
    monkeypatch.setattr("httpx.post", post)
    monkeypatch.setattr(llm, "_gemini_stt", lambda p, timeout=0: None)
    llm.transcribe_live(_wav(tmp_path / "a.wav", 1))
    out = capsys.readouterr()
    assert "sk-secret-test" not in out.out + out.err + caplog.text
    assert "sarvam failed" in out.out


def test_no_fallback_when_budget_nearly_spent(env, monkeypatch, tmp_path):
    import httpx
    monkeypatch.setattr("httpx.post", lambda *a, **k: (_ for _ in ()).throw(httpx.ReadTimeout("x")))
    monkeypatch.setattr(llm, "_gemini_stt", lambda *a, **k: pytest.fail("fallback must be skipped"))
    assert llm.transcribe_live(_wav(tmp_path / "a.wav", 1), budget=3) == (None, None)
