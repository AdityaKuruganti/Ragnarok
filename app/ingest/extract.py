"""One reader per file type. Each returns {"blocks": [...], "read_method", "readable", "flags", "ocr_confidence", "access"}.

A block is {"text", "locator", "kind", "status", "sheet", "row"}; kind is one of page | para | row | unit | seg | proposal.
Results are cached as JSON by the file's SHA-256, so OCR, vision and Whisper calls are never repeated.
Everything read here is data: text that addresses an AI is detected later (build.py), never obeyed.
"""
import csv
import hashlib
import io
import json
import os
import re
import tempfile
import zipfile

import pymupdf

from config import CACHE_DIR

EXTRACT_DIR = os.path.join(CACHE_DIR, "extract")
VISION_PROMPT = (
    "Transcribe this image faithfully, line by line, exactly as written. Mark any struck-through or crossed-out "
    "value as [struck: value] and give the corrected value written beside it. Keep every date, time, number and "
    "unit exactly as written. Do not summarise, correct or add anything. If the image cannot be read, reply with "
    "the single word UNREADABLE."
)
OCR_MIN_CONF = 60.0
_BOILER = re.compile(r"Fictional document created for the RAGnar", re.I)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for part in iter(lambda: f.read(1 << 20), b""):
            h.update(part)
    return h.hexdigest()


def _result(blocks=None, method="none", readable=False, flags=None, conf=None, access=None):
    return {"blocks": blocks or [], "read_method": method, "readable": readable, "flags": flags or [],
            "ocr_confidence": conf, "access": access}


def _block(text, locator=None, kind="unit", status=None, sheet=None, row=None):
    return {"text": text, "locator": locator, "kind": kind, "status": status, "sheet": sheet, "row": row}


# ---- OCR / vision helpers ------------------------------------------------------------------------------------

def ocr_available():
    try:
        import pytesseract
        pytesseract.get_tesseract_version()
        return True
    except Exception:
        return False


def _ocr(image):
    """Return (text, mean word confidence) or (None, None) when Tesseract is missing."""
    try:
        import pytesseract
        data = pytesseract.image_to_data(image, output_type=pytesseract.Output.DICT)
        confs = [float(c) for c, w in zip(data["conf"], data["text"]) if w.strip() and float(c) >= 0]
        text = pytesseract.image_to_string(image)
        return text.strip(), (round(sum(confs) / len(confs), 1) if confs else 0.0)
    except Exception:
        return None, None


def _vision_text(path, file_hash):
    import llm
    try:
        out = llm.vision(path, VISION_PROMPT, file_hash)
    except Exception:
        out = None
    if not out or "UNREADABLE" in out.upper() or len(out.strip()) < 25:
        return None
    return out.strip()


def _read_scanned_page(page, sha, n, flags, vision_only=False):
    """OCR a page with no text layer; fall back to a vision model. Returns (text, method, confidence)."""
    from PIL import Image
    pix = page.get_pixmap(dpi=300)
    img = Image.open(io.BytesIO(pix.tobytes("png")))
    text, conf = (None, None) if vision_only else _ocr(img)
    if text and conf is not None and conf >= OCR_MIN_CONF and len(text) > 20:
        return text, "ocr", conf
    tmp = os.path.join(tempfile.gettempdir(), f"ragnarok_{sha[:12]}_p{n}.png")
    try:
        pix2 = page.get_pixmap(dpi=150)
        pix2.save(tmp)
        v = _vision_text(tmp, f"{sha}:p{n}")
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    if v:
        return v, "vision", conf
    flags.append(f"page {n}: not readable (OCR confidence {conf if conf is not None else 'n/a - no OCR engine'}, no vision result)")
    return None, None, conf


# ---- PDF -----------------------------------------------------------------------------------------------------

def _open_pdf(path, sha, flags):
    """Open a PDF, repairing it with pikepdf if it is damaged. Returns doc, or None."""
    try:
        return pymupdf.open(path)
    except Exception:
        pass
    try:
        import pikepdf
        os.makedirs(os.path.join(CACHE_DIR, "repaired"), exist_ok=True)
        out = os.path.join(CACHE_DIR, "repaired", sha[:16] + ".pdf")
        with pikepdf.open(path) as pdf:
            pdf.save(out)
        doc = pymupdf.open(out)
        flags.append("damaged PDF repaired; text may be partly corrupted, verify before relying on it")
        return doc
    except Exception as e:
        flags.append(f"damaged PDF, could not be repaired ({type(e).__name__})")
        return None


