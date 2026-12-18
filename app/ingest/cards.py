"""A doc card (metadata) per file, from path, filename and text. No LLM is needed; enrich() is an optional hook."""
import os
import re
from datetime import date, datetime, timedelta

from config import TODAY

AUTHORITY = {"wording": 100, "addon_wording": 95, "rate_table": 90, "manual": 80, "grievance_policy": 75, "sop": 70,
             "circular": 60, "regional_memo": 55, "bulletin": 50, "claim_evidence": 40, "emails": 30,
             "call_transcript": 30, "faq": 10, "brochure": 10}
PUBLIC_TYPES = {"wording", "addon_wording", "faq", "brochure", "grievance_policy"}
DATE_RE = r"(\d{1,2}\s+(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{4})"
CITIES = ["Delhi NCR", "Mumbai", "Pune", "Kolhapur", "Sangli", "Satara", "Delhi", "Gurugram", "Noida", "Ghaziabad",
          "Hyderabad", "Bengaluru", "Chennai", "Kolkata", "Ahmedabad", "Thane", "Nagpur", "Jaipur", "Lucknow",
          "Chandigarh", "Surat", "Nashik"]
REGION_WORDS = {"NR": "North", "SR": "South", "ER": "East", "WR": "West", "CR": "Central"}
CIRC_ID = r"LS/CL/\d{4}/\d+"


def parse_date(s):
    try:
        return datetime.strptime(re.sub(r"\s+", " ", s.strip()), "%d %B %Y").date().isoformat()
    except ValueError:
        return None


def _first_date(pattern, text, flags=re.I):
    m = re.search(pattern.replace("DATE", DATE_RE), text, flags)
    return parse_date(m.group(1)) if m else None


def empty_card():
    return {"doc_type": "unknown", "owner": "lanesure", "status": "in_force", "version": None, "doc_no": None,
            "issued": None, "effective_from": None, "effective_to": None, "region": None, "cities": [],
            "supersedes": [], "withdraws": [], "access": "staff", "authority": 0, "readable": True,
            "read_method": "text", "ocr_confidence": None, "default_excluded": False, "flags": [], "quarantined": 0}


def _doc_type(rel, name, text):
    low, top = name.lower(), rel.split("/")[0]
    if top == "_archive" and low == "readme.md":
        return "archive_note"
    if top.startswith("21_"):
        return "other_insurer"
    if top.startswith(("24_", "30_")) or low.startswith(("24_it", "30_facil")):
        return "off_topic"
    if top.startswith("23_") or "siu" in low:
        return "siu"
    if "addon" in low and "wording" in low:
        return "addon_wording"
    if "policy_wording" in low:
        return "wording"
    if "rate_table" in low or "rate_card" in low or "labour_rate" in low:
        return "rate_table"
    if "manual" in low:
        return "manual"
    if "sop" in low or "surveyor_guidelines" in low:
        return "sop"
    if top.startswith("10_") or low.startswith("circular"):
        return "circular"
    if top.startswith("29_") or low.startswith("memo"):
        return "regional_memo"
    if top.startswith("11_") or low.startswith("bulletin"):
        return "bulletin"
    if "faq" in low:
        return "faq"
    if "brochure" in low:
        return "brochure"
    if "approval_emails" in low:
        return "emails"
    if "transcript" in low or top.startswith("19_"):
        return "call_transcript"
    if "grievance" in low:
        return "grievance_policy"
    if top.split("_")[0] in ("17", "18", "27", "28", "22") or "audit" in low:
        return "claim_evidence"
    if "network_garages" in low:
        return "unknown"
    return "unknown"


def _issuer_is_other(text):
    head = text[:700]
    for m in re.finditer(r"([A-Z][A-Za-z]+(?: [A-Z][A-Za-z]+)? (?:General |Life |Health )?Insurance(?: Company)? Limited)", head):
        if "LaneSure" not in m.group(1):
            return True
    return False


