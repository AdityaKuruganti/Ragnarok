"""follow_references: a general multi-hop step for the document branch, plus a deadline calculator.

After the first retrieval, the chunks are read for references ("section 7.3", "clause C4A", "Annexure C", "Endorsement E-07",
"SOP section 5", "see the grievance policy", "as defined in 1.14") and for terms the manual's section 1 defines. The cited
chunks are fetched by file + locator from the corpus (or by a filtered search). Endorsements that amend a cited section are
added when in force; proposed or withdrawn ones come back as notices only. Nothing here knows a claim, garage or answer.
"""
from __future__ import annotations

import re
from datetime import date, timedelta

RULE_TYPES = {"wording", "addon_wording", "manual", "sop", "circular", "bulletin", "faq", "grievance_policy", "rate_table",
              "brochure", "regional_memo"}
NON_CONTRACT = {"manual", "sop", "faq", "bulletin", "brochure"}
ACCESS = {"customer": ["all"], "claims_executive": ["all", "staff"], "claims_manager": None}

NUM_SECTION = re.compile(r"(?:(SOP|manual)\s+)?\bsections?\s+(\d{1,2}(?:\.\d{1,2})?)(?![\d%])", re.I)
NUM_DOTTED = re.compile(r"\b(?:see|under|per|defined in|definition|read with|as in|in|of)\s+(\d{1,2}\.\d{1,2})(?!\d)", re.I)
CLAUSE = re.compile(r"\bclauses?\s+([A-Z]\d+[A-Z]?)\b")
ANNEX = re.compile(r"\bAnnexure\s+([A-Z])\b")
ENDORSE = re.compile(r"\bEndorsement\s+(E-\d+)\b", re.I)
NAMED_DOC = re.compile(r"\b(?:see|under|in|per|read with|according to|as per)\s+(?:the|our|its|this)\s+((?:[a-z-]+\s+){0,3}?)"
                       r"(policy|manual|sop|guidelines|wording|circular)\b", re.I)
AMENDS = re.compile(r"amends (?:manual )?section ([\w.]+)", re.I)
_STOP = {"the", "our", "its", "this", "a", "an", "of", "and", "claims", "desk", "motor", "customer", "private", "car"}


def _card(c):
    return c.get("card") or {}


# Document-requirement guidance in the manual is customer-facing: a customer asking what to hand over may read it.
CUSTOMER_FACING = re.compile(r"section 3\.\d+$|Annexure A$")


def customer_facing(c):
    return _card(c).get("doc_type") == "manual" and bool(CUSTOMER_FACING.match(c.get("locator") or ""))


def allowed(role, c):
    card = _card(c)
    acc = ACCESS.get(role, ["all"])
    if acc is not None and card.get("access") not in acc and not (role == "customer" and customer_facing(c)):
        return False
    return card.get("readable") is not False and not card.get("quarantined") and card.get("owner") != "other"


class Corpus:
    def __init__(self, chunks):
        self.chunks = list(chunks or [])
        self.by_id = {c["id"]: c for c in self.chunks}
        self.terms = {}      # defined term (lower) -> (chunk, document frequency)
        self.endorsements = []   # (chunk, amended section)
        manual = [c for c in self.chunks if _card(c).get("doc_type") == "manual" and _card(c).get("status") == "in_force"]
        for c in self.chunks:
            card, loc = _card(c), c.get("locator") or ""
            if card.get("doc_type") == "manual" and re.fullmatch(r"section 1\.\d+", loc):
                head = (c.get("text") or "").partition(":")[0].strip()
                if 3 <= len(head) <= 40 and len(head.split()) <= 5:
                    rx = re.compile(r"\b" + re.escape(head.lower()) + r"\b")
                    df = sum(1 for m in manual if rx.search((m.get("text") or "").lower()))
                    self.terms[head.lower()] = (c, df)
            if card.get("doc_type") == "manual" and re.match(r"Annexure C, E-\d+", loc):
                m = AMENDS.search(c.get("text") or "")
                if m:
                    self.endorsements.append((c, m.group(1).rstrip(".")))

    def find(self, role, locator, file=None, doc_types=None, statuses=("in_force",), version=None):
        out = []
        for c in self.chunks:
            card = _card(c)
            if (c.get("locator") or "") != locator or not allowed(role, c):
                continue
            if file and c.get("file") != file:
                continue
            if doc_types and card.get("doc_type") not in doc_types:
                continue
            if statuses and card.get("status") not in statuses:
                continue
            if card.get("default_excluded"):
                continue
            out.append(c)
        if version is not None:
            pref = [c for c in out if str(_card(c).get("version")).lstrip("vV") == str(version).lstrip("vV")]
            out = pref or out
        return out