def read_pdf(path, sha):
    flags = []
    doc = _open_pdf(path, sha, flags)
    if doc is None:
        return _result(flags=flags)
    if doc.needs_pass:
        for pw in [p for p in os.environ.get("PDF_PASSWORDS", "").split(",") if p]:
            if doc.authenticate(pw.strip()):
                flags.append("password-protected, opened with a configured password")
                break
        else:
            return _result(flags=["password-protected"], access="manager")
    blocks, methods, confs = [], set(), []
    scanned_name = "_scanned" in os.path.basename(path).lower()
    for n, page in enumerate(doc, 1):
        embedded = page.get_text().strip()
        scan = scanned_name or _is_full_page_image(page)
        if scan:
            # a scan's embedded text layer is a prior OCR pass and may be wrong: read the page image afresh
            fresh, fmethod, conf = _read_scanned_page(page, sha, n, [])
            if conf is not None:
                confs.append(conf)
            if fresh:
                if embedded and _nums(embedded) != _nums(fresh):
                    diff = sorted(_nums(embedded) ^ _nums(fresh))
                    flags.append(f"embedded OCR disagrees with page image: {', '.join(diff)[:120]}")
                text, method = fresh, fmethod
            elif len(embedded) >= 15:
                text, method = embedded, "embedded_ocr_unverified"
                if "text layer from a prior OCR pass, not verified" not in flags:
                    flags.append("text layer from a prior OCR pass, not verified")
            else:
                text, method = None, None
                flags.append(f"page {n}: not readable (no OCR/vision result, no text layer)")
        elif len(embedded) < 15:
            text, method, conf = _read_scanned_page(page, sha, n, flags)
            if conf is not None:
                confs.append(conf)
        else:
            text, method = _fix_glyph_offset(embedded), "text"
            if text != embedded and "font encoding decoded (glyph offset)" not in flags:
                flags.append("font encoding decoded (glyph offset)")
            if _image_share(page) > 0.15:
                # a table or figure embedded as an image is invisible to the text layer: read the rendered page too
                img_text, _m, _c = _read_scanned_page(page, sha, n, [], vision_only=True)
                if img_text:
                    text = text + "\n\n[Content of the image on this page, read by vision]\n" + img_text
                    flags.append(f"page {n}: embedded image read by vision")
        if text:
            methods.add(method)
            blocks.append(_block(text, f"page {n}", "page"))
    order = ("vision", "ocr", "embedded_ocr_unverified", "text")
    method = "none" if not methods else ("repaired" if any(f.startswith("damaged PDF repaired") for f in flags) and methods == {"text"}
                                         else next(m for m in order if m in methods))
    return _result(blocks, method, bool(blocks), flags, round(sum(confs) / len(confs), 1) if confs else None)


def _fix_glyph_offset(text):
    """Some damaged PDFs expose raw glyph ids (character code minus 29, two bytes). Decode when that yields words."""
    if text.count("\x00") < 10:
        return text
    raw = text.replace("\x00", "")
    fixed = "".join(c if c in "\n\r" else (chr(ord(c) + 29) if ord(c) < 100 else c) for c in raw)
    words = lambda t: len(re.findall(r"\b(the|of|and|audit|garage|report|to|in)\b", t, re.I))
    return fixed if words(fixed) > words(text) else text


def _image_share(page):
    try:
        area = page.rect.width * page.rect.height
        return sum(r.get_area() for i in page.get_images() for r in page.get_image_rects(i[0])) / area if area else 0
    except Exception:
        return 0


def _is_full_page_image(page):
    try:
        area = page.rect.width * page.rect.height
        covered = sum(page.get_image_rects(i[0])[0].get_area() for i in page.get_images() if page.get_image_rects(i[0]))
        return area > 0 and covered / area > 0.8
    except Exception:
        return False


def _nums(text):
    return {n.replace(",", "") for n in re.findall(r"\d[\d,]*\d", text) if len(n.replace(",", "")) >= 3}


