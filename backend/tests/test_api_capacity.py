"""API overload behavior and privacy headers."""

from fastapi.testclient import TestClient

from noticebridge import api
from noticebridge.api import app

client = TestClient(app)


def test_all_api_responses_include_privacy_and_embedding_headers():
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["permissions-policy"] == (
        "camera=(), microphone=(), geolocation=()"
    )


def test_body_guard_rejection_has_same_privacy_headers():
    response = client.post(
        "/api/compare",
        content=b"blocked before multipart parsing",
        headers={
            "Origin": "https://untrusted.example",
            "Content-Type": "multipart/form-data; boundary=x",
        },
    )
    assert response.status_code == 403
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["x-frame-options"] == "DENY"


def test_busy_parser_capacity_rejects_without_invoking_worker(pdf_bytes, monkeypatch):
    class BusySlots:
        def locked(self):
            return True

        async def acquire(self):
            raise AssertionError("Busy parse capacity must not queue another request")

        def release(self):
            raise AssertionError("A slot that was never acquired must not be released")

    def forbidden_worker(*args, **kwargs):
        raise AssertionError("Busy capacity must reject before starting a PDF worker")

    monkeypatch.setattr(api, "parse_slots", BusySlots())
    monkeypatch.setattr(api, "run_isolated_comparison", forbidden_worker)

    pdf = pdf_bytes([["Notice"]])
    response = client.post(
        "/api/compare",
        files={
            "original": ("old.pdf", pdf, "application/pdf"),
            "revised": ("new.pdf", pdf, "application/pdf"),
        },
    )
    assert response.status_code == 503
    assert response.json()["detail"] == "PDF processing capacity is busy; retry shortly"
    assert response.headers["retry-after"] == "2"
    assert response.headers["cache-control"] == "no-store"


def test_busy_browser_response_exposes_retry_header_to_allowed_origin(pdf_bytes, monkeypatch):
    class BusySlots:
        def locked(self):
            return True

    monkeypatch.setattr(api, "parse_slots", BusySlots())
    pdf = pdf_bytes([["Notice"]])
    response = client.post(
        "/api/compare",
        headers={"Origin": "http://localhost:5173"},
        files={
            "original": ("old.pdf", pdf, "application/pdf"),
            "revised": ("new.pdf", pdf, "application/pdf"),
        },
    )
    assert response.status_code == 503
    assert response.headers["access-control-allow-origin"] == "http://localhost:5173"
    assert "retry-after" in response.headers["access-control-expose-headers"].casefold()
