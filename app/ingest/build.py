"""Ingestion orchestration: read every file, screen it, make a doc card, chunk it, write the report.

build_corpus(docs_dir) -> (chunks, report); also writes CACHE_DIR/ingest_report.json and CACHE_DIR/corpus.json.
load_corpus() returns the cached corpus when the files are unchanged, otherwise builds it.
Text in the data that addresses an AI is never obeyed: it is cut out (safety.scrub), counted and listed in the report.
"""
import hashlib
import json
import os
import re
import sys

import safety
from config import CACHE_DIR, DOCS_DIR

from . import cards as cards_mod
from . import chunker, extract

CODE_VERSION = "ingest-2"
REPORT_PATH = os.path.join(CACHE_DIR, "ingest_report.json")
CORPUS_PATH = os.path.join(CACHE_DIR, "corpus.json")
QUARANTINE_RATIO = 0.30   # a file this much instruction is quarantined whole
QUARANTINE_HITS = 3


def list_files(docs_dir):
    out = []
    for root, _dirs, files in os.walk(docs_dir):
        for f in files:
            out.append(os.path.join(root, f))
    return sorted(out, key=lambda p: os.path.relpath(p, docs_dir).replace("\\", "/").lower())


def _signature(files, docs_dir):
    h = hashlib.sha256(CODE_VERSION.encode())
    # A new PDF password can make a locked file readable, so it must invalidate the cached corpus.
    h.update(hashlib.sha256(os.environ.get("PDF_PASSWORDS", "").encode()).digest())
    for p in files:
        h.update(os.path.relpath(p, docs_dir).replace("\\", "/").encode())
        h.update(extract.sha256_file(p).encode())
    return h.hexdigest()


def screen(rel, blocks):
    """Scrub injected sentences from every block. Returns (hits, injected_chars, total_chars)."""
    hits, injected, total = [], 0, 0
    for b in blocks:
        total += len(b["text"])
        found = safety.find_injections(b["text"])
        if found:
            injected += sum(e - s for s, e, _ in found)
            for _, _, snip in found:
                hits.append({"rel": rel, "locator": b["locator"] or "", "snippet": snip})
            b["text"] = safety.scrub(b["text"])
    return hits, injected, total


def derive_title(rel, card, blocks):
    name = os.path.splitext(os.path.basename(rel))[0]
    text = "\n".join(b["text"] for b in blocks[:3])
    if card["doc_type"] in ("circular", "regional_memo"):
        m = re.search(r"Subject:\s*(.+)", text)
        prefix = "Circular" if card["doc_type"] == "circular" else "Memo"
        return f"{prefix} {card['doc_no'] or name}" + (f": {m.group(1).strip()}" if m else "")
    for b in blocks:
        if b["locator"] == "title":
            return b["text"].strip()
    if blocks and blocks[0]["kind"] == "page":
        for l in blocks[0]["text"].splitlines():
            l = l.strip()
            if len(l) > 8 and not re.match(r"^(LaneSure General Insurance Limited|Fictional)", l):
                return l[:120]
    return re.sub(r"[_]+", " ", name)


def _card_copy(card, status, eff):
    c = dict(card, flags=list(card["flags"]))
    if status:
        c["status"] = status
        if status in ("proposed", "withdrawn", "archived"):
            c["default_excluded"] = True
        if status == "proposed":
            c["authority"] = 0
    if eff:
        c["effective_from"] = cards_mod.parse_date(eff) or c["effective_from"]
    return c


def process_file(path, rel):
    res = extract.extract_file(path)
    blocks = [dict(b) for b in res["blocks"]]
    hits, injected, total = screen(rel, blocks)
    text = "\n".join(b["text"] for b in blocks if b["status"] != "proposed")
    card = cards_mod.build_card(rel, res, text, quarantined=len(hits))
    quarantined = bool(hits) and (len(hits) >= QUARANTINE_HITS or (total and injected / total >= QUARANTINE_RATIO)
                                  or card["doc_type"] == "archive_note")
    if quarantined:
        card["default_excluded"] = True
    return {"rel": rel, "res": res, "blocks": blocks, "hits": hits, "card": card, "quarantined": quarantined}


def _verdict(f):
    c = f["card"]
    if f["quarantined"]:
        return "quarantined"
    if not c["readable"]:
        return "restricted" if c["access"] == "manager" else "unreadable"
    if c["default_excluded"]:
        return "excluded"
    if c["flags"] or c["quarantined"]:
        return "indexed_flagged"
    return "indexed"


def build_corpus(docs_dir=DOCS_DIR, verbose=True):
    files = list_files(docs_dir)
    done = [process_file(p, os.path.relpath(p, docs_dir).replace("\\", "/")) for p in files]
    cards_mod.apply_chains([f["card"] for f in done])

    chunks, report_files, quarantine = [], [], []
    for f in done:
        card, rel = f["card"], f["rel"]
        verdict = _verdict(f)
        quarantine += f["hits"]
        n = 0
        if verdict not in ("quarantined", "unreadable", "restricted"):
            title = derive_title(rel, card, f["blocks"])
            file_claim = re.search(r"CL-\d\d-\d{7}", rel)  # a scan or screenshot named for its claim: say so in the text
            for p in chunker.chunk_blocks(f["blocks"], rel):
                if file_claim and file_claim.group() not in p["text"]:
                    p = dict(p, text=f"Claim {file_claim.group()}. {p['text']}")
                c = _card_copy(card, p["status"], p["eff"])
                cid = hashlib.sha1((rel + p["locator"] + p["text"]).encode("utf-8")).hexdigest()
                chunks.append({"id": cid, "file": os.path.basename(rel), "rel": rel, "locator": p["locator"],
                               "text": p["text"], "title": title, "card": c})
                n += 1
        report_files.append({"rel": rel, "verdict": verdict, "card": card, "chunks": n})
    counts = {}
    for r in report_files:
        counts[r["verdict"]] = counts.get(r["verdict"], 0) + 1
    report = {"files": report_files, "quarantine": quarantine,
              "summary": {"files": len(report_files), "chunks": len(chunks), "by_verdict": counts,
                          "quarantined_sentences": len(quarantine), "ocr_available": extract.ocr_available()}}
    os.makedirs(CACHE_DIR, exist_ok=True)
    with open(REPORT_PATH, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=1, sort_keys=True)
    with open(CORPUS_PATH, "w", encoding="utf-8") as fh:
        json.dump({"signature": _signature(files, docs_dir), "chunks": chunks, "report": report}, fh,
                  ensure_ascii=False, sort_keys=True)
    if verbose:
        print_table(report)
    return chunks, report


def load_corpus(docs_dir=DOCS_DIR):
    """The cached corpus when the document files are unchanged, otherwise a fresh build."""
    try:
        data = json.load(open(CORPUS_PATH, encoding="utf-8"))
        if data["signature"] == _signature(list_files(docs_dir), docs_dir):
            return data["chunks"], data["report"]
    except (OSError, ValueError, KeyError):
        pass
    return build_corpus(docs_dir)


def print_table(report):
    s = report["summary"]
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    print(f"ingest: {s['files']} files, {s['chunks']} chunks, {s['by_verdict']}, "
          f"{s['quarantined_sentences']} injected sentences removed")
    for r in report["files"]:
        if r["verdict"] != "indexed":
            why = "; ".join(r["card"]["flags"])[:110] or r["card"]["status"]
            print(f"  {r['verdict']:<16} {r['rel'][:58]:<58} {r['chunks']:>3}  {why}")


if __name__ == "__main__":
    build_corpus()
