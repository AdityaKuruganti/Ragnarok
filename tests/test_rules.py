"""Rules-engine tests. Run from the repository folder:  python -m pytest tests -q

The amounts are the kit's own worked examples (hackathon/PRIMER.md) and the payable-amount scenarios
(hackathon/SCENARIOS.md). If one breaks after a change, the change is wrong.
"""
import os
import sys
from datetime import date

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))

import rules  # noqa: E402
from facts import wordings  # noqa: E402


def test_wording_chosen_by_start_date():
    assert wordings.wording_for(date(2026, 8, 10)).version == 3
    assert wordings.wording_for(date(2026, 9, 30)).version == 3
    assert wordings.wording_for(date(2026, 10, 1)).version == 4
    assert wordings.wording_for(date(2026, 12, 14)).version == 4
    assert wordings.wording_for(date(2026, 12, 15)).version == 5


def test_completed_months():
    assert rules.completed_months(date(2023, 3, 15), date(2026, 11, 2)) == 43
    assert rules.completed_months(date(2024, 11, 26), date(2026, 12, 17)) == 24
    assert rules.completed_months(date(2024, 11, 26), date(2026, 11, 25)) == 23


@pytest.mark.parametrize("start, expected", [(date(2026, 8, 10), 23500), (date(2026, 10, 20), 23600)])
def test_primer_worked_example(start, expected):
    """PRIMER section 3: a 1,197 cc Swift, 43 months old, ₹2,500 voluntary deductible, no add-ons."""
    w = wordings.wording_for(start)
    age = rules.completed_months(date(2023, 3, 15), date(2026, 11, 2))
    door, bumper, windshield = 18000, 6000, 5000
    parts_after = door * (1 - w.metal_rate(age)) + bumper * (1 - w.part_rates["plastic"]) + windshield * (1 - w.part_rates["glass"])
    labour = 4000 + 1000 + 500
    assert round(parts_after + labour - w.compulsory_deductible(1197) - 2500) == expected


def test_consumables_cap_in_version_5():
    paid, cite = rules.consumables_payable(date(2026, 12, 16), 6800)
    assert paid == 5000 and cite.endswith("clause C4A") and "v5" in cite


@pytest.mark.parametrize("claim_no, expected, version", [
    ("CL-26-0004802", 35970, 4),   # B4 standard case
    ("CL-26-0001231", 12800, 4),   # B5 Nil Depreciation
    ("CL-26-0002389", 274000, 3),  # B6 constructive total loss
    ("CL-26-0004501", 31210, 4),   # B7 third claim: Nil Depreciation no longer applies
    ("CL-26-0002263", 31590, 3),   # D5 older policy, Consumables add-on
    ("CL-26-0001847", 19940, 4),   # D6 follow-up
    ("CL-26-0003895", 109200, 3),  # E1 flood with Engine Protect
])
def test_payable_scenarios(claim_no, expected, version):
    p = rules.payable(claim_no)
    assert abs(p.amount - expected) <= 1
    assert p.version == version
    assert any(f"Policy_Wording_Private_Car_v{version}" in s and "clause" in s for s in p.sources)
