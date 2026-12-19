"""LaneSure claims-desk assistant: FastAPI service.

Run (from the repository folder):
       pip install -r app/requirements.txt
       cp app/.env.example app/.env        then paste free keys into app/.env
       python app/app.py
Endpoints: POST /ask, POST /voice, GET /health, GET /ingest/report, GET /users, GET / (voice demo), GET /docs
"""
import asyncio
import io
import logging
import os
import re
import sys
import tempfile
import time
from contextlib import asynccontextmanager

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # app/ modules import flat

from fastapi import FastAPI, File, Form, Header, Request, UploadFile  # noqa: E402
from fastapi.responses import FileResponse, JSONResponse  # noqa: E402
from pydantic import BaseModel  # noqa: E402

import auth  # noqa: E402
import config  # noqa: E402,F401  (loads app/.env)
import db  # noqa: E402
import llm  # noqa: E402
import pipeline  # noqa: E402

logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(name)s %(message)s")
WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")


@asynccontextmanager
async def lifespan(_app):
    t = time.time()
    pipeline.ensure_ready()
    logging.getLogger("app").warning("stt providers: %s", llm.stt_providers() or "none")
    logging.getLogger("app").warning("startup complete in %.1fs", time.time() - t)
    yield


app = FastAPI(title="LaneSure claims desk", lifespan=lifespan)


class User(BaseModel):
    id: str
    role: str


class Ask(BaseModel):
    question: str
    user: User
    conversation_id: str | None = None


class Answer(BaseModel):
    answer: str
    value: int | float | str | None = None
    sources: list[str] = []
    refused: bool = False


class Login(BaseModel):
    user_id: str
    password: str


@app.exception_handler(auth.AuthError)
async def _auth_error(_request, exc: auth.AuthError):
    return JSONResponse({"detail": exc.message}, status_code=exc.status, headers={"WWW-Authenticate": "Bearer"} if exc.status == 401 else None)


def voice_enabled() -> bool:
    return os.environ.get("VOICE_ENABLED", "0").strip().lower() in ("1", "true", "yes", "on")


@app.post("/auth/login")
def auth_login(req: Login, request: Request):
    ip = request.client.host if request.client else "?"
    return auth.login(req.user_id, req.password, ip)


@app.get("/auth/me")
def auth_me(authorization: str | None = Header(None)):
    tok = auth.bearer(authorization)
    if not tok:
        raise auth.AuthError("Authentication required.")
    u = auth.verify_token(tok)
    return {"id": u["id"], "role": u["role"], "name": u["name"]}


@app.post("/auth/logout")
def auth_logout(authorization: str | None = Header(None)):
    tok = auth.bearer(authorization)
    if tok:
        auth.revoke(tok)
    return {"ok": True}


@app.post("/ask", response_model=Answer)
def ask(req: Ask, authorization: str | None = Header(None)):
    user = auth.resolve_user(authorization, {"id": req.user.id, "role": req.user.role})
    return pipeline.answer(req.question, user, req.conversation_id)


@app.get("/health")
def health():
    return {"status": "ok", "retrieval_backend": pipeline.backend(), "llm_configured": bool(llm._chain("LLM_CHAIN")
            and any(os.environ.get(k) for _, _, k in llm._chain("LLM_CHAIN"))), "scenario_date": config.TODAY.isoformat(),
            "auth_mode": auth.mode(), "login_available": auth.login_available(), "voice_enabled": voice_enabled(), "stt_providers": llm.stt_providers()}


@app.get("/ingest/report")
def ingest_report():
    return JSONResponse(pipeline.report())


@app.get("/users")
def users(authorization: str | None = Header(None)):
    """Sample ids for the demo page (ids and roles only, no names or contact details)."""
    if auth.mode() == "enforced" and not auth.bearer(authorization):
        raise auth.AuthError("Authentication required.")
    cust = [r["customer_id"] for r in db.many("SELECT customer_id FROM customers ORDER BY customer_id LIMIT 8")]
    staff = db.many("SELECT staff_id, role FROM staff ORDER BY staff_id")
    return {"customers": [{"id": c, "role": "customer"} for c in cust],
            "staff": [{"id": s["staff_id"], "role": s["role"]} for s in staff[:12]]}


