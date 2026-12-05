# PDF navigation filtering and API resilience

This engineering layer reduces comparison noise and makes overload behavior explicit
without changing NoticeBridge's evidence or authority boundaries.

## Page-navigation filtering

Native PDF extraction can surface page furniture such as `1`, `Page 2 of 8`, or
`- 3 -` as ordinary text. If a revision changes pagination, those strings can create
false document differences that have nothing to do with the notice.

NoticeBridge now ignores a line only when all of these conditions hold:

1. the text exactly matches a bounded page-navigation pattern;
2. the printed page number equals the physical PDF page being extracted;
3. an optional printed total equals the document's physical page count; and
4. the source bounding box is near the top or bottom edge.

Plain numeric page markers use a stricter edge band than decorated `Page N of M`
markers. Central numeric values are preserved so table cells and substantive numbered
content are not silently removed. Mismatched navigation text is also retained for human
review instead of being guessed away.

Unicode decimal digits are normalized only for this page-navigation check. The original
source text remains unchanged everywhere else.

## API overload behavior

The parser worker pool is intentionally bounded. A comparison request that arrives after
all parser slots are occupied is rejected with HTTP 503 and `Retry-After: 2` instead
of waiting indefinitely behind already-running native/OCR work.

This is process-local backpressure, not authentication, admission control, or a complete
production denial-of-service defense. Public hosting still needs upstream rate limits,
resource quotas and operating-system isolation.

The browser preserves the selected PDFs after a 503 response and displays the bounded
retry guidance returned by the API.

## Privacy-oriented response headers

API and early upload-guard responses now consistently include:

- `Cache-Control: no-store`
- `X-Content-Type-Options: nosniff`
- `Referrer-Policy: no-referrer`
- `X-Frame-Options: DENY`
- `Permissions-Policy: camera=(), microphone=(), geolocation=()`

The static browser entry point also declares a no-referrer policy and dark color scheme.
These headers improve browser privacy and embedding behavior; they are not substitutes
for authentication, TLS, CSP, sandboxing, or deployment-specific access controls.

## Review UX

The result summary now exposes the number of structured, source-linked impacts alongside
the total, confirmed and possible findings. This count reflects deterministic impact
records only and must not be read as a count of legally effective changes.
