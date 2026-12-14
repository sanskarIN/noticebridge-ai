"""Opt-in Q&A transport, provenance, abstention and deterministic fallback."""

import json
from dataclasses import replace

import httpx
import pytest

from noticebridge import grounded_answer
from noticebridge.document_search import SearchAnswer, SearchHit


def search_result():
    return SearchAnswer(
        question="When does registration close?",
        status="matches",
        hits=(SearchHit(
            "revised", "private.pdf", 2, "Registration deadline is 20 June.",
            1.0, "native_text_layer", 11, ("register",),
        ),),
        searched_pages=3,
        indexed_passages=10,
        uncovered_pages={"original": [], "revised": []},
        truncated_pages={"original": [], "revised": []},
        matching_roles=("revised",),
        authority_verified=False,
        comparison_verified=False,
        warnings=(),
        limitation="Not official verification",
    )


@pytest.fixture
def fake_ollama(monkeypatch):
    calls = []
    mode = {"status": {"cloud": {"disabled": True}}}
    model = "qwen2.5:3b"
    monkeypatch.delenv("NOTICEBRIDGE_QA_MODEL", raising=False)

    def streamed(payload):
        return httpx.Response(200, stream=httpx.ByteStream(json.dumps(payload).encode()))

    def dispatch(request):
        body = json.loads(request.content) if request.content else None
        calls.append((str(request.url), body))
        path = request.url.path
        if path == "/api/status":
            if mode.get("redirect"):
                return httpx.Response(302, headers={"Location": "https://example.invalid/"})
            return streamed(mode["status"])
        if path == "/api/tags":
            return streamed({"models": [{
                "name": model, "digest": "a" * 64, **mode.get("tags", {}),
            }]})
        assert path == "/api/generate"
        if mode.get("oversize"):
            return httpx.Response(200, stream=httpx.ByteStream(b"x" * 65537))
        return streamed({
            "model": model, "done": True, "done_reason": "stop",
            "response": mode.get("raw", '{"selected":["e1"]}'), **mode.get("envelope", {}),
        })

    actual = httpx.AsyncClient

    def make_client(**kw):
        assert not kw["trust_env"] and not kw["follow_redirects"]
        assert kw["headers"]["Accept-Encoding"] == "identity"
        return actual(transport=httpx.MockTransport(dispatch), **kw)

    monkeypatch.setattr(grounded_answer.httpx, "AsyncClient", make_client)
    return calls, mode


def test_valid_selection_only_uses_host_supplied_citation(fake_ollama):
    calls, _ = fake_ollama
    result = grounded_answer.add_grounded_answer(search_result(), {"revised": "b" * 64})
    assert result["status"] == "model_selected_source_excerpts"
    assert result["model_inventory"] == {"name": "qwen2.5:3b", "digest": "a" * 64}
    assert result["authority_verified"] is False
    assert result["meaning_or_applicability_verified"] is False
    assert result["citations"] == [{
        "evidence_id": f"revised:{'b' * 64}:2:11", "document": "private.pdf",
        "document_id": "revised", "page": 2, "quote": "Registration deadline is 20 June.",
        "sha256": "b" * 64, "extraction_method": "native_text_layer",
    }]
    assert [url for url, _ in calls] == [
        "http://127.0.0.1:11434/api/status", "http://127.0.0.1:11434/api/tags",
        "http://127.0.0.1:11434/api/generate",
    ]
    assert calls[0][1] is calls[1][1] is None
    prompt = calls[2][1]["prompt"]
    assert "Registration deadline is 20 June." in prompt
    assert "private.pdf" not in prompt and "b" * 64 not in prompt
    assert "untrusted data" in calls[2][1]["system"]
    assert "tools" not in calls[2][1]
    assert calls[2][1]["think"] is False


@pytest.mark.parametrize("change,call_count", [
    ({"status": {"cloud": {"disabled": False}}}, 1),
    ({"status": {"cloud": {"disabled": 1}}}, 1),
    ({"status": {}}, 1),
    ({"redirect": True}, 1),
    ({"tags": {"name": "different:3b"}}, 2),
    ({"tags": {"remote_host": "https://example.invalid"}}, 2),
    ({"tags": {"digest": None}}, 2),
    ({"oversize": True}, 3),
    ({"raw": '{"selected":["e99"]}'}, 3),
    ({"raw": '{"selected":["e1","e1"]}'}, 3),
    ({"raw": '{"selected":["e1"],"answer":"unsupported eligibility"}'}, 3),
    ({"raw": '{"selected":["e1"],"selected":[]}'}, 3),
    ({"envelope": {"done_reason": "length"}}, 3),
    ({"envelope": {"remote_model": "anything"}}, 3),
])
def test_invalid_responses_never_emit_model_content(fake_ollama, change, call_count):
    calls, mode = fake_ollama
    mode.update(change)
    result = grounded_answer.add_grounded_answer(search_result(), {"revised": "b" * 64})
    assert result["status"] == "deterministic_fallback_model_unavailable_or_invalid"
    assert result["citations"] == []
    assert len(calls) == call_count
    assert all(body is None for _, body in calls[:2])


def test_abstention_is_distinct_from_rejected_output(fake_ollama):
    _, mode = fake_ollama
    mode["raw"] = '{"selected":[]}'
    assert grounded_answer.add_grounded_answer(search_result(), {})["status"] == "model_abstained"


@pytest.mark.parametrize("changed", [
    {"status": "limited"}, {"hits": ()},
    {"uncovered_pages": {"original": [1], "revised": []}},
    {"truncated_pages": {"original": [], "revised": [2]}},
    {"hits": search_result().hits * 9},
])
def test_insufficient_evidence_never_contacts_model(fake_ollama, changed):
    calls, _ = fake_ollama
    result = grounded_answer.add_grounded_answer(replace(search_result(), **changed), {})
    assert result["status"] == "deterministic_only_insufficient_or_limited"
    assert not calls


def test_prompt_budget_rejects_escaped_payload_without_clipping_or_sending(fake_ollama):
    calls, _ = fake_ollama
    base = search_result()
    hit = replace(base.hits[0], text="\x00" * 480)
    search = replace(base, hits=(hit,) * 8)
    result = grounded_answer.add_grounded_answer(search, {})
    assert result["status"] == "deterministic_fallback_model_unavailable_or_invalid"
    assert not calls
