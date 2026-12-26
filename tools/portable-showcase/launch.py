"""Verify or serve a fixture-only NoticeBridge showcase bundle on loopback."""

from __future__ import annotations

import argparse
import hashlib
import json
import mimetypes
import re
import stat
import sys
import webbrowser
import zipfile
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

VERSION = 1
MANIFEST = "SHOWCASE-MANIFEST.json"
MAX_FILE = 32 * 1024 * 1024
MAX_TOTAL = 96 * 1024 * 1024
MAX_MANIFEST = 128 * 1024
MAX_FILES = 512
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,159}", re.ASCII)
DIGEST = re.compile(r"[0-9a-f]{64}", re.ASCII)
REVISION = re.compile(r"[0-9a-f]{40}", re.ASCII)
RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)),
            *(f"lpt{i}" for i in range(1, 10))}
SUPPORT = {"NOTICEBRIDGE-LICENSE.txt", "START-HERE.txt", "Start-NoticeBridge.cmd",
           "Start-NoticeBridge.sh", "launch.py"}
WEB_TYPES = {".html", ".pdf", ".svg", ".ico", ".png", ".webp", ".jpg", ".jpeg",
             ".js", ".mjs", ".css", ".json", ".wasm", ".woff", ".woff2",
             ".ttf", ".otf", ".bcmap", ".txt", ".gif", ".avif"}
CSP = (
    "default-src 'self'; connect-src 'self' blob:; "
    "script-src 'self' 'wasm-unsafe-eval'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; font-src 'self' data: blob:; worker-src 'self' blob:; "
    "object-src 'none'; frame-ancestors 'none'; form-action 'none'; base-uri 'none'"
)


def checked_name(value: str) -> str:
    if not isinstance(value, str) or not value or len(value) > 240:
        raise ValueError("invalid member name")
    for part in value.split("/"):
        if (not NAME.fullmatch(part) or part.endswith(".")
                or part.split(".", 1)[0].lower() in RESERVED):
            raise ValueError(f"unsafe member name: {value!r}")
    if value not in SUPPORT and not (
        value.startswith("site/") and PurePosixPath(value).suffix.lower() in WEB_TYPES
    ):
        raise ValueError(f"unsupported member: {value!r}")
    return value


def unique_json(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def parse_manifest(data: bytes) -> dict:
    if len(data) > MAX_MANIFEST:
        raise ValueError("manifest exceeds size limit")
    manifest = json.loads(data, object_pairs_hook=unique_json)
    if not isinstance(manifest, dict) or set(manifest) != {
        "schema", "product", "edition", "source_revision", "files"
    }:
        raise ValueError("unsupported manifest fields")
    if (type(manifest["schema"]) is not int or manifest["schema"] != VERSION
            or manifest["product"] != "NoticeBridge AI"
            or manifest["edition"] != "fictional-offline-showcase"
            or not isinstance(manifest["source_revision"], str)
            or not REVISION.fullmatch(manifest["source_revision"])):
        raise ValueError("invalid showcase identity")
    entries = manifest["files"]
    if not isinstance(entries, dict) or not 1 <= len(entries) <= MAX_FILES:
        raise ValueError("invalid member count")
    if not (SUPPORT | {"site/index.html"}) <= entries.keys():
        raise ValueError("required launcher or showcase content missing")
    folded = set()
    total = 0
    for name, entry in entries.items():
        checked_name(name)
        key = name.casefold()
        if key in folded:
            raise ValueError("duplicate case-insensitive member name")
        folded.add(key)
        if (not isinstance(entry, dict) or set(entry) != {"length", "sha256"}
                or type(entry["length"]) is not int or not 1 <= entry["length"] <= MAX_FILE
                or not isinstance(entry["sha256"], str) or not DIGEST.fullmatch(entry["sha256"])):
            raise ValueError(f"invalid metadata for {name}")
        total += entry["length"]
        if total > MAX_TOTAL:
            raise ValueError("bundle exceeds size limit")
    for key in folded:
        for parent in PurePosixPath(key).parents:
            if parent.as_posix() in folded:
                raise ValueError("file and directory clash")
    return manifest


def checked_bytes(data: bytes, entry: dict, name: str) -> bytes:
    if len(data) != entry["length"] or hashlib.sha256(data).hexdigest() != entry["sha256"]:
        raise ValueError(f"content mismatch for {name}")
    return data


def verify_zip(path: Path) -> dict:
    with zipfile.ZipFile(path) as archive:
        members = archive.infolist()
        if len(members) > MAX_FILES + 1:
            raise ValueError("ZIP has too many members")
        names = set()
        for member in members:
            name = member.filename
            if name != MANIFEST:
                checked_name(name)
            key = name.casefold()
            mode = member.external_attr >> 16
            if (key in names or name != member.orig_filename or member.is_dir()
                    or member.flag_bits & 1 or stat.S_IFMT(mode) not in (0, stat.S_IFREG)):
                raise ValueError(f"unsupported or duplicate ZIP entry: {name}")
            names.add(key)
        try:
            info = archive.getinfo(MANIFEST)
        except KeyError as error:
            raise ValueError("manifest missing") from error
        if info.file_size > MAX_MANIFEST:
            raise ValueError("manifest exceeds size limit")
        manifest = parse_manifest(archive.read(info))
        files = manifest["files"]
        if {member.filename for member in members} != {MANIFEST, *files}:
            raise ValueError("ZIP inventory does not match manifest")
        for name, entry in files.items():
            info = archive.getinfo(name)
            if entry["length"] != info.file_size:
                raise ValueError(f"ZIP size does not match manifest: {name}")
            with archive.open(info) as source:
                checked_bytes(source.read(entry["length"] + 1), entry, name)
        return manifest


def read_regular(root: Path, name: str, length: int) -> bytes:
    current = root
    for part in name.split("/"):
        current = current / part
        attributes = current.lstat()
        if (current.is_symlink()
                or getattr(attributes, "st_file_attributes", 0)
                & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)):
            raise ValueError(f"unsupported file link: {name}")
    if not stat.S_ISREG(attributes.st_mode) or attributes.st_size > length:
        raise ValueError(f"unsupported file or size mismatch: {name}")
    with current.open("rb") as source:
        return source.read(length + 1)


