"""Clause-aware chunking. Splits on structure (clause ids, section numbers, schedules, annexures, endorsements,
headings, rows) rather than size. Short clauses stay as their own chunk so a citation like "clause C4A" or
"section 4.6" points at exactly that text; only over-long pieces are split (on sentence/line boundaries)."""
import re

MAX_CHARS = 1200
MIN_CHARS = 300
ROW_MAX = {"sheet": 700, "csv": 1200}

CLAUSE = re.compile(r"^([A-Z]\d{1,2}[A-Z]?)$")                      # A1, C4A, N3, K1, P2
SECTION_ID = re.compile(r"^(\d{1,2}\.\d{1,2}(?:\.\d{1,2})?)$")     # 7.3, 12.1
HEADING_NUM = re.compile(r"^(\d{1,2})\.\s+([A-Z].*)$")             # "4. Survey" / "1. Heads of ..."
DOC_HEAD = re.compile(r"^(Schedule|Annexure) ([A-Z])\s*(?:[:.].{0,70})?$")
PART = re.compile(r"^Part [A-Z]\.")
SITUATION = re.compile(r"^Situation [A-Z]$")
FOOTER = re.compile(r"^(Page \d+ of \d+|LaneSure General Insurance Limited|Policy wording LS-.*|Policy LS-.*|"
                    r".*Fictional document created.*|.*is not a real company\.?)$")
VALUE = re.compile(r"^(Nil|\d+%|₹[\d,]+|By vehicle age.*)$")


def clean(s):
    return re.sub(r"[ \t\u00a0]+", " ", s).strip()


def _strip_footer(lines):
    while lines and (not lines[-1].strip() or FOOTER.match(lines[-1].strip())):
        lines.pop()
    return lines


def _render(lines):
    """Join wrapped lines; label/value pairs (schedule tables) become 'label: value' lines."""
    pairs, i, out = 0, 0, []
    while i < len(lines):
        if i + 1 < len(lines) and VALUE.match(lines[i + 1]) and not VALUE.match(lines[i]):
            out.append(f"{lines[i]}: {lines[i + 1]}")
            pairs += 1
            i += 2
        else:
            out.append(lines[i])
            i += 1
    return "\n".join(out) if pairs >= 2 else " ".join(lines)


def split_text(text, limit=MAX_CHARS):
    """Split over-long text on line, then sentence boundaries."""
    if len(text) <= limit + 200:
        return [text]
    units = text.split("\n") if "\n" in text else re.split(r"(?<=[.!?])\s+", text)
    out, cur = [], ""
    for u in units:
        if cur and len(cur) + len(u) + 1 > limit:
            out.append(cur)
            cur = u
        else:
            cur = f"{cur}\n{u}" if cur and "\n" in text else (f"{cur} {u}".strip() if cur else u)
    if cur:
        out.append(cur)
    return out


def _piece(locator, lines, status=None, eff=None):
    return {"locator": locator, "lines": lines, "status": status, "eff": eff}


def _endorsements(lines):
    """Annexure C register: records start at 'E-NN'; the last date + status end each one."""
    joined, i = [], 0
    while i < len(lines):
        if lines[i] == "E-" and i + 1 < len(lines) and lines[i + 1].isdigit():
            joined.append("E-" + lines[i + 1])
            i += 2
        else:
            joined.append(lines[i])
            i += 1
    intro, recs, cur = [], [], None
    for ln in joined:
        if re.fullmatch(r"E-\d+", ln):
            cur = [ln]
            recs.append(cur)
        elif cur is not None:
            cur.append(ln)
        else:
            intro.append(ln)
    out = []
    intro = [l for l in intro if l not in ("No.", "Amends", "Change", "Effective", "Status")]
    if intro:
        out.append(_piece("Annexure C", intro))
    for r in recs:
        eid, rest = r[0], r[1:]
        if rest and rest[0] == "Annexure" and len(rest) > 1:
            amends, rest = "Annexure " + rest[1], rest[2:]
        else:
            amends, rest = (rest[0] if rest else "?"), rest[1:]
        body = " ".join(rest)
        m = re.match(r"^(?P<change>.*?)\s+(?P<eff>\d{1,2} [A-Z][a-z]+ \d{4})\s+(?P<status>(Approved|Proposed|Withdrawn).*)$", body)
        if m:
            change, eff, status = m.group("change"), m.group("eff"), m.group("status")
        else:
            change, eff, status = body, "", ""
        st = ("in_force" if status.startswith("Approved") else "proposed" if status.startswith("Proposed")
              else "withdrawn" if status.startswith("Withdrawn") else None)
        text = f"Endorsement {eid} amends manual section {amends}: {change}. Effective {eff}. Status: {status}."
        out.append(_piece(f"Annexure C, {eid}", [text], status=st, eff=eff))
    return out


