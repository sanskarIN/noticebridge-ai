"""Tests for the isolated experimental localhost demo routes."""

import unittest

from httpx import ASGITransport, AsyncClient

from noticebridge.corpus_upload_api import app

ROUTES = {
    "/experimental/corpus": ("text/html", b"Find a source passage"),
    "/experimental/corpus.js": ("text/javascript", b"quote.textContent"),
    "/experimental/corpus.css": ("text/css", b"color-scheme"),
}


class CorpusDemoRoutesTest(unittest.IsolatedAsyncioTestCase):
    async def test_assets_are_local_only_and_nonsniffable(self):
        transport = ASGITransport(app=app, client=("127.0.0.1", 20400))
        async with AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
            for path, (kind, marker) in ROUTES.items():
                with self.subTest(path=path):
                    response = await client.get(path)
                    self.assertEqual(response.status_code, 200)
                    self.assertTrue(response.headers["content-type"].startswith(kind))
                    self.assertEqual(response.headers["cache-control"], "no-store")
                    self.assertEqual(response.headers["x-content-type-options"], "nosniff")
                    csp = response.headers["content-security-policy"]
                    self.assertIn("default-src 'none'", csp)
                    self.assertIn("connect-src 'self'", csp)
                    self.assertNotIn("unsafe-inline", csp)
                    self.assertIn(marker, response.content)
            self.assertEqual((await client.get("/experimental/corpus.wasm")).status_code, 404)

    async def test_demo_rejects_nonlocal_hosts_and_peers(self):
        local = ASGITransport(app=app, client=("127.0.0.1", 20400))
        async with AsyncClient(transport=local, base_url="http://local.example:8000") as client:
            for path in ROUTES:
                self.assertEqual((await client.get(path)).status_code, 404)
        remote = ASGITransport(app=app, client=("192.0.2.22", 20401))
        async with AsyncClient(transport=remote, base_url="http://127.0.0.1:8000") as client:
            for path in ROUTES:
                self.assertEqual((await client.get(path)).status_code, 404)

    def test_default_api_has_no_experimental_routes(self):
        from noticebridge.api import app as default_app

        self.assertFalse({route.path for route in default_app.routes} & ROUTES.keys())
