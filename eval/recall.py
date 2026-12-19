"""Retrieval harness: recall@1, recall@5 and MRR over eval/retrieval_gold.jsonl, overall, by doc type and by kind of source.

Run:  .venv/Scripts/python eval/recall.py [--k 5] [--fixture] [--gold PATH] [--misses]
Uses ingest.build.load_corpus() when available, otherwise the fixture corpus from app/retrieval/fixture.py.
Set RETRIEVAL_BACKEND=bm25 for the fallback, RERANK=1 for the cross-encoder rerank.
"""
import argparse
import json
import os
import sys
import time
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "app"))
sys.stdout.reconfigure(encoding="utf-8")


_DROP = {"clause", "section", "para", "paragraph"}


def _toks(loc):
    import re
    return {t for t in re.findall(r"[a-z0-9][a-z0-9.\-]*", str(loc).lower().replace(",", " ")) if t.rstrip(".") not in _DROP}


def is_hit(h, g):
    if not (h["file"] == g["expect_file"] or h["rel"].endswith(g["expect_file"])):
        return False
    want = _toks(g.get("expect_locator") or "")
    return not want or want <= {t.rstrip(".") for t in _toks(h["locator"])}


def evaluate(gold, k=5, search=None, use_version=True):
    from retrieval import index, resolve
    search = search or index.search
    rows = []
    for g in gold:
        # "version" in a gold row = the pipeline already knows the governing wording (from the policy start date)
        flt = resolve.wording_filter(g["version"]) if use_version and g.get("version") else None
        hits = search(g["q"], g["role"], k=k, filters=flt)
        rank = next((i + 1 for i, h in enumerate(hits) if is_hit(h, g)), None)
        rows.append({"g": g, "rank": rank, "top": hits[0] if hits else None, "hits": hits})
    return rows


_VISION_MARK = "read by vision"
_SCAN_METHODS = {"vision", "ocr", "tesseract"}


def source_kinds(chunks):
    """file -> text_pdf | scan | image | audio | spreadsheet | word | markdown | other.
    Uses the file extension plus card["read_method"] (and the 'read by vision' marker for
    PDFs whose embedded image page is read by vision inside an otherwise text PDF)."""
    info = {}
    for c in chunks:
        d = info.setdefault(c["file"], {"methods": set(), "marker": False})
        d["methods"].add(c["card"].get("read_method"))
        d["marker"] |= _VISION_MARK in c["text"]
    kinds = {}
    for f, d in info.items():
        ext = f.rsplit(".", 1)[-1].lower()
        if ext in ("wav", "mp3", "m4a", "ogg", "flac") or "whisper" in d["methods"]:
            k = "audio"
        elif ext in ("png", "jpg", "jpeg", "gif", "webp", "tif", "tiff", "bmp"):
            k = "image"
        elif ext == "pdf":
            k = "image" if d["marker"] else "scan" if d["methods"] & _SCAN_METHODS else "text_pdf"
        elif ext in ("xlsx", "xls", "csv"):
            k = "spreadsheet"
        elif ext in ("docx", "doc"):
            k = "word"
        elif ext == "md":
            k = "markdown"
        else:
            k = "other"
        kinds[f] = k
    return kinds


def summarize(rows, k, group_of, label="doc_type"):
    groups = defaultdict(list)
    for r in rows:
        groups["ALL"].append(r)
        groups[group_of(r["g"])].append(r)
    lines = [f"{label:<14}{'n':>4}{'recall@1':>10}{'recall@'+str(k):>10}{'MRR':>8}", "-" * 46]
    for name in ["ALL"] + sorted(x for x in groups if x != "ALL"):
        rs = groups[name]
        r1 = sum(1 for r in rs if r["rank"] == 1) / len(rs)
        rec = sum(1 for r in rs if r["rank"]) / len(rs)
        mrr = sum(1 / r["rank"] for r in rs if r["rank"]) / len(rs)
        lines.append(f"{name:<14}{len(rs):>4}{r1:>10.2f}{rec:>10.2f}{mrr:>8.3f}")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--k", type=int, default=5)
    ap.add_argument("--gold", default=os.path.join(HERE, "retrieval_gold.jsonl"))
    ap.add_argument("--fixture", action="store_true")
    ap.add_argument("--misses", action="store_true", help="list questions whose expected chunk is not in the top k")
    a = ap.parse_args()
    from retrieval import fixture, index
    t = time.time()
    chunks = fixture.build_fixture() if a.fixture else fixture.load()
    import tempfile
    qpath = os.environ.get("EVAL_QDRANT_PATH") or os.path.join(tempfile.gettempdir(), "ragnarok_eval_qdrant")
    import warnings
    warnings.simplefilter("always")
    index.build(chunks, qpath)  # own storage, never the running app's CACHE_DIR/qdrant
    if index.backend() != "qdrant" and os.environ.get("RETRIEVAL_BACKEND") != "bm25":
        print("WARNING: Qdrant backend NOT active - numbers below are the bm25 fallback!", file=sys.stderr)
    build_s = time.time() - t
    types = {}
    for c in chunks:
        types.setdefault(c["file"], c["card"]["doc_type"])
    with open(a.gold, encoding="utf-8") as f:
        gold = [json.loads(l) for l in f if l.strip()]
    rows = evaluate(gold, a.k)
    raw = evaluate(gold, a.k, use_version=False)
    print(f"Retrieval eval: backend={index.backend()} rerank={os.environ.get('RERANK') == '1'} "
          f"chunks={len(chunks)} questions={len(gold)} (index ready in {build_s:.1f}s)\n")
    print(summarize(rows, a.k, lambda g: types.get(g["expect_file"], "other")))
    kinds = source_kinds(chunks)
    print("\nBy kind of source (file type + read_method):")
    print(summarize(rows, a.k, lambda g: kinds.get(g["expect_file"], "other"), label="source_kind"))
    n = sum(1 for g in gold if g.get("version"))
    print(f"\nWithout the wording-version filter ({n} questions carry one): "
          f"recall@1={sum(1 for r in raw if r['rank'] == 1) / len(raw):.2f} "
          f"recall@{a.k}={sum(1 for r in raw if r['rank']) / len(raw):.2f} "
          f"MRR={sum(1 / r['rank'] for r in raw if r['rank']) / len(raw):.3f}")
    if a.misses:
        print("\nMisses:")
        for r in rows:
            if not r["rank"]:
                t0 = r["top"]
                print(f"- {r['g']['q']}\n    want {r['g']['expect_file']} {r['g']['expect_locator']!r}; "
                      f"top: {t0 and (t0['file'], t0['locator'])}")


if __name__ == "__main__":
    main()
