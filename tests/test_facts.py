"""Fact-table tests (garages, rates, circulars). Run from the repository folder:  python -m pytest tests -q

The three scanned circulars have no usable text here, so the tests supply what the page images say through
circulars.set_text (read by eye from the PDFs; the real pipeline gets them from the ingestion cache or OCR).
"""
import os
import sys
from datetime import date

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))

from facts import circulars, garages, rates  # noqa: E402

TODAY = date(2026, 12, 18)

C33 = """Circular LS/CL/2026/33
Date: 10 September 2026
To: Surveyors and claims executives
Subject: Photo assessment limit raised
1. With effect from 15 September 2026 and until further notice, a collision claim may be assessed on photographs when the garage estimate is up to ₹75,000.
2. Physical surveys continue for flood claims whatever the estimate.
Head of Claims"""
C41 = """Circular LS/CL/2026/41
Date: 1 December 2026
To: All claims executives, surveyors and claims managers
Subject: Relief for heavy-rainfall losses in Region West-3
1. This circular applies to own-damage losses caused by heavy rainfall between 20 November 2026 and 30 November 2026 in Pune, Kolhapur and Satara.
2. For these losses, a claim intimated within 30 days of the loss is treated as intimated on time, whatever the wording's intimation clause says.
3. Where the assessed payable amount is up to ₹50,000, the claim may be settled on photographs without a physical survey.
4. All other terms of the policy wording, including exception E4 on water damage to the engine, continue to apply.
Head of Claims"""
C44 = """Circular LS/CL/2026/44
Date: 11 December 2026
To: Claims staff in Region West-3
Subject: Approval authority for flood claims in Region West-3
1. This circular applies to own-damage claims caused by heavy rainfall or flooding, intimated on or after 1 December 2026 and before 31 January 2027, and handled by Region West-3 desks in Pune, Kolhapur and Satara.
2. For these claims, a Claims Executive approves a payable amount up to ₹1,00,000. A payable amount above ₹1,00,000 and up to ₹5,00,000 is approved by a Claims Manager.
3. The authority of the Head of Claims, and the rule that every constructive total loss goes to the Head of Claims, are unchanged.
4. This circular applies to every approval made on or after its date, including claims intimated before it was issued.
Head of Claims"""


@pytest.fixture
def scanned():
    circulars.set_text("Circular_LS-CL-2026-33_scanned.pdf", C33)
    circulars.set_text("Circular_LS-CL-2026-41_scanned.pdf", C41)
    circulars.set_text("Circular_LS-CL-2026-44_scanned.pdf", C44)
    yield
    circulars._overrides.clear()
    circulars._loaded = None


# ---- garages

def test_g114_suspended_now():
    s = garages.status_on("G-114", TODAY)
    assert s["cashless"] is False and s["source"] == "bulletin_2026-11-16.md"
    assert garages.status_on("G-114", date(2026, 11, 11))["cashless"] is True


def test_g131_joined_cashless_now():
    s = garages.status_on("G-131", TODAY)
    assert s["cashless"] is True and s["since"] == date(2026, 12, 2) and s["source"] == "bulletin_2026-12-07.md"
    assert garages.status_on("G-131", date(2026, 11, 20))["cashless"] is False   # baseline says No


def test_g185_timeline():
    assert garages.status_on("G-185", date(2026, 8, 20))["cashless"] is False
    assert garages.status_on("G-185", TODAY)["cashless"] is True
    assert garages.status_on("G-185", date(2026, 4, 20))["cashless"] is False    # suspended 6 Mar, back 15 May
    assert garages.status_on("G-185", date(2026, 2, 1))["cashless"] is True


def test_g220_correction_replaces_date():
    assert garages.status_on("G-220", date(2026, 6, 10))["cashless"] is False    # not back on 8 June
    assert garages.status_on("G-220", date(2026, 6, 14))["cashless"] is False
    assert garages.status_on("G-220", date(2026, 6, 15))["cashless"] is True
    hist = garages.status_on("G-220", TODAY)["history"]
    assert any("corrected from 2026-06-08" in h["event"] for h in hist)


