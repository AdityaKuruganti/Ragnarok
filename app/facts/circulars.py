"""Circulars (10_Circulars) and regional memos (29_Regional_Memos) as records with effective dates and links.

Text comes from the PDF text layer. Scanned files (*_scanned.pdf) may have no text layer, or a text layer that is a
bad OCR pass (the text layer of circular 44 reads Rs 1,60,000 where the page image says ₹1,00,000). Text for them can
be supplied with set_text(rel, text), or comes from the ingestion cache (CACHE_DIR/extract/<sha256>.json, a list of blocks
with "text", or {"blocks": [...]}). A record built from a scanned file's own text layer has verified=False.
Without any text the record is kept with readable=False.
"""
from __future__ import annotations  # the field named "date" shadows the type; Python 3.12 evaluates annotations eagerly

import glob
import hashlib
import json
import os
import re
import sqlite3
from functools import lru_cache
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

import pymupdf

from config import CACHE_DIR, DB_PATH, DOCS_DIR

MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"
DATE = rf"\d{{1,2}} (?:{MONTHS}) \d{{4}}"
DATE_NOYEAR = rf"\d{{1,2}} (?:{MONTHS})"
RUPEES = r"(?:₹|Rs\.?|INR)\s*([\d,]+)"
DOC_NO = r"(?:LS/CL/\d{4}/\d+|[A-Z]{2}-\d/\d{4}/\d+)"
FOLDERS = ("10_Circulars", "29_Regional_Memos")
CAUSES = (("flood", r"flood|rainfall|waterlogging|monsoon|rain"), ("collision", r"collision"))

_overrides = {}   # rel path -> text, set by set_text
_loaded = None


def _d(s):
    return datetime.strptime(s.strip(), "%d %B %Y").date()


def _num(s):
    return int(re.sub(r"[^\d]", "", s))


@dataclass
class Circular:
    doc_no: str = ""
    file: str = ""
    rel: str = ""
    date: date | None = None
    subject: str = ""
    region: str | None = None
    cities: list = field(default_factory=list)
    cause: str | None = None
    effective_from: date | None = None
    effective_to: date | None = None          # inclusive; None = until further notice
    period_from: date | None = None           # loss or intimation window the document names, if any
    period_to: date | None = None
    changes: str = ""                         # the numbered paragraphs, free text
    terms: dict = field(default_factory=dict)  # numbers found: photo_limit, intimation_days, executive_limit, ...
    links: list = field(default_factory=list)  # [{"type", "target", "effective"}]
    text: str = ""
    readable: bool = True
    scanned: bool = False
    verified: bool = True                     # False: text came from a scanned file's own text layer
    text_source: str = "text layer"
    withdrawn_on: date | None = None          # set when another document withdraws/replaces this one

    def to_dict(self):
        return {k: v for k, v in self.__dict__.items() if k != "text"}


def set_text(rel, text):
    """Supply the text of a scanned file (rel = file name or path below documents/). Resets the loaded records."""
    global _loaded
    _overrides[os.path.basename(rel)] = text
    _loaded = None


def _cached_text(path):
    h = hashlib.sha256(open(path, "rb").read()).hexdigest()
    p = os.path.join(CACHE_DIR, "extract", h + ".json")
    if not os.path.exists(p):
        return None
    try:
        data = json.load(open(p, encoding="utf-8"))
        blocks = data.get("blocks", data) if isinstance(data, dict) else data
        return "\n".join(b.get("text", "") for b in blocks if isinstance(b, dict)) or None
    except (ValueError, OSError):
        return None


def _read(path):
    """(text, source, verified)"""
    name = os.path.basename(path)
    scanned = "scanned" in name.lower()
    if name in _overrides:
        return _overrides[name], "supplied by set_text", True
    cached = _cached_text(path)
    if cached and scanned:
        return cached, "ingestion cache", True
    text = "\n".join(p.get_text() for p in pymupdf.open(path)).strip()
    if text:
        return text, "text layer", not scanned
    return (cached or ""), ("ingestion cache" if cached else "none"), bool(cached)


@lru_cache(maxsize=1)
def _known_cities():
    try:
        c = sqlite3.connect("file:" + DB_PATH.replace("\\", "/") + "?mode=ro", uri=True)
        try:
            return sorted({r[0] for r in c.execute("select distinct city from garages") if r[0]} |
                          {r[0] for r in c.execute("select distinct loss_city from claims") if r[0]})
        finally:
            c.close()
    except sqlite3.Error:
        return []


