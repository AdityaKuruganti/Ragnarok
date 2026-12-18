import os
import sys
from datetime import date

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))

from retrieval import fixture, index, resolve  # noqa: E402


@pytest.fixture(scope="module")
def corpus():
    return fixture.build_fixture()


@pytest.fixture(scope="module")
def built(corpus, tmp_path_factory):
    path = tmp_path_factory.mktemp("qd") / "qdrant"
    os.environ.pop("RETRIEVAL_BACKEND", None)
    index.build(corpus, path)
    yield corpus
    index._close()


def test_default_filters(built):
    for q in ["lapse", "health policy hospital cover", "draft wording version 6", "consumables", "garage suspended"]:
        for h in index.search(q, "claims_manager", k=10):
            c = h["card"]
            assert not c["default_excluded"] and c["owner"] == "lanesure" and c["status"] != "archived"
            assert c["readable"] is not False


def test_customer_never_sees_staff_chunks(built):
    for q in ["approval authority of a claims executive", "fraud flag", "towing reimbursement", "garage suspended",
              "claims manual odometer"]:
        for h in index.search(q, "customer", k=10):
            assert h["card"]["access"] == "all", (q, h["file"])
    hits = index.search("approval authority of a claims executive", "claims_executive", k=5)
    assert any(h["card"]["access"] == "staff" for h in hits)


def test_v4_c4a_for_consumables(built):
    hits = index.search("are consumables like engine oil paid in full under my policy", "customer", k=5,
                        filters=resolve.wording_filter("4"))
    assert any(h["file"].startswith("01_") and h["locator"] == "C4A" for h in hits)


def test_as_of_filter(built):
    hits = index.search("wording applies to policies", "customer", k=20, as_of=date(2026, 11, 1))
    assert hits and all((h["card"]["effective_from"] or "0000") <= "2026-11-01" for h in hits)
    assert not any(h["file"].startswith("15_") for h in hits)  # v5 starts 15 Dec 2026


def test_search_excluded(built):
    hits = index.search_excluded("health insurance Arogya policy wording", k=3)
    assert hits and all(h["card"]["default_excluded"] or h["card"]["owner"] == "other" for h in hits)


def test_rebuild_skipped_when_unchanged(built, tmp_path):
    p = tmp_path / "q"
    index.build(built[:40], p)
    fp = str(p) + ".fingerprint"
    m = os.path.getmtime(fp)
    index.build(built[:40], p)
    assert os.path.getmtime(fp) == m
    index._close()


def test_bm25_fallback(corpus, monkeypatch):
    monkeypatch.setenv("RETRIEVAL_BACKEND", "bm25")
    assert index.build(corpus) == "bm25"
    hits = index.search("consumables engine oil paid in full", "customer", k=5, filters=resolve.wording_filter("4"))
    assert any(h["file"].startswith("01_") and h["locator"] == "C4A" for h in hits)
    for h in index.search("approval authority claims executive", "customer", k=10):
        assert h["card"]["access"] == "all"
    for h in index.search("health policy", "claims_manager", k=10):
        assert h["card"]["owner"] == "lanesure"
    assert index.search_excluded("health insurance Arogya", k=2)


def test_resolve():
    def mk(i, dt, auth, text, loc, v=None):
        return {"id": i, "file": i, "locator": loc, "text": text, "score": 1.0,
                "card": {"doc_type": dt, "authority": auth, "version": v, "effective_from": None}}
    faq = mk("faq", "faq", 20, "Report your claim within 7 days of the accident.", "Q1")
    w = mk("w4", "wording", 100, "The insured must intimate a claim within 48 hours of the loss.", "F1", v="4")
    assert resolve.rank([faq, w])[0]["id"] == "w4"
    c = resolve.conflicts([faq, w])
    assert c and c[0]["winner"] == "w4" and "F1" in c[0]["note"] and "prevails" in c[0]["note"]
    assert resolve.wording_filter("v4")["doc_type"] == "wording"
