"""Cashless-network status of every garage on any date.

Baseline: DATA_DIR/documents/*Network_Garages_as_of_<date>*.xlsx (the date is in the file name).
Events: bullets in 11_Weekly_Bulletins/*.md that name a garage id (suspended / back in / joined / moved), each with its
own "From <date>" effective date. A bulletin line that corrects an earlier one ("Correction ... returned ... from
15 June 2026, not 8 June 2026") replaces the date of the earlier event. Garages are matched on id, never on name
(several share a trading name).

Timeline model: the baseline workbook shows the state on its own date. Events dated after it are applied forward.
Events dated on or before it are already reflected in it; asking about an earlier day undoes the ones after that day.
"""
from __future__ import annotations  # a field named "date" shadows the type; keep annotations lazy on Python 3.12

import glob
import os
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from functools import lru_cache

import openpyxl

from config import DOCS_DIR

DATE_RE = r"\d{1,2} (?:January|February|March|April|May|June|July|August|September|October|November|December) \d{4}"
BULLET_RE = re.compile(r"^\s*[-*]\s+(.*\S)\s*$")
ID_RE = re.compile(r"\bG-\d{2,4}\b")


def _d(s):
    return datetime.strptime(s.strip(), "%d %B %Y").date()


@dataclass
class Event:
    garage_id: str
    kind: str            # suspend | resume | join | moved | other
    date: date
    source: str          # bulletin file name
    text: str
    name: str = ""
    corrected_from: date | None = None
    corrected_by: str | None = None

    @property
    def status_after(self):
        return {"suspend": False, "resume": True, "join": True}.get(self.kind)


@dataclass
class Data:
    baseline_file: str = ""
    baseline_date: date | None = None
    rows: dict = field(default_factory=dict)      # id -> dict(name, city, cashless, network_since)
    events: dict = field(default_factory=dict)    # id -> [Event] sorted by date
    names: dict = field(default_factory=dict)     # id -> (name, city) learnt from bulletins


def _kind(text):
    t = text.lower()
    if "suspended" in t:
        return "suspend"
    if "joined" in t:
        return "join"
    if re.search(r"back in|returned to|reinstated|restored", t):
        return "resume"
    if "moved" in t or "new address" in t:
        return "moved"
    return "other"


def _name_city(text, gid):
    m = re.search(re.escape(gid) + r"\s+(.+?)\s+(?:is|has|was|returned|moved|joined|are)\b", text)
    if not m:
        return None
    name = m.group(1).strip()
    return name, name.split()[-1]


def _parse_baseline(d):
    files = sorted(glob.glob(os.path.join(DOCS_DIR, "*Network_Garages_as_of_*.xlsx")))
    if not files:
        return
    path = files[-1]
    d.baseline_file = os.path.basename(path)
    m = re.search(r"as_of_(\d{4}-\d{2}-\d{2})", path)
    d.baseline_date = date.fromisoformat(m.group(1)) if m else None
    ws = openpyxl.load_workbook(path, data_only=True).active
    header = None
    for row in ws.iter_rows(values_only=True):
        cells = [str(c).strip().lower() if c is not None else "" for c in row]
        if header is None:
            if "garage_id" in cells:
                header = cells
            continue
        r = dict(zip(header, row))
        gid = str(r.get("garage_id") or "").strip()
        if not ID_RE.fullmatch(gid):
            continue
        d.rows[gid] = {"name": str(r.get("garage_name") or "").strip(), "city": str(r.get("city") or "").strip(),
                       "cashless": str(r.get("cashless") or "").strip().lower() in ("yes", "y", "true", "1"),
                       "network_since": str(r.get("network_since") or "").strip()}


