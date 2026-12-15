"""V3.1 experimental suppress-only proof gate for citations.

Not a contradiction or entailment system. Never invents or substitutes a span.
"""
import re
import unicodedata

EXPLICIT_MISSING = re.compile(
    r"\b(?:not\s+(?:given|stated|listed|specified|provided|disclosed|published|recorded)"
    r"|(?:does|do|did)\s+not\s+(?:give|state|list|specify|provide|disclose|publish|record))\b",
    flags=re.IGNORECASE,
)


def canonical(s):
    return " ".join(unicodedata.normalize("NFKC", s).casefold().split())


def suppress_line(text, start, end):
    if not 0 <= start < end <= len(text):
        return True
    a = max(text.rfind("\n", 0, start), text.rfind("\r", 0, start)) + 1
    endings = [p for sep in "\r\n" if (p := text.find(sep, end)) >= 0]
    b = min(endings, default=len(text))
    if "\n" in text[a:b] or "\r" in text[a:b] or EXPLICIT_MISSING.search(text[a:b]):
        return True
    # If multiple lines assert the exact same nontrivial surrounding clause
    # but supply a different slot, there may be an unresolved discrepancy.
    # Require a whitespace-delimited slot and at least three prefix words.
    lead, tail = text[a:start], text[end:b]
    if not lead or not lead[-1].isspace() or (tail and tail[0].isalnum()):
        return False
    prefix = canonical(lead)
    suffix = canonical(tail)
    value = canonical(text[start:end])
    if len(prefix.split()) < 3 or not value or len(value) > 96:
        return False
    for raw in text.splitlines():
        line = canonical(raw)
        if not line.startswith(prefix + " ") or (suffix and not line.endswith(suffix)):
            continue
        stop = len(line) - len(suffix)
        if stop <= len(prefix):
            continue
        slot = line[len(prefix):stop].strip()
        if not slot or len(slot) > 96 or len(slot.split()) > 8:
            continue
        # Sentence punctuation and spacing must not itself create a conflict.
        if slot.strip(" .,;:!?") != value.strip(" .,;:!?"):
            return True
    return False


def apply(row, result):
    if result["status"] == "abstain":
        return result
    docs = {d["id"]:d["text"] for d in row["documents"]}
    for c in result["citations"]:
        text = docs.get(c["document_id"], "")
        if text[c["start"]:c["end"]] != c["quote"] or suppress_line(text,c["start"],c["end"]):
            return {"id":row["id"], "status":"abstain", "citations":[]}
    return result
