"""Assemble a reviewable portable ZIP from an existing Vite showcase build."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
import sys
import tempfile
import zipfile
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

import launch

START = """NoticeBridge AI | fictional offline showcase only

Read the repository instructions and verify the ZIP digest against the one provided
through the trusted delivery channel BEFORE running these scripts. The embedded
manifest checks file integrity; it is not a signature or an identity assertion.

Extract the entire ZIP. Requires an installed Python 3.11+ and a modern browser.
Windows: double-click Start-NoticeBridge.cmd, or run py -3 launch.py.
Linux/macOS: run sh Start-NoticeBridge.sh, or run python3 launch.py.
If a browser does not open, copy the displayed 127.0.0.1 URL into a browser.
The launcher uses a random local port and stops when you press Ctrl+C.
This is not an installer or a native executable. No live PDF uploads, models,
or network service are supplied. The bundled showcase examples are fictional.
"""

WINDOWS = """@echo off
setlocal
cd /d "%~dp0"
where py.exe >nul 2>nul
if not errorlevel 1 goto usepy
where python.exe >nul 2>nul
if errorlevel 1 (
  echo Install Python 3.11 or later and make it available on PATH.
  exit /b 2
)
python launch.py %*
exit /b %errorlevel%
:usepy
py -3 launch.py %*
exit /b %errorlevel%
"""

UNIX = """#!/bin/sh
set -eu
cd -- "$(dirname -- "$0")"
exec python3 launch.py "$@"
"""


class PageAssets(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.refs: list[str] = []

    def handle_starttag(self, tag, attrs):
        ins = dict(attrs)
        if tag == "base":
            raise ValueError("a portable page may not declare a base URL")
        if tag == "script":
            if "src" not in ins:
                raise ValueError("inline scripts are not supported in portable pages")
            self.refs.append(ins["src"] or "")
        if tag == "link" and ins.get("rel", "").lower() in {"stylesheet", "modulepreload"}:
            self.refs.append(ins.get("href") or "")


def input_names(dist: Path) -> list[str]:
    names = []
    regular_dirs = 0
    for root, dirs, files in os.walk(dist, followlinks=False):
        regular_dirs += 1
        if regular_dirs > launch.MAX_FILES:
            raise ValueError("too many input directories")
        for name in dirs:
            path = Path(root) / name
            attr = path.lstat()
            if (path.is_symlink() or getattr(attr, "st_file_attributes", 0)
                    & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)):
                raise ValueError(f"input contains a directory link: {name}")
        for leaf in files:
            relative = (Path(root) / leaf).relative_to(dist).as_posix()
            launch.checked_name("site/" + relative)
            names.append(relative)
            if len(names) > launch.MAX_FILES - len(launch.SUPPORT):
                raise ValueError("too many showcase files")
    return sorted(names)


def check_pages(dist: Path, paths: list[str]) -> None:
    known = set(paths)
    if "index.html" not in known:
        raise ValueError("showcase index.html missing")
    for name in paths:
        if not name.endswith(".html"):
            continue
        parsed = PageAssets()
        parsed.feed(launch.read_regular(dist, name, launch.MAX_FILE).decode("utf-8"))
        if name == "index.html" and not parsed.refs:
            raise ValueError("showcase index has no packaged assets")
        for reference in parsed.refs:
            parts = urlsplit(reference)
            clean = parts.path.removeprefix("./")
            if (not clean or parts.scheme or parts.netloc or parts.query or parts.fragment
                    or clean.startswith("/") or ".." in clean.split("/")):
                raise ValueError(f"non-portable asset on {name}: {reference!r}")
            item = (PurePosixPath(name).parent / clean).as_posix()
            if item not in known:
                raise ValueError(f"missing local asset on {name}: {reference!r}")


def pack(dist: Path, output: Path, revision: str, license_path: Path) -> str:
    if not launch.REVISION.fullmatch(revision):
        raise ValueError("source revision must be a full lowercase Git commit ID")
    if output.suffix.lower() != ".zip":
        raise ValueError("output name must end in .zip")
    if not dist.is_dir() or dist.is_symlink() or not output.parent.is_dir():
        raise ValueError("supply an existing build directory and output parent")
    dist = dist.resolve()
    if output.resolve().is_relative_to(dist) or output.exists():
        raise ValueError("output must be new and outside the build directory")
    paths = input_names(dist)
    check_pages(dist, paths)
    support = {
        "NOTICEBRIDGE-LICENSE.txt": launch.read_regular(
            license_path.parent, license_path.name, launch.MAX_MANIFEST
        ),
        "START-HERE.txt": START.encode("utf-8"),
        "Start-NoticeBridge.cmd": WINDOWS.replace("\n", "\r\n").encode("ascii"),
        "Start-NoticeBridge.sh": UNIX.encode("ascii"),
        "launch.py": Path(launch.__file__).read_bytes(),
    }
    manifest = {"schema": launch.VERSION, "product": "NoticeBridge AI",
                "edition": "fictional-offline-showcase", "source_revision": revision,
                "files": {}}
    total = 0
    provisional = None
    try:
        with tempfile.NamedTemporaryFile(dir=output.parent, suffix=".tmp", delete=False) as f:
            provisional = Path(f.name)
        with zipfile.ZipFile(provisional, "w", compression=zipfile.ZIP_DEFLATED,
                             compresslevel=9) as archive:
            for name in sorted([*support, *("site/" + path for path in paths)]):
                data = support.get(name)
                if data is None:
                    data = launch.read_regular(dist, name.removeprefix("site/"), launch.MAX_FILE)
                total += len(data)
                if not 0 < len(data) <= launch.MAX_FILE or total > launch.MAX_TOTAL:
                    raise ValueError("empty file or bundle resource limit exceeded")
                manifest["files"][name] = {
                    "length": len(data), "sha256": hashlib.sha256(data).hexdigest()
                }
                entry = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                entry.compress_type = zipfile.ZIP_DEFLATED
                entry.create_system = 3
                entry.external_attr = (stat.S_IFREG | 0o644) << 16
                archive.writestr(entry, data, compresslevel=9)
            raw = (json.dumps(manifest, sort_keys=True, indent=2) + "\n").encode("ascii")
            launch.parse_manifest(raw)
            entry = zipfile.ZipInfo(launch.MANIFEST, date_time=(1980, 1, 1, 0, 0, 0))
            entry.compress_type = zipfile.ZIP_DEFLATED
            entry.create_system = 3
            entry.external_attr = (stat.S_IFREG | 0o644) << 16
            archive.writestr(entry, raw, compresslevel=9)
        launch.verify_zip(provisional)
        with provisional.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        # Never replace a previously published artifact, including in a race.
        if os.name == "nt":
            os.rename(provisional, output)
        else:
            os.link(provisional, output)
        return digest
    finally:
        if provisional is not None:
            provisional.unlink(missing_ok=True)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("showcase_dist", type=Path)
    parser.add_argument("output_zip", type=Path)
    parser.add_argument("--source-revision", required=True)
    arguments = parser.parse_args(argv)
    license_path = Path(__file__).resolve().parents[2] / "LICENSE"
    try:
        digest = pack(arguments.showcase_dist, arguments.output_zip,
                      arguments.source_revision, license_path)
        print(digest, "", arguments.output_zip.name)
        return 0
    except (OSError, ValueError, RuntimeError, zipfile.BadZipFile) as error:
        print(f"NoticeBridge showcase: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
