"""Stand-in corpus builder so retrieval can be developed and tested without app/ingest.

Produces chunks in the ingestion contract from the real text PDFs / MD / DOCX in data/documents.
Not used in production when `ingest.build.load_corpus` exists (see `load()`).
"""
import os
import re
import sys
import glob
import warnings

from config import DOCS_DIR

# (path prefix) -> (doc_type, version, authority, access, status)
_META = [
    ("01_", "wording", "4", 100, "all", "in_force", "2026-10-01"),
    ("02_", "wording", "3", 100, "all", "in_force", "2025-04-01"),
    ("15_", "wording", "5", 100, "all", "in_force", "2026-12-15"),
    ("03_", "addon", "2", 100, "all", "in_force", "2025-04-01"),
    ("04_", "sop", "2.3", 65, "staff", "in_force", "2026-11-04"),
    ("16_", "manual", "1.2", 70, "staff", "in_force", "2026-04-01"),
    ("08_", "faq", None, 20, "all", "in_force", "2026-03-12"),
    ("09_", "brochure", None, 10, "all", "in_force", None),
    ("05_", "guidelines", None, 60, "staff", "in_force", None),
    ("14_", "grievance_policy", None, 60, "all", "in_force", None),
    ("20_", "rate_card", None, 60, "staff", "in_force", "2027-01-01"),
    ("30_", "notice", None, 5, "all", "in_force", None),
    ("13_", "transcript", None, 30, "staff", "in_force", None),
]


def _card(rel, text):
    rel_n = rel.replace("\\", "/")
    base = os.path.basename(rel_n)
    card = dict(doc_type="other", owner="lanesure", status="in_force", version=None, doc_no=None,
                issued=None, effective_from=None, effective_to=None, region=None, cities=[],
                supersedes=None, withdraws=None, access="all", authority=30, readable=True,
                default_excluded=False, flags=[], quarantined=False)
    if rel_n.startswith("10_Circulars/"):
        m = re.search(r"Circular\s+(LS/CL/\d+/\d+)", text)
        card.update(doc_type="circular", authority=85, access="staff", doc_no=m.group(1) if m else None)
        d = re.search(r"Date:\s*(\d+ \w+ \d{4})", text)
        if d:
            from datetime import datetime
            iso = datetime.strptime(d.group(1), "%d %B %Y").date().isoformat()
            card.update(issued=iso, effective_from=iso)
    elif rel_n.startswith("11_Weekly_Bulletins/"):
        card.update(doc_type="bulletin", authority=40, access="staff", issued=base[9:19], effective_from=base[9:19])
    elif rel_n.startswith("21_Other_Insurers/"):
        card.update(doc_type="other_insurer", owner="other", authority=0, default_excluded=True)
    elif rel_n.startswith("_archive/"):
        card.update(doc_type="archive", status="archived", authority=0, default_excluded=True)
        if "DRAFT" in base:
            card["status"] = "draft"
    elif rel_n.startswith("29_Regional_Memos/"):
        card.update(doc_type="regional_memo", authority=50, access="staff", region="North-2")
    else:
        for pre, dt, ver, auth, acc, st, eff in _META:
            if base.startswith(pre):
                card.update(doc_type=dt, version=ver, authority=auth, access=acc, status=st, effective_from=eff)
                break
    if len(text.strip()) < 30:
        card["readable"] = False
    return card


def _pdf_text(path):
    warnings.filterwarnings("ignore")
    import pymupdf
    d = pymupdf.open(path)
    pages = [p.get_text() for p in d]
    return pages


_CLAUSE = re.compile(r"^([A-Z]\d{1,2}[A-Z]?)$")
_SECT = re.compile(r"^(\d{1,2}\.\d{1,2})$")
_NOISE = re.compile(r"^(LaneSure General Insurance Limited|Policy wording LS-.*|Add-on wording LS-.*|Fictional document.*|Page \d+ of \d+)$")