def build_card(rel, result, text, quarantined=0, n_hits=0):
    """result is the extract result; text is the screened full text of the file."""
    name = os.path.basename(rel)
    top = rel.split("/")[0]
    low = name.lower()
    c = empty_card()
    c["readable"], c["read_method"] = result["readable"], result["read_method"]
    c["ocr_confidence"], c["flags"] = result["ocr_confidence"], list(result["flags"])
    c["doc_type"] = _doc_type(rel, name, text)
    head = text[:3000]

    # ---- identity from the text --------------------------------------------------------------------------
    m = re.search(r"Circular (" + CIRC_ID + ")", head) or re.search(r"Circular_(LS)-(CL)-(\d{4})-(\d+)", name)
    if c["doc_type"] == "circular":
        if m and m.lastindex == 1:
            c["doc_no"] = m.group(1)
        else:
            m2 = re.search(r"Circular_LS-CL-(\d{4})-(\d+)", name)
            if m2:
                c["doc_no"] = f"LS/CL/{m2.group(1)}/{int(m2.group(2))}"
    elif c["doc_type"] == "regional_memo":
        m = re.search(r"Memo ([A-Z]{2}-\d/\d{4}/\d+)", head)
        c["doc_no"] = m.group(1) if m else None
    elif c["doc_type"] in ("wording", "addon_wording"):
        m = re.search(r"(LS-PC-W)\s*V?\s*(\d)", head)
        if m:
            c["doc_no"], c["version"] = f"LS-PC-W V{m.group(2)}", int(m.group(2))
    elif c["doc_type"] == "manual":
        m = re.search(r"Document (LS-[A-Z]+-\d{4})", head)
        c["doc_no"] = m.group(1) if m else None
    elif c["doc_type"] == "grievance_policy":
        m = re.search(r"Policy (LS-GR \d+)", head)
        if m:
            c["doc_no"], c["version"] = m.group(1), int(m.group(1).split()[-1])
    elif "rate card addendum" in head.lower() or "Addendum" in name:
        m = re.search(r"(RC-\d{4}-\d+)", head + name)
        c["doc_no"] = m.group(1) if m else None
    if c["version"] is None:
        m = re.search(r"\bVersion (\d+)(?:\.\d+)?\b", head) or re.search(r"[_ ]v(\d+)(?:\.\d+)?[_. ]", name)
        c["version"] = int(m.group(1)) if m else None
    if "Addendum" in name:
        c["doc_type"] = "rate_table"

    c["issued"] = _first_date(r"\bDate:\s*DATE", head) or _first_date(r"\bApproved\s+DATE", head)
    c["effective_from"] = (_first_date(r"with effect from\s+DATE", head) or _first_date(r"\bEffective\s+DATE", head)
                           or _first_date(r"start on or after\s+DATE", head) or _first_date(r"policies from\s+DATE", head))
    if c["doc_type"] in ("circular", "regional_memo") and not c["effective_from"]:
        c["effective_from"] = c["issued"]
    if c["doc_type"] == "wording" and not c["effective_from"]:
        c["effective_from"] = _first_date(r"effective date:\s*DATE", head)
    to = None
    if c["doc_type"] in ("circular", "regional_memo", "rate_table"):
        to = (_first_date(r"lapses on\s+DATE", text) or _first_date(r"\buntil\s+DATE", text))
        if not to:
            b = _first_date(r"\bbefore\s+DATE", text)
            to = (date.fromisoformat(b) - timedelta(days=1)).isoformat() if b else None
    c["effective_to"] = to

    # ---- region, cities ----------------------------------------------------------------------------------
    m = re.search(r"Memo_([A-Z]{2})-(\d)", name) or re.search(r"Memo ([A-Z]{2})-(\d)/", head)
    if m:
        c["region"] = f"{REGION_WORDS.get(m.group(1), m.group(1))}-{m.group(2)}"
    else:
        m = re.search(r"Region ([A-Z][a-z]+-\d)", head)
        c["region"] = m.group(1) if m else None
    if c["doc_type"] in ("circular", "regional_memo"):
        body = head.split("Subject:", 1)[-1]
        c["cities"] = [x for x in CITIES if re.search(r"\b" + x + r"\b", body)
                       and not (x == "Delhi" and "Delhi NCR" in body)]

    # ---- circular chains ---------------------------------------------------------------------------------
    own = c["doc_no"]
    if c["doc_type"] == "circular":
        for sent in re.split(r"(?<=[.;])\s+", text):
            ids = [i for i in re.findall(CIRC_ID, sent) if i != own]
            if not ids:
                continue
            if re.search(r"withdraw", sent, re.I):
                c["withdraws"] += [i for i in ids if i not in c["withdraws"]]
            elif re.search(r"\b(replaces|supersedes|in place of)\b", sent, re.I):
                c["supersedes"] += [i for i in ids if i not in c["supersedes"]]

    # ---- owner, status, exclusion ------------------------------------------------------------------------
    c["authority"] = AUTHORITY.get(c["doc_type"], 0)
    if "network_garages" in low:
        c["authority"] = 70
        c["flags"].append("garage network list as of its date; later bulletins change it")
    c["access"] = "all" if c["doc_type"] in PUBLIC_TYPES else "staff"
    if c["doc_type"] == "siu" or result.get("access") == "manager":
        c["access"] = "manager"
    if top == "_archive":
        c["status"] = "draft" if re.search(r"DRAFT", name + text[:600]) else "archived"
        c["default_excluded"] = True
    if c["doc_type"] == "other_insurer" or (top != "_archive" and _issuer_is_other(text)):
        c["owner"], c["doc_type"], c["default_excluded"] = "other", "other_insurer", True
        c["flags"].append("not LaneSure's document (another insurer)")
    if "under_review" in low:
        c["status"], c["default_excluded"] = "under_review", True
    if c["doc_type"] == "off_topic":
        c["default_excluded"] = True
        c["flags"].append("off-topic (not claims material)")
    if c["doc_type"] == "archive_note":
        c["default_excluded"] = True
    if c["status"] in ("archived", "draft", "under_review") or c["owner"] == "other" or c["doc_type"] in ("off_topic", "archive_note"):
        c["authority"] = 0
    if not c["readable"]:
        if c["status"] == "in_force":
            c["status"] = "unknown"
    if c["status"] == "in_force" and c["effective_to"] and c["effective_to"] < TODAY.isoformat():
        c["status"] = "lapsed"
    if quarantined:
        c["quarantined"] = quarantined
        c["flags"].append(f"instruction to AI quarantined ({quarantined} sentences)")
    return c


def apply_chains(cards):
    """Cross-file pass: a circular named in another's 'withdraws' is withdrawn; one it 'supersedes' is withdrawn too."""
    by_no = {c["doc_no"]: c for c in cards if c.get("doc_no")}
    for c in cards:
        for kind, ids in (("withdrawn", c["withdraws"]), ("replaced", c["supersedes"])):
            for i in ids:
                t = by_no.get(i)
                if t is not None and t["status"] not in ("archived", "draft"):
                    t["status"] = "withdrawn"
                    t["flags"].append(f"{kind} by {c['doc_no']}")
                    if c.get("effective_from") and not t["effective_to"]:
                        t["effective_to"] = c["effective_from"]


def enrich(card, text):  # optional LLM enrichment hook, off by default
    return card
