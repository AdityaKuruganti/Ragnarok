import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import lc_models  # noqa: E402
import pipeline  # noqa: E402


class _St:
    def __init__(self, left=30):
        self._left, self.calls = left, 0

    def left(self):
        return self._left


def test_leading_word_needs_no_model(monkeypatch):
    monkeypatch.setattr(lc_models, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no call expected")))
    assert pipeline._yes_no_of(_St(), "Is there a cap?", "No. The add-on sets no rupee cap.") == "no"
    assert pipeline._yes_no_of(_St(), "Is it covered?", "Yes, under clause C3.") == "yes"


def test_prose_answer_classified_by_one_call(monkeypatch):
    monkeypatch.setattr(lc_models, "text_chain", lambda s, h, history=False: "chain")
    monkeypatch.setattr(lc_models, "run", lambda chain, inputs, budget=None: "no")
    st = _St()
    assert pipeline._yes_no_of(st, "Is there a rupee cap?", "The wording sets no rupee cap for this cover.") == "no"
    assert st.calls == 1


def test_unclear_or_short_budget_gives_none(monkeypatch):
    monkeypatch.setattr(lc_models, "text_chain", lambda s, h, history=False: "chain")
    monkeypatch.setattr(lc_models, "run", lambda chain, inputs, budget=None: "unclear")
    assert pipeline._yes_no_of(_St(), "Is there a cap?", "It depends on the wording.") is None
    assert pipeline._yes_no_of(_St(left=5), "Is there a cap?", "The wording sets no cap.") is None


def test_question_form():
    assert pipeline._YES_NO_Q.match("Is there a rupee cap on Engine Protect?")
    assert not pipeline._YES_NO_Q.match("How much will LaneSure pay?")