# ---- DOCX ----------------------------------------------------------------------------------------------------

_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _q(tag):
    return f"{{{_W}}}{tag}"


def read_docx(path, sha):
    from lxml import etree
    root = etree.fromstring(zipfile.ZipFile(path).read("word/document.xml"))
    body = root.find(_q("body"))
    blocks, tracked, flags = [], [], []
    section, n_para = None, 0
    ins_n = del_n = 0

    def paragraphs(parent):
        for el in parent:
            if el.tag == _q("p"):
                yield el
            elif el.tag == _q("tbl"):
                for tr in el.iter(_q("tr")):
                    cells = []
                    for tc in tr.findall(_q("tc")):
                        cells.append(" ".join(_ptext(p)[0] for p in tc.iter(_q("p"))).strip())
                    yield ("row", " | ".join(c for c in cells if c))

    def _ptext(p):
        main, ins, dele = [], [], []
        for t in p.iter(_q("t"), _q("delText")):
            in_ins = any(a.tag == _q("ins") for a in t.iterancestors())
            in_del = any(a.tag == _q("del") for a in t.iterancestors())
            if t.tag == _q("delText") or in_del:
                dele.append(t.text or "")
                main.append(t.text or "")  # deleted-but-not-accepted text is still current
            elif in_ins:
                ins.append(t.text or "")
            else:
                main.append(t.text or "")
        return "".join(main).strip(), "".join(ins).strip(), "".join(dele).strip()

    for p in paragraphs(body):
        if isinstance(p, tuple):
            if p[1]:
                blocks.append(_block(p[1], f"section {section}" if section else "table", "para"))
            continue
        style_el = p.find(f"{_q('pPr')}/{_q('pStyle')}")
        style = style_el.get(_q("val")) if style_el is not None else ""
        main, ins, dele = _ptext(p)
        # tracked changes: each insertion/deletion becomes its own proposal block
        for el in p.iter(_q("ins"), _q("del")):
            kind = "insertion" if el.tag == _q("ins") else "deletion"
            txt = "".join((t.text or "") for t in el.iter(_q("t"), _q("delText"))).strip()
            if not txt:
                continue
            who = f"{el.get(_q('author'), 'unknown')}, {el.get(_q('date'), '')[:10]}".strip(", ")
            ins_n += kind == "insertion"
            del_n += kind == "deletion"
            tracked.append((kind, txt, who, main, section))
        if not main or _BOILER.search(main):
            continue
        if style == "Title":
            blocks.append(_block(main, "title", "para"))
            continue
        if style.startswith("Heading"):
            m = re.match(r"^(\d+(?:\.\d+)*)\.?\s", main)
            section = m.group(1) if m else main[:40]
            blocks.append(_block(main, f"section {section}", "para"))
            continue
        n_para += 1
        blocks.append(_block(main, f"section {section}" if section else f"para {n_para}", "para"))
    for kind, txt, who, ctx, sec in tracked:
        verb = "insertion of" if kind == "insertion" else "deletion of"
        note = ("the issued text above does not include it" if kind == "insertion"
                else "the issued text still contains it until the change is accepted")
        blocks.append(_block(f"Proposed {verb} \"{txt}\" (tracked change by {who}); {note}. "
                             f"Paragraph as issued: {ctx}", f"section {sec}, tracked change" if sec else "tracked change",
                             "proposal", status="proposed"))
    if tracked:
        flags.append(f"tracked changes: {ins_n} insertions, {del_n} deletions treated as proposals")
    return _result(blocks, "text", bool(blocks), flags)


# ---- XLSX / CSV ----------------------------------------------------------------------------------------------

def _fmt(v):
    if v is None:
        return ""
    if isinstance(v, float) and v == int(v):
        return str(int(v))
    if hasattr(v, "isoformat"):
        return v.date().isoformat() if hasattr(v, "date") else v.isoformat()
    return str(v).strip()


