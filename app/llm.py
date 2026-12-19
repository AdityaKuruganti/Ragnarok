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

LONG_TIMEOUT = 120  # ingestion is not latency-critical: vision and speech get longer than complete()


def _usable(text):
    """A provider error string or an UNREADABLE verdict is never cached as a success."""
    return bool(text) and "UNREADABLE" not in text.upper() and len(text.strip()) >= 5


_CACHE = os.path.join(CACHE_DIR, "llm")
os.makedirs(_CACHE, exist_ok=True)


def _chain(var, default=""):
    return [m.split("|") for m in os.environ.get(var, default).split(",") if m.count("|") == 2]


def _clients(var, default="", timeout=40, retries=1):
    for base_url, model, key_env in _chain(var, default):
        key = os.environ.get(key_env, "")
        if key_env != "NONE" and not key:
            continue
        yield OpenAI(base_url=base_url, api_key=key or "none", timeout=timeout, max_retries=retries), model


def _cached(kind, payload, fn, ok=None):
    h = hashlib.sha256((kind + json.dumps(payload, sort_keys=True, default=str)).encode()).hexdigest()
    path = os.path.join(_CACHE, h + ".json")
    if os.path.exists(path):
        return json.load(open(path, encoding="utf-8"))["out"]
    out = fn()
    if out is not None and (ok is None or ok(out)):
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
        for client, model in _clients("VISION_CHAIN", timeout=LONG_TIMEOUT, retries=0):
            try:
                r = client.chat.completions.create(model=model, temperature=0, max_tokens=8000, messages=[{
                    "role": "user", "content": [{"type": "text", "text": prompt},
                                                {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{data}"}}]}])
                if r.choices[0].finish_reason == "length":  # cut off mid-text: never keep a partial read
                    print(f"vision: {model} output truncated")
                    continue
                return r.choices[0].message.content
            except Exception as e:
                print(f"vision: {model} failed: {type(e).__name__}")
        return None

    return _cached("vision", [file_hash, prompt], call, ok=_usable)


STT_PROMPT = ("Transcribe this audio verbatim. Label each speaker (Speaker 1, Speaker 2, ...) and start each line with "
              "a timestamp like [00:12]. Keep every date, time, number and name exactly as spoken. Do not summarise "
              "or add anything. If the audio cannot be heard or understood, reply with the single word UNREADABLE.")


def _is_whisper(base_url, model):
    return "whisper" in model.lower() or "groq" in base_url.lower()


STT_DEFAULT = "https://api.groq.com/openai/v1|whisper-large-v3-turbo|GROQ_API_KEY"


def _gemini_stt(path, timeout=LONG_TIMEOUT):
    """STT_CHAIN path (Whisper endpoints or Gemini input_audio). Returns text or None."""
    for base_url, model, key_env in _chain("STT_CHAIN", STT_DEFAULT):
        key = os.environ.get(key_env, "")
        if key_env != "NONE" and not key:
            continue
        client = OpenAI(base_url=base_url, api_key=key or "none", timeout=timeout, max_retries=0)
        try:
            if _is_whisper(base_url, model):
                with open(path, "rb") as f:
                    r = client.audio.transcriptions.create(model=model, file=f, response_format="verbose_json")
                segs = getattr(r, "segments", None) or []
                if segs:
                    return "\n".join(f"[{_ts(s['start'] if isinstance(s, dict) else s.start)}] "
                                     f"{(s['text'] if isinstance(s, dict) else s.text).strip()}" for s in segs)
                return r.text
            data = base64.b64encode(open(path, "rb").read()).decode()
            r = client.chat.completions.create(model=model, temperature=0, max_tokens=16000, messages=[{
                "role": "user", "content": [{"type": "text", "text": STT_PROMPT},
                                            {"type": "input_audio", "input_audio": {"data": data, "format": "wav"}}]}])
            out = r.choices[0].message.content
            if r.choices[0].finish_reason == "length":
                print(f"stt: {model} output truncated")
            elif _usable(out):
                return out
            print(f"stt: {model} gave no usable transcript")
        except Exception as e:
            print(f"stt: {model} failed: {type(e).__name__}")
    return None


def transcribe(path, file_hash):
    """Data-room speech to text (timestamps where available), Gemini/Whisper chain only. Cached by the file's hash."""
    return _cached("stt", [file_hash], lambda: _gemini_stt(path), ok=_usable)


# ---- Sarvam AI speech-to-text (voice feature) ------------------------------------------------
# Docs (docs.sarvam.ai, checked 2026-12): POST https://api.sarvam.ai/speech-to-text, header api-subscription-key,
# multipart file/model/language_code ("unknown" = auto-detect)/mode (transcribe|translate|verbatim|translit|codemix),
# model saaras:v4 (saaras:v3 legacy). REST is for audio under ~30 s (longer: Batch API). Response: transcript,
# language_code, language_probability, request_id.
SARVAM_URL_DEFAULT = "https://api.sarvam.ai/speech-to-text"
SARVAM_MAX_CHUNK_S = 25  # stay under the ~30 s synchronous limit
SARVAM_TIMEOUT_S = 15
MIN_FALLBACK_S = 5       # do not start a fallback provider with less than this left
last_provider = None     # provider used by the most recent transcribe_live call (prefer the return value)


def stt_providers():
    """Names of configured STT providers in STT_PROVIDER order (names only, never keys)."""
    gemini = any(os.environ.get(k) or k == "NONE" for _, _, k in _chain("STT_CHAIN", STT_DEFAULT))
    out = []
    for name in (n.strip().lower() for n in os.environ.get("STT_PROVIDER", "sarvam,gemini").split(",")):
        if name == "sarvam" and os.environ.get("SARVAM_API_KEY") and name not in out:
            out.append(name)
        elif name == "gemini" and gemini and name not in out:
            out.append(name)
    return out


def _split_wav(path, max_s=SARVAM_MAX_CHUNK_S):
    """List of WAV byte strings each <= max_s seconds; None if the file is not a readable WAV."""
    import io
    import wave
    try:
        with wave.open(path, "rb") as w:
            params, per = w.getparams(), max(1, int(w.getframerate() * max_s))
            chunks = []
            for _ in range(0, max(w.getnframes(), 1), per):
                buf = io.BytesIO()
                with wave.open(buf, "wb") as o:
                    o.setparams(params)
                    o.writeframes(w.readframes(per))
                chunks.append(buf.getvalue())
            return chunks
    except Exception:
        return None


def _sarvam_call(audio_bytes, timeout):
    import httpx
    data = {"model": os.environ.get("SARVAM_STT_MODEL", "saaras:v4"),
            "language_code": os.environ.get("SARVAM_LANGUAGE", "unknown")}
    if os.environ.get("SARVAM_TRANSLATE", "").lower() in ("1", "true", "yes"):
        data["mode"] = "translate"  # English transcript; default mode keeps the original words
    r = httpx.post(os.environ.get("SARVAM_STT_URL", SARVAM_URL_DEFAULT), timeout=timeout,
                   headers={"api-subscription-key": os.environ["SARVAM_API_KEY"]},
                   files={"file": ("audio.wav", audio_bytes, "audio/wav")}, data=data)
    r.raise_for_status()
    return (r.json().get("transcript") or "").strip()


def _sarvam_stt(path, timeout):
    """Long WAVs are split into <=25 s chunks, sent in parallel, joined in order."""
    from concurrent.futures import ThreadPoolExecutor
    chunks = _split_wav(path)
    if chunks is None:  # not a WAV: send as is
        with open(path, "rb") as f:
            chunks = [f.read()]
    with ThreadPoolExecutor(max_workers=min(4, len(chunks))) as ex:
        parts = list(ex.map(lambda c: _sarvam_call(c, timeout), chunks))
    return " ".join(p for p in parts if p).strip() or None


def transcribe_live(path, budget=18.0):
    """Voice-feature STT -> (transcript or None, provider or None). Not cached: live audio is per-user.
    Providers are tried in STT_PROVIDER order; Sarvam gets min(15 s, time left); a fallback only starts if >= 5 s remain."""
    global last_provider
    import time
    start = time.monotonic()
    last_provider = None
    for i, name in enumerate(stt_providers()):
        left = budget - (time.monotonic() - start)
        if left < (1 if i == 0 else MIN_FALLBACK_S):
            break
        try:
            out = _sarvam_stt(path, min(SARVAM_TIMEOUT_S, left)) if name == "sarvam" else _gemini_stt(path, timeout=left)
        except Exception as e:  # timeout, 4xx/5xx: log the type only (never headers or keys)
            print(f"stt: {name} failed: {type(e).__name__}")
            continue
        if out and _usable(out):
            last_provider = name
            return out, name
        print(f"stt: {name} gave no usable transcript")
    return None, None


def _ts(sec):
    return f"{int(sec // 60):02d}:{int(sec % 60):02d}"