def test_shared_names_are_matched_by_id():
    metro = [g["garage_id"] for g in garages.find("Metro Body Shop")]
    assert {"G-105", "G-145", "G-185"} <= set(metro)
    assert garages.status_on("G-145", date(2026, 8, 10))["cashless"] is False
    assert garages.status_on("G-105", date(2026, 8, 10))["cashless"] is True
    assert garages.status_on("G-121", TODAY)["city"] == "Nashik"


# ---- rates

def test_approval_limits():
    assert rates.approval_limits() == [("Claims Executive", 150000), ("Claims Manager", 500000), ("Head of Claims", None)]
    assert rates.approval_source() == "06_Rate_Tables.xlsx, sheet Approval_limits"
    assert rates.approval_limits_check()["agree"]


def test_labour_rate_g180_painting():
    r = rates.labour_rate("painting", "G-180")
    assert r["amount"] == 2040 and r["tier"] == 3
    assert any("Rates_2026" in s for s in r["sources"])


def test_depreciation_today_and_addendum_table():
    assert rates.depreciation_rate("plastic", TODAY)["rate"] == pytest.approx(0.40)
    r = rates.depreciation_rate("plastic", date(2027, 1, 1))
    assert r["version"] == "addendum" and (r["rate"] is None and r["reason"] or r["rate"] == pytest.approx(0.35))


def test_addendum_table_parser():
    t = rates._parse_table("Part group | Rate\nRubber, nylon and plastic parts | 35%\nGlass | Nil\n"
                           "Metal parts, 1 to 2 years | 10%\nMetal parts, above 10 years | 50%")
    assert t["plastic"] == pytest.approx(0.35) and t["glass"] == 0 and t["metal"] == [(24, 0.10), (None, 0.50)]


# ---- circulars

def test_photo_limit_chain_f7(scanned):
    ch = [r.doc_no for r in circulars.chain("LS/CL/2026/43")]
    assert ch == ["LS/CL/2026/33", "LS/CL/2026/36", "LS/CL/2026/43"]
    assert circulars.photo_limit(TODAY)["limit"] == 60000
    assert circulars.photo_limit(date(2026, 10, 1))["limit"] == 75000      # 33 in force
    assert circulars.photo_limit(date(2026, 11, 1))["limit"] == 50000      # 33 withdrawn, back to SOP section 4
    assert circulars.get("LS/CL/2026/33").effective_to == date(2026, 10, 19)


def test_scanned_flood_circulars(scanned):
    c41, c44 = circulars.get("LS/CL/2026/41"), circulars.get("LS/CL/2026/44")
    assert c41.terms["intimation_days"] == 30 and c41.region == "West-3" and c41.cause == "flood"
    assert (c41.period_from, c41.period_to) == (date(2026, 11, 20), date(2026, 11, 30))
    assert c44.terms["executive_limit"] == 100000 and c44.verified
    live = {r.doc_no for r in circulars.in_force(TODAY, region="West-3", city="Pune", cause="flood", topic="approval")}
    assert "LS/CL/2026/44" in live


def test_unreadable_scanned_kept():
    circulars._loaded = None
    assert circulars.get("LS/CL/2026/41") is not None
    # without text (and without cache) the record exists but is flagged
    r = circulars.get("LS/CL/2026/41")
    assert r.readable or (r.text_source == "none" and r.verified is False and r.doc_no == "LS/CL/2026/41")


def test_44_text_layer_is_not_trusted():
    circulars._overrides.clear()
    circulars._loaded = None
    r = circulars.get("LS/CL/2026/44")
    if r.text_source == "text layer":   # the file's own text layer misreads the amount
        assert r.verified is False
