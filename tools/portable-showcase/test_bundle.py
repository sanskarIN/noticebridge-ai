"""Portable showcase packaging tests: no npm, browser, model, or network needed."""

import http.client
import json
import tempfile
import threading
import unittest
import warnings
import zipfile
from pathlib import Path

import launch
import make_bundle

REVISION = "a" * 40


class ShowcaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.dist = self.root / "dist-showcase"
        self.dist.mkdir()
        (self.dist / "assets").mkdir()
        (self.dist / "assets" / "app.js").write_text("console.log('fixture only');", encoding="utf-8")
        (self.dist / "index.html").write_text(
            '<!doctype html><title>Fictional</title><script src="./assets/app.js"></script>',
            encoding="utf-8",
        )
        self.license = self.root / "LICENSE"
        self.license.write_text("Synthetic license test only.\n", encoding="utf-8")
        self.output = self.root / "showcase.zip"

    def pack(self, name=None):
        return make_bundle.pack(self.dist, name or self.output, REVISION, self.license)

    def mutate(self, action):
        replacement = self.root / "changed.zip"
        with zipfile.ZipFile(self.output) as source, zipfile.ZipFile(replacement, "w") as target:
            for info in source.infolist():
                blob = source.read(info)
                target.writestr(info, action(info.filename, blob))
        return replacement

    def test_deterministic_inventory_no_overwrite(self):
        first = self.pack()
        other = self.root / "second.zip"
        self.assertEqual(self.pack(other), first)
        self.assertEqual(self.output.read_bytes(), other.read_bytes())
        self.assertEqual(launch.verify_zip(self.output)["source_revision"], REVISION)
        with self.assertRaisesRegex(ValueError, "outside"):
            self.pack()
        self.assertEqual(self.output.read_bytes(), other.read_bytes())

    def test_rejects_nonportable_page_assets(self):
        index = self.dist / "index.html"
        examples = ('<script src="/assets/app.js"></script>',
                    '<script src="https://example.invalid/load.js"></script>',
                    '<script src="./assets/missing.js"></script>',
                    '<script>console.log(1)</script>',
                    '<base href="/"><script src="./assets/app.js"></script>')
        for sample in examples:
            with self.subTest(sample=sample):
                index.write_text(sample, encoding="utf-8")
                with self.assertRaises(ValueError):
                    self.pack()
                self.assertFalse(self.output.exists())

    def test_rejects_non_web_members_and_invalid_revision(self):
        (self.dist / "assets" / "secrets.exe").write_text("synthetic", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "unsupported member"):
            self.pack()
        with self.assertRaisesRegex(ValueError, "Git commit"):
            make_bundle.pack(self.dist, self.output, "main", self.license)

    def test_rejects_unsafe_cross_platform_members(self):
        for name in ("../x.js", "site/../x.js", "site/x\\y.js", "site/aux.js",
                     "site/x.js:bad", "site/x.js.", "site//x.js"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                launch.checked_name(name)

    def test_rejects_case_collision(self):
        value = self.pack()
        if not value:
            self.fail("bundle generation failed")
        source_manifest = launch.verify_zip(self.output)
        source_manifest["files"]["site/ASSETS/APP.JS"] = source_manifest["files"]["site/assets/app.js"]
        with self.assertRaisesRegex(ValueError, "duplicate case-insensitive"):
            launch.parse_manifest(json.dumps(source_manifest).encode())

    def test_same_length_modified_content_fails(self):
        self.pack()
        altered = self.mutate(lambda n, b: b.replace(b"fixture", b"changed") if n.endswith(".js") else b)
        with self.assertRaisesRegex(ValueError, "content mismatch"):
            launch.verify_zip(altered)

    def test_duplicate_and_extra_zip_members_rejected(self):
        self.pack()
        with warnings.catch_warnings(), zipfile.ZipFile(self.output, "a") as archive:
            warnings.simplefilter("ignore", UserWarning)
            archive.writestr("site/index.html", b"duplicate")
        with self.assertRaisesRegex(ValueError, "duplicate"):
            launch.verify_zip(self.output)
        self.output = self.root / "new.zip"
        self.pack()
        with zipfile.ZipFile(self.output, "a") as archive:
            archive.writestr("site/extra.html", b"unlisted")
        with self.assertRaisesRegex(ValueError, "inventory"):
            launch.verify_zip(self.output)

    def test_local_http_serves_inventory_and_rejects_uploads(self):
        self.pack()
        extracted = self.root / "extract"
        launch.verify_zip(self.output)
        with zipfile.ZipFile(self.output) as archive:
            archive.extractall(extracted)
        manifest = launch.verify_extracted(extracted)
        with launch.open_server(extracted, manifest) as server:
            runner = threading.Thread(target=server.serve_forever, daemon=True)
            runner.start()
            try:
                address, port = server.server_address
                self.assertEqual(address, "127.0.0.1")
                with self.http(address, port) as connection:
                    connection.request("GET", "/")
                    response = connection.getresponse()
                    self.assertEqual(response.status, 200)
                    self.assertIn("Fictional", response.read().decode())
                    self.assertIn("form-action 'none'", response.getheader("Content-Security-Policy"))
                for method, path, headers, expected in (
                    ("HEAD", "/assets/app.js", {}, 200),
                    ("GET", "/launch.py", {}, 404),
                    ("GET", "/../launch.py", {}, 404),
                    ("GET", "/assets/%2e%2e/index.html", {}, 404),
                    ("GET", "/", {"Host": "example.invalid"}, 400),
                    ("POST", "/api/compare", {}, 405),
                ):
                    with self.subTest(method=method, path=path), self.http(address, port) as connection:
                        connection.request(method, path, headers=headers)
                        self.assertEqual(connection.getresponse().status, expected)
                (extracted / "site" / "assets" / "app.js").write_text("changed", encoding="utf-8")
                with self.http(address, port) as connection:
                    connection.request("GET", "/assets/app.js")
                    self.assertEqual(connection.getresponse().status, 409)
            finally:
                server.shutdown()
                runner.join(2)

    @staticmethod
    def http(address, port):
        from contextlib import closing
        return closing(http.client.HTTPConnection(address, port, timeout=3))


if __name__ == "__main__":
    unittest.main()
