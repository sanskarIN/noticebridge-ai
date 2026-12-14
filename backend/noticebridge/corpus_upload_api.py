"""Opt-in local ASGI app for request-only lexical evidence over uploaded text."""

import unicodedata
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from python_multipart.exceptions import MultipartParseError
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import FileResponse, JSONResponse

from .body_limit import SECURITY_RESPONSE_HEADERS, CompareBodyLimit
from .corpus_search_cli import (
    MAX_CORPUS_BYTES,
    MAX_DOCUMENTS,
    CorpusSource,
    SearchError,
    search_corpus,
)
from .document_ingestion import MAX_SOURCE_BYTES, IngestionError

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


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(CorpusBodyLimit)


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


def _demo_asset(request: Request, name: str, kind: str) -> FileResponse:
    host = request.headers.get("host")
    client = request.client
    if host not in DEMO_HOSTS or client is None or client.host not in {"127.0.0.1", "::1"}:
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


def _source_name(name: str | None) -> str:
    if (
        not name
        or len(name) > 200
        or any(ch in "/\\:" or unicodedata.category(ch) in {"Cc", "Cs"} for ch in name)
        or any(unicodedata.bidirectional(ch) in BIDI_FORMAT for ch in name)
    ):
        raise HTTPException(422, "Invalid upload display name.")
    stem, dot, suffix = name.rpartition(".")
    if not dot or not stem.strip() or suffix.lower() not in SUPPORTED_SUFFIXES:
        raise HTTPException(415, "Only TXT, Markdown and CSV uploads are supported.")
    return name


async def _read_uploads(request: Request) -> tuple[str, tuple[CorpusSource, ...]]:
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
        names = [_source_name(upload.filename) for upload in files]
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
