"""Opt-in local ASGI app for request-only lexical evidence over uploaded text."""

import os
import re
import unicodedata
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from python_multipart.exceptions import MultipartParseError
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import FileResponse, JSONResponse

from .body_limit import SECURITY_RESPONSE_HEADERS, CompareBodyLimit, _permitted_browser_context
from .corpus_pdf import MAX_PDF_DOCUMENTS, PdfWorkerUnavailable, search_pdf_corpus
from .corpus_search_cli import (
    MAX_CORPUS_BYTES,
    MAX_DOCUMENTS,
    CorpusSource,
    SearchError,
    _query_terms,
    search_corpus,
)
from .document_ingestion import MAX_SOURCE_BYTES, IngestionError
from .pdf_closing_time import inspect_closing_time
from .trained_pdf_qa import inspect_trained_pdf

SUPPORTED_SUFFIXES = frozenset({"txt", "md", "markdown", "csv"})
BIDI_FORMAT = frozenset({"LRE", "RLE", "LRO", "RLO", "PDF", "LRI", "RLI", "FSI", "PDI"})
MAX_UPLOAD_BODY = MAX_CORPUS_BYTES + 64 * 1024
MAX_ACTIVE_UPLOADS = 2
BAD_FORM = "Use one question field and one to eight files fields."


class CorpusBodyLimit(CompareBodyLimit):
    path = "/api/experimental/corpus-search"
    upload_kind = "corpus uploads"
    upload_label = "Corpus upload"
    origin_description = "corpus search"

    @staticmethod
    def body_bytes_limit() -> int:
        return MAX_UPLOAD_BODY

    @staticmethod
    def active_limit() -> int:
        return MAX_ACTIVE_UPLOADS


class LocalDocumentChatLimit(CorpusBodyLimit):
    path = "/api/experimental/document-chat"

    def permitted_browser_context(self, scope: dict) -> bool:
        return _permitted_browser_context(scope, LOCAL_CHAT_ORIGINS)

    async def __call__(self, scope, receive, send):
        if scope.get("type") == "http" and scope.get("path") == self.path:
            headers = scope.get("headers", [])
            hosts = [v for k, v in headers if k.lower() == b"host"]
            origins = [v for k, v in headers if k.lower() == b"origin"]
            client = scope.get("client")
            if (
                len(hosts) != 1 or hosts[0] not in LOCAL_CHAT_HOSTS
                or not client or client[0] not in {"127.0.0.1", "::1"}
                or (origins and origins != [b"http://" + hosts[0]])
            ):
                await self._reject(
                    scope, receive, send, status=403, detail="Local document chat only.",
                )
                return
        await super().__call__(scope, receive, send)


LOCAL_CHAT_HOSTS = {
    f"{name}:{port}".encode("ascii") for name in ("127.0.0.1", "localhost")
    for port in (8000, 8189, 8190, 8191)
}
LOCAL_CHAT_ORIGINS = frozenset(b"http://" + host for host in LOCAL_CHAT_HOSTS)
LOCAL_CHAT_ASSET_HOSTS = {host.decode("ascii") for host in LOCAL_CHAT_HOSTS}


def _trusted_pdf_preview() -> bool:
    return os.environ.get("NOTICEBRIDGE_TRUSTED_PDF_PREVIEW") == "1"


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(CorpusBodyLimit)
app.add_middleware(LocalDocumentChatLimit)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.update(SECURITY_RESPONSE_HEADERS)
    return response


DEMO_ROOT = Path(__file__).with_name("demo")
DEMO_HOSTS = {"127.0.0.1:8000", "localhost:8000"}
DEMO_CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "form-action 'none'; base-uri 'none'; frame-ancestors 'none'"
)


def _demo_asset(
    request: Request, name: str, kind: str, *, allowed_hosts=DEMO_HOSTS,
) -> FileResponse:
    host = request.headers.get("host")
    client = request.client
    if host not in allowed_hosts or client is None or client.host not in {"127.0.0.1", "::1"}:
        raise HTTPException(404, "Not found.")
    return FileResponse(
        DEMO_ROOT / name, media_type=kind, headers={"Content-Security-Policy": DEMO_CSP}
    )


@app.get("/experimental/corpus")
async def demo_page(request: Request):
    return _demo_asset(request, "index.html", "text/html")


@app.get("/experimental/corpus.js")
async def demo_script(request: Request):
    return _demo_asset(request, "corpus.js", "text/javascript")


@app.get("/experimental/corpus.css")
async def demo_styles(request: Request):
    return _demo_asset(request, "corpus.css", "text/css")


def _source_name(name: str | None, *, allow_pdf: bool = False) -> str:
    if (
        not name
        or len(name) > 200
        or any(ch in "/\\:" or unicodedata.category(ch) in {"Cc", "Cs"} for ch in name)
        or any(unicodedata.bidirectional(ch) in BIDI_FORMAT for ch in name)
    ):
        raise HTTPException(422, "Invalid upload display name.")
    stem, dot, suffix = name.rpartition(".")
    allowed = SUPPORTED_SUFFIXES | {"pdf"} if allow_pdf else SUPPORTED_SUFFIXES
    if not dot or not stem.strip() or suffix.lower() not in allowed:
        raise HTTPException(415, "Only TXT, Markdown and CSV uploads are supported.")
    return name