def explicit_refs(chunk):
    """[(kind, value, sop_prefixed)] cited in a chunk's text."""
    t = chunk.get("text") or ""
    refs = []
    for m in NUM_SECTION.finditer(t):
        refs.append(("section", m.group(2), (m.group(1) or "").lower() == "sop"))
    for m in NUM_DOTTED.finditer(t):
        refs.append(("section", m.group(1), False))
    for m in CLAUSE.finditer(t):
        refs.append(("clause", m.group(1).upper(), False))
    for m in ANNEX.finditer(t):
        refs.append(("annex", m.group(1).upper(), False))
    for m in ENDORSE.finditer(t):
        refs.append(("endorsement", m.group(1).upper(), False))
    return list(dict.fromkeys(refs))


def _resolve(corpus, role, src, ref, version):
    kind, val, sop = ref
    sf, sdt = src.get("file"), _card(src).get("doc_type")
    if kind == "section":
        loc = f"section {val}"
        if sop:
            return corpus.find(role, loc, doc_types={"sop"})
        got = corpus.find(role, loc, file=sf)
        return got or corpus.find(role, loc, doc_types={"manual"})
    if kind == "clause":
        loc = f"clause {val}"
        got = corpus.find(role, loc, file=sf)
        return got or corpus.find(role, loc, doc_types={"wording", "addon_wording"}, version=version)
    if kind == "annex":
        loc = f"Annexure {val}"
        return corpus.find(role, loc, file=sf) or corpus.find(role, loc, doc_types={"manual"})
    if kind == "endorsement":
        return [c for c, _ in corpus.endorsements if (c.get("locator") or "").endswith(", " + val)
                and c.get("status", _card(c).get("status")) is not None and _card(c).get("status") == "in_force" and allowed(role, c)]
    return []


def _named_doc_files(corpus, text):
    """Files whose names match a phrase like 'the grievance policy'."""
    out = []
    for m in NAMED_DOC.finditer(text):
        words = [w for w in re.findall(r"[a-z]+", m.group(1).lower()) if w not in _STOP]
        kind = m.group(2).lower()
        if not words:
            continue
        for f in dict.fromkeys(c["file"] for c in corpus.chunks):
            name = re.sub(r"[^a-z]+", " ", f.lower())
            if kind in name and all(w in name for w in words):
                out.append(f)
    return list(dict.fromkeys(out))


