"""Native Chromium user flow for the loopback chat prototype, using only fictional PDFs."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import URLError
from urllib.request import urlopen

import pymupdf
from playwright.sync_api import expect, sync_playwright

ORIGIN = "http://127.0.0.1:8189"


def pdf(text):
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((30, 90), text)
        return doc.tobytes()


def smoke():
    env = dict(os.environ, NOTICEBRIDGE_TRUSTED_PDF_PREVIEW="1", PYTHONDONTWRITEBYTECODE="1")
    try:
        with urlopen(f"{ORIGIN}/experimental/document-chat/config", timeout=0.5):
            raise RuntimeError("An existing listener occupies the preview port")
    except URLError:
        pass
    with TemporaryDirectory() as temp:
        log = Path(temp, "server.log")
        with log.open("wb") as output:
            process = subprocess.Popen(
                [sys.executable, "-B", "-m", "uvicorn", "noticebridge.corpus_upload_api:app",
                 "--host", "127.0.0.1", "--port", "8189", "--no-proxy-headers"],
                env=env, stdout=output, stderr=subprocess.STDOUT,
            )
        try:
            for _ in range(45):
                if process.poll() is not None:
                    raise RuntimeError(log.read_text(errors="replace"))
                try:
                    with urlopen(f"{ORIGIN}/experimental/document-chat/config", timeout=0.8) as r:
                        assert json.load(r) == {"trusted_pdf_preview": True}
                    break
                except URLError:
                    time.sleep(0.25)
            else:
                raise TimeoutError("Private preview did not start")
            with sync_playwright() as p:
                chrome = os.environ.get("NOTICEBRIDGE_CHROMIUM")
                browser = p.chromium.launch(executable_path=chrome)
                try:
                    page = browser.new_page(viewport={"width": 320, "height": 760})
                    outside = []
                    def request(route):
                        if route.request.url.startswith(ORIGIN + "/"):
                            route.continue_()
                        else:
                            outside.append(route.request.url)
                            route.abort()
                    page.route("**/*", request)
                    assert page.goto(f"{ORIGIN}/experimental/document-chat").ok
                    pdf_notice = page.get_by_text("Trusted PDF preview is enabled", exact=False)
                    expect(pdf_notice).to_be_visible()
                    original = {"name": "original.pdf", "mimeType": "application/pdf",
                                "buffer": pdf("Applications close at 17:00 UTC.")}
                    revised = {"name": "revised.pdf", "mimeType": "application/pdf",
                               "buffer": pdf("Applications close at 18:15 UTC.")}
                    chooser = page.get_by_label("Choose source files")
                    chooser.set_input_files(original)
                    logbook = page.get_by_role("log")
                    for question in ("What time do applications close?", "Where is the venue?"):
                        page.get_by_label("Your question").fill(question)
                        page.get_by_role("button", name="Send question").click()
                        expect(page.get_by_role("status")).to_contain_text("Done.")
                    expect(logbook).to_contain_text("17:00 UTC")
                    expect(logbook).to_contain_text("original.pdf, page 1, extracted line 1")
                    expect(logbook).to_contain_text("No supported answer")
                    expect(logbook.locator(":scope > li")).to_have_count(2)
                    chooser.set_input_files([original, revised])
                    expect(logbook.locator(":scope > li")).to_have_count(0)
                    page.get_by_label("Your question").fill("What time do applications close?")
                    page.get_by_role("button", name="Send question").click()
                    expect(logbook).to_contain_text("The sources disagree")
                    expect(logbook.locator("blockquote")).to_have_count(2)
                    assert page.evaluate("document.documentElement.scrollWidth") <= 321
                    page.set_viewport_size({"width": 1440, "height": 930})
                    shot = os.environ.get("NOTICEBRIDGE_PREVIEW_SCREENSHOT")
                    if shot:
                        page.screenshot(path=shot)
                    page.get_by_role("button", name="Clear documents and chat").click()
                    expect(logbook.locator(":scope > li")).to_have_count(0)
                    expect(chooser).to_be_focused()
                    assert not outside, outside
                    print(json.dumps({"pdf_answers": "supported, abstain, conflict",
                                      "chat_history": "retained until source change",
                                      "screens": [320, 1440], "external_requests": 0}))
                finally:
                    browser.close()
        finally:
            process.terminate()
            try:
                process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


if __name__ == "__main__":
    smoke()
