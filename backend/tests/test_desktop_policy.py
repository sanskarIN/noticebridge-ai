import asyncio
import socket
import tempfile
import unittest
from pathlib import Path

from noticebridge.desktop import desktop_socket
from noticebridge.desktop_policy import DesktopApp, MARKER


class DesktopTests(unittest.TestCase):
    host = b"127.0.0.1:41009"
    origin = b"http://" + host
    token = b"A" * 43

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "index.html").write_bytes(b"<meta " + MARKER + b">")
        (self.root / "assets").mkdir()
        self.api_scopes = []
        self.static_paths = []

        async def api(scope, receive, send):
            self.api_scopes.append(scope)
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"{}"})

        def mount_static(_):
            async def static(scope, receive, send):
                self.static_paths.append(scope["path"])
                await send({"type": "http.response.start", "status": 200, "headers": [
                    (b"cache-control", b"public"),
                ]})
                await send({"type": "http.response.body", "body": b"fixture"})
            return static

        self.make = lambda: DesktopApp(self.root, 41009, self.token.decode(), api, mount_static)
        self.app = self.make()

    def request(self, path, method="GET", headers=None):
        async def never_read():
            self.fail("Desktop boundary unexpectedly consumed a PDF request body")
        messages = []

        async def send(message):
            messages.append(message)

        asyncio.run(self.app({
            "type": "http", "method": method, "path": path,
            "headers": headers if headers is not None else [(b"host", self.host)],
        }, never_read, send))
        return messages[0]["status"], dict(messages[0]["headers"])

    def test_static_headers_and_route_closure(self):
        code, headers = self.request("/")
        self.assertEqual(code, 200)
        self.assertEqual(headers[b"cache-control"], b"no-store")
        self.assertEqual(headers[b"referrer-policy"], b"no-referrer")
        self.assertIn(b"connect-src 'self'", headers[b"content-security-policy"])
        for route in ["/docs", "/openapi.json", "/assets/../private.html",
                      "/assets/.secret.js", "/assets/parser.js.map", "/private.pdf"]:
            with self.subTest(route=route):
                self.assertEqual(self.request(route)[0], 404)
        self.assertEqual(self.static_paths, ["/"])

    def test_wrong_or_ambiguous_host_does_not_dispatch(self):
        for hosts in [[], [(b"host", self.host), (b"host", self.host)],
                      [(b"host", b"127.0.0.1:41010")], [(b"host", b"localhost:41009")]]:
            self.assertEqual(self.request("/", headers=hosts)[0], 421)
        self.assertEqual(self.static_paths, [])

    def test_upload_rejects_missing_or_ambiguous_browser_credentials(self):
        host = [(b"host", self.host)]
        origin = (b"origin", self.origin)
        session = (b"x-noticebridge-session", self.token)
        for rest in [
            [origin], [session], [origin, session, session], [origin, origin, session],
            [(b"origin", b"https://outside.invalid"), session],
            [(b"origin", b"http://127.0.0.1:2"), session],
            [origin, (b"x-noticebridge-session", b"wrong")],
            [origin, session, (b"sec-fetch-site", b"same-site")],
        ]:
            self.assertEqual(self.request("/api/compare", "POST", host + rest)[0], 403)
        self.assertEqual(self.api_scopes, [])

    def test_authorized_session_passes_only_launcher_owned_origin_to_api(self):
        headers = [(b"host", self.host), (b"origin", self.origin),
                   (b"x-noticebridge-session", self.token), (b"sec-fetch-site", b"same-origin")]
        self.assertEqual(self.request("/api/compare", "POST", headers)[0], 200)
        self.assertEqual(self.api_scopes[0]["noticebridge.desktop_origin"], self.origin)
        self.assertEqual(self.request("/api/health")[0], 200)
        self.assertNotIn("noticebridge.desktop_origin", self.api_scopes[1])

    def test_reserved_ipv4_listener_is_loopback_only(self):
        with desktop_socket() as listener:
            host, port = listener.getsockname()
            self.assertEqual(host, "127.0.0.1")
            self.assertGreater(port, 1023)
            self.assertTrue(listener.getsockopt(socket.SOL_SOCKET, socket.SO_ACCEPTCONN))

    def test_showcase_cannot_be_used_as_live_root(self):
        (self.root / "index.html").write_text("<title>Fictional showcase</title>", encoding="ascii")
        with self.assertRaisesRegex(ValueError, "Desktop-mode"):
            self.make()


if __name__ == "__main__":
    unittest.main()