def follow_references(evidence, question, role, corpus, *, claim=None, version=None, search=None, max_extra=6, hops=2,
                      time_ok=lambda: True):
    """Return (extra_chunks, notices). `search(query, role, k, **filters)` is the retrieval callable (optional).
    notices are endorsement/rule chunks that exist but are not in force: mention only, never cite."""
    have = {c["id"] for c in evidence}
    extras, notices = [], []
    frontier = list(evidence[:6])

    def add(c, quota=None):
        if c["id"] in have or len(extras) >= max_extra:
            return False
        have.add(c["id"])
        extras.append(c)
        return True

    for hop in range(max(1, hops)):
        if hop > 0 and not time_ok():
            break
        before = len(extras)
        new_front = []
        # 1. explicit references
        for src in frontier:
            for ref in explicit_refs(src):
                for c in _resolve(corpus, role, src, ref, version)[:1]:
                    if add(c):
                        new_front.append(c)
        # 2. endorsements that amend a section already in hand
        sections = {(re.match(r"section ([\w.]+)", c.get("locator") or "") or [None, None])[1] for c in list(evidence) + extras}
        sections |= {r[1] for src in frontier for r in explicit_refs(src) if r[0] == "section"}
        for e, sec in corpus.endorsements:
            if sec in sections and allowed(role, e):
                if _card(e).get("status") == "in_force":
                    if add(e):
                        new_front.append(e)
                elif e["id"] not in {n["id"] for n in notices}:
                    notices.append(e)
        # 3. defined terms (at most 2 per hop, rare terms first)
        hay = " ".join((c.get("text") or "") for c in frontier).lower() + (" " + question.lower() if hop == 0 else "")
        cand = sorted(((df, term, c) for term, (c, df) in corpus.terms.items()
                       if df <= 15 and re.search(r"\b" + re.escape(term) + r"\b", hay)), key=lambda x: x[0])
        for _, _, c in cand[:2]:
            if allowed(role, c) and add(c):
                new_front.append(c)
        if hop == 0 and search:
            # 4. a policy/manual named in words ("the grievance policy")
            for f in _named_doc_files(corpus, " ".join(c.get("text") or "" for c in frontier)):
                for h in search(question, role, 2, file=f):
                    if add(h):
                        new_front.append(h)
            # 5. claim evidence (chat, call, field note) names facts the rules turn on: search the rules with them
            ev = [c for c in evidence if _card(c).get("doc_type") not in RULE_TYPES and (c.get("text") or "")]
            if ev:
                q2 = question + " " + re.sub(r"\s+", " ", ev[0]["text"])[:350]
                got = [h for h in search(q2, role, 8) if _card(h).get("doc_type") in RULE_TYPES]
                for h in got[:2]:
                    if add(h):
                        new_front.append(h)
            # 6. the contract prevails over desk papers: bring the wording/add-on text when only desk papers were found
            top = list(evidence[:5]) + extras
            types = {_card(c).get("doc_type") for c in top}
            if types & NON_CONTRACT and not types & {"wording", "addon_wording"}:
                got = search(question, role, 2, doc_type="addon_wording")
                if version is not None:
                    got += search(question, role, 2, doc_type="wording", version=[str(version), f"v{version}", f"V{version}"])
                for h in got[:3]:
                    if _card(h).get("status") == "in_force" and add(h):
                        new_front.append(h)
        frontier = new_front
        if not new_front or len(extras) >= max_extra:
            break
    return extras, notices


# ------------------------------------------------------------------------------------------------ deadline tool
def add_months(d, n):
    y, m = divmod(d.month - 1 + n, 12)
    y, m = d.year + y, m + 1
    for day in (d.day, 30, 29, 28):
        try:
            return date(y, m, min(day, d.day))
        except ValueError:
            continue
    return d


def compute_deadline(start, period, unit="days", working_days=False, weekend=(6,), holidays=()):
    """Date arithmetic is code, never the model. `weekend` = weekday numbers that are not working days
    (the manual's definition 1.29: Monday to Saturday -> (6,))."""
    unit = (unit or "days").lower().rstrip("s")
    period = int(period)
    if unit == "month":
        return add_months(start, period)
    if unit == "year":
        return add_months(start, 12 * period)
    if unit == "week":
        period, unit = period * (len(range(7)) - len(weekend) if working_days else 7), "day"
    if unit == "hour":
        period, unit = -(-period // 24), "day"
    if not working_days:
        return start + timedelta(days=period)
    d, left = start, period
    while left > 0:
        d += timedelta(days=1)
        if d.weekday() not in weekend and d not in holidays:
            left -= 1
    return d


def working_weekend(corpus):
    """Non-working weekdays from the manual's definition of a working day (default: Sunday only)."""
    c = corpus.terms.get("working day", (None, 0))[0] if corpus else None
    t = (c or {}).get("text", "").lower()
    if "monday to friday" in t:
        return (5, 6)
    return (6,)