def _parse(path, rel):
    text, source, verified = _read(path)
    name = os.path.basename(path)
    r = Circular(file=name, rel=rel, scanned="scanned" in name.lower(), text=text, text_source=source, verified=verified)
    if not text.strip():
        r.readable = False
        m = re.search(r"(LS)-(CL)-(\d{4})-(\d+)", name)
        r.doc_no = f"LS/CL/{m.group(3)}/{m.group(4)}" if m else name
        return r
    head = re.search(r"(?:Circular|Memo)\s+(" + DOC_NO + ")", text)
    fm = re.search(r"(LS)-(CL)-(\d{4})-(\d+)|Memo_([A-Z]{2})-(\d)_(\d{4})_(\d+)", name)
    r.doc_no = head.group(1) if head else (f"LS/CL/{fm.group(3)}/{fm.group(4)}" if fm and fm.group(1) else name)
    dm = re.search(r"Date:\s*(" + DATE + ")", text)
    r.date = _d(dm.group(1)) if dm else None
    sm = re.search(r"Subject:\s*(.+?)(?:\n\s*\n|\n\s*\d+\.\s)", text, re.S)
    r.subject = re.sub(r"\s+", " ", sm.group(1)).strip() if sm else ""
    body_start = re.search(r"\n\s*1\.\s", text)
    body = text[body_start.start():] if body_start else text
    body = re.split(r"\n(?:Head of Claims|Regional Claims Head)", body)[0]
    r.changes = re.sub(r"\s+", " ", body).strip()
    flat = re.sub(r"\s+", " ", text)
    flat_body = r.changes

    # region and cities (OCR noise tolerated: "Reg1on West-3")
    rm = re.search(r"Reg\w{1,3}n ([A-Z][a-z]+-\d)", flat)
    r.region = rm.group(1) if rm else None
    rm = re.search(r"^Region ([A-Z][a-z]+-\d)", text, re.M)
    r.region = r.region or (rm.group(1) if rm else None)
    scope = re.sub(r"Corporate Office, \w+|Regional Claims Office, \w+", "", flat) + " " + r.subject  # letterhead is not scope
    r.cities = [c for c in _known_cities() if re.search(rf"\b{re.escape(c)}\b", scope)]
    if re.search(r"\bDelhi NCR\b", scope) and "Delhi NCR" not in r.cities:
        r.cities.append("Delhi NCR")
    low = (r.subject + " " + flat_body).lower()
    for text_ in (r.subject.lower(), flat_body.lower()):   # the subject decides; else the first cause named in the body
        hits = [(m.start(), c) for c, rx in CAUSES if (m := re.search(rx, text_))]
        if hits:
            r.cause = min(hits)[1]
            break

    # effective dates
    eff = re.search(r"with effect from (" + DATE + ")", flat_body, re.I)
    rng = re.search(rf"from ({DATE_NOYEAR})(?: (\d{{4}}))? to ({DATE})", flat_body)
    lapse = re.search(r"lapses on (" + DATE + ")", flat_body, re.I)
    until = re.search(r"until (" + DATE + ")", flat_body, re.I)
    r.effective_from = r.date
    if eff:
        r.effective_from = _d(eff.group(1))
    if rng:
        end = _d(rng.group(3))
        r.effective_from = _d(f"{rng.group(1)} {rng.group(2) or end.year}")
        r.effective_to = end
    if lapse:
        r.effective_to = _d(lapse.group(1))
    elif until and not rng:
        r.effective_to = _d(until.group(1))
    pm = re.search(rf"between ({DATE_NOYEAR})(?: (\d{{4}}))? and ({DATE})", flat_body)
    if pm:
        r.period_to = _d(pm.group(3))
        r.period_from = _d(f"{pm.group(1)} {pm.group(2) or r.period_to.year}")
    pm = re.search(rf"on or after ({DATE}) and before ({DATE})", flat_body)
    if pm:
        r.period_from, r.period_to = _d(pm.group(1)), _d(pm.group(2)) - timedelta(days=1)
    elif (pm := re.search(rf"on or after ({DATE})", flat_body)) and r.period_from is None and r.region:
        r.period_from = _d(pm.group(1))

    # numbers
    t = r.terms
    m = re.search(r"within (\d+) days of the loss", flat_body)
    if m:
        t["intimation_days"] = int(m.group(1))
    for sent in re.split(r"(?<=[.;])\s+(?=[A-Z0-9])", flat_body):
        s = sent.lower()
        am = re.search(RUPEES, sent)
        if am and re.search(r"photograph", s) and re.search(r"up to|within the limit|not more than|estimate", s):
            t["photo_limit"] = _num(am.group(1))
        if am and "claims executive approves" in s:
            t["executive_limit"] = _num(am.group(1))
        if am and "claims manager" in s and "executive" not in s and "approved by" in s:
            t.setdefault("manager_floor", _num(am.group(1)))
        if re.search(r"photographs?\b", s) and re.search(r"sop section 4", s):
            t["photo_limit_ref"] = "SOP section 4"
    if re.search(r"photograph", low) or "photo assessment" in low:
        r.terms["topic"] = "photo_limit"

    # links to other circulars
    for sent in re.split(r"(?<=[.;])\s+", flat_body):
        refs = [x for x in re.findall(DOC_NO, sent) if x != r.doc_no]
        if not refs:
            continue
        s = sent.lower()
        kind = ("withdraws" if "withdrawn" in s or "withdraws" in s else "replaces" if "replaces" in s or "replaced" in s else
                "supersedes" if "supersede" in s else "extends" if "extends" in s or "extended" in s else
                "amends" if "amends" in s or "amended" in s else "refers_to")
        em = re.search(r"(?:with effect from|from) (" + DATE + ")", sent)
        for ref in refs:
            r.links.append({"type": kind, "target": ref, "effective": _d(em.group(1)) if em else r.effective_from})
    return r


