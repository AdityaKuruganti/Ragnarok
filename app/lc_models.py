"""LangChain chat models built from LLM_CHAIN, with a persistent cache and JSON helpers.

LLM_CHAIN entries (base_url|model|KEY_ENV) become ChatOpenAI clients chained with .with_fallbacks().
Entries whose key is empty are skipped. Ingestion keeps using llm.vision / llm.transcribe (untouched).
"""
from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout

from langchain_core.caches import BaseCache
from langchain_core.globals import set_llm_cache
from langchain_core.load import dumps, loads
from langchain_core.output_parsers import JsonOutputParser, StrOutputParser
from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder
from langchain_openai import ChatOpenAI

from config import CACHE_DIR

log = logging.getLogger("lc_models")
CALL_TIMEOUT = 25
_POOL = ThreadPoolExecutor(max_workers=8)


class SQLiteCache(BaseCache):
    """Small persistent LLM cache (langchain_community is not a dependency)."""

    def __init__(self, path):
        self._path = path
        self._lock = threading.Lock()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with self._conn() as c:
            c.execute("CREATE TABLE IF NOT EXISTS lc_cache (prompt TEXT, llm TEXT, out TEXT, PRIMARY KEY (prompt, llm))")

    def _conn(self):
        return sqlite3.connect(self._path, timeout=10)

    def lookup(self, prompt, llm_string):
        try:
            with self._lock, self._conn() as c:
                row = c.execute("SELECT out FROM lc_cache WHERE prompt=? AND llm=?", (prompt, llm_string)).fetchone()
            return [loads(g) for g in json.loads(row[0])] if row else None
        except Exception as e:
            log.warning("cache lookup failed: %s", e)
            return None

    def update(self, prompt, llm_string, return_val):
        try:
            blob = json.dumps([dumps(g) for g in return_val])
            with self._lock, self._conn() as c:
                c.execute("INSERT OR REPLACE INTO lc_cache VALUES (?,?,?)", (prompt, llm_string, blob))
        except Exception as e:
            log.warning("cache update failed: %s", e)

    def clear(self, **kwargs):
        with self._lock, self._conn() as c:
            c.execute("DELETE FROM lc_cache")


_STATE = {"cache": False, "models": None}


def _enable_cache():
    if _STATE["cache"]:
        return
    try:
        try:
            from langchain_community.cache import SQLiteCache as CommunityCache  # optional
            set_llm_cache(CommunityCache(database_path=os.path.join(CACHE_DIR, "lc_cache.sqlite")))
        except ImportError:
            set_llm_cache(SQLiteCache(os.path.join(CACHE_DIR, "lc_cache.sqlite")))
    except Exception as e:
        log.warning("llm cache unavailable: %s", e)
    _STATE["cache"] = True


def chain_entries():
    out = []
    for m in os.environ.get("LLM_CHAIN", "").split(","):
        if m.count("|") != 2:
            continue
        base_url, model, key_env = m.strip().split("|")
        key = os.environ.get(key_env, "")
        if key_env != "NONE" and not key:
            continue
        out.append((base_url, model, key or "none"))
    return out


def available():
    return bool(chain_entries()) and not os.environ.get("LLM_DISABLE")


def models():
    """The list of ChatOpenAI clients, in chain order."""
    if _STATE["models"] is None:
        _enable_cache()
        _STATE["models"] = [ChatOpenAI(base_url=b, api_key=k, model=m, temperature=0, timeout=CALL_TIMEOUT, max_retries=0)
                            for b, m, k in chain_entries()]
    return _STATE["models"]


def chat_model():
    """One runnable: first model with the others as fallbacks, or None when no key is set."""
    ms = models()
    if not ms or os.environ.get("LLM_DISABLE"):
        return None
    return ms[0].with_fallbacks(ms[1:]) if len(ms) > 1 else ms[0]


def _template(system, human, history):
    parts = [("system", system)]
    if history:  # prior chat turns: pass them as inputs["history"] (a list of HumanMessage/AIMessage)
        parts.append(MessagesPlaceholder("history", optional=True))
    parts.append(("human", human))
    return ChatPromptTemplate.from_messages(parts)


def text_chain(system, human, history=False):
    """prompt | model | StrOutputParser. `system`/`human` are templates with {variables} (escape literal braces)."""
    m = chat_model()
    if m is None:
        return None
    return _template(system, human, history) | m | StrOutputParser()


def json_chain(system, human, schema=None, history=False):
    """prompt | model | JSON parser. With a Pydantic `schema`, models that support it use with_structured_output
    (json_mode); the lenient JsonOutputParser fallback copes with providers that wrap JSON in prose or fences."""
    ms = models()
    if not ms or os.environ.get("LLM_DISABLE"):
        return None
    prompt = _template(system + "\nReply with one JSON object only.", human, history)
    parser = JsonOutputParser(pydantic_object=schema) if schema else JsonOutputParser()
    chains = []
    for m in ms:
        try:
            if schema is not None:
                chains.append(prompt | m.with_structured_output(schema, method="json_mode") | _dump)
                continue
        except Exception:
            pass
        chains.append(prompt | m | parser)
    first, rest = chains[0], chains[1:]
    chain = first.with_fallbacks(rest) if rest else first
    # last resort: the lenient parser on the first model, if structured output returns junk on every model
    return chain


def _dump(x):
    return x.model_dump() if hasattr(x, "model_dump") else x


def run(chain, inputs, budget=None):
    """Invoke a chain with a wall-clock budget (seconds). Returns None on any failure or timeout. Never raises."""
    if chain is None:
        return None
    wait = CALL_TIMEOUT * 2 if budget is None else max(0.0, budget)
    if wait < 3:
        return None
    fut = _POOL.submit(chain.invoke, inputs)
    try:
        return fut.result(timeout=wait)
    except FutureTimeout:
        log.warning("llm call exceeded %.0fs budget", wait)
    except Exception as e:
        log.warning("llm call failed: %s", type(e).__name__)
    return None