MAX_AUDIO_BYTES = 10 * 1024 * 1024
MAX_AUDIO_SECONDS = 60
TOO_SLOW = "That took too long, please type your question."


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


def _wav_seconds(data: bytes) -> float | None:
    if data[:4] != b"RIFF":
        return None
    import wave
    try:
        with wave.open(io.BytesIO(data)) as w:
            return w.getnframes() / float(w.getframerate() or 1)
    except Exception:
        return None


class _Transcript(str):
    provider = None


STT_BUDGET_S = 18.5  # inside the 20 s wait_for below


def _transcribe_sync(data: bytes, suffix: str):
    """Live voice STT: not cached (audio is per-user). Returns the transcript (a str carrying .provider) or None."""
    path = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as f:
            f.write(data)
            path = f.name
        text, provider = llm.transcribe_live(path, STT_BUDGET_S)
        if not text:
            return None
        out = _Transcript(text)
        out.provider = provider
        return out
    except Exception:
        return None
    finally:
        if path and os.path.exists(path):
            os.unlink(path)


@app.post("/voice")
async def voice(audio: UploadFile = File(...), user_id: str = Form(""), role: str = Form(""), conversation_id: str | None = Form(None),
                authorization: str | None = Header(None)):
    if not voice_enabled():
        return JSONResponse({"detail": "Voice is disabled in this deployment"}, status_code=503)
    user = auth.resolve_user(authorization, {"id": user_id, "role": role})
    if not (audio.content_type or "").lower().startswith("audio/"):
        return JSONResponse({"detail": "Only audio/* uploads are accepted"}, status_code=415)
    data = await audio.read(MAX_AUDIO_BYTES + 1)
    if len(data) > MAX_AUDIO_BYTES:
        return JSONResponse({"detail": "Audio is larger than 10 MB"}, status_code=413)
    secs = _wav_seconds(data)
    if secs is not None and secs > MAX_AUDIO_SECONDS:
        return JSONResponse({"detail": "Audio is longer than 60 seconds"}, status_code=413)
    total = _env_float("VOICE_TIMEOUT_S", 45)
    deadline = time.monotonic() + total
    suffix = os.path.splitext(audio.filename or "")[1] or ".webm"
    empty = {"value": None, "sources": [], "refused": False}
    try:
        transcript = await asyncio.wait_for(asyncio.to_thread(_transcribe_sync, data, suffix), timeout=min(20.0, total))
    except asyncio.TimeoutError:
        return {"transcript": "", "answer": TOO_SLOW, **empty}
    if not transcript:
        return {"transcript": "", "answer": "I couldn't transcribe that audio (no speech-to-text service is configured or it was unclear). "
                                           "Please type your question.", **empty}
    provider = getattr(transcript, "provider", None)
    # Drop timestamps and speaker labels ("[00:01] Speaker 1: ..."); ids are normalised in pipeline.answer.
    text = " ".join(re.sub(r"^\s*(?:speaker\s*\d+|user|customer)\s*:\s*", "", line.split("] ", 1)[-1], flags=re.I)
                    for line in transcript.splitlines()).strip()
    remaining = deadline - time.monotonic()
    try:
        if remaining <= 0:
            raise asyncio.TimeoutError
        out = await asyncio.wait_for(asyncio.to_thread(pipeline.answer, text, user, conversation_id), timeout=remaining)
    except asyncio.TimeoutError:
        return {"transcript": text, "stt_provider": provider, "answer": TOO_SLOW, **empty}
    return {"transcript": text, "stt_provider": provider, **out}


@app.get("/")
def index():
    return FileResponse(os.path.join(WEB, "index.html"))


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", 8000)))
