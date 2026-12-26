# Signed desktop candidate: packaged live two-PDF acceptance

The native showcase CI executable is an unsigned fictional static application. Do not
attach it to stable assets or use a showcase run as proof of live document processing.
This handoff is source-only. Base inspected: `7caad9c8329894df27eae798b7ef270dd701c7df`.

## Architecture and gates

- `python -m noticebridge` starts only the Uvicorn API at 127.0.0.1:8000.
  Vite's /api proxy is a **development** server feature. The non-showcase browser
  build uses relative /api/compare; a desktop launcher must serve that frontend and
  the existing API on one origin, resolve embedded assets without relying on CWD,
  and never expose backend docs, fixture/demo-only endpoints as live, or a network listener.
- Pre-bind one loopback socket and keep it reserved into Uvicorn. Harden the launcher
  with exact Host and the actual session Origin (current compare guard allowlists
  fixed dev ports); avoid dev CORS and reject cross-origin requests before multipart.
  Establish a per-launch browser-session credential before processing uploads; do not
  put private notices, tokens or local filenames in URL/logs. Binding is not proof of
  authentication. Add a real-browser clean-profile test for the credential and no-network behavior.
- Freeze the existing PDF worker deliberately: isolation currently spawns
  `sys.executable -m noticebridge.worker_entry`. In a frozen build sys.executable is
  the launcher, not the Python interpreter. Pick an explicit child entry and
  test worker dispatch, stderr suppression, Windows Job/Object and POSIX timeout,
  kill/cleanup, exit/relaunch and concurrent request limits. Workers are not a sandbox.
- Bundle only dependency versions reviewed per OS/architecture. In particular
  evaluate PyMuPDF's applicable redistribution terms with the project owner before
  publishing the backend; do not infer Apache-2.0 coverage for bundled dependencies.
  Pin wheel hashes, include third-party notices, record OS/package minimums and SBOM,
  and qualify per-user no-admin install and removal on clean machines.
- Data is request-scoped but multipart/parser work can spool in OS temp. Test with
  unwritable/limited temp, interrupted upload, cancel/crash and restart under
  an unprivileged account. No OCR, remote semantics, or model by default in the
  initial product candidate; separately qualify any optional feature before advertising.
- Windows x64: verify Authenticode signer/timestamp post-build and after download
  on clean Windows 11. Linux x64: choose supported distro/glibc, document prerequisites,
  verify release detached signature from a trusted key and test install/removal.
  macOS arm64/x64: clean machines of both architectures, sign nested executables,
  notarize/staple the signed installer, verify Gatekeeper and receipt. No signing keys
  or credentials are handled here. Candidate integrity and installer signature checking
  belong to the separate stable-download policy, not this probe.

## Acceptance command

On the exact signed candidate in a clean isolated test OS, start the packaged app with
no documents, note the assigned IPv4 loopback port and run from a test-only Python 3.11+
installation (the probe is not a runtime dependency or a payload):

```text
python tools/desktop-qualification/runtime_acceptance.py --port PORT --version PRODUCT_VERSION
```

The probe has a fixed direct 127.0.0.1 connection (no redirects or proxies). It requires
the HTML, the matching live API, a bad Host and cross-origin rejection, and an actual
same-origin multipart comparison with randomized fictional PDF contents and names.
It checks exact extracted original/revised PDF evidence, roles, native extraction,
page, coordinates and no-store. No real documents and no live data are used or logged.
Only the executable's own ordinary startup counts; do not stand up Vite or API
manually to fake an integrated pass. This is a necessary HTTP gate, not a browser,
egress, ACL, clean shutdown, or installer test. If per-launch auth is required,
use a controlled test-mode credential exchange before extending this test; never
remove the guard merely to make this gate pass. Verify listener/startup and browser
network/process behavior independently. Record each platform receipt separately,
and do not publish or create stable download links until all applicable gates pass.