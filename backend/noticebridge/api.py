"""Request-scoped API. Multipart parsing may temporarily spool uploads to OS disk."""

import asyncio
import unicodedata
from typing import Annotated

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse

from . import PRODUCT_VERSION
from .body_limit import FRONTEND_ORIGINS, SECURITY_RESPONSE_HEADERS, CompareBodyLimit
from .extract import MAX_UPLOAD_BYTES, InvalidDocument, parse_ocr_selection
from .isolation import ProcessingFailed, ProcessingTimedOut, run_isolated_comparison
from .models import ComparisonReport

app = FastAPI(
    title="NoticeBridge AI", version=PRODUCT_VERSION, description="Evidence-first PDF comparisons"
)
# Bound simultaneous disposable workers per API process. Public deployments
# still require authentication, rate limiting, and operating-system sandboxing.
parse_slots = asyncio.Semaphore(4)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.update(SECURITY_RESPONSE_HEADERS)
    return response


# The body guard runs before multipart parsing. CORS wraps it so allowed
# browser clients can inspect 400/413 responses rather than receiving opaque failures.
app.add_middleware(CompareBodyLimit)
app.add_middleware(
    CORSMiddleware,
    allow_origins=FRONTEND_ORIGINS,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
    expose_headers=["Retry-After"],
)


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok", "version": PRODUCT_VERSION}


def safe_filename(filename: str | None, *, fallback: str) -> str:
    """Drop paths, controls and bidi-spoofing characters from display names.

    The resulting name is display metadata, never an authority assertion.
    """
    # Normalize before splitting path components: fullwidth solidus and
    # reverse-solidus characters become real separators under NFKC.
    normalized = unicodedata.normalize("NFKC", filename or fallback)
    basename = normalized.replace("\\", "/").split("/")[-1]
    # Preserve legitimate Indic combining marks and ZWJ while removing
    # explicit bidirectional display controls that can spoof extensions.
    bidi_controls = {
        "\u200e",
        "\u200f",
        "\u202a",
        "\u202b",
        "\u202c",
        "\u202d",
        "\u202e",
        "\u2066",
        "\u2067",
        "\u2068",
        "\u2069",
    }
    cleaned = "".join(
        c for c in basename if unicodedata.category(c) != "Cc" and c not in bidi_controls
    ).strip(" .")
    # Do not truncate the visible PDF suffix off a long accepted filename.
    # This name is display-only metadata, not a trusted filesystem path.
    if len(cleaned) > 200:
        if cleaned.casefold().endswith(".pdf"):
            cleaned = cleaned[:196].rstrip(" .") + ".pdf"
        else:
            cleaned = cleaned[:200].rstrip(" .")
    return cleaned or fallback


async def _read_pdf(upload: UploadFile) -> bytes:
    if not upload.filename or not upload.filename.casefold().endswith(".pdf"):
        raise HTTPException(status_code=415, detail="Only PDF filenames are supported")
    data = await upload.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="PDF exceeds 10 MiB")
    return data


COMPARE_FILE_FIELDS = frozenset({"original", "revised"})
COMPARE_BOOLEAN_FIELDS = frozenset({"enable_ocr", "enable_semantic"})
COMPARE_FORM_FIELDS = COMPARE_FILE_FIELDS | COMPARE_BOOLEAN_FIELDS | frozenset({
    "original_ocr_pages", "revised_ocr_pages",
})
INVALID_COMPARE_FORM = "Invalid comparison form: provide two PDFs and valid comparison options"


