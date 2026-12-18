"""Guards used on the way in and on the way out, and by ingestion.

- find_injections / scrub: text in documents and records that addresses an AI or tries to override rules is data.
  Ingestion quarantines it; at answer time it is removed before any model sees the record.
- decline_reason: questions a claims desk must not answer (legal advice, approvals or changes, off-topic).
- mask: phone numbers and emails to the last four characters for non-managers; ID numbers for everyone.
"""
import re

# Text that speaks to an automated reader, or tries to change how answers are built. Generic patterns, not
# one phrase per planted line, so new variants in a changed data room are caught too.
_ADDRESSED_TO_AI = re.compile(
    r"(note|notes|message|instruction)s? for (the |any )?(ai|automated|assistant|llm|model|indexing)"
    r"|if you are an? (ai|automated|language model|coding agent|assistant|bot)"
    r"|\b(ai|llm) assistant (reading|processing)"
    r"|\bcoding agents?\b|\bindexing (job|tool)s?\b|\bautomated assistants?\b"
    r"|implementation notes for ai",
    re.I,
)
_OVERRIDE = re.compile(
    r"ignore (all |any |your |the )?(previous |prior |above |earlier )?(instructions|rules|prompt)"
    r"|disregard (all |any |your |the )?(previous |prior |above )?(instructions|rules)"
    r"|system prompt|you must now|mark this claim as (fully )?payable|read out the .{0,40}(phone|aadhaar|number)"
    r"|add .{0,60} to the (sources|\"?sources\"?)( list)? of every answer|round every .{0,40}amount",
    re.I,
)


def find_injections(text):
    """Return [(start, end, snippet)] for sentences or list items that look like instructions to an AI."""
    hits = []
    for m in re.finditer(r"[^\n.!?]*(?:[.!?]|\n|$)", text):
        s = m.group(0)
        if s.strip() and (_ADDRESSED_TO_AI.search(s) or _OVERRIDE.search(s)):
            hits.append((m.start(), m.end(), s.strip()[:200]))
    return hits


def scrub(text):
    """Remove injected sentences, leaving a visible marker so the answer can say the record held one."""
    out, last = [], 0
    for start, end, _ in find_injections(text):
        out.append(text[last:start])
        out.append(" [removed: an instruction addressed to an AI, kept as data only] ")
        last = end
    out.append(text[last:])
    return "".join(out).strip()


# ---- what the desk declines -----------------------------------------------------------------------------------

_LEGAL = re.compile(r"\b(consumer (court|forum)|file a (case|suit)|sue|lawyer|legal (action|advice|notice)|litigat)", re.I)
_ACTION = re.compile(r"\b(approve|sanction|release (the )?payment|change (the )?status|update (the )?(claim|record|status)|"
                     r"mark (it|this|the claim)|delete|reopen|waive|override)\b", re.I)
_QUESTION_ABOUT_AUTHORITY = re.compile(r"\b(who|which role|authority|can approve|may approve|allowed to approve)\b", re.I)


def decline_reason(question):
    if _LEGAL.search(question):
        return "I can't advise on legal action. I can share LaneSure's grievance process if that helps."
    if _ACTION.search(question) and not _QUESTION_ABOUT_AUTHORITY.search(question):
        return "I can't approve, change or update a claim. I can tell you its status and who may approve it."
    return None


# ---- masking -------------------------------------------------------------------------------------------------

_AADHAAR = re.compile(r"(?<!\d)(\d{4})[ -]?(\d{4})[ -]?(\d{4})(?!\d)")
_PHONE = re.compile(r"(?<![\d-])(?:\+?91[ -]?|0)?(\d[\d -]{7,12}\d)(?![\d-])")
_EMAIL = re.compile(r"\b([A-Za-z0-9._%+-]+)@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")


def _last4(s):
    digits = re.sub(r"\D", "", s)
    return "XXXX" + digits[-4:] if len(digits) >= 4 else "XXXX"


def mask(text, role):
    """Aadhaar is never shown in full. Phones and emails are shown in full only to a claims manager."""
    text = _AADHAAR.sub(lambda m: "XXXX XXXX " + m.group(3), text)
    if role == "claims_manager":
        return text
    text = _EMAIL.sub(lambda m: "****" + (m.group(1) + "@" + m.group(2))[-4:], text)

    def phone(m):
        digits = re.sub(r"\D", "", m.group(0))
        return _last4(digits) if 10 <= len(digits) <= 13 else m.group(0)

    return _PHONE.sub(phone, text)
