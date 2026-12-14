# Private document chat preview

Run this experimental app only on a local machine or isolated private test
environment. It is not part of GitHub Pages, the public comparison service, or
the beta release. Its backend is stateless: the browser sends the selected
files with each independent question. Twelve turns are retained only in the
page; changing or clearing the sources erases the visible conversation. A
follow-up is not interpreted using earlier turns. Multipart processing can
use temporary server storage; this is not a secure-deletion guarantee.

From `backend` with the repository dependencies installed:

```sh
python -m uvicorn noticebridge.corpus_upload_api:app --host 127.0.0.1 --port 8189 --no-proxy-headers
```

Open `http://127.0.0.1:8189/experimental/document-chat`. The default supports
TXT, Markdown, and CSV excerpts (up to eight sources, each at most 2 MiB and
at most 4 MiB total). No model is called. A quote with a source fingerprint
does not prove factual correctness or the issuer's authority.

For **trusted or synthetic PDFs only**, set
`NOTICEBRIDGE_TRUSTED_PDF_PREVIEW=1` in the server process. One or two PDFs are
accepted, not mixed formats. Try “What time do applications close?” with a
plain text-layer PDF containing a supported explicit line, such as
“Applications close at 17:00 UTC.” The prototype returns the stated time,
contrasting quotes, or a reason for abstention. A standalone source statement
such as "This notice has been withdrawn." blocks this closing-time decision.
Known different closing dates are shown as a disagreement even when the clock
times match. If one passage leaves the date out, the preview only reports the
shared clock time and flags the missing date.
The rule does not infer notice status from other wording or confirm that any
unmarked file is authoritative or current. Other queries only retrieve
lexical excerpts. Scans and incomplete pages are not read; no OCR is invoked.
The native PDF worker is bounded but is **not an OS sandbox** and does not
make untrusted PDF uploads safe. Do not bind publicly or reverse proxy this
preview. No private document or question is sent to a model.

Tests (from `backend`):

```sh
python -B -m unittest discover -s tests -p test_document_chat_preview.py -v
python -B scripts/smoke_private_document_chat.py
```

The browser smoke uses Playwright Chromium. Install its bundled Chromium
with `python -m playwright install chromium --only-shell` or provide an
installed Chromium executable via `NOTICEBRIDGE_CHROMIUM`. It starts a
temporary loopback server and uses only fictional in-memory PDFs.