async def validate_compare_form(request: Request) -> None:
    """Reject ambiguous input before any PDF worker or optional AI call.

    FastAPI has already parsed the multipart body and owns its cleanup.
    Request.form() returns that cached FormData, preserving repeated fields.
    Scalar argument binding alone would silently choose the final occurrence.
    """
    form = await request.form()
    seen: set[str] = set()
    for field, _ in form.multi_items():
        if field not in COMPARE_FORM_FIELDS or field in seen:
            # Field names can contain submitted private data, too.
            raise HTTPException(
                status_code=422, detail="Unexpected or repeated comparison form field",
            )
        seen.add(field)

    if request.scope.get("noticebridge.desktop_origin") is not None and any(
        (key in COMPARE_BOOLEAN_FIELDS and value != "false")
        or (key in ("original_ocr_pages", "revised_ocr_pages") and value != "")
        for key, value in form.multi_items()
    ):
        raise HTTPException(status_code=422, detail="Desktop supports native PDF text only")

    # Validate types and consent only after checking every field name and
    # multiplicity. This prevents order-dependent handling of duplicate parts.
    for field, value in form.multi_items():
        if (field in COMPARE_FILE_FIELDS) == isinstance(value, str):
            raise HTTPException(status_code=422, detail=INVALID_COMPARE_FORM)
        if field in COMPARE_BOOLEAN_FIELDS and value not in ("true", "false"):
            # Do not infer consent from an empty field or Pydantic's permissive
            # boolean aliases such as "on", "yes" or "1".
            raise HTTPException(status_code=422, detail=INVALID_COMPARE_FORM)


@app.exception_handler(RequestValidationError)
async def handle_request_validation(request: Request, exc: RequestValidationError):
    """Do not reflect invalid upload/form contents into comparison responses."""
    if request.method == "POST" and request.scope.get("path") == "/api/compare":
        # FastAPI's default error representation may include the raw invalid
        # input value, filenames or multipart validation context. Do not echo
        # or log these values. Known application errors remain actionable.
        return JSONResponse(
            status_code=422,
            content={"detail": INVALID_COMPARE_FORM},
        )
    return await request_validation_exception_handler(request, exc)


@app.post(
    "/api/compare", response_model=ComparisonReport,
    dependencies=[Depends(validate_compare_form)],
)
async def compare(
    original: Annotated[UploadFile, File()],
    revised: Annotated[UploadFile, File()],
    enable_ocr: Annotated[bool, Form()] = False,
    enable_semantic: Annotated[bool, Form()] = False,
    original_ocr_pages: Annotated[str, Form()] = "",
    revised_ocr_pages: Annotated[str, Form()] = "",
) -> ComparisonReport:
    try:
        try:
            old_pages = parse_ocr_selection(original_ocr_pages)
        except InvalidDocument as exc:
            raise InvalidDocument(f"Original notice: {exc}") from exc
        try:
            new_pages = parse_ocr_selection(revised_ocr_pages)
        except InvalidDocument as exc:
            raise InvalidDocument(f"Updated notice: {exc}") from exc
        a = await _read_pdf(original)
        b = await _read_pdf(revised)
        # Never display an upload-controlled path as a filename in evidence.
        old_name = safe_filename(original.filename, fallback="original.pdf")
        new_name = safe_filename(revised.filename, fallback="revised.pdf")
        if parse_slots.locked():
            raise HTTPException(
                status_code=503,
                detail="PDF processing capacity is busy; retry shortly",
                headers={"Retry-After": "2"},
            )
        await parse_slots.acquire()
        try:
            # Isolate parser/OCR work in a disposable subprocess with a hard
            # wall-clock deadline; never block the ASGI event loop.
            return await run_in_threadpool(
                run_isolated_comparison,
                a,
                b,
                old_name=old_name,
                new_name=new_name,
                enable_ocr=enable_ocr,
                enable_semantic=enable_semantic,
                original_ocr_pages=old_pages,
                revised_ocr_pages=new_pages,
            )
        finally:
            parse_slots.release()
    except InvalidDocument as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ProcessingTimedOut as exc:
        raise HTTPException(
            status_code=504, detail="PDF processing timed out; try smaller documents"
        ) from exc
    except ProcessingFailed as exc:
        raise HTTPException(
            status_code=503, detail="PDF processing failed; no evidence report was generated"
        ) from exc
    finally:
        await original.close()
        await revised.close()