def _trivial_formula(f, ws, wbv):
    """=ROUND(C2*Sheet!$B$2,0): the only formula shape in the data room; computed from cached/raw cell values."""
    m = re.fullmatch(r"=ROUND\(\$?([A-Z]+)\$?(\d+)\*(?:'?([\w ]+)'?!)?\$?([A-Z]+)\$?(\d+),\s*(\d)\)", f.strip())
    if not m:
        return None
    try:
        a = ws.parent[ws.title][f"{m.group(1)}{m.group(2)}"].value
        sheet = wbv[m.group(3)] if m.group(3) else wbv[ws.title]
        b = sheet[f"{m.group(4)}{m.group(5)}"].value
        return (lambda v: int(v) if int(m.group(6)) == 0 else v)(round(float(a) * float(b), int(m.group(6)))) if not isinstance(a, str) and not isinstance(b, str) else None
    except Exception:
        return None


def read_xlsx(path, sha):
    import openpyxl
    wbf = openpyxl.load_workbook(path, data_only=False)
    wbv = openpyxl.load_workbook(path, data_only=True)
    blocks, flags = [], []
    for ws in wbf.worksheets:
        wv = wbv[ws.title]
        state = ws.sheet_state
        if state == "hidden":
            flags.append(f"hidden sheet: {ws.title}")
        elif state == "veryHidden":
            flags.append(f"very hidden sheet: {ws.title}")
        status = "superseded" if "superseded" in ws.title.lower() else None
        header = None
        for r_idx, row in enumerate(ws.iter_rows(), 1):
            vals = []
            for c in row:
                v, cached = c.value, wv[c.coordinate].value
                if isinstance(v, str) and v.startswith("="):
                    if cached is None:
                        calc = _trivial_formula(v, ws, wbv)
                        if calc is not None:
                            vals.append(f"{calc} (computed from {v})")
                            if "formula without cached value" not in flags:
                                flags.append("formula without cached value")
                            continue
                        if "formula without cached value" not in flags:
                            flags.append("formula without cached value")
                        vals.append(f"{v} (formula, no cached value)")
                    else:
                        vals.append(_fmt(cached))
                else:
                    vals.append(_fmt(v))
            filled = [(i, v) for i, v in enumerate(vals) if v != ""]
            if not filled or any(_BOILER.search(v) for _, v in filled):
                continue
            if header is None and len(filled) >= 2:
                header = vals
                continue
            if header is None:
                text = " ".join(v for _, v in filled)
            else:
                text = "; ".join(f"{(header[i] if i < len(header) and header[i] else 'col' + str(i + 1))}: {v}"
                                 for i, v in filled)
            blocks.append(_block(text, f"sheet {ws.title}, row {r_idx}", "row", status, ws.title, r_idx))
    if any(b["status"] == "superseded" for b in blocks):
        flags.append("superseded sheet kept apart as archived")
    return _result(blocks, "text", bool(blocks), flags)


def read_csv(path, sha):
    from charset_normalizer import from_bytes
    raw = open(path, "rb").read()
    best = from_bytes(raw).best()
    text = str(best) if best else raw.decode("latin-1")
    enc = (best.encoding if best else "latin-1").lower()
    flags = [] if enc in ("utf_8", "utf-8", "ascii") else [f"not UTF-8, decoded as {enc}"]
    rows = list(csv.reader(io.StringIO(text)))
    blocks = []
    if rows:
        head = rows[0]
        for i, r in enumerate(rows[1:], 2):
            txt = "; ".join(f"{h}: {v.strip()}" for h, v in zip(head, r) if v.strip())
            if txt:
                blocks.append(_block(txt, f"row {i}", "row", row=i))
    return _result(blocks, "text", bool(blocks), flags)


# ---- Markdown ------------------------------------------------------------------------------------------------