def load():
    global _loaded
    if _loaded is not None:
        return _loaded
    recs = []
    for folder in FOLDERS:
        for path in sorted(glob.glob(os.path.join(DOCS_DIR, folder, "*.pdf"))):
            recs.append(_parse(path, f"{folder}/{os.path.basename(path)}"))
    by = {r.doc_no: r for r in recs}
    for r in recs:   # a withdrawal ends its target the day before it takes effect
        for l in r.links:
            if l["type"] in ("withdraws", "replaces", "supersedes") and l["target"] in by and l["effective"]:
                tgt = by[l["target"]]
                tgt.withdrawn_on = l["effective"]
                end = l["effective"] - timedelta(days=1)
                tgt.effective_to = end if tgt.effective_to is None else min(tgt.effective_to, end)
    _loaded = sorted(recs, key=lambda r: (r.date or date.min, r.doc_no))
    return _loaded


def get(doc_no):
    return next((r for r in load() if r.doc_no == doc_no), None)


def _active(r, day):
    return r.readable and r.effective_from is not None and r.effective_from <= day and (r.effective_to is None or day <= r.effective_to)


def chain(doc_no):
    """Documents that modify one another or the same rule, oldest first. The last is the one in force now
    (or the latest if none is). Links: withdraws, replaces, supersedes, extends, amends. Documents that fix the same
    limit (photo assessment) for the same cause join the same chain."""
    recs = load()
    start = get(doc_no)
    if start is None:
        return []
    hard = ("withdraws", "replaces", "supersedes", "extends", "amends")
    group, todo = {start.doc_no}, [start]
    while todo:
        cur = todo.pop()
        for r in recs:
            linked = any(l["type"] in hard and l["target"] == cur.doc_no for l in r.links) or \
                any(l["type"] in hard and l["target"] == r.doc_no for l in cur.links)
            same = cur.terms.get("topic") and cur.terms.get("topic") == r.terms.get("topic") and \
                cur.cause == r.cause and cur.cause is not None and "photo_limit" in cur.terms and "photo_limit" in r.terms
            if (linked or same) and r.doc_no not in group:
                group.add(r.doc_no)
                todo.append(r)
    members = sorted((r for r in recs if r.doc_no in group), key=lambda r: (r.effective_from or r.date or date.min, r.doc_no))
    return members


def in_force(day, region=None, city=None, cause=None, topic=None):
    """Records in force on `day` that match the filters. A record with no region/city/cause is general and matches any."""
    out = []
    for r in load():
        if not _active(r, day):
            continue
        if region and r.region and r.region.lower() != region.lower():
            continue
        if city and r.cities and city.lower() not in [c.lower() for c in r.cities]:
            continue
        if cause and r.cause and r.cause != cause:
            continue
        if topic and topic.lower() not in (r.subject + " " + r.text).lower():
            continue
        out.append(r)
    return out


def photo_limit(day, cause="collision", sop_limit=None):
    """Garage estimate up to which a claim may be assessed on photographs on `day`.

    Walks the photo-limit documents for the cause in date order; a withdrawn one falls back to the SOP section 4 figure.
    Returns {"limit", "source", "chain": [doc_no...]}."""
    from facts import rates
    if sop_limit is None:
        for p in rates.sop_paragraphs():
            m = re.search(r"estimate exceeds " + RUPEES, p)
            if m:
                sop_limit = _num(m.group(1))
    limit, source, used = sop_limit, "04_Claims_Desk_SOP.docx, section 4", []
    for r in load():
        if "photo_limit" in r.terms and r.cause in (cause, None) and _active(r, day):
            limit, source = r.terms["photo_limit"], r.file
            used.append(r.doc_no)
    return {"limit": limit, "source": source, "chain": used}
