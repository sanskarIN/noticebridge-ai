"""Opt-in bridge from local trained span predictions to literal PDF citations."""
from bisect import bisect_right
import os
import re

from .corpus_pdf import _citation, _read_pdf_corpus
from .pdf_closing_time import _marked_inactive

SCHEMA = "noticebridge-trained-pdf-evidence-v1"
MAX_MODEL_DOC_CHARS = 16_000

_OVERVIEW = re.compile(
    r"(?:what is (?:in )?(?:this|the|my) (?:pdf(?: file)?|document|notice|file)(?: about)?"
    r"|what does (?:this|the|my) (?:pdf|document|notice|file) cover"
    r"|(?:summarize|summarise|give me an overview of) (?:this|the|my) (?:pdf(?: file)?|document|notice|file))[?.!]?",
    re.ASCII | re.I,
)



def _decision(*, status="abstain", reason=None, answers=(), citations=()):
    return {
        "schema": SCHEMA,
        "status": status,
        "reason": reason,
        "answers": list(answers),
        "citations": list(citations),
        "authority_or_applicability_verified": False,
    }


def _line_table(document):
    marks = []
    chunks = []
    start = 0
    for line in document.lines:
        marks.append(start)
        chunks.append(line.text)
        start += len(line.text) + 1
    return "\n".join(chunks), marks


def _map_span(span, tables):
    # Model output is not evidence until bounded offsets replay exactly.
    if type(span) is not dict:
        return None
    doc_id = span.get("document_id")
    if type(doc_id) is not str or doc_id not in tables:
        return None
    slot, source, document, text, marks = tables[doc_id]
    start, end, quote = (span.get(k) for k in ("start", "end", "quote"))
    if (
        type(start) is not int or type(end) is not int or not 0 <= start < end <= len(text)
        or type(quote) is not str or not quote.strip() or text[start:end] != quote
    ):
        return None
    line_index = bisect_right(marks, start) - 1
    if line_index < 0:
        return None
    line = document.lines[line_index]
    if end > marks[line_index] + len(line.text):
        return None
    return slot, quote, _citation(slot, source, document, line)


def inspect_trained_pdf(sources, question, predictor=None, overview_predictor=None):
    documents = _read_pdf_corpus(sources)
    if any(document.unindexed_pages for document in documents):
        return _decision(reason="pdf_text_incomplete")
    if any(_marked_inactive(document.lines) for document in documents):
        return _decision(reason="source_marked_inactive")

    tables = {}
    for slot, (source, document) in enumerate(zip(sources, documents, strict=True), 1):
        text, marks = _line_table(document)
        if len(text) > MAX_MODEL_DOC_CHARS:
            return _decision(reason="model_document_limit")
        tables[str(slot)] = (slot, source, document, text, marks)

    row = {
        "id": "local-turn",
        "question": question,
        "documents": [{"id": key, "text": value[3]} for key, value in tables.items()],
    }
    if _OVERVIEW.fullmatch(" ".join(question.split())):
        if len(documents) != 1:
            return _decision(reason="overview_requires_one_pdf")
        if overview_predictor is None:
            if os.environ.get("NOTICEBRIDGE_EXPERIMENTAL_OVERVIEW") != "1":
                return _decision(reason="overview_unavailable")
            from .trained_overview_predictor import predict_overview as overview_predictor
        return _verified_overview(row, tables, overview_predictor)

    if predictor is None:
        from .trained_qa_predictor import predict as predictor
    result = predictor(row)
    if type(result) is not dict or result.get("id") != row["id"]:
        return _decision(reason="model_invalid_output")
    kind, raw = result.get("status"), result.get("citations")
    if kind == "abstain" and raw == []:
        return _decision(reason="model_no_supported_span")
    if type(raw) is not list or not 1 <= len(raw) <= 2:
        return _decision(reason="model_invalid_output")
    evidence = [_map_span(span, tables) for span in raw]
    if any(item is None for item in evidence):
        return _decision(reason="model_citation_failed_replay")

    if kind == "conflict":
        if len(evidence) != 2 or evidence[0][0] == evidence[1][0]:
            return _decision(reason="model_invalid_output")
        if evidence[0][1].casefold().strip() == evidence[1][1].casefold().strip():
            return _decision(reason="model_invalid_output")
        return _decision(status="possible_conflict", citations=[item[2] for item in evidence])
    if kind != "answer" or len(evidence) != 1:
        return _decision(reason="model_invalid_output")
    # The experimental scorer cannot certify that uncited documents agree.
    if len(documents) != 1:
        return _decision(reason="model_multisource_unverified")
    _, answer, citation = evidence[0]
    return _decision(status="answer", answers=[answer], citations=[citation])

def _verified_overview(row, tables, predictor):
    result = predictor(row)
    if type(result) is not dict or result.get("id") != row["id"]:
        return _decision(reason="model_invalid_output")
    spans = result.get("citations")
    if result.get("status") == "abstain" and spans == []:
        return _decision(reason="model_no_supported_span")
    if result.get("status") not in {"overview", "answer"} or type(spans) is not list or not 1 <= len(spans) <= 3:
        return _decision(reason="model_invalid_output")
    rows = [_map_span(span, tables) for span in spans]
    if any(item is None for item in rows):
        return _decision(reason="model_citation_failed_replay")
    if len({item[2]["evidence_id"] for item in rows}) != len(rows):
        return _decision(reason="model_invalid_output")
    if len({item[1].casefold().strip() for item in rows}) != len(rows):
        return _decision(reason="model_invalid_output")
    return _decision(status="overview", answers=[item[1] for item in rows],
                     citations=[item[2] for item in rows])
