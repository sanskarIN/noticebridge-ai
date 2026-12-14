# Opt-in local corpus upload API

Run the separate app on loopback only, from a backend installation:

```sh
python -m uvicorn noticebridge.corpus_upload_api:app --host 127.0.0.1 --port 8000 --no-proxy-headers
curl --fail-with-body -F 'question=orchid boarding' \
  -F 'files=@notice.txt' -F 'files=@schedule.csv' \
  http://127.0.0.1:8000/api/experimental/corpus-search
```

The default comparison app does not expose the route. This prototype allows
up to two concurrent multipart uploads per process.
Use 1–8 explicitly selected TXT/Markdown/CSV files under the repeated
`files` field, plus one `question` field. The guard bounds actual received
bytes (4 MiB plus 64 KiB framing), rejects untrusted browser origins, and
enforces a receive deadline. File reads stop at 2 MiB per file and 4 MiB
aggregate. The underlying lexical extractor and query limits apply too.
DOCX, PDF and all other formats are unsupported on this route.

The response uses the existing lexical excerpt/abstention schema and
versioned, replayable citations; it is not model inference or a factual
answer. Errors do not echo input filenames, form keys or text. The route
does not retain files, answers, identities or a corpus after the request.
Bounded temporary OS spooling by the ASGI guard and multipart parser can
occur: do not treat this as memory-only or secure erasure. Malformed multipart
may trigger dependency-level parser diagnostics; review process logging. The response
uses `Cache-Control: no-store`. Loopback origin checks are not authentication;
do not publish this experimental endpoint without isolation, auth, quotas
and an independent security review.

## Local browser demo

With the loopback command above running, open
http://127.0.0.1:8000/experimental/corpus in a local browser. The demo rejects
non-loopback peers and noncanonical Host headers; still bind only to loopback,
disable proxy-header rewriting, and do not expose or proxy this service.
The production comparison app and hosted beta do not include this screen.

For example, create a fictional `notice.txt` containing only
`Applications close on 18 January 2027 at 5:00 PM IST.` and ask
`When do applications close?`. The demo shows that exact line with the
filename, source slot, line number, and expandable source fingerprint.
Ask `Where is the venue?` to see the explicit no-evidence response.
If a second fictional notice has a different date, matching excerpts remain
separate; the app does not infer which date is authoritative.

Use only sample files in this prototype. Selection is in memory in the
browser until submitted. Each request uploads the currently selected
files anew to the same loopback app, which may temporarily spool uploads
as explained above. No model, external request, generated answer or
retained corpus is involved. File names and excerpts are rendered as text.

Optional browser reproduction (test-only Playwright installed independently,
and an existing compatible Chromium executable; no new runtime dependency):

```sh
cd backend
python scripts/smoke_local_corpus_demo.py --chromium /path/to/chromium
```
