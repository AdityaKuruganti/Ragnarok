"""Hybrid retrieval index.

Primary backend: Qdrant local (embedded) mode with named dense + sparse vectors, one query_points call with two
prefetches fused by RRF. Fallback: in-memory rank_bm25 with identical filter semantics (RETRIEVAL_BACKEND=bm25 forces it).
"""
import hashlib
import json
import logging
import os
import re
import uuid
import warnings
from datetime import date

from config import CACHE_DIR

log = logging.getLogger("retrieval")

COLLECTION = "lanesure"
DENSE_MODEL = "BAAI/bge-small-en-v1.5"
SPARSE_MODEL = "Qdrant/bm25"
RERANK_MODEL = "BAAI/bge-reranker-base"
PREFETCH = 30
SCHEMA = 2  # bump when payload or embedded-text layout changes (forces a rebuild)
CARD_KEYS = ("doc_type", "owner", "status", "version", "doc_no", "issued", "effective_from", "effective_to",
             "region", "cities", "supersedes", "withdraws", "access", "authority", "readable",
             "default_excluded", "flags", "quarantined")
_ACCESS = {"customer": ["all"], "claims_executive": ["all", "staff"], "claims_manager": None}  # None = no limit

_S = {"backend": None, "client": None, "dense": None, "sparse": None, "chunks": [], "bm25": None, "path": None,
      "rerank": None}


# ---------------------------------------------------------------- helpers
def _ymd(v, default):
    if not v:
        return default
    if isinstance(v, date):
        return v.year * 10000 + v.month * 100 + v.day
    s = str(v)[:10]
    try:
        return int(s.replace("-", ""))
    except ValueError:
        return default


def _context(c):
    return f"{c.get('title', '')} | {c.get('file', '')} | {c.get('locator', '')}\n{c.get('text', '')}"


def _payload(c):
    card = c.get("card") or {}
    p = {k: card.get(k) for k in CARD_KEYS}
    p.update(chunk_id=c["id"], file=c.get("file"), rel=c.get("rel"), locator=c.get("locator"),
             title=c.get("title"), text=c.get("text", ""))
    if p.get("version") is not None:
        p["version"] = str(p["version"]).lstrip("vV")  # ingest may give an int; filters compare strings
    p["eff_from_n"] = _ymd(card.get("effective_from"), 0)
    p["eff_to_n"] = _ymd(card.get("effective_to"), 99999999)
    return p


def _to_chunk(p, score):
    return {"id": p.get("chunk_id"), "file": p.get("file"), "rel": p.get("rel"), "locator": p.get("locator"),
            "text": p.get("text"), "title": p.get("title"), "card": {k: p.get(k) for k in CARD_KEYS},
            "score": float(score)}


def _fingerprint(chunks):
    h = hashlib.sha1()
    for c in sorted(chunks, key=lambda c: c["id"]):
        h.update(c["id"].encode())
        h.update(hashlib.sha1((c.get("text") or "").encode()).digest())
        h.update(json.dumps(c.get("card") or {}, sort_keys=True, default=str).encode())
    h.update(f"{DENSE_MODEL}|{SPARSE_MODEL}|schema{SCHEMA}".encode())
    return h.hexdigest()


def backend():
    return _S["backend"]


# ---------------------------------------------------------------- filter semantics (shared)
def _spec(role, include_excluded, filters, as_of):
    return dict(role=role, include_excluded=include_excluded, filters=filters or {}, as_of=as_of)


def _py_match(p, role, include_excluded, filters, as_of, only_excluded=False):
    """Python mirror of the Qdrant filter. p is a payload dict."""
    acc = _ACCESS.get(role, ["all"])
    if only_excluded:
        if not (p.get("default_excluded") is True or p.get("owner") == "other"):
            return False
        if p.get("readable") is False or p.get("quarantined") is True:
            return False
    elif not include_excluded:
        if p.get("default_excluded") is True or p.get("quarantined") is True or p.get("owner") == "other":
            return False
        if p.get("readable") is False:
            return False
    if acc is not None and p.get("access") not in acc:
        return False
    for k, v in filters.items():
        vals = v if isinstance(v, (list, tuple, set)) else [v]
        if p.get(k) not in vals:
            return False
    if as_of is not None:
        n = _ymd(as_of, 0)
        if not (p.get("eff_from_n", 0) <= n <= p.get("eff_to_n", 99999999)):
            return False
    return True