async def _read_uploads(
    request: Request, *, allow_pdf: bool = False,
) -> tuple[str, tuple[CorpusSource, ...]]:
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != (
        "multipart/form-data"
    ):
        raise HTTPException(415, "Use multipart/form-data.")
    try:
        form = await request.form(max_files=MAX_DOCUMENTS, max_fields=1, max_part_size=4096)
    except (StarletteHTTPException, MultipartParseError):
        raise HTTPException(422, BAD_FORM) from None
    try:
        questions = form.getlist("question")
        files = form.getlist("files")
        if (
            set(form) != {"question", "files"}
            or len(questions) != 1
            or not isinstance(questions[0], str)
            or not 1 <= len(files) <= MAX_DOCUMENTS
            or not all(isinstance(upload, UploadFile) for upload in files)
        ):
            raise HTTPException(422, BAD_FORM)
        names = [_source_name(upload.filename, allow_pdf=allow_pdf) for upload in files]
        pdf_count = sum(name.lower().endswith(".pdf") for name in names)
        if pdf_count and (pdf_count != len(names) or pdf_count > MAX_PDF_DOCUMENTS):
            raise HTTPException(415, "Select one or two PDFs without mixing formats.")
        sources = []
        remaining = MAX_CORPUS_BYTES
        for name, upload in zip(names, files, strict=True):
            cap = min(remaining, MAX_SOURCE_BYTES)
            data = await upload.read(cap + 1)
            if len(data) > cap:
                raise HTTPException(413, "Source or corpus byte limit exceeded.")
            remaining -= len(data)
            sources.append(CorpusSource(name, data))
        return questions[0], tuple(sources)
    finally:
        await form.close()


@app.post(CorpusBodyLimit.path)
async def corpus_search(request: Request):
    question, sources = await _read_uploads(request)
    try:
        result = await run_in_threadpool(search_corpus, sources, question)
    except IngestionError as exc:
        code = 415 if exc.code == "format" else 422
        raise HTTPException(code, "Unsupported or invalid document content.") from None
    except SearchError:
        raise HTTPException(422, "Invalid or over-limit corpus or question.") from None
    return JSONResponse(result)


@app.get("/experimental/document-chat")
async def document_chat_page(request: Request):
    return _demo_asset(
        request, "document-chat.html", "text/html", allowed_hosts=LOCAL_CHAT_ASSET_HOSTS,
    )


@app.get("/experimental/document-chat.js")
async def document_chat_script(request: Request):
    return _demo_asset(
        request, "document-chat.js", "text/javascript", allowed_hosts=LOCAL_CHAT_ASSET_HOSTS,
    )


@app.get("/experimental/document-chat.css")
async def document_chat_styles(request: Request):
    return _demo_asset(
        request, "document-chat.css", "text/css", allowed_hosts=LOCAL_CHAT_ASSET_HOSTS,
    )


@app.get("/experimental/document-chat/config")
async def document_chat_config(request: Request):
    if (
        request.headers.get("host") not in LOCAL_CHAT_ASSET_HOSTS
        or request.client is None or request.client.host not in {"127.0.0.1", "::1"}
    ):
        raise HTTPException(404, "Not found.")
    state = {"trusted_pdf_preview": _trusted_pdf_preview()}
    if os.environ.get("NOTICEBRIDGE_EXPERIMENTAL_OVERVIEW") == "1":
        state["trained_overview"] = True
    return state


@app.post(LocalDocumentChatLimit.path)
async def document_chat_turn(request: Request):
    question, sources = await _read_uploads(request, allow_pdf=_trusted_pdf_preview())
    # Recognize only the verified time-of-day question. Do not treat a date-only
    # question, an inferred follow-up, or an applicant-specific question as equal.
    requested_time = re.fullmatch(
        r"(?:what time do applications close|what is the application closing time)[?.]?",
        question.strip(), re.IGNORECASE | re.ASCII,
    )
    try:
        _query_terms(question)  # Apply the same bounds to every chat mode.
        if sources[0].filename.lower().endswith(".pdf"):
            if requested_time:
                result = await run_in_threadpool(inspect_closing_time, sources)
            elif os.environ.get("NOTICEBRIDGE_EXPERIMENTAL_TRAINED_PDF_QA") == "1":
                result = await run_in_threadpool(inspect_trained_pdf, sources, question)
            else:
                result = await run_in_threadpool(search_pdf_corpus, sources, question)
        else:
            result = await run_in_threadpool(search_corpus, sources, question)
    except (IngestionError, SearchError):
        raise HTTPException(422, "Invalid or over-limit document or question.") from None
    except PdfWorkerUnavailable:
        raise HTTPException(503, "The local PDF reader could not complete this request.") from None
    return JSONResponse(result)
