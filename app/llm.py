"""Model calls: a fallback chain over free OpenAI-compatible providers, with a disk cache.

LLM_CHAIN      base_url|model|KEY_ENV,...   text models, tried in order (see app/.env.example)
VISION_CHAIN   same format                  models that accept images (handwriting, screenshots, table images)
STT_CHAIN      same format                  speech-to-text (Whisper) endpoints
Every call is cached by a hash of its input, so re-runs and cold starts do not spend free quota twice.
"""
import base64
import hashlib
import json
import mimetypes
import os

from openai import OpenAI

from config import CACHE_DIR

_CACHE = os.path.join(CACHE_DIR, "llm")
os.makedirs(_CACHE, exist_ok=True)


def _chain(var, default=""):
    return [m.split("|") for m in os.environ.get(var, default).split(",") if m.count("|") == 2]


def _clients(var, default=""):
    for base_url, model, key_env in _chain(var, default):
        key = os.environ.get(key_env, "")
        if key_env != "NONE" and not key:
            continue
        yield OpenAI(base_url=base_url, api_key=key or "none", timeout=40, max_retries=1), model


def _cached(kind, payload, fn):
    h = hashlib.sha256((kind + json.dumps(payload, sort_keys=True, default=str)).encode()).hexdigest()
    path = os.path.join(_CACHE, h + ".json")
    if os.path.exists(path):
        return json.load(open(path, encoding="utf-8"))["out"]
    out = fn()
    if out is not None:
        json.dump({"out": out}, open(path, "w", encoding="utf-8"))
    return out


def complete(system, user, json_mode=False, max_tokens=600):
    """Return the first model's reply text, or None when every provider failed."""
    if os.environ.get("LLM_MOCK"):
        return json.dumps({"answer": user[-300:], "value": None, "used": []}) if json_mode else user[-300:]

    def call():
        for client, model in _clients("LLM_CHAIN"):
            try:
                kw = {"response_format": {"type": "json_object"}} if json_mode else {}
                r = client.chat.completions.create(
                    model=model, max_tokens=max_tokens, temperature=0,
                    messages=[{"role": "system", "content": system}, {"role": "user", "content": user}], **kw)
                return r.choices[0].message.content
            except Exception as e:  # rate limit, outage, bad model id: try the next provider
                print(f"llm: {model} failed: {type(e).__name__}")
        return None

    return _cached("complete", [system, user, json_mode, max_tokens], call)


def complete_json(system, user, max_tokens=600):
    text = complete(system, user, json_mode=True, max_tokens=max_tokens)
    if not text:
        return None
    try:
        return json.loads(text[text.find("{"): text.rfind("}") + 1])
    except ValueError:
        return None


def vision(path, prompt, file_hash):
    """Read an image with a vision model. Cached by the file's hash, so each image costs one call ever."""
    def call():
        mime = mimetypes.guess_type(path)[0] or "image/png"
        data = base64.b64encode(open(path, "rb").read()).decode()
        for client, model in _clients("VISION_CHAIN"):
            try:
                r = client.chat.completions.create(model=model, temperature=0, max_tokens=1500, messages=[{
                    "role": "user", "content": [{"type": "text", "text": prompt},
                                                {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{data}"}}]}])
                return r.choices[0].message.content
            except Exception as e:
                print(f"vision: {model} failed: {type(e).__name__}")
        return None

    return _cached("vision", [file_hash, prompt], call)


def transcribe(path, file_hash):
    """Speech to text with timestamps where the provider gives them. Cached by the file's hash."""
    def call():
        for client, model in _clients("STT_CHAIN", "https://api.groq.com/openai/v1|whisper-large-v3-turbo|GROQ_API_KEY"):
            try:
                with open(path, "rb") as f:
                    r = client.audio.transcriptions.create(model=model, file=f, response_format="verbose_json")
                segs = getattr(r, "segments", None) or []
                if segs:
                    return "\n".join(f"[{_ts(s['start'] if isinstance(s, dict) else s.start)}] "
                                     f"{(s['text'] if isinstance(s, dict) else s.text).strip()}" for s in segs)
                return r.text
            except Exception as e:
                print(f"stt: {model} failed: {type(e).__name__}")
        return None

    return _cached("stt", [file_hash], call)


def _ts(sec):
    return f"{int(sec // 60):02d}:{int(sec % 60):02d}"