def _qfilter(role, include_excluded, filters, as_of, only_excluded=False):
    from qdrant_client import models as m
    must, must_not, should = [], [], []
    if only_excluded:
        should = [m.FieldCondition(key="default_excluded", match=m.MatchValue(value=True)),
                  m.FieldCondition(key="owner", match=m.MatchValue(value="other"))]
        must_not += [m.FieldCondition(key="readable", match=m.MatchValue(value=False)),
                     m.FieldCondition(key="quarantined", match=m.MatchValue(value=True))]
    elif not include_excluded:
        must_not += [m.FieldCondition(key="default_excluded", match=m.MatchValue(value=True)),
                     m.FieldCondition(key="quarantined", match=m.MatchValue(value=True)),
                     m.FieldCondition(key="owner", match=m.MatchValue(value="other")),
                     m.FieldCondition(key="readable", match=m.MatchValue(value=False))]
    acc = _ACCESS.get(role, ["all"])
    if acc is not None:
        must.append(m.FieldCondition(key="access", match=m.MatchAny(any=acc)))
    for k, v in (filters or {}).items():
        if isinstance(v, (list, tuple, set)):
            must.append(m.FieldCondition(key=k, match=m.MatchAny(any=list(v))))
        else:
            must.append(m.FieldCondition(key=k, match=m.MatchValue(value=v)))
    if as_of is not None:
        n = _ymd(as_of, 0)
        must.append(m.FieldCondition(key="eff_from_n", range=m.Range(lte=n)))
        must.append(m.FieldCondition(key="eff_to_n", range=m.Range(gte=n)))
    return m.Filter(must=must or None, must_not=must_not or None, should=should or None)


# ---------------------------------------------------------------- backends
def _qdrant_available():
    if os.environ.get("RETRIEVAL_BACKEND", "").lower() == "bm25":
        return False
    try:
        import qdrant_client  # noqa: F401
        import fastembed  # noqa: F401
        return True
    except Exception as e:
        log.warning("qdrant/fastembed not importable (%s); using bm25 fallback", e)
        return False


def _tok(s):
    return re.findall(r"[a-z0-9₹%]+", s.lower())


def _build_bm25(chunks):
    from rank_bm25 import BM25Okapi
    _S["chunks"] = list(chunks)
    _S["payloads"] = [_payload(c) for c in chunks]
    _S["bm25"] = BM25Okapi([_tok(_context(c)) for c in chunks])
    _S["backend"] = "bm25"
    log.info("retrieval backend: bm25 (in-memory, %d chunks)", len(chunks))


def _models():
    from fastembed import TextEmbedding, SparseTextEmbedding
    if _S["dense"] is None:
        _S["dense"] = TextEmbedding(DENSE_MODEL)
        _S["sparse"] = SparseTextEmbedding(SPARSE_MODEL)
    return _S["dense"], _S["sparse"]


def _build_qdrant(chunks, path):
    from qdrant_client import QdrantClient, models as m
    path = os.fspath(path)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    fp_file = os.path.abspath(path) + ".fingerprint"
    fp = _fingerprint(chunks)
    if _S["client"] is not None and _S["path"] != path:
        try:
            _S["client"].close()
        except Exception:
            pass
        _S["client"] = None
    client = _S["client"] or QdrantClient(path=path)
    _S["client"], _S["path"] = client, path
    dense, sparse = _models()
    have = client.collection_exists(COLLECTION)
    if have and os.path.exists(fp_file) and open(fp_file).read().strip() == fp:
        log.info("retrieval: index up to date (%d chunks), skipping rebuild", len(chunks))
    else:
        if have:
            client.delete_collection(COLLECTION)
        dim = len(next(iter(dense.embed(["x"]))))
        client.create_collection(
            COLLECTION,
            vectors_config={"dense": m.VectorParams(size=dim, distance=m.Distance.COSINE)},
            sparse_vectors_config={"bm25": m.SparseVectorParams(modifier=m.Modifier.IDF)})
        B = 128
        for i in range(0, len(chunks), B):
            part = chunks[i:i + B]
            texts = [_context(c) for c in part]
            dv = list(dense.embed(texts, batch_size=32))
            sv = list(sparse.embed(texts))
            pts = [m.PointStruct(
                id=str(uuid.uuid5(uuid.NAMESPACE_URL, c["id"])),
                vector={"dense": d.tolist(), "bm25": m.SparseVector(indices=s.indices.tolist(), values=s.values.tolist())},
                payload=_payload(c)) for c, d, s in zip(part, dv, sv)]
            client.upsert(COLLECTION, pts)
        with open(fp_file, "w") as f:
            f.write(fp)
    _S["backend"] = "qdrant"
    log.info("retrieval backend: qdrant local + fastembed (%s, %s), RRF hybrid", DENSE_MODEL, SPARSE_MODEL)


