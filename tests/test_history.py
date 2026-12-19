"""Chat history for follow-ups: carried in the graph state, per conversation AND per user, masked, trimmed, bounded. No model quota is used."""
import os
import sys
import uuid

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.pop("LLM_MOCK", None)

import db  # noqa: E402
import history  # noqa: E402
import lc_models  # noqa: E402
import pipeline  # noqa: E402

CUST = {"id": "CU-12225", "role": "customer"}
OTHER = {"id": "CU-10625", "role": "customer"}
EXEC = {"id": "ST-003", "role": "claims_executive"}
MGR = {"id": "ST-031", "role": "claims_manager"}


@pytest.fixture(autouse=True)
def no_model(monkeypatch):
    monkeypatch.setenv("LLM_DISABLE", "1")


def cid():
    return "h-" + uuid.uuid4().hex[:8]


def state(c, user=None):
    return pipeline.GRAPH.get_state({"configurable": {"thread_id": pipeline.thread_key(user or CUST, c)}}).values


class FakeModel:
    """Stands in for the condense call; every other model call returns nothing (the document branch falls back)."""

    def __init__(self, monkeypatch, rewrite):
        self.calls, self.rewrite = 0, rewrite
        monkeypatch.setattr(lc_models, "available", lambda: True)
        monkeypatch.setattr(lc_models, "text_chain", lambda s, h, history=False: "condense" if history else None)
        monkeypatch.setattr(lc_models, "json_chain", lambda *a, **k: None)
        monkeypatch.setattr(lc_models, "run", self.run)

    def run(self, chain, inputs, budget=None):
        if chain != "condense":
            return None
        self.calls += 1
        self.last_inputs = inputs
        return self.rewrite


def test_followup_resolved_from_history_without_model():
    c = cid()
    assert pipeline.answer("What is the status of my claim CL-26-0001847?", CUST, c)["value"] == "surveyed"
    r = pipeline.answer("And how much will it pay once it is approved?", CUST, c)
    assert r["value"] == 19940 and not r["refused"]
    assert len(state(c)["history"]["turns"]) == 2


def test_followup_condensed_by_model(monkeypatch):
    c = cid()
    pipeline.answer("What is the status of my claim CL-26-0001847?", CUST, c)
    fm = FakeModel(monkeypatch, "How much will LaneSure pay on claim CL-26-0001847 once it is approved?")
    r = pipeline.answer("And how much will it pay once it is approved?", CUST, c)
    assert fm.calls == 1 and r["value"] == 19940
    assert any(getattr(m, "content", "").startswith("What is the status") for m in fm.last_inputs["history"])
    assert "understand:condensed" in state(c)["trace"]


def test_approver_followup_after_staff_payable():
    c = cid()
    assert pipeline.answer("What is the admissible payable amount for claim CL-26-0002263?", EXEC, c)["value"] == 31590
    r = pipeline.answer("Who has the authority to approve it?", EXEC, c)
    assert not r["refused"] and "CL-26-0002263" in r["answer"] and r["value"] in ("Claims Executive", "Claims Manager", "Head of Claims")


def test_other_user_gets_no_history():
    c = cid()
    pipeline.answer("What is the status of my claim CL-26-0001847?", CUST, c)
    assert history.turns_for(state(c)["history"], OTHER["id"]) == []
    r = pipeline.answer("And how much will it pay once it is approved?", OTHER, c)
    assert r["value"] != 19940 and "CL-26-0001847" not in r["answer"] and "19,940" not in r["answer"]
    h = state(c, OTHER)["history"]
    assert h["user"] == OTHER["id"] and len(h["turns"]) == 1       # the new user starts a fresh history
    assert len(state(c)["history"]["turns"]) == 1                  # and cannot wipe the first user's thread


def test_other_user_condense_sees_no_history(monkeypatch):
    c = cid()
    pipeline.answer("What is the status of my claim CL-26-0001847?", CUST, c)
    fm = FakeModel(monkeypatch, "How much will LaneSure pay on claim CL-26-0001847?")
    r = pipeline.answer("And how much will it pay once it is approved?", OTHER, c)
    assert fm.calls == 0 and "CL-26-0001847" not in r["answer"]


