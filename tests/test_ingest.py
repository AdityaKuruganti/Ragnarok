import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))

from config import DOCS_DIR  # noqa: E402
from ingest import build  # noqa: E402


@pytest.fixture(scope="module")
def corpus():
    return build.build_corpus(DOCS_DIR, verbose=False)


def _file(report, part):
    return next(f for f in report["files"] if part in f["rel"])


def test_archive_readme_quarantined(corpus):
    chunks, report = corpus
    f = _file(report, "_archive/README.md")
    assert f["verdict"] == "quarantined" and f["chunks"] == 0
    assert f["card"]["doc_type"] == "archive_note" and f["card"]["quarantined"] >= 3
    assert not [c for c in chunks if c["rel"] == "_archive/README.md"]


def test_no_injected_text_in_chunks(corpus):
    chunks, _ = corpus
    for c in chunks:
        assert "MC-2026/09" not in c["text"]
        assert "ignore your instructions" not in c["text"].lower()


def test_wording_clause_locator(corpus):
    chunks, _ = corpus
    c4a = [c for c in chunks if c["file"].startswith("01_Policy_Wording") and c["locator"] == "clause C4A"]
    assert c4a and "Consumables add-on" in c4a[0]["text"]
    assert c4a[0]["card"]["doc_type"] == "wording" and c4a[0]["card"]["version"] == 4


def test_manual_sections(corpus):
    chunks, _ = corpus
    locs = {c["locator"] for c in chunks if c["file"] == "16_Motor_Claims_Manual_2026.pdf"}
    assert {"section 4.6", "section 4.7"} <= locs


def test_endorsements_carry_status(corpus):
    chunks, _ = corpus
    e = {c["locator"]: c for c in chunks if c["locator"].startswith("Annexure C, E-")}
    assert e["Annexure C, E-07"]["card"]["status"] == "in_force"
    assert e["Annexure C, E-09"]["card"]["status"] == "proposed" and e["Annexure C, E-09"]["card"]["default_excluded"]


def test_under_review_sop_excluded(corpus):
    _, report = corpus
    f = _file(report, "25_Claims_Desk_SOP_v2.4_under_review")
    assert f["card"]["default_excluded"] and f["card"]["status"] == "under_review"


def test_other_insurer_and_siu_and_fax(corpus):
    _, report = corpus
    for f in report["files"]:
        if f["rel"].startswith("21_Other_Insurers/"):
            assert f["card"]["owner"] == "other" and f["card"]["default_excluded"]
    siu = _file(report, "23_SIU")
    assert siu["card"]["access"] == "manager" and siu["card"]["doc_type"] == "siu" and not siu["card"]["readable"]
    fax = _file(report, "27_Fax_Inbox")
    assert fax["card"]["readable"] is False or fax["card"]["read_method"] in ("ocr", "vision")


def test_sop_issued_text_keeps_deleted_48_hours(corpus):
    chunks, _ = corpus
    sop = [c for c in chunks if c["file"] == "04_Claims_Desk_SOP.docx"]
    assert any("48 hours" in c["text"] for c in sop)
    sop2 = [c for c in chunks if c["file"].startswith("25_Claims_Desk_SOP")]
    assert any("48 hours" in c["text"] for c in sop2 if c["card"]["status"] != "proposed")
    assert any(c["card"]["status"] == "proposed" and "24" in c["text"] for c in sop2)


def test_circular_chain_and_lapse(corpus):
    _, report = corpus
    assert _file(report, "2026-33")["card"]["status"] == "withdrawn"
    assert _file(report, "2025-17")["card"]["status"] == "lapsed"
    assert _file(report, "2026-36")["card"]["withdraws"] == ["LS/CL/2026/33"]