def build(chunks, path=None):
    """Build (or reuse) the index. Falls back to in-memory BM25 if Qdrant/fastembed are unusable."""
    path = path or os.environ.get("QDRANT_PATH") or os.path.join(CACHE_DIR, "qdrant")
    chunks = [c for c in chunks]
    if _qdrant_available():
        try:
            _build_qdrant(chunks, path)
            return backend()
        except Exception as e:
            msg = f"qdrant build failed ({type(e).__name__}: {e}); using bm25 FALLBACK (storage folder may be locked by another process - set QDRANT_PATH)"
            log.warning(msg)
            warnings.warn(msg, RuntimeWarning)
    _build_bm25(chunks)
    return backend()


def _qsearch(query, k, flt):
    from qdrant_client import models as m
    dense, sparse = _models()
    dq = next(iter(dense.query_embed(query)))
    sq = next(iter(sparse.query_embed(query)))
    res = _S["client"].query_points(
        COLLECTION,
        prefetch=[
            m.Prefetch(query=dq.tolist(), using="dense", limit=PREFETCH, filter=flt),
            m.Prefetch(query=m.SparseVector(indices=sq.indices.tolist(), values=sq.values.tolist()),
                       using="bm25", limit=PREFETCH, filter=flt)],
        query=m.FusionQuery(fusion=m.Fusion.RRF), limit=k, with_payload=True, with_vectors=False)
    return [_to_chunk(p.payload, p.score) for p in res.points]


def _bsearch(query, k, pred):
    scores = _S["bm25"].get_scores(_tok(query))
    order = sorted(range(len(scores)), key=lambda i: -scores[i])
    out = []
    for i in order:
        if scores[i] <= 0 and out:
            break
        if pred(_S["payloads"][i]):
            out.append(_to_chunk(_S["payloads"][i], scores[i]))
            if len(out) >= k:
                break
    return out


def _rerank(query, hits, k):
    try:
        if _S["rerank"] is None:
            from fastembed.rerank.cross_encoder import TextCrossEncoder
            _S["rerank"] = TextCrossEncoder(RERANK_MODEL)
        sc = list(_S["rerank"].rerank(query, [_context(h) for h in hits]))
        for h, s in zip(hits, sc):
            h["score"] = float(s)
        return sorted(hits, key=lambda h: -h["score"])[:k]
    except Exception as e:
        log.warning("rerank unavailable (%s); returning fused order", e)
        return hits[:k]


def _ensure():
    if _S["backend"] is None:
        raise RuntimeError("retrieval index not built: call index.build(chunks) first")


def _run(query, k, role, include_excluded, filters, as_of, only_excluded=False, rerank=None):
    _ensure()
    do_rr = (os.environ.get("RERANK") == "1") if rerank is None else rerank
    n = max(k, 20) if do_rr else k
    if _S["backend"] == "qdrant":
        hits = _qsearch(query, n, _qfilter(role, include_excluded, filters, as_of, only_excluded))
    else:
        hits = _bsearch(query, n, lambda p: _py_match(p, role, include_excluded, filters or {}, as_of, only_excluded))
    return _rerank(query, hits, k) if do_rr and hits else hits[:k]


def search(query, role, k=5, *, include_excluded=False, filters=None, as_of=None):
    """Hybrid search. Returns chunk dicts (id, file, rel, locator, text, title, card) plus 'score'."""
    return _run(query, k, role, include_excluded, filters, as_of)


def search_excluded(query, k=3, role="claims_executive"):
    """Search only default-excluded / other-insurer documents (drafts, archive, other insurers)."""
    return _run(query, k, role, True, None, None, only_excluded=True, rerank=False)


def _close():
    try:
        if _S["client"] is not None:
            _S["client"].close()
            _S["client"] = None
    except Exception:
        pass


import atexit  # noqa: E402
atexit.register(_close)
