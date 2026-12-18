"""Ordering and conflict notes for retrieved hits. Simple and explainable by design."""
import re

# Which source prevails when two disagree (highest first). Mirrors Motor Claims Manual section 2.
# wording/add-on contract > circular in force > manual > SOP > bulletin > guidelines > FAQ > brochure.
AUTHORITY = ["wording", "addon", "circular", "manual", "sop", "regional_memo", "bulletin", "guidelines", "faq", "brochure"]
_NICE = {"wording": "wording", "addon": "add-on wording", "circular": "circular", "manual": "claims manual", "sop": "SOP",
         "bulletin": "bulletin", "faq": "FAQ", "brochure": "brochure", "guidelines": "surveyor guidelines",
         "regional_memo": "regional memo"}
BAND = 0.8  # a hit is "as relevant" as the best if its score >= BAND * best score


def _card(h):
    return h.get("card") or {}


def _auth(h):
    a = _card(h).get("authority")
    if a is None:
        dt = _card(h).get("doc_type")
        a = 100 - 10 * AUTHORITY.index(dt) if dt in AUTHORITY else 0
    return a


def _recency(h):
    c = _card(h)
    return c.get("effective_from") or c.get("issued") or ""


def rank(hits):
    """Order hits for the answer writer: relevance band first, then authority, then recency.

    Hits keep their retrieval order inside a band only as a final tie-break (sort is stable)."""
    if not hits:
        return []
    best = max(h.get("score", 0) for h in hits) or 1.0
    def key(h):
        band = 0 if h.get("score", 0) >= BAND * best else 1
        return (band, -_auth(h), _neg(_recency(h)))
    return sorted(hits, key=key)


def _neg(s):  # descending string compare for ISO dates
    return tuple(-ord(c) for c in s)


_UNIT = r"(days?|hours?|hrs?|%|km|cc|months?|years?|working days?)"
_NUM = re.compile(r"(₹\s?[\d,]+|\b\d[\d,]*(?:\.\d+)?\s?" + _UNIT + r"\b|\b\d[\d,]*%)", re.I)
_STOP = set("the a an of to in on or and is are be for with by at as it that this from will not any must may have has "
            "under your you we our if than then which when where who whom into per each every shall can".split())


def _words(t):
    return {w for w in re.findall(r"[a-z]{4,}", t.lower()) if w not in _STOP}


def _figs(t):
    out = set()
    for m in _NUM.finditer(t):
        s = re.sub(r"[\s,]", "", m.group(0).lower())
        s = re.sub(r"(days?|hours?|hrs?)$", lambda x: x.group(0)[0], s)
        out.add(s)
    return out


def _label(h):
    c = _card(h)
    kind = _NICE.get(c.get("doc_type"), c.get("doc_type") or "document")
    ver = f" v{str(c['version']).lstrip('vV')}" if c.get("version") and c.get("doc_type") in ("wording",) else ""
    return f"{kind}{ver}", h.get("locator")


def conflicts(hits, min_overlap=0.25):
    """Find pairs of hits from different doc_types that appear to answer the same question with different figures.

    Heuristic: topic overlap (shared content words / same locator family such as 'F1') + both state figures with units
    (days, hours, %, km, ₹ amounts) and the figure sets differ. The higher-authority hit is named as prevailing.
    Returns [{"topic", "winner", "loser", "note"}]."""
    out, seen = [], set()
    for i, a in enumerate(hits):
        for b in hits[i + 1:]:
            ca, cb = _card(a), _card(b)
            if ca.get("doc_type") == cb.get("doc_type"):
                continue
            fa, fb = _figs(a.get("text", "")), _figs(b.get("text", ""))
            if not fa or not fb or fa == fb or (fa <= fb or fb <= fa):
                continue
            wa, wb = _words(a.get("text", "")), _words(b.get("text", ""))
            overlap = len(wa & wb) / max(1, min(len(wa), len(wb)))
            same_loc = bool(a.get("locator")) and a.get("locator") == b.get("locator")
            if overlap < min_overlap and not same_loc:
                continue
            win, lose = (a, b) if _auth(a) >= _auth(b) else (b, a)
            key = (win["id"], lose["id"])
            if key in seen:
                continue
            seen.add(key)
            wl, wloc = _label(win)
            ll, lloc = _label(lose)
            note = (f"The {ll}{' ' + str(lloc) if lloc else ''} says {', '.join(sorted(_figs(lose['text'])))}; "
                    f"{wl}{' clause ' + str(wloc) if wloc else ''} says {', '.join(sorted(_figs(win['text'])))} and prevails.")
            out.append({"topic": sorted(wa & wb)[:5], "winner": win["id"], "loser": lose["id"], "note": note})
    return out


def wording_filter(version):
    """Filter dict for search(): policy wording of one version ('4', 'v4' and 'V4' all match)."""
    v = str(version).lstrip("vV")
    return {"doc_type": "wording", "version": [v, f"v{v}", f"V{v}"]}
