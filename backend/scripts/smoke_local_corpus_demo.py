"""Opt-in fictional Chromium smoke against one real loopback ASGI server."""
from __future__ import annotations

import argparse
import json
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

BASE = "http://127.0.0.1:8000"
PAGE = BASE + "/experimental/corpus"
API = BASE + "/api/experimental/corpus-search"
NOTICE = "Applications close on 18 January 2027 at 5:00 PM IST."
CONTROL = "Applications close on 20 January 2027 at 5:00 PM IST. <script>fictional text</script>"


def ready(server: subprocess.Popen) -> None:
    for _ in range(30):
        if server.poll() is not None:
            raise RuntimeError("Loopback server exited before it was ready")
        try:
            with urlopen(PAGE, timeout=0.5) as response:
                if response.status == 200:
                    return
        except URLError:
            time.sleep(0.1)
    raise RuntimeError("Loopback server did not become ready")


def run(chromium: Path) -> dict:
    from playwright.sync_api import expect, sync_playwright

    with socket.socket() as probe:
        if probe.connect_ex(("127.0.0.1", 8000)) == 0:
            raise RuntimeError("Port 8000 is already in use; did not start a server")
    with subprocess.Popen(
        [
            sys.executable, "-m", "uvicorn", "noticebridge.corpus_upload_api:app",
            "--host", "127.0.0.1", "--port", "8000", "--no-proxy-headers",
            "--no-access-log", "--log-level", "warning",
        ]
    ) as server:
        try:
            ready(server)
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(
                    executable_path=str(chromium), headless=True,
                    args=["--disable-background-networking"],
                )
                try:
                    context = browser.new_context(service_workers="block")
                    allowed = {PAGE, PAGE + ".js", PAGE + ".css", API}
                    unexpected = []
                    errors = []
                    observed_requests = []

                    def filter_requests(route):
                        if route.request.url in allowed:
                            observed_requests.append((route.request.method, route.request.url))
                            route.continue_()
                        else:
                            unexpected.append(route.request.url)
                            route.abort()

                    context.route("**/*", filter_requests)
                    page = context.new_page()
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    page.goto(PAGE, wait_until="load", timeout=8000)
                    heading = page.get_by_role("heading", name="Find a source passage")
                    expect(heading).to_be_visible()
                    page.get_by_label("Source files").set_input_files([
                        {"name": "notice.txt", "mimeType": "text/plain", "buffer": NOTICE.encode()},
                        {"name": "<b>update.txt", "mimeType": "text/plain",
                         "buffer": CONTROL.encode()},
                    ])

                    def ask(question):
                        page.get_by_label("Question or search terms").fill(question)
                        with page.expect_response(
                            lambda response: response.url == API
                            and response.request.method == "POST",
                            timeout=8000,
                        ) as submitted:
                            page.get_by_role("button", name="Find evidence").click()
                        response = submitted.value
                        assert response.status == 200, response.status
                        return response.json()

                    excerpts = ask("When do applications close?")
                    expect(page.get_by_role("status")).to_contain_text("2 matching source excerpts")
                    expect(page.locator("blockquote")).to_have_text(
                        [NOTICE, CONTROL], use_inner_text=True
                    )
                    expect(page.locator("#results strong").first).to_contain_text(
                        "notice.txt · source 1, line 1"
                    )
                    expect(page.locator("#results strong").last).to_contain_text("<b>update.txt")
                    assert page.locator("#results script, #results b").count() == 0
                    assert excerpts["citations"][0]["location"]["start_line"] == 1
                    assert excerpts["citations"][0]["location"]["end_line"] == 1
                    control = ask("Where is the venue?")
                    expect(page.get_by_role("status")).to_have_text(
                        "No evidence found in the selected files."
                    )
                    expect(page.locator("blockquote")).to_have_count(0)
                    assert control["status"] == "abstain" and control["citations"] == []
                    assert unexpected == [] and errors == [], (unexpected, errors)
                    assert sorted(observed_requests) == sorted([
                        ("GET", PAGE), ("GET", PAGE + ".css"), ("GET", PAGE + ".js"),
                        ("POST", API), ("POST", API),
                    ]), observed_requests
                    return {
                        "browser": browser.version,
                        "backend": "real loopback Uvicorn",
                        "exact_text": NOTICE,
                        "source": "notice.txt · source 1, line 1",
                        "conflict_candidates": len(excerpts["citations"]),
                        "literal_markup": True,
                        "unrelated_question": control["status"],
                        "browser_requests": observed_requests,
                        "unexpected_requests": unexpected,
                        "page_errors": errors,
                    }
                finally:
                    browser.close()
        finally:
            server.terminate()
            try:
                server.wait(timeout=3)
            except subprocess.TimeoutExpired:
                server.kill()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium", type=Path, required=True)
    print(json.dumps(run(parser.parse_args().chromium.resolve()), indent=2))
