"""Exercise the native recipe's pre-build and frozen-payload contracts."""

import hashlib
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import build_native
import make_bundle
import native_launch


class NativeContracts(unittest.TestCase):
    def setUp(self):
        ownership = tempfile.TemporaryDirectory()
        self.addCleanup(ownership.cleanup)
        self.root = Path(ownership.name)
        self.revision = "b" * 40
        dist = self.root / "source"
        dist.mkdir()
        (dist / "index.html").write_text('<script src="./app.js"></script>', encoding="utf-8")
        (dist / "app.js").write_text("console.log('synthetic')", encoding="utf-8")
        license_file = self.root / "LICENSE"
        license_file.write_text("synthetic test notice", encoding="utf-8")
        self.payload = self.root / "showcase.zip"
        self.sha = make_bundle.pack(dist, self.payload, self.revision, license_file)

    def test_single_architecture_header_allowlist(self):
        binary = self.root / "headers"
        for head, expected in (
            (b"\x7fELF\x02\x01" + b"\x00" * 12 + struct.pack("<H", 62), "linux-x64"),
            (b"\xcf\xfa\xed\xfe" + struct.pack("<I", 0x01000007), "macos-x64"),
            (b"\xcf\xfa\xed\xfe" + struct.pack("<I", 0x0100000C), "macos-arm64"),
            (b"MZ" + b"\x00" * 58 + struct.pack("<I", 64) + b"PE\x00\x00\x64\x86", "windows-x64"),
        ):
            with self.subTest(expected=expected):
                binary.write_bytes(head)
                self.assertEqual(build_native.executable_target(binary), expected)
        for head in (b"MZ", b"#!/bin/sh", b"\xcf\xfa\xed\xfe\x00\x00\x00\x00"):
            binary.write_bytes(head)
            with self.assertRaisesRegex(ValueError, "not a supported"):
                build_native.executable_target(binary)

    def test_native_runtime_input_is_bound_to_exact_digest_and_revision(self):
        destination = self.root / "out"
        destination.mkdir()
        with self.assertRaisesRegex(ValueError, "digest"):
            native_launch.extract_payload(self.payload, destination, "a" * 64, self.revision)
        with self.assertRaisesRegex(ValueError, "revision"):
            native_launch.extract_payload(self.payload, destination, self.sha, "c" * 40)
        self.assertEqual(list(destination.iterdir()), [])
        result = native_launch.extract_payload(self.payload, destination, self.sha, self.revision)
        self.assertEqual(result["source_revision"], self.revision)
        self.assertTrue((destination / "site" / "index.html").is_file())

    def test_native_runtime_smoke_without_frozen_binary(self):
        with patch.object(native_launch.tempfile, "tempdir", str(self.root)):
            native_launch.launch_embedded(self.payload, self.sha, self.revision, test=True)
        self.assertEqual(list(self.root.glob("noticebridge-showcase-*")), [])

    def test_refuses_mismatched_host_before_any_pyinstaller_load(self):
        with patch.object(build_native, "host_target", return_value="windows-x64"):
            with self.assertRaisesRegex(ValueError, "wrong target"):
                build_native.build(self.payload, self.root / "native.zip", "linux-x64", self.revision)

    def test_vendored_python_license_exact(self):
        license_file = Path(build_native.__file__).with_name("CPython-LICENSE.txt")
        self.assertEqual(hashlib.sha256(license_file.read_bytes()).hexdigest(),
                         build_native.PYTHON_LICENSE_SHA256)


if __name__ == "__main__":
    unittest.main()