def verify_extracted(root: Path) -> dict:
    manifest = parse_manifest(read_regular(root, MANIFEST, MAX_MANIFEST))
    for name, entry in manifest["files"].items():
        checked_bytes(read_regular(root, name, entry["length"]), entry, name)
    return manifest


def open_server(root: Path, manifest: dict) -> HTTPServer:
    files = manifest["files"]

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args) -> None:
            return  # No request filenames, addresses, or headers logged.

        def do_GET(self) -> None:
            self.reply(True)

        def do_HEAD(self) -> None:
            self.reply(False)

        def do_POST(self) -> None:
            self.send_error(405)

        def reply(self, include_body: bool) -> None:
            if self.headers.get_all("Host") != [f"127.0.0.1:{self.server.server_port}"]:
                self.send_error(400)
                return
            if not self.path.startswith("/") or self.path.startswith("//"):
                self.send_error(404)
                return
            try:
                path = urlsplit(self.path)
            except ValueError:
                self.send_error(404)
                return
            name = "site" + ("/index.html" if path.path == "/" else path.path)
            entry = files.get(name)
            if entry is None or path.query or path.fragment:
                self.send_error(404)
                return
            try:
                data = checked_bytes(read_regular(root, name, entry["length"]), entry, name)
            except (OSError, ValueError):
                self.send_error(409)
                return
            suffix = PurePosixPath(name).suffix.lower()
            types = {".js": "text/javascript", ".mjs": "text/javascript", ".wasm":
                     "application/wasm", ".pdf": "application/pdf"}
            media_type = types.get(suffix) or mimetypes.guess_type(name)[0]
            self.send_response(200)
            self.send_header("Content-Type", media_type or "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", CSP)
            self.end_headers()
            if include_body:
                self.wfile.write(data)

    class LocalServer(HTTPServer):
        def get_request(self):
            connection, address = super().get_request()
            connection.settimeout(3.0)
            return connection, address

    return LocalServer(("127.0.0.1", 0), Handler)


def main(argv=None) -> int:
    if sys.version_info < (3, 11):
        print("NoticeBridge requires Python 3.11 or later.", file=sys.stderr)
        return 2
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--verify-only", action="store_true")
    group.add_argument("--verify-zip", type=Path)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.verify_zip:
            manifest = verify_zip(args.verify_zip)
            print("Verified fictional showcase ZIP:", manifest["source_revision"])
            return 0
        root = Path(__file__).resolve().parent
        manifest = verify_extracted(root)
        if args.verify_only:
            print("Verified extracted fictional showcase:", manifest["source_revision"])
            return 0
        with open_server(root, manifest) as server:
            url = f"http://127.0.0.1:{server.server_port}/"
            print(f"Fictional showcase only: {url}", flush=True)
            print("No upload API. Press Ctrl+C to stop.", flush=True)
            if not args.no_browser:
                webbrowser.open(url)
            server.serve_forever()
    except KeyboardInterrupt:
        return 0
    except (OSError, ValueError, RuntimeError, zipfile.BadZipFile) as error:
        print(f"NoticeBridge showcase: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
