"""Rate facts: approval limits, labour rates, depreciation (including the rate-card addendum that is only an image).

Everything is read from files under DATA_DIR/documents; no value is hard-coded.
"""
import glob
import hashlib
import json
import os
import re
import sqlite3
import zipfile
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache

import openpyxl
import pymupdf
from lxml import etree

from config import CACHE_DIR, DB_PATH, DOCS_DIR
from facts import wordings

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
RUPEES = r"(?:₹|Rs\.?|INR)\s*([\d,]+)"


def _rupees(s):
    return int(re.sub(r"[^\d]", "", s))


def _find(pattern):
    hits = sorted(glob.glob(os.path.join(DOCS_DIR, pattern)))
    return hits[0] if hits else None


# ---------------------------------------------------------------- approval limits

def _role_order(rows):
    return sorted(rows, key=lambda r: (r[1] is None, r[1] or 0))


@lru_cache(maxsize=1)
def _approval_table():
    path = _find("*Rate_Tables*.xlsx")
    wb = openpyxl.load_workbook(path, data_only=True)
    sheet = next(n for n in wb.sheetnames if "approval" in n.lower())
    rows = []
    for role, cap, *_ in list(wb[sheet].iter_rows(values_only=True))[1:]:
        if not role:
            continue
        rows.append((str(role).strip(), None if isinstance(cap, str) and not re.search(r"\d", cap) or cap is None
                     else _rupees(str(cap))))
    return _role_order(rows), f"{os.path.basename(path)}, sheet {sheet}"


def approval_limits():
    """[(role, cap rupees or None for no limit)] smallest authority first."""
    return list(_approval_table()[0])


def approval_source():
    return _approval_table()[1]


def sop_paragraphs(path=None):
    """Issued text of the SOP: tracked deletions still count, tracked insertions are proposals and are left out."""
    path = path or _find("04_Claims_Desk_SOP*.docx") or _find("*Claims_Desk_SOP*.docx")
    root = etree.fromstring(zipfile.ZipFile(path).read("word/document.xml"))
    out = []
    for p in root.iter(W + "p"):
        parts = []
        for t in p.iter(W + "t", W + "delText"):
            if any(a.tag == W + "ins" for a in t.iterancestors()):
                continue
            parts.append(t.text or "")
        s = "".join(parts).strip()
        if s:
            out.append(s)
    return out


def sop_approval_limits():
    """Limits as the SOP's approval section states them: [(role, cap or None)]."""
    paras = sop_paragraphs()
    start = next((i for i, p in enumerate(paras) if re.match(r"\d+\.\s*Approval", p)), None)
    if start is None:
        return []
    rows = []
    for p in paras[start + 1:]:
        if re.match(r"\d+\.\s", p):
            break
        m = re.match(r"An? ([A-Z][\w ]+?) approves (?:a payable amount )?up to " + RUPEES, p)
        if m:
            rows.append((m.group(1), _rupees(m.group(2))))
        elif re.match(r"The ([A-Z][\w ]+?) approves anything above", p):
            rows.append((re.match(r"The ([A-Z][\w ]+?) approves", p).group(1), None))
    return _role_order(rows)


def approval_limits_check():
    """Rate table vs SOP section 5: {"agree": bool, "table": ..., "sop": ..., "source", "differences": [...]}."""
    table, sop = approval_limits(), sop_approval_limits()
    diff = [f"{r}: table {dict(table).get(r, 'absent')} vs SOP {dict(sop).get(r, 'absent')}"
            for r in {x[0] for x in table} | {x[0] for x in sop} if dict(table).get(r, "absent") != dict(sop).get(r, "absent")]
    return {"agree": not diff, "table": table, "sop": sop, "source": approval_source(), "differences": diff}


# ---------------------------------------------------------------- labour rates

def _tier_of_garage(garage_id):
    """(tier int, source) from the claims database, else from the manual's Annexure E by the garage's city."""
    try:
        c = sqlite3.connect("file:" + DB_PATH.replace("\\", "/") + "?mode=ro", uri=True)
        try:
            row = c.execute("select city, city_tier from garages where garage_id=?", (garage_id,)).fetchone()
        finally:
            c.close()
        if row and row[1] is not None:
            return int(row[1]), "lanesure_claims.db, table garages"
        city = row[0] if row else None
    except sqlite3.Error:
        city = None
    if city is None:
        from facts import garages
        g = garages.garage(garage_id)
        city = g["city"] if g else None
    if city:
        tier = _annexure_e_tiers().get(city.lower())
        if tier:
            return tier, "16_Motor_Claims_Manual_2026.pdf, Annexure E"
    return None, ""


@lru_cache(maxsize=1)
def _annexure_e_tiers():
    path = _find("16_Motor_Claims_Manual*.pdf")
    if not path:
        return {}
    text = "\n".join(p.get_text() for p in pymupdf.open(path))
    i = text.rfind("Annexure E:")
    seg = text[i:text.find("Part\n", i)]
    lines = [l.strip() for l in seg.splitlines() if l.strip()]
    return {lines[k].lower(): int(lines[k + 1]) for k in range(len(lines) - 1) if re.fullmatch(r"[1-3]", lines[k + 1])
            and not lines[k].isdigit()}