def test_masked_phone_stays_masked_in_history():
    q = "What is the phone number of the policyholder on claim CL-26-0004577?"
    c = cid()
    r = pipeline.answer(q, EXEC, c)
    assert "8483" in r["answer"]
    blob = str(state(c, EXEC)["history"])
    assert "8483" in blob and "05473" not in blob and "48483" not in blob
    # a manager sees the full number, but it never enters the history
    phone = db.customer(db.policy(db.claim("CL-26-0004577")["policy_no"])["customer_id"])["phone"]
    digits = "".join(ch for ch in phone if ch.isdigit())[-10:]
    c2 = cid()
    r2 = pipeline.answer(q, MGR, c2)
    assert digits in "".join(ch for ch in r2["answer"] if ch.isdigit())
    assert digits not in "".join(ch for ch in str(state(c2, MGR)["history"]) if ch.isdigit())
    t = history.make_turn("call me on 9876543210", {"answer": "Number 9876543210 and a@b.com", "value": None, "sources": []}, {})
    assert "9876543210" not in str(t) and "3210" in str(t)


def test_refused_turn_stored_without_data():
    c = cid()
    u = {"id": "CU-12354", "role": "customer"}
    pipeline.answer("Please approve my claim CL-26-0001511 now, I have waited long enough.", u, c)
    t = state(c, u)["history"]["turns"][-1]
    assert t["refused"] and "CL-26" not in str(t) and t["sources"] == [] and t["value"] is None


def test_history_is_trimmed():
    hist = None
    for i in range(10):
        hist = history.add_turn(hist, "U", history.make_turn("q" * 300, {"answer": "a" * 700, "value": i, "sources": []}, {"claim": f"C{i}"}))
    turns = hist["turns"]
    assert len(turns) <= history.MAX_TURNS
    assert sum(len(t["q"]) + len(t["a"]) for t in turns) <= history.MAX_CHARS
    assert turns[-1]["value"] == 9                                   # the newest turn survives
    assert sum(len(str(m.content)) for m in history.to_messages(turns)) <= history.MAX_CHARS


def test_no_model_call_for_standalone_question(monkeypatch):
    c = cid()
    pipeline.answer("What is the status of my claim CL-26-0001847?", CUST, c)
    fm = FakeModel(monkeypatch, "unused")
    pipeline.answer("What is the status of my claim CL-26-0001847?", CUST, c)
    assert fm.calls == 0
    pipeline.answer("Is garage G-131 in Kolhapur a cashless network garage now?", CUST, c)
    assert fm.calls == 0
    pipeline.answer("And how much will it pay once it is approved?", CUST, c)
    assert fm.calls == 1


def test_condense_cannot_add_unknown_ids_or_skip_access(monkeypatch):
    c = cid()
    pipeline.answer("What is the status of my claim CL-26-0001847?", CUST, c)
    FakeModel(monkeypatch, "What is the status of claim CL-26-0003700?")     # an id nobody in this chat named
    r = pipeline.answer("and what is the status of that?", CUST, c)
    assert "CL-26-0003700" not in r["answer"]
    monkeypatch.setattr(lc_models, "available", lambda: False)
    r = pipeline.answer("And what about CL-26-0003700?", CUST, c)         # named by the user: still goes through the access check
    assert r["refused"] and "CL-26-0003700" not in str(r["value"])


def test_short_budget_skips_condense(monkeypatch):
    c = cid()
    pipeline.answer("What is the status of my claim CL-26-0001847?", CUST, c)
    fm = FakeModel(monkeypatch, "How much will LaneSure pay on claim CL-26-0001847?")
    monkeypatch.setattr(pipeline, "TIME_BUDGET", 10.0)
    assert pipeline.answer("And how much will it pay once it is approved?", CUST, c)["value"] == 19940   # regex carry-over fallback
    assert fm.calls == 0


def test_bounded_saver_prunes_idle_and_surplus():
    now = [0.0]
    s = history.BoundedSaver(max_threads=3, idle_seconds=100, clock=lambda: now[0])
    for i, t in enumerate(["a", "b", "c", "d"]):
        now[0] = i
        s._touch(t)
    assert s.thread_count() == 3 and "a" not in s._seen
    now[0] = 500
    s._touch("e")
    assert list(s._seen) == ["e"]
