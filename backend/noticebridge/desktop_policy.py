"""ASGI boundary for the installed desktop application only."""

import hmac
import json
import re

MARKER = b'name="noticebridge-runtime" content="desktop"'
STATIC_PATH = re.compile(r"/(?:assets/)?[A-Za-z0-9_./-]+", re.ASCII)
SESSION_HEADER = b"x-noticebridge-session"
CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; font-src 'self'; worker-src 'self' blob:; "
    "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'; "
    "object-src 'none'"
)
DESKTOP_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Content-Security-Policy": CSP,
    "X-Robots-Tag": "noindex, nofollow",
    "Cross-Origin-Resource-Policy": "same-origin",
}


def header_values(scope, name):
    return [value for key, value in scope.get("headers", ()) if key.lower() == name]


class DesktopApp:
    def __init__(self, root, port, token, api, make_static):
        root = root.resolve(strict=True)
        index = root / "index.html"
        with index.open("rb") as source:
            if MARKER not in source.read(128 * 1024):
                raise ValueError("Desktop-mode frontend build is required")
        if not (root / "assets").is_dir():
            raise ValueError("Incomplete desktop frontend build")
        self.static = make_static(root)
        self.api = api
        self.host = f"127.0.0.1:{port}".encode("ascii")
        self.origin = b"http://" + self.host
        self.token = token.encode("ascii")

    async def __call__(self, scope, receive, send):
        kind = scope["type"]
        if kind == "lifespan":
            await self.api(scope, receive, send)
            return
        if kind != "http":
            if kind == "websocket":
                await send({"type": "websocket.close", "code": 1008})
            return

        async def protected_send(message):
            if message["type"] == "http.response.start":
                controlled = {key.lower().encode("ascii") for key in DESKTOP_HEADERS}
                message["headers"] = [
                    (key, value) for key, value in message.get("headers", [])
                    if key.lower() not in controlled
                ] + [(key.lower().encode("ascii"), val.encode("ascii"))
                     for key, val in DESKTOP_HEADERS.items()]
            await send(message)

        async def reject(status, detail):
            data = json.dumps({"detail": detail}).encode("ascii")
            await protected_send({
                "type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"),
                            (b"content-length", str(len(data)).encode("ascii"))],
            })
            await protected_send({"type": "http.response.body",
                                  "body": b"" if method == "HEAD" else data})

        path, method = scope.get("path"), scope.get("method")
        if header_values(scope, b"host") != [self.host]:
            await reject(421, "Unexpected desktop host")
            return
        origins = header_values(scope, b"origin")
        if origins and origins != [self.origin]:
            await reject(403, "Unexpected desktop origin")
            return
        if path == "/api/compare" and method == "POST":
            credentials = header_values(scope, SESSION_HEADER)
            sites = header_values(scope, b"sec-fetch-site")
            if (origins != [self.origin] or sites not in ([], [b"same-origin"])
                    or len(credentials) != 1
                    or not hmac.compare_digest(credentials[0], self.token)):
                await reject(403, "A valid desktop session is required")
                return
            await self.api({**scope, "noticebridge.desktop_origin": self.origin},
                           receive, protected_send)
            return
        if path == "/api/health" and method == "GET":
            await self.api(scope, receive, protected_send)
            return
        if method not in ("GET", "HEAD") or not self._static_path(path):
            await reject(404, "Desktop route unavailable")
            return
        await self.static(scope, receive, protected_send)

    @staticmethod
    def _static_path(path):
        if path == "/":
            return True
        if not isinstance(path, str) or not STATIC_PATH.fullmatch(path):
            return False
        if any(not segment or segment.startswith(".") for segment in path[1:].split("/")):
            return False
        return (
            (path.count("/") == 1 and path.endswith((".html", ".svg", ".ico", ".png")))
            or (path.startswith("/assets/") and path.endswith(
                (".js", ".mjs", ".css", ".png", ".svg", ".woff2", ".wasm", ".ttf", ".bcmap")
            ))
        )
