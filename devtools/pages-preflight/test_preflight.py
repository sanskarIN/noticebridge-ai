import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess
import sys
import unittest
from unittest.mock import patch

from preflight import ALLOWED, MODE, Refusal, entries, manifest, source, check


PIN = "1" * 40

class Controls(unittest.TestCase):
    def test_relative_complete_entry(self):
        text = b'<script type="module" src="./assets/app.js"></script><link rel="stylesheet" href="./assets/a.css">'
        entries({"index.html", "assets/app.js", "assets/a.css"}, lambda _: text)

    def test_bad_entries(self):
        for text, reason in [
            (b'<script type="module" src="/assets/app.js"></script>', "script-entry"),
            (b'<base href="https://example.invalid/">', "base-override"),
            (b'<script type="module" src="./assets/missing.js"></script>', "entry-file-missing"),
            (b'<script>alert(1)</script>', "script-entry"),
            (b'', "module-entry-count"),
        ]:
            with self.subTest(reason=reason), self.assertRaisesRegex(Refusal, reason):
                entries({"index.html", "assets/app.js"}, lambda _: text)

    def test_unsupported_artifact_names(self):
        for name in ("attachment.pdf", "assets/checkpoint.gguf", "assets/train.jsonl",
                     "backend/service.py", "assets/app.js.map", ".env"):
            with self.subTest(name=name):
                self.assertIsNone(ALLOWED.fullmatch(name))

    def test_real_cli_refuses_non_exact_commit(self):
        result = subprocess.run(
            [sys.executable, "-B", str(Path(__file__).with_name("preflight.py")),
             "--repo", ".", "--commit", "main"], capture_output=True, check=False,
        )
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(json.loads(result.stdout)["refused"], "invalid-commit")

    def test_pdf_worker_asset_allowlist(self):
        self.assertIsNotNone(ALLOWED.fullmatch("assets/pdf.worker.min-wgc6bjNh.mjs"))
        self.assertIsNone(ALLOWED.fullmatch("assets/local.mjs"))

    def test_manifest_exact_mode_and_no_duplicate_keys(self):
        record = {"commit": PIN, "mode": MODE, "files": {"index.html": "b" * 64}}
        self.assertEqual(manifest(json.dumps(record), PIN), record["files"])
        with self.assertRaisesRegex(Refusal, "manifest-mode-or-source"):
            manifest(json.dumps({**record, "mode": "full-app"}), PIN)
        with self.assertRaisesRegex(Refusal, "manifest-duplicate-key"):
            manifest('{"commit":"a","commit":"b"}', PIN)

    def test_dirty_or_wrong_commit_refused(self):
        for outputs, reason in [
            ([b"a" * 40], "source-head"),
            ([PIN.encode(), b" M tracked.ts\0"], "source-dirty"),
        ]:
            with self.subTest(reason=reason), patch("preflight.git", side_effect=outputs):
                with self.assertRaisesRegex(Refusal, reason):
                    source(Path("."), PIN)

    def test_package_exact_files_and_bytes(self):
        with TemporaryDirectory() as directory:
            self.package_controls(Path(directory))

    def package_controls(self, root):
        (root / "assets").mkdir()
        (root / "assets/app.js").write_bytes(b"export {};")
        (root / "index.html").write_bytes(b'<script type="module" src="./assets/app.js"></script>')
        matches = {
            name: hashlib.sha256((root / name).read_bytes()).hexdigest()
            for name in ("index.html", "assets/app.js")
        }
        self.assertEqual(check(root, matches), 2)
        with self.assertRaisesRegex(Refusal, "manifest-paths"):
            check(root, {"index.html": matches["index.html"]})
        with self.assertRaisesRegex(Refusal, "manifest-byte-mismatch"):
            check(root, {**matches, "assets/app.js": "0" * 64})


if __name__ == "__main__":
    unittest.main()
