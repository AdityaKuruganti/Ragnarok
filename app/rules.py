"""The payable-amount engine. Amounts are worked out here, in code, and every step names the clause behind it.

Order of calculation is clause C8 of the governing wording:
    parts less depreciation + labour + consumables where C4 allows them - compulsory deductible - voluntary deductible
with clause C7 (constructive total loss above 75% of IDV) checked first, and the add-on wording's N1 to N3
(Nil Depreciation for the first two claims, never on tyres, tubes and batteries) and P1 (Engine Protect).
"""
from dataclasses import dataclass, field
from datetime import date

import db
from facts import wordings

# claim_items.material -> the Schedule A part group
MATERIAL_GROUP = {"plastic": "plastic", "rubber": "plastic", "nylon": "plastic", "tyre": "tyre", "tube": "tyre",
                  "battery": "tyre", "fibreglass": "fibreglass", "glass": "glass", "metal": "metal"}
TOTAL_LOSS_SHARE = 0.75  # clause C7


@dataclass
class Payable:
    claim_no: str
    amount: int
    version: int
    total_loss: bool
    steps: list = field(default_factory=list)     # (description, rupees, citation)
    sources: list = field(default_factory=list)   # "file, clause" strings, deciding clause first
    warnings: list = field(default_factory=list)  # where the record and the rules disagree


def completed_months(start, end):
    months = (end.year - start.year) * 12 + (end.month - start.month)
    return months - 1 if end.day < start.day else months


def _d(s):
    return date.fromisoformat(s)


def _cite(src, file, clause):
    entry = f"{file}, clause {clause}" if not clause.startswith("Schedule") else f"{file}, {clause}"
    if entry not in src:
        src.append(entry)
    return entry


def zd_applies(pol, clm, addons, warnings):
    """Clauses N1, N3 and N4: Nil Depreciation for the first N non-rejected claims of the policy year."""
    if "ZD" not in (pol["addons"] or "").split(","):
        return False
    counted = [c["claim_no"] for c in db.policy_claims(pol["policy_no"]) if c["status"] != "rejected"]
    rank = counted.index(clm["claim_no"]) + 1 if clm["claim_no"] in counted else len(counted) + 1
    if addons.zd_max_car_age_months is not None:
        age_at_start = completed_months(_d(pol["registration_date"]), _d(pol["start_date"]))
        if age_at_start > addons.zd_max_car_age_months:
            warnings.append(f"Nil Depreciation was sold on a car {age_at_start} months old at the policy start, "
                            f"above the limit in clause N4 of {addons.file}.")
    if rank > addons.zd_claim_limit:
        warnings.append(f"This is claim {rank} on the policy this year, so Nil Depreciation no longer applies (clause N3).")
        return False
    return True


def payable(claim_no):
    clm = db.claim(claim_no)
    if clm is None:
        raise LookupError(claim_no)
    pol = db.policy(clm["policy_no"])
    its = db.items(claim_no)
    _, addons = wordings.load()
    w = wordings.wording_for(_d(pol["start_date"]))
    src, warn, steps = [], [], []
    addon_codes = set((pol["addons"] or "").split(","))

    if pol["wording_version"] and pol["wording_version"].lstrip("v") != str(w.version):
        warn.append(f"The policy record says wording {pol['wording_version']}, but its start date {pol['start_date']} "
                    f"falls under version {w.version} (clause A2).")
    _cite(src, w.file, "A2")

    comp = w.compulsory_deductible(pol["engine_cc"])
    vol = pol["voluntary_deductible"] or 0

    # Clause C7: constructive total loss on the estimate before depreciation.
    estimate = sum(i["part_cost"] + i["labour_cost"] for i in its)
    if estimate > TOTAL_LOSS_SHARE * pol["idv"]:
        amount = max(0, round(pol["idv"] - comp - vol))
        steps = [("Insured Declared Value", pol["idv"], _cite(src, w.file, "C7")),
                 ("Compulsory deductible", -comp, _cite(src, w.file, "Schedule B")),
                 ("Voluntary deductible", -vol, _cite(src, w.file, "C6"))]
        src.insert(0, src.pop(src.index(f"{w.file}, clause C7")))
        return Payable(claim_no, amount, w.version, True, steps, src + ["database: claims, claim_items, policies"], warn)

    age = completed_months(_d(pol["registration_date"]), _d(clm["loss_date"]))
    nil_dep = zd_applies(pol, clm, addons, warn)
    engine_excluded = clm["cause"] == "flood_engine" and "EP" not in addon_codes

    parts = dep = labour = consumables = 0
    for it in its:
        if engine_excluded and it["category"] == "engine":
            _cite(src, w.file, "E4")
            continue  # water damage to the engine is excluded without Engine Protect
        if it["material"] == "consumable" or it["category"] == "consumable":
            if "CON" in addon_codes:
                consumables += it["part_cost"]
            labour += it["labour_cost"]
            continue
        group = MATERIAL_GROUP.get(it["material"], "metal" if it["material"] == "metal" else None)
        if group is None:
            warn.append(f"Unknown material '{it['material']}' on {it['part_name']}; treated as metal.")
            group = "metal"
        rate = w.metal_rate(age) if group == "metal" else w.part_rates[group]
        if nil_dep and it["material"] not in addons.zd_excluded_materials and group != "tyre":
            rate = 0.0
        parts += it["part_cost"]
        dep += round(it["part_cost"] * rate, 2)
        labour += it["labour_cost"]

    if consumables and w.consumables_cap is not None and consumables > w.consumables_cap:
        warn.append(f"Consumables of ₹{consumables:,} are capped at ₹{w.consumables_cap:,} (clause C4A).")
        consumables = w.consumables_cap

    steps.append(("Parts", parts, _cite(src, w.file, "C3")))
    steps.append(("Depreciation" + (" (Nil Depreciation add-on)" if nil_dep else f" (car {age} months old)"),
                  -dep, _cite(src, w.file, "Schedule A")))
    if nil_dep:
        _cite(src, addons.file, "N1")
        _cite(src, addons.file, "N2")
    steps.append(("Labour", labour, _cite(src, w.file, "C3")))
    if "CON" in addon_codes:
        steps.append(("Consumables", consumables, _cite(src, w.file, "C4A")))
        _cite(src, addons.file, "K1")
    else:
        _cite(src, w.file, "C4")
    steps.append(("Compulsory deductible", -comp, _cite(src, w.file, "Schedule B")))
    steps.append(("Voluntary deductible", -vol, _cite(src, w.file, "C6")))
    amount = max(0, round(parts - dep + labour + consumables - comp - vol))
    _cite(src, w.file, "C8")
    src.insert(0, src.pop(src.index(f"{w.file}, clause C8")))
    return Payable(claim_no, amount, w.version, False, steps, src + ["database: claims, claim_items, policies"], warn)


def consumables_payable(start, amount):
    """For questions about a hypothetical policy (D7): what the governing wording pays on consumables."""
    w = wordings.wording_for(start)
    paid = amount if w.consumables_cap is None else min(amount, w.consumables_cap)
    return paid, f"{w.file}, clause C4A"


def approver_for(amount, limits):
    """Smallest authority whose limit covers the amount. limits: [(role, max rupees or None)] from the rate tables,
    after any circular in force has changed them (resolved by the caller)."""
    for role, cap in limits:
        if cap is None or amount <= cap:
            return role
    return limits[-1][0]