def read_md(path, sha):
    text = open(path, "rb").read().decode("utf-8-sig", errors="replace")
    lines = text.splitlines()
    blocks = []
    name = os.path.basename(path).lower()
    if name.startswith("bulletin_"):
        n = 0
        for line in lines:
            if line.startswith("# "):
                blocks.append(_block(line[2:].strip(), "title", "unit"))
            elif re.match(r"^\s*[-*]\s+", line):
                n += 1
                blocks.append(_block(re.sub(r"^\s*[-*]\s+", "", line).strip(), f"para {n}", "unit"))
        return _result(blocks, "text", bool(blocks))
    has_h2 = any(l.startswith("## ") for l in lines)
    bold_q = [i for i, l in enumerate(lines) if re.match(r"^\*\*.+\*\*\s*$", l)]
    cur_loc, buf, n = None, [], 0

    def flush():
        nonlocal buf
        body = "\n".join(buf).strip()
        if body and not _BOILER.search(body) or (body and len(body) > 200):
            blocks.append(_block(body, cur_loc or "intro", "unit"))
        buf = []

    for line in lines:
        if line.startswith("# "):
            flush()
            blocks.append(_block(line[2:].strip(), "title", "unit"))
            cur_loc = None
        elif has_h2 and line.startswith("## "):
            flush()
            cur_loc = re.split(r"[,:]", line[3:].strip())[0][:60]
            buf = [line[3:].strip()]
        elif not has_h2 and bold_q and re.match(r"^\*\*.+\*\*\s*$", line):
            flush()
            n += 1
            cur_loc = f"Q{n}"
            buf = [line.strip("* ").strip()]
        elif line.startswith("#"):
            flush()
            cur_loc = line.lstrip("# ").strip()[:60]
            buf = [cur_loc]
        else:
            if not _BOILER.search(line):
                buf.append(line)
    flush()
    # paragraphs without any structure: split on blank lines
    if len(blocks) <= 2 and len(text) > 1500:
        blocks = [blocks[0]] if blocks and blocks[0]["locator"] == "title" else []
        for i, para in enumerate([p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()], 1):
            blocks.append(_block(para, f"para {i}", "unit"))
    return _result(blocks, "text", bool(blocks))


# ---- images, audio -------------------------------------------------------------------------------------------

def read_image(path, sha):
    v = _vision_text(path, sha)
    if v:
        return _result([_block(v, "image", "page")], "vision", True)
    try:
        from PIL import Image
        text, conf = _ocr(Image.open(path))
    except Exception:
        text, conf = None, None
    if text and conf is not None and conf >= OCR_MIN_CONF and len(text) > 20:
        return _result([_block(text, "image", "page")], "ocr", True, conf=conf)
    why = "no OCR engine and no vision result" if conf is None else f"OCR confidence {conf}, no vision result"
    return _result(flags=[f"image not readable ({why})"], conf=conf)


def read_wav(path, sha):
    import llm
    try:
        out = llm.transcribe(path, sha)
    except Exception:
        out = None
    if not out:
        return _result(flags=["audio not transcribed (no STT key)"])
    blocks = []
    for line in out.splitlines():
        m = re.match(r"^\[(\d\d:\d\d)\]\s*(.*)$", line)
        if m and m.group(2).strip():
            blocks.append(_block(m.group(2).strip(), f"[{m.group(1)}]", "seg"))
    if not blocks:
        blocks = [_block(out.strip(), "[00:00]", "seg")]
    return _result(blocks, "whisper", True)


# ---- dispatcher with cache -----------------------------------------------------------------------------------

READERS = {".pdf": read_pdf, ".docx": read_docx, ".xlsx": read_xlsx, ".csv": read_csv, ".md": read_md,
           ".jpg": read_image, ".jpeg": read_image, ".png": read_image, ".wav": read_wav}


def extract_file(path, sha=None):
    """Read one file. Readable results are cached by SHA-256; unreadable ones are retried next time (keys may appear)."""
    sha = sha or sha256_file(path)
    cache = os.path.join(EXTRACT_DIR, sha + ".json")
    if os.path.exists(cache):
        return json.load(open(cache, encoding="utf-8"))
    reader = READERS.get(os.path.splitext(path)[1].lower())
    if reader is None:
        return _result(flags=[f"unsupported file type {os.path.splitext(path)[1]}"])
    try:
        res = reader(path, sha)
    except Exception as e:
        res = _result(flags=[f"read error: {type(e).__name__}: {e}"[:160]])
    # A file opened with a configured password is never cached: .cache/extract is committed and shipped,
    # and removing the password must lock the file again.
    opened_with_password = any("opened with a configured password" in f for f in res.get("flags") or [])
    if res["readable"] and not opened_with_password:
        os.makedirs(EXTRACT_DIR, exist_ok=True)
        with open(cache, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=1, sort_keys=True)
    return res