def _split_lines(lines, pat):
    """Split a line list into (locator, text) at lines matching pat (the line is the locator)."""
    out, cur, buf = [], None, []
    for ln in lines:
        s = ln.strip()
        if not s or _NOISE.match(s):
            continue
        m = pat.match(s)
        if m:
            if cur:
                out.append((cur, " ".join(buf)))
            cur, buf = m.group(1), []
        elif cur:
            buf.append(s)
    if cur:
        out.append((cur, " ".join(buf)))
    return out


def _chunks_for(path, rel):
    rel_n = rel.replace("\\", "/")
    ext = os.path.splitext(path)[1].lower()
    parts = []  # (locator, text)
    title = os.path.splitext(os.path.basename(path))[0].replace("_", " ")
    if ext == ".pdf":
        pages = _pdf_text(path)
        full = "\n".join(pages)
        lines = full.splitlines()
        head = next((l.strip() for l in lines if l.strip()), "")
        if re.match(r"^(0[123]_|15_)", os.path.basename(path)):
            parts = _split_lines(lines, _CLAUSE)
            # schedules as their own chunks
            for m in re.finditer(r"(Schedule [A-C]:.*?)(?=Schedule [A-C]:|LaneSure General|\Z)", full, re.S):
                t = " ".join(m.group(1).split())
                parts.append((t.split(":")[0], t))
        elif os.path.basename(path).startswith("16_"):
            parts = _split_lines(lines, _SECT)
        else:
            parts = [("p1" if len(pages) == 1 else f"p{i+1}", " ".join(p.split())) for i, p in enumerate(pages)]
        text_all = full
    elif ext == ".md":
        text_all = open(path, encoding="utf-8").read()
        if rel_n.startswith("08_"):
            for m in re.finditer(r"\*\*(.+?)\*\*\n(.+?)(?=\n\n|\Z)", text_all, re.S):
                parts.append((m.group(1).strip(), m.group(2).strip()))
        elif rel_n.startswith("13_"):
            for m in re.finditer(r"^## (.+?)\n(.*?)(?=^## |\Z)", text_all, re.S | re.M):
                parts.append((m.group(1).split(":")[0].strip(), m.group(2).strip()))
        else:
            parts = [(os.path.basename(path)[:-3], " ".join(text_all.split()))]
    elif ext == ".docx":
        import docx
        d = docx.Document(path)
        text_all = "\n".join(p.text for p in d.paragraphs)
        cur, buf = None, []
        for p in d.paragraphs:
            if p.style.name.startswith("Heading"):
                if cur:
                    parts.append((cur, " ".join(buf)))
                m = re.match(r"(\d+)\.\s*(.*)", p.text)
                cur, buf = (m.group(1) if m else p.text), [p.text]
            elif p.text.strip():
                buf.append(p.text.strip())
        if cur:
            parts.append((cur, " ".join(buf)))
    else:
        return []
    if not parts:
        parts = [("doc", " ".join(text_all.split()))]
    card = _card(rel_n, text_all)
    out = []
    for i, (loc, text) in enumerate(parts):
        out.append(dict(id=f"{rel_n}#{loc}#{i}", file=os.path.basename(path), rel=rel_n, locator=str(loc),
                        text=text, title=title, card=dict(card)))
    return out


def build_fixture(root=None, only_text=True):
    root = root or DOCS_DIR
    chunks = []
    for p in sorted(glob.glob(os.path.join(root, "**", "*"), recursive=True)):
        if not os.path.isfile(p) or os.path.splitext(p)[1].lower() not in (".pdf", ".md", ".docx"):
            continue
        rel = os.path.relpath(p, root)
        try:
            chunks += _chunks_for(p, rel)
        except Exception as e:  # damaged/protected files are simply skipped in the fixture
            print(f"fixture: skip {rel}: {e}", file=sys.stderr)
    return chunks


def load():
    """Real corpus if the ingestion module exists, else the fixture. Returns chunks."""
    try:
        from ingest import build
        chunks, _report = build.load_corpus()
        return chunks
    except Exception as e:
        print(f"retrieval: ingest.build unavailable ({type(e).__name__}); using fixture corpus", file=sys.stderr)
        return build_fixture()