def _round_half_up(x):
    return int(Decimal(str(x)).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _eval_formula(f, base, mult_cells):
    """The card's formulas are =ROUND(C2*Multipliers!$B$n,0): evaluate that shape, anything else is refused."""
    m = re.fullmatch(r"=ROUND\(\s*[A-Z]+\d+\s*\*\s*Multipliers!\$?B\$?(\d+)\s*,\s*0\s*\)", f.replace(" ", ""), re.I) or \
        re.fullmatch(r"=ROUND\(\s*[A-Z]+\d+\s*\*\s*Multipliers!\$?B\$?(\d+)\s*,\s*0\s*\)", f, re.I)
    if not m:
        raise ValueError(f"unsupported labour-card formula {f}")
    return _round_half_up(Decimal(str(base)) * Decimal(str(mult_cells[int(m.group(1))])))


@lru_cache(maxsize=1)
def _labour_card():
    path = _find("*Labour_Rate_Card*.xlsx")
    vals, forms = openpyxl.load_workbook(path, data_only=True), openpyxl.load_workbook(path, data_only=False)
    live = [n for n in forms.sheetnames if "rates" in n.lower() and "supersed" not in n.lower()]
    mult_sheet = next(n for n in forms.sheetnames if "multipl" in n.lower())
    mult = {}  # row number -> multiplier, and tier -> multiplier
    tier_mult = {}
    for r, row in enumerate(vals[mult_sheet].iter_rows(values_only=True), start=1):
        if row[0] and isinstance(row[1], (int, float)):
            mult[r] = row[1]
            tier_mult[int(re.search(r"\d+", str(row[0])).group())] = row[1]
    return {"path": path, "vals": vals, "forms": forms, "sheet": live[0], "mult_sheet": mult_sheet, "mult": mult,
            "tier_mult": tier_mult}


def labour_rate(operation, garage_id):
    """2026 base rate x multiplier for the garage's city tier (Motor Claims Manual 12.2).

    Returns {"amount", "operation", "unit", "tier", "base", "multiplier", "garage_id", "sources", "note"} or None.
    The superseded 2025 sheet (very hidden in the workbook) is ignored.
    """
    card = _labour_card()
    tier, tier_src = _tier_of_garage(garage_id)
    if tier is None:
        return None
    fws, vws = card["forms"][card["sheet"]], card["vals"][card["sheet"]]
    q = operation.strip().lower()
    hdr = [str(c.value or "").lower() for c in fws[1]]
    base_col = next(i for i, h in enumerate(hdr) if "base" in h)
    tier_col = next(i for i, h in enumerate(hdr) if re.search(rf"tier\s*{tier}\b", h))
    row = None
    for r in range(2, fws.max_row + 1):
        name = str(fws.cell(r, 1).value or "").lower()
        if name and (q == name or q in name or name in q):
            row = r
            break
    if row is None:
        return None
    base = fws.cell(row, base_col + 1).value
    cached = vws.cell(row, tier_col + 1).value
    formula = fws.cell(row, tier_col + 1).value
    mult = card["tier_mult"][tier]
    if cached is not None:
        amount = _round_half_up(cached)
    elif isinstance(formula, str) and formula.startswith("="):
        amount = _eval_formula(formula, base, card["mult"])
    else:
        amount = _round_half_up(Decimal(str(base)) * Decimal(str(mult)))
    fname = os.path.basename(card["path"])
    return {"amount": amount, "operation": fws.cell(row, 1).value, "unit": fws.cell(row, 2).value, "tier": tier,
            "base": base, "multiplier": mult, "garage_id": garage_id,
            "sources": [f"{fname}, sheet {card['sheet']}", f"{fname}, sheet {card['mult_sheet']} (hidden)", tier_src],
            "note": "base rate x tier multiplier; tier cells have no cached value, evaluated from the formula"
            if cached is None else "cached value from the workbook"}


# ---------------------------------------------------------------- depreciation

GROUPS = {"plastic": "plastic", "rubber": "plastic", "nylon": "plastic", "tyre": "tyre", "tube": "tyre",
          "battery": "tyre", "fibreglass": "fibreglass", "glass": "glass", "metal": "metal"}


def _addendum():
    """(path, effective_from date) of the rate-card addendum, from its text."""
    path = _find("*Rate_Card_Addendum*.pdf")
    if not path:
        return None, None
    text = "\n".join(p.get_text() for p in pymupdf.open(path))
    m = re.search(r"start on or after (" + r"\d{1,2} \w+ \d{4})", text)
    return path, (datetime.strptime(m.group(1), "%d %B %Y").date() if m else None)


def _file_hash(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def _parse_table(text):
    """Lines 'label | rate' or alternating label / rate lines -> {"plastic": .35, ..., "metal": [(upper months|None, rate)]}."""
    lines = [l.strip(" |*") for l in text.splitlines() if l.strip(" |*")]
    pairs = []
    for i, l in enumerate(lines):
        m = re.match(r"(.+?)\s*[|:\t]\s*(Nil|\d+\s*%)$", l, re.I)
        if m:
            pairs.append((m.group(1), m.group(2)))
        elif i + 1 < len(lines) and re.fullmatch(r"Nil|\d+\s*%", lines[i + 1], re.I) and not re.fullmatch(r"Nil|\d+\s*%", l, re.I):
            pairs.append((l, lines[i + 1]))
    table = {"metal": []}
    for label, val in pairs:
        low, rate = label.lower(), (0.0 if val.lower() == "nil" else float(val.rstrip("% ")) / 100)
        if "plastic" in low:
            table["plastic"] = rate
        elif "tyre" in low:
            table["tyre"] = rate
        elif "fibreglass" in low:
            table["fibreglass"] = rate
        elif "glass" in low:
            table["glass"] = rate
        elif "metal" in low:
            nums = re.findall(r"(\d+)\s*(months?|years?)", low)
            if "above" in low or "exceeding" in low and "not exceeding" not in low:
                table["metal"].append((None, rate))
            elif nums:
                n, unit = nums[-1]
                table["metal"].append((int(n) * (12 if unit.startswith("year") else 1), rate))
    return table if len(table) > 1 or table["metal"] else None


def _addendum_table(path):
    """The addendum's table: text layer, else the ingestion cache, else a vision model on the rendered page."""
    h = _file_hash(path)
    text = "\n".join(p.get_text() for p in pymupdf.open(path))
    t = _parse_table(text)
    if t and "plastic" in t:
        return t, "text layer", None
    cache = os.path.join(CACHE_DIR, "extract", h + ".json")
    if os.path.exists(cache):
        try:
            blocks = json.load(open(cache, encoding="utf-8"))
            blocks = blocks.get("blocks", blocks) if isinstance(blocks, dict) else blocks
            t = _parse_table("\n".join(b.get("text", "") for b in blocks if isinstance(b, dict)))
            if t and "plastic" in t:
                return t, "ingestion cache", None
        except (ValueError, OSError):
            pass
    try:
        import llm
    except Exception as e:  # openai missing or no config
        return None, "", f"vision unavailable ({type(e).__name__})"
    png = os.path.join(CACHE_DIR, "render", h + ".png")
    os.makedirs(os.path.dirname(png), exist_ok=True)
    if not os.path.exists(png):
        pymupdf.open(path)[0].get_pixmap(dpi=150).save(png)
    prompt = ("Transcribe the depreciation table in this image. Output one line per row as: part group | rate "
              "(for example 'Metal parts, 1 to 2 years | 10%'). Output only the rows.")
    out = llm.vision(png, prompt, h)
    if not out:
        return None, "", "the rates are only in an image and no vision model is configured (set VISION_CHAIN keys) or cached"
    t = _parse_table(out)
    return (t, "vision model on the rendered table image", None) if t and "plastic" in t else (None, "", "vision output could not be parsed")


def depreciation_rate(material, start_date, age_months=None):
    """Depreciation rate for a material group on a policy starting `start_date`.

    Returns {"rate": float|None, "version", "source", "reason"}. Policies starting on or after the addendum's effective
    date use its table (read from the image); earlier ones use the wording in force on their start date.
    """
    group = GROUPS.get(material.strip().lower(), material.strip().lower())
    path, eff = _addendum()
    if path and eff and start_date >= eff:
        table, how, why = _addendum_table(path)
        src = os.path.basename(path) + f" ({how})"
        if table is None:
            return {"rate": None, "version": "addendum", "source": os.path.basename(path), "reason": why}
        if group == "metal":
            if age_months is None:
                return {"rate": None, "version": "addendum", "source": src, "reason": "metal depends on vehicle age: pass age_months"}
            for upper, rate in table["metal"]:
                if upper is not None and age_months <= upper:
                    return {"rate": rate, "version": "addendum", "source": src, "reason": ""}
            rest = [r for u, r in table["metal"] if u is None]
            return {"rate": rest[0] if rest else None, "version": "addendum", "source": src, "reason": ""}
        return {"rate": table.get(group), "version": "addendum", "source": src,
                "reason": "" if group in table else f"no row for {group}"}
    w = wordings.wording_for(start_date)
    src = f"{w.file}, Schedule A"
    if group == "metal":
        if age_months is None:
            return {"rate": None, "version": w.version, "source": src, "reason": "metal depends on vehicle age: pass age_months"}
        return {"rate": w.metal_rate(age_months), "version": w.version, "source": src, "reason": ""}
    return {"rate": w.part_rates.get(group), "version": w.version, "source": src,
            "reason": "" if group in w.part_rates else f"no row for {group}"}