def _pdf_pieces(blocks):
    """Structure-aware split of page blocks into pieces."""
    lines = []   # (text, page)
    for b in blocks:
        m = re.search(r"\d+", b["locator"] or "")
        page = int(m.group()) if m else 1
        pl = [l.strip() for l in b["text"].splitlines()]
        for l in _strip_footer(pl):
            lines.append((l, page))
    # contents tables in a manual are junk: skip from 'Contents' to the first numbered heading
    flat = [l for l, _ in lines]
    ids_alone = sum(1 for l in flat if SECTION_ID.match(l))
    manual_mode = ids_alone >= 3
    pieces, loc, buf, parent = [], None, [], None
    first_page = lines[0][1] if lines else 1
    skipping = False
    in_c = False

    def flush():
        nonlocal buf
        if buf:
            pieces.append(_piece(loc or f"page {first_page}", buf))
        buf = []

    i, n = 0, len(lines)
    while i < n:
        s, page = lines[i]
        if not s:
            i += 1
            continue
        if s == "Contents":
            skipping = True
            i += 1
            continue
        if skipping:
            if HEADING_NUM.match(s) and i + 1 < n:
                skipping = False
            else:
                i += 1
                continue
        if in_c and not DOC_HEAD.match(s):
            buf.append(s)
            i += 1
            continue
        if CLAUSE.match(s):
            flush()
            loc, parent = f"clause {s}", None
            i += 1
            continue
        if manual_mode and SECTION_ID.match(s):
            flush()
            loc = f"section {s}"
            i += 1
            continue
        d = DOC_HEAD.match(s)
        if d:
            flush()
            loc = f"{d.group(1)} {d.group(2)}"
            parent = loc if d.group(1) == "Annexure" else None
            in_c = loc == "Annexure C"
            buf = [s]
            i += 1
            continue
        if parent and SITUATION.match(s):
            flush()
            loc = f"{parent}, {s}"
            buf = [s]
            i += 1
            continue
        if PART.match(s):
            flush()
            loc, parent = None, None
            buf = []
            first_page = page
            i += 1
            continue
        h = HEADING_NUM.match(s)
        if h and manual_mode and len(s) < 70:
            flush()
            loc, parent = f"section {h.group(1)}", None
            buf = [s]
            i += 1
            continue
        if h and not manual_mode:
            flush()
            loc = f"para {h.group(1)}"
            buf = [s]
            i += 1
            continue
        buf.append(s)
        i += 1
    flush()
    out = []
    for p in pieces:
        if p["locator"] == "Annexure C" and any(re.fullmatch(r"E-\d+|E-", l) for l in p["lines"]):
            out.extend(_endorsements(p["lines"]))
        else:
            out.append(p)
    # a heading-only piece ("4. Survey" with ids following) carries no body: drop it
    final = []
    for p in out:
        body = [l for l in p["lines"] if not (p["locator"].startswith("section") and HEADING_NUM.match(l)
                                              and len(p["lines"]) == 1)]
        if body and sum(len(l) for l in body) >= 12:
            final.append(p)
    return final


def _rows(blocks, sheet_mode):
    out, group, size = [], [], 0
    kind = "sheet" if sheet_mode else "csv"
    lim = ROW_MAX[kind]
    data_rows = [b for b in blocks]
    whole = sheet_mode and len(data_rows) <= 12 and sum(len(b["text"]) for b in data_rows) <= MAX_CHARS

    def emit():
        nonlocal group, size
        if not group:
            return
        a, z = group[0]["row"], group[-1]["row"]
        rng = f"row {a}" if a == z else f"rows {a}-{z}"
        loc = f"sheet {group[0]['sheet']}, {rng}" if sheet_mode else rng
        out.append(_piece(loc, [b["text"] for b in group], status="archived" if group[0]["status"] == "superseded" else None))
        group, size = [], 0

    for b in blocks:
        if group and (not whole and size + len(b["text"]) > lim or b["sheet"] != group[0]["sheet"]
                      or b["status"] != group[0]["status"]):
            emit()
        group.append(b)
        size += len(b["text"]) + 1
    emit()
    return out


def chunk_blocks(blocks, rel=""):
    """Return pieces [{"locator","text","status","eff"}] for one file's (already screened) blocks."""
    pieces = []
    by_kind = {}
    for b in blocks:
        by_kind.setdefault(b["kind"], []).append(b)
    if "page" in by_kind:
        pieces += _pdf_pieces(by_kind["page"])
    if "para" in by_kind:   # docx: one chunk per section
        cur_loc, cur = None, []
        for b in by_kind["para"]:
            if b["locator"] == "title":
                pieces.append(_piece("title", [b["text"]]))
                continue
            if b["locator"] != cur_loc and cur:
                pieces.append(_piece(cur_loc, cur))
                cur = []
            cur_loc = b["locator"]
            cur.append(b["text"])
        if cur:
            pieces.append(_piece(cur_loc, cur))
        for p in pieces:
            p["joiner"] = "\n"
    if "row" in by_kind:
        pieces += _rows(by_kind["row"], by_kind["row"][0]["sheet"] is not None)
        for p in pieces:
            p.setdefault("joiner", "\n")
    for b in by_kind.get("unit", []):
        if b["locator"] == "title":
            continue
        pieces.append(dict(_piece(b["locator"], [b["text"]]), joiner="\n"))
    if "seg" in by_kind:
        cur, loc = [], None
        for b in by_kind["seg"]:
            if cur and sum(len(x) for x in cur) + len(b["text"]) > MAX_CHARS:
                pieces.append(dict(_piece(loc, cur), joiner="\n"))
                cur, loc = [], None
            loc = loc or b["locator"]
            cur.append(f"{b['locator']} {b['text']}")
        if cur:
            pieces.append(dict(_piece(loc, cur), joiner="\n"))
    for b in by_kind.get("proposal", []):
        pieces.append(dict(_piece(b["locator"], [b["text"]], status=b["status"]), joiner="\n"))
    final = []
    for p in pieces:
        text = p.get("joiner", None)
        body = _render(p["lines"]) if text is None else "\n".join(p["lines"])
        body = clean(body) if "\n" not in body else "\n".join(clean(x) for x in body.split("\n"))
        if not body:
            continue
        for part in split_text(body):
            final.append({"locator": p["locator"], "text": part, "status": p["status"], "eff": p["eff"]})
    return final
