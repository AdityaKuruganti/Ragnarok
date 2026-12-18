"""LaneSure claims-desk assistant: FastAPI service.

Run (from the repository folder):
       pip install -r app/requirements.txt
       cp app/.env.example app/.env        then paste free keys into app/.env
       python app/app.py
Endpoints: POST /ask, POST /voice, GET /health, GET /ingest/report, GET /users, GET / (voice demo), GET /docs
"""
import logging
import os
import sys
import tempfile
import time
from contextlib import asynccontextmanager

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # app/ modules import flat

from fastapi import FastAPI, File, Form, UploadFile  # noqa: E402
from fastapi.responses import FileResponse, JSONResponse  # noqa: E402
from pydantic import BaseModel  # noqa: E402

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


@app.post("/ask", response_model=Answer)
def ask(req: Ask):
    return pipeline.answer(req.question, {"id": req.user.id, "role": req.user.role}, req.conversation_id)


@app.get("/health")
def health():
    return {"status": "ok", "retrieval_backend": pipeline.backend(), "llm_configured": bool(llm._chain("LLM_CHAIN")
            and any(os.environ.get(k) for _, _, k in llm._chain("LLM_CHAIN"))), "scenario_date": config.TODAY.isoformat()}


@app.get("/ingest/report")
def ingest_report():
    return JSONResponse(pipeline.report())


@app.get("/users")
def users():
    """Sample ids for the demo page (ids and roles only, no contact details)."""
    cust = [r["customer_id"] for r in db.many("SELECT customer_id FROM customers ORDER BY customer_id LIMIT 8")]
    staff = db.many("SELECT staff_id, role FROM staff ORDER BY staff_id")
    return {"customers": [{"id": c, "role": "customer"} for c in cust],
            "staff": [{"id": s["staff_id"], "role": s["role"]} for s in staff[:12]]}


@app.post("/voice")
async def voice(audio: UploadFile = File(...), user_id: str = Form(...), role: str = Form(...), conversation_id: str | None = Form(None)):
    data = await audio.read()
    import hashlib
    h = hashlib.sha256(data).hexdigest()
    suffix = os.path.splitext(audio.filename or "")[1] or ".webm"
    path = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as f:
            f.write(data)
            path = f.name
        transcript = llm.transcribe(path, h)
    except Exception:
        transcript = None
    finally:
        if path and os.path.exists(path):
            os.unlink(path)
    if not transcript:
        return {"transcript": "", "answer": "I couldn't transcribe that audio (no speech-to-text service is configured or it was unclear). "
                                           "Please type your question.", "value": None, "sources": [], "refused": False}
    text = " ".join(line.split("] ", 1)[-1] for line in transcript.splitlines())
    out = pipeline.answer(text, {"id": user_id, "role": role}, conversation_id)
    return {"transcript": text, **out}


@app.get("/")
def index():
    return FileResponse(os.path.join(WEB, "index.html"))


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", 8000)))
