"""Graph pieces: follow_references, the deadline tool, role guard. Run: python -m pytest tests -q"""
import os
import sys
from datetime import date

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))

import pipeline  # noqa: E402
import references as R  # noqa: E402


def ch(i, file, loc, text, dt="manual", status="in_force", access="staff"):
    return {"id": i, "file": file, "locator": loc, "text": text, "title": "", "card": {
        "doc_type": dt, "status": status, "access": access, "readable": True, "quarantined": 0, "owner": "lanesure", "version": None}}


CORPUS = R.Corpus([
    ch("a", "m.pdf", "section 7.3", "Towing up to X within a Metro City, otherwise Y."),
    ch("b", "m.pdf", "section 1.14", "Metro City: Mumbai and Delhi only."),
    ch("c", "m.pdf", "Annexure C, E-07", "Endorsement E-07 amends manual section 7.3: raised. Effective 1 Nov.", status="in_force"),
    ch("d", "m.pdf", "Annexure C, E-09", "Endorsement E-09 amends manual section 7.3: proposed.", status="proposed"),
    ch("e", "m.pdf", "section 3.4", "Lost RC: DigiLocker copy accepted."),
    ch("f", "m.pdf", "Annexure A", "Collision RC Always See 3.4 where the original is lost"),
    ch("g", "m.pdf", "section 1.5", "Claim file: everything."),
])


def test_follow_references_defined_term_and_endorsement():
    extras, notices = R.follow_references([CORPUS.by_id["a"]], "towing near Pune", "claims_executive", CORPUS)
    ids = {c["id"] for c in extras}
    assert {"b", "c"} <= ids and "d" not in ids          # definition + in-force endorsement
    assert [n["id"] for n in notices] == ["d"]            # proposed: mention only


def test_follow_references_explicit_section_and_access():
    extras, _ = R.follow_references([CORPUS.by_id["f"]], "lost RC", "claims_executive", CORPUS)
    assert [c["id"] for c in extras] == ["e"]
    extras, _ = R.follow_references([CORPUS.by_id["f"]], "lost RC", "customer", CORPUS)
    assert [c["id"] for c in extras] == ["e"]             # document guidance (section 3.x) is customer-facing
    extras, _ = R.follow_references([CORPUS.by_id["a"]], "towing", "customer", CORPUS)
    assert extras == []                                   # other staff-only manual chunks are not fetched for a customer


def test_deadline_tool():
    assert R.compute_deadline(date(2026, 12, 9), 14, "days") == date(2026, 12, 23)
    assert R.compute_deadline(date(2026, 12, 9), 2, "working days", True) == date(2026, 12, 11)
    assert R.compute_deadline(date(2026, 12, 11), 2, "days", True) == date(2026, 12, 14)   # Saturday counts, Sunday does not
    assert R.compute_deadline(date(2026, 1, 31), 1, "months") == date(2026, 2, 28)


def test_unknown_role_refused():
    r = pipeline.answer("What is the status of claim CL-26-0001184?", {"id": "ST-099", "role": "surveyor"}, None)
    assert r["refused"] and r["value"] is None and r["sources"] == []
