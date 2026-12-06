"""Security contract for the manual GitHub Pages showcase deployment."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "pages.yml"


def _workflow() -> str:
    return WORKFLOW.read_text(encoding="utf-8")


def test_pages_deployment_is_manual_only():
    text = _workflow()
    assert "workflow_dispatch:" in text
    assert "\n  push:" not in text
    assert "\n  pull_request:" not in text
    assert "\n  schedule:" not in text


def test_pages_deploys_only_the_static_showcase():
    text = _workflow()
    assert "npm run build:showcase" in text
    assert "frontend/dist-showcase" in text
    assert "npm run build\n" not in text
    assert "uvicorn" not in text
    assert "noticebridge.api" not in text


def test_pages_deployment_has_narrow_deployment_permissions():
    text = _workflow()
    assert "contents: read" in text
    assert "pages: write" in text
    assert "id-token: write" in text
    assert "name: github-pages" in text


def test_pages_actions_are_sha_pinned():
    text = _workflow()
    assert (
        "actions/upload-pages-artifact@"
        "fc324d3547104276b827a68afc52ff2a11cc49c9"
    ) in text
    assert (
        "actions/deploy-pages@"
        "368f82528645a54fb793d4d04e342629a3f51346"
    ) in text
