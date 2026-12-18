"""Reads the private-car policy wordings and the add-on wording into structured terms.

Nothing here is hard-coded per version: every rate, deductible, cap and start date is parsed from the PDFs
found in DATA_DIR/documents (top level only; _archive holds drafts and old copies). A changed data folder
therefore changes the rules engine's numbers too.
"""
import glob
import os
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from functools import lru_cache

import pymupdf

from config import DOCS_DIR

CLAUSE_RE = re.compile(r"^([A-Z]\d{1,2}[A-Z]?)\s*$")  # a clause id alone on its line: A1, C4A, F1
MONTH_WORDS = {"month": 1, "months": 1, "year": 12, "years": 12}


def pdf_text(path):
    with pymupdf.open(path) as doc:
        return "\n".join(page.get_text() for page in doc)


def _rupees(s):
    return int(re.sub(r"[^\d]", "", s))


def _parse_date(s):
    return datetime.strptime(s.strip(), "%d %B %Y").date()


def split_clauses(text):
    """Return {clause_id: text} for numbered clauses, plus {'Schedule A': text, ...} for schedules."""
    clauses, cur, buf = {}, None, []
    for line in text.splitlines():
        line = line.strip()
        m = CLAUSE_RE.match(line)
        sched = re.match(r"^(Schedule [A-Z])\b", line)
        part = re.match(r"^Part [A-Z]\.", line)
        if m or sched or part:
            if cur:
                clauses[cur] = " ".join(buf).strip()
            cur, buf = (m.group(1) if m else sched.group(1) if sched else None), ([line] if sched else [])
            continue
        if cur and not line.startswith(("LaneSure General Insurance Limited", "Policy wording", "Fictional document", "Page ")):
            buf.append(line)
    if cur:
        clauses[cur] = " ".join(buf).strip()
    return clauses


def _pairs(segment):
    """Schedules print as alternating label and value lines; pair each label with the value line after it."""
    lines = [l.strip() for l in segment.splitlines() if l.strip()]
    value = re.compile(r"^(Nil|\d+%|₹[\d,]+|By vehicle age.*)$")
    return [(lines[i], lines[i + 1]) for i in range(len(lines) - 1) if value.match(lines[i + 1]) and not value.match(lines[i])]


def _pct(v):
    return 0.0 if v.lower() == "nil" else float(v.rstrip("%")) / 100


@dataclass
class Wording:
    version: int
    file: str
    effective_from: date
    clauses: dict
    part_rates: dict = field(default_factory=dict)   # material group -> rate
    metal_by_age: list = field(default_factory=list)  # [(max completed months or None, rate)]
    deductible: list = field(default_factory=list)    # [(max cc or None, rupees)]
    consumables_cap: int | None = None                 # clause C4A; None means paid in full
    intimation_text: str = ""

    def metal_rate(self, age_months):
        for upper, rate in self.metal_by_age:
            if upper is None or age_months <= upper:
                return rate
        raise ValueError("metal table is empty")

    def compulsory_deductible(self, cc):
        for upper, amount in self.deductible:
            if upper is None or cc <= upper:
                return amount
        raise ValueError("deductible table is empty")


def parse_wording(path):
    text = pdf_text(path)
    version = int(re.search(r"Version (\d+)", text).group(1))
    effective = _parse_date(re.search(r"Effective (\d{1,2} \w+ \d{4})", text).group(1))
    w = Wording(version=version, file=os.path.basename(path), effective_from=effective, clauses=split_clauses(text))

    sched_a = text[text.find("Schedule A:"):text.find("Schedule B:")]
    for label, val in _pairs(sched_a):
        low = label.lower()
        if "plastic" in low:
            w.part_rates["plastic"] = _pct(val)
        elif "tyre" in low:
            w.part_rates["tyre"] = _pct(val)
        elif "fibreglass" in low:
            w.part_rates["fibreglass"] = _pct(val)
        elif "glass" in low:
            w.part_rates["glass"] = _pct(val)
        elif "exceeding" in low:
            m = re.findall(r"(\d+)\s+(months?|years?)", low)
            upper = None if (low.startswith("exceeding") and "not exceeding" not in low) else int(m[-1][0]) * MONTH_WORDS[m[-1][1]]
            w.metal_by_age.append((upper, _pct(val)))

    sched_b = text[text.find("Schedule B:"):text.find("Schedule C:")]
    for label, val in _pairs(sched_b):
        cc = int(re.search(r"([\d,]+)\s*cc", label).group(1).replace(",", ""))
        w.deductible.append((cc if "up to" in label.lower() else None, _rupees(val)))

    cap = re.search(r"up to ₹([\d,]+) per claim", w.clauses.get("C4A", ""))
    w.consumables_cap = _rupees(cap.group(1)) if cap else None
    w.intimation_text = w.clauses.get("F1", "")
    return w


@dataclass
class AddonTerms:
    file: str
    clauses: dict
    zd_claim_limit: int
    zd_max_car_age_months: int | None
    zd_excluded_materials: tuple = ("tyre", "battery")


WORD_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5}


def parse_addons(path):
    text = pdf_text(path)
    clauses = split_clauses(text)
    n3 = re.search(r"first (\w+) own-damage claims", clauses.get("N3", ""))
    n4 = re.search(r"not more than (\w+) years? old", clauses.get("N4", ""))
    to_int = lambda s: WORD_NUM.get(s, None) or int(s)
    return AddonTerms(
        file=os.path.basename(path),
        clauses=clauses,
        zd_claim_limit=to_int(n3.group(1)) if n3 else 2,
        zd_max_car_age_months=to_int(n4.group(1)) * 12 if n4 else None,
    )


@lru_cache(maxsize=1)
def load():
    """Return (wordings sorted by effective date, add-on terms). Only top-level files count: drafts live in _archive."""
    wordings = sorted(
        (parse_wording(p) for p in glob.glob(os.path.join(DOCS_DIR, "*Policy_Wording_Private_Car_v*.pdf"))),
        key=lambda w: w.effective_from,
    )
    addon_files = glob.glob(os.path.join(DOCS_DIR, "*Addon_Covers_Wording*.pdf"))
    return wordings, (parse_addons(addon_files[0]) if addon_files else None)


def wording_for(start_date):
    """Clause A1/A2: the wording in force on the policy's start date governs the whole policy year."""
    wordings, _ = load()
    applicable = [w for w in wordings if w.effective_from <= start_date]
    if not applicable:
        raise LookupError(f"no wording in the data room covers a policy starting {start_date}")
    return applicable[-1]
