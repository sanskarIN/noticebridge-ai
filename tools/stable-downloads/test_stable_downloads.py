"""Exercise the stable chooser contract using synthetic release evidence only."""

import copy
import hashlib
import tempfile
import unittest
from pathlib import Path

import stable_downloads as tool

VERSION = "1.2.3"
REVISION = "b" * 40
WIN = "windows-x64"
LINUX = "linux-x64"
MAC = "macos-arm64"
INTEL = "macos-x64"
IDENTITIES = {WIN: "a" * 64, LINUX: "F" * 40, MAC: "A123456789", INTEL: "A123456789"}
MARKERS = {WIN: bytes.fromhex("d0cf11e0a1b11ae1"), LINUX: bytes.fromhex("1f8b08"),
           MAC: b"xar!", INTEL: b"xar!"}


class StablePolicyTests(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.root = Path(holder.name)
        self.release = {
            "id": 4242, "draft": False, "prerelease": False,
            "tag_name": "v" + VERSION, "html_url": f"{tool.GITHUB}/releases/tag/v{VERSION}",
            "published_at": "2025-12-01T00:00:00Z", "assets": [],
        }
        self.snapshot = {
            "schema": 1, "source_revision": REVISION, "release": self.release,
            "tag": {"ref": f"refs/tags/v{VERSION}", "commit": REVISION},
        }
        self.policy = {"schema": 1, "trusted_identities": IDENTITIES.copy()}
        self.receipts = {"schema": 1, "source_revision": REVISION, "release_id": 4242, "offers": {}}

    def make_attachment(self, filename, data):
        path = self.root / filename
        path.write_bytes(data)
        digest = hashlib.sha256(data).hexdigest()
        self.release["assets"].append({
            "id": len(self.release["assets"]) + 1,
            "name": filename, "state": "uploaded", "size": len(data),
            "digest": "sha256:" + digest,
            "browser_download_url": f"{tool.GITHUB}/releases/download/v{VERSION}/{filename}",
        })
        return digest

    def fixture(self, target):
        name = tool.expected_file(VERSION, target)
        digest = self.make_attachment(name, MARKERS[target] + b"synthetic only")
        _, _, kind, signature_tool = tool.PLATFORMS[target]
        review = {"sha256": digest, "signature": {
            "kind": kind, "status": "verified", "tool": signature_tool,
            "identity": IDENTITIES[target], "sha256": digest,
        }, "notarization": {"status": "not-applicable"}}
        if target.startswith("macos-"):
            review["notarization"] = {
                "status": "stapled-and-verified", "tool": "xcrun stapler",
                "stapler": "passed", "gatekeeper": "passed", "sha256": digest,
            }
        if target == LINUX:
            review["detached_sig_sha256"] = self.make_attachment(name + ".sig", b"synthetic signature")
        self.receipts["offers"][target] = review

    def gate(self):
        return tool.qualify(self.snapshot, self.receipts, self.policy, self.root)

    def test_four_real_asset_metadata_slots_when_all_proofs_match(self):
        for platform in tool.PLATFORMS:
            self.fixture(platform)
        data = self.gate()
        self.assertEqual(data["version"], VERSION)
        self.assertEqual({item["platform"] for item in data["offers"]}, set(tool.PLATFORMS))
        self.assertEqual(data["source_revision"], REVISION)
        rendered = tool.chooser(data)
        self.assertEqual(rendered.count(">Download "), 4)
        self.assertIn("Detached signature", rendered)
        self.assertIn('content="noindex, nofollow"', rendered)

    def test_draft_and_prerelease_are_never_selectable(self):
        self.fixture(WIN)
        for key in ("draft", "prerelease"):
            with self.subTest(key=key):
                self.release[key] = True
                with self.assertRaisesRegex(ValueError, "already published, non-prerelease"):
                    self.gate()
                self.release[key] = False

    def test_unsigned_ci_asset_name_cannot_stand_in_for_msi(self):
        self.fixture(WIN)
        self.release["assets"][0]["name"] = "NoticeBridge-Showcase-windows-x64-unsigned.zip"
        with self.assertRaisesRegex(ValueError, "expected asset missing"):
            self.gate()

    def test_wrong_repo_or_download_url_rejected(self):
        self.fixture(WIN)
        previous = self.release["html_url"]
        self.release["html_url"] = "https://example.invalid/releases/tag/v1.2.3"
        with self.assertRaisesRegex(ValueError, "release origin"):
            self.gate()
        self.release["html_url"] = previous
        self.release["assets"][0]["browser_download_url"] += "?redirect=other"
        with self.assertRaisesRegex(ValueError, "URL"):
            self.gate()

    def test_invalid_version_and_tag_mismatch(self):
        self.fixture(WIN)
        self.release["tag_name"] = "v1.2.3-beta"
        with self.assertRaisesRegex(ValueError, "vMAJOR.MINOR.PATCH"):
            self.gate()
        self.release["tag_name"] = "v" + VERSION
        self.snapshot["tag"]["commit"] = "0" * 40
        with self.assertRaisesRegex(ValueError, "tag and source"):
            self.gate()

    def test_signature_signer_and_status_must_match(self):
        self.fixture(WIN)
        signature = copy.deepcopy(self.receipts["offers"][WIN]["signature"])
        for key, value in {"identity": "e" * 64, "status": "unsigned", "tool": "untested"}.items():
            with self.subTest(key=key):
                self.receipts["offers"][WIN]["signature"] = dict(signature, **{key: value})
                with self.assertRaisesRegex(ValueError, "trusted signer"):
                    self.gate()

    def test_macos_requires_stapler_gatekeeper_and_exact_digest(self):
        self.fixture(MAC)
        original = self.receipts["offers"][MAC]["notarization"]
        for key, value in {"gatekeeper": "skipped", "stapler": "pending", "sha256": "4" * 64}.items():
            with self.subTest(key=key):
                self.receipts["offers"][MAC]["notarization"] = dict(original, **{key: value})
                with self.assertRaisesRegex(ValueError, "notarization and Gatekeeper"):
                    self.gate()

    def test_missing_linux_signature_release_asset_rejected(self):
        self.fixture(LINUX)
        self.release["assets"].pop()
        with self.assertRaisesRegex(ValueError, r"expected asset missing.*\.sig"):
            self.gate()

    def test_same_size_mutated_download_rejected(self):
        self.fixture(WIN)
        file = self.root / tool.expected_file(VERSION, WIN)
        data = file.read_bytes()
        file.write_bytes(data[:-1] + b"Z")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            self.gate()

    def test_legacy_or_wrong_package_header_rejected(self):
        self.fixture(WIN)
        file = self.root / tool.expected_file(VERSION, WIN)
        current = file.read_bytes()
        file.write_bytes(b"PK" + current[2:])
        with self.assertRaisesRegex(ValueError, "package type"):
            self.gate()

    def test_duplicate_release_asset_identity_rejected(self):
        self.fixture(WIN)
        self.release["assets"].append(self.release["assets"][0].copy())
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.gate()

    def test_checked_in_fallback_matches_no_release_renderer(self):
        fallback = Path(__file__).with_name("index.html").read_text(encoding="utf-8")
        self.assertEqual(fallback, tool.chooser(tool.EMPTY))

    def test_missing_or_unsupported_platform_has_no_action_link(self):
        missing = tool.chooser(tool.EMPTY)
        self.assertIn("No stable NoticeBridge download", missing)
        self.assertNotIn("<a ", missing)
        self.fixture(WIN)
        result = self.gate()
        for requested in ("windows-arm64", "linux-x64", '<img src="http://example.invalid">'):
            rendered = tool.chooser(result, requested)
            self.assertNotIn("<a ", rendered)
            self.assertNotIn("<img", rendered)
            self.assertIn("No verified stable download", rendered)


if __name__ == "__main__":
    unittest.main()
