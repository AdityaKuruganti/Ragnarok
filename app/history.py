"""Chat history for follow-up questions, kept in the graph state (checkpointed per conversation_id) and tied to the asking user.

A turn is stored AFTER guard_out, so the answer text is already masked; phones/emails are masked here again for every role
(a manager's full numbers never enter the history). Refused turns keep no data at all. The history only helps the model
understand a follow-up and phrase prose: it never replaces evidence, and sources are never taken from it.
Also: BoundedSaver, a MemorySaver that forgets idle or surplus conversations so a long-running instance does not grow forever.
"""
from __future__ import annotations

import re
import threading
import time
from collections import OrderedDict

from langchain_core.messages import AIMessage, HumanMessage, trim_messages
from langgraph.checkpoint.memory import MemorySaver

import safety

MAX_TURNS = 6
MAX_CHARS = 3000
ANSWER_CAP = 700
QUESTION_CAP = 300
MAX_THREADS = 1000
IDLE_SECONDS = 2 * 3600

REFUSED_Q = "(a request that was declined)"
REFUSED_A = "I declined that request."

# a follow-up leans on the conversation: pronouns, "that claim", or a connective opener
_REF = re.compile(
    r"\b(it|its|that|this|those|these|they|them|their|he|she|his|her|the same|same one|above|earlier|previous|before)\b|"
    r"^\s*(and|then|so|also|but|what about|how about|why)\b|\bwhy\s*\??\s*$|\b(that|the|this) (claim|policy|garage|one)\b", re.I)
_ID = re.compile(r"\b(CL-\d{2}-\d{7}|LS-PC-\d{2}-\d{6}|G-\d{3})\b", re.I)


def has_reference(q):
    return bool(_REF.search(q or ""))


def own_ids(q):
    return {m.upper() for m in _ID.findall(q or "")}


def needs_condense(q):
    """True when the question depends on earlier turns. A question that names its own claim, policy or garage id and has
    no pronoun reference is standalone and costs no model call."""
    if has_reference(q):
        return True
    return not own_ids(q) and len((q or "").split()) <= 8


def _mask(s):
    return safety.mask(str(s or ""), "claims_executive")


def make_turn(question, res, ids):
    """One stored turn from the final (guarded) result. ids: claim/policy/garage the turn was about."""
    if res.get("refused"):
        return {"q": REFUSED_Q, "a": REFUSED_A, "value": None, "claim": None, "policy": None, "garage": None, "sources": [], "refused": True}
    val = res.get("value")
    return {"q": _mask(question)[:QUESTION_CAP], "a": _mask(res.get("answer"))[:ANSWER_CAP],
            "value": _mask(val) if isinstance(val, str) else val,
            "claim": ids.get("claim"), "policy": ids.get("policy"), "garage": ids.get("garage"),
            "sources": [_mask(s) for s in (res.get("sources") or [])][:4], "refused": False}


def _size(t):
    return len(t.get("q", "")) + len(t.get("a", ""))


def add_turn(hist, user_id, turn):
    """Append a turn to the history of THIS user (another user's history is dropped), keep the last MAX_TURNS within MAX_CHARS."""
    turns = turns_for(hist, user_id) + [turn]
    turns = turns[-MAX_TURNS:]
    while len(turns) > 1 and sum(_size(t) for t in turns) > MAX_CHARS:
        turns = turns[1:]
    return {"user": user_id, "turns": turns}


def turns_for(hist, user_id):
    if not hist or hist.get("user") != user_id or not user_id:
        return []
    return list(hist.get("turns") or [])


def _note(t):
    bits = [f"{k} {t[k]}" for k in ("claim", "policy", "garage") if t.get(k)]
    if t.get("value") is not None:
        bits.append(f"value {t['value']}")
    return f"\n[{'; '.join(bits)}]" if bits else ""


def to_messages(turns):
    """LangChain messages for the model, trimmed to MAX_CHARS (the newest turns win)."""
    msgs = []
    for t in turns[-MAX_TURNS:]:
        msgs.append(HumanMessage(content=t["q"]))
        msgs.append(AIMessage(content=t["a"] + _note(t)))
    if not msgs:
        return []
    return trim_messages(msgs, max_tokens=MAX_CHARS, strategy="last", token_counter=lambda ms: sum(len(str(m.content)) for m in ms),
                         start_on="human", allow_partial=False)


def known_ids(turns):
    out = set()
    for t in turns:
        out |= {t[k].upper() for k in ("claim", "policy", "garage") if t.get(k)}
    return out


# ------------------------------------------------------------------------------------------------ bounded checkpointer
class BoundedSaver(MemorySaver):
    """MemorySaver that drops conversations idle for IDLE_SECONDS and keeps at most MAX_THREADS (least recently used go first)."""

    def __init__(self, max_threads=MAX_THREADS, idle_seconds=IDLE_SECONDS, clock=time.time):
        super().__init__()
        self.max_threads, self.idle_seconds, self.clock = max_threads, idle_seconds, clock
        self._seen = OrderedDict()   # thread_id -> last touched, oldest first
        self._mu = threading.Lock()

    def put(self, config, checkpoint, metadata, new_versions):
        out = super().put(config, checkpoint, metadata, new_versions)
        self._touch(config["configurable"]["thread_id"])
        return out

    def _touch(self, tid):
        with self._mu:
            self._seen[tid] = self.clock()
            self._seen.move_to_end(tid)
            self._prune(keep=tid)

    def _prune(self, keep):
        now = self.clock()
        for tid in list(self._seen):
            if tid == keep:
                continue
            if now - self._seen[tid] > self.idle_seconds or len(self._seen) > self.max_threads:
                del self._seen[tid]
                super().delete_thread(tid)
            else:
                break  # ordered by last use: the rest are newer and within the cap

    def delete_thread(self, thread_id):
        with self._mu:
            self._seen.pop(thread_id, None)
        super().delete_thread(thread_id)

    def thread_count(self):
        return len(self._seen)