def _parse_bulletins(d):
    files = sorted(glob.glob(os.path.join(DOCS_DIR, "11_Weekly_Bulletins", "*.md")))
    for path in files:  # file names sort by date, so a correction is seen after the bulletin it corrects
        src = os.path.basename(path)
        m = re.search(r"(\d{4}-\d{2}-\d{2})", src)
        bdate = date.fromisoformat(m.group(1)) if m else None
        for line in open(path, encoding="utf-8-sig"):
            b = BULLET_RE.match(line)
            if not b or not ID_RE.search(b.group(1)):
                continue
            text = b.group(1)
            gid = ID_RE.search(text).group(0)
            nc = _name_city(text, gid)
            if nc:
                d.names[gid] = nc
            dm = re.search(r"\bfrom (" + DATE_RE + ")", text, re.I)
            eff = _d(dm.group(1)) if dm else bdate
            kind = _kind(text)
            evs = d.events.setdefault(gid, [])
            if re.match(r"\s*correction\b", text, re.I):
                wrong = re.search(r"\bnot (" + DATE_RE + ")", text)
                old = _d(wrong.group(1)) if wrong else None
                target = next((e for e in reversed(evs) if e.kind == kind and (old is None or e.date == old)), None)
                if target:
                    target.corrected_from, target.corrected_by, target.date = target.date, src, eff
                else:  # nothing to correct: keep it as an event of its own
                    evs.append(Event(gid, kind, eff, src, text, nc[0] if nc else ""))
                continue
            evs.append(Event(gid, kind, eff, src, text, nc[0] if nc else ""))
    for evs in d.events.values():
        evs.sort(key=lambda e: e.date)


@lru_cache(maxsize=1)
def load():
    d = Data()
    _parse_baseline(d)
    _parse_bulletins(d)
    return d


def garage(garage_id):
    """Baseline row (plus name/city learnt from bulletins for garages added later), or None."""
    d = load()
    if garage_id in d.rows:
        return dict(d.rows[garage_id], garage_id=garage_id)
    if garage_id in d.names:
        n, c = d.names[garage_id]
        return {"garage_id": garage_id, "name": n, "city": c, "cashless": None, "network_since": ""}
    return None


def find(name_or_city):
    """All garages whose name or city contains the text (case-insensitive). Names repeat: use the ids."""
    d = load()
    q = name_or_city.strip().lower()
    out = {}
    for gid, r in d.rows.items():
        if q in r["name"].lower() or q in r["city"].lower():
            out[gid] = dict(r, garage_id=gid)
    for gid, (n, c) in d.names.items():
        if gid not in out and (q in n.lower() or q in c.lower()):
            out[gid] = {"garage_id": gid, "name": n, "city": c, "cashless": None, "network_since": ""}
    return sorted(out.values(), key=lambda r: r["garage_id"])


def events(garage_id):
    return list(load().events.get(garage_id, []))


def _since_baseline(s):
    m = re.match(r"(\d{4})-(\d{2})", s or "")
    return date(int(m.group(1)), int(m.group(2)), 1) if m else None


def status_on(garage_id, day):
    d = load()
    row, evs = d.rows.get(garage_id), events(garage_id)
    status_evs = [e for e in evs if e.status_after is not None]
    base = d.baseline_date
    info = garage(garage_id) or {"name": "", "city": ""}
    out = {"garage_id": garage_id, "name": info["name"], "city": info["city"], "cashless": None, "since": None,
           "source": d.baseline_file, "history": []}
    if row is None and not evs:
        return out

    if row is not None:
        state = row["cashless"]
        if base and day < base:   # undo the events after `day` that the baseline already reflects
            for e in reversed([e for e in status_evs if day < e.date <= base]):
                state = not e.status_after if e.kind != "join" else False
        for e in status_evs:      # events after the baseline are not in it
            if (base is None or e.date > base) and e.date <= day:
                state = e.status_after
        since, source = _since_baseline(row["network_since"]), d.baseline_file
    else:   # not on the baseline list: the bulletins that added it are the whole record
        state, since, source = None, None, ""
        for e in status_evs:
            if e.date <= day:
                state = e.status_after
    last = [e for e in status_evs if e.date <= day]
    if last and last[-1].status_after == state:   # the latest event explains the state: cite it
        since, source = last[-1].date, last[-1].source
    elif row is None:
        source = status_evs[0].source if status_evs else ""
    out.update(cashless=state, since=since if state else None, source=source)

    hist = []
    if row is not None and base:
        hist.append({"date": base, "event": f"baseline: {'cashless' if row['cashless'] else 'not cashless'}"
                     f" (network since {row['network_since']})", "source": d.baseline_file})
    for e in evs:
        if e.date <= day:
            note = f" (corrected from {e.corrected_from.isoformat()} by {e.corrected_by})" if e.corrected_from else ""
            hist.append({"date": e.date, "event": e.text.rstrip(".") + note, "source": e.source})
    out["history"] = sorted(hist, key=lambda h: h["date"])
    return out
