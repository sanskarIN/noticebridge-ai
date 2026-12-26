"""Frozen launcher for the fictional offline showcase; no compare service."""

from __future__ import annotations

import argparse
import hashlib
import http.client
import shutil
import sys
import tempfile
import threading
import webbrowser
import zipfile
from pathlib import Path

import launch

MAX_PAYLOAD = launch.MAX_TOTAL + 1024 * 1024


def extract_payload(payload: Path, root: Path, expected_sha: str, revision: str) -> dict:
    if not launch.DIGEST.fullmatch(expected_sha) or not launch.REVISION.fullmatch(revision):
        raise ValueError("invalid frozen payload identity")
    if payload.stat().st_size > MAX_PAYLOAD:
        raise ValueError("embedded payload exceeds limit")
    with payload.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != expected_sha:
            raise ValueError("embedded ZIP digest differs from build identity")
    manifest = launch.verify_zip(payload)
    if manifest["source_revision"] != revision:
        raise ValueError("embedded source revision differs from build identity")
    # Only verified tracked members under a new private TemporaryDirectory.
    # Do not use extractall or execute any program from the ZIP.
    with zipfile.ZipFile(payload) as archive:
        for name in [launch.MANIFEST, *manifest["files"]]:
            target = root.joinpath(*name.split("/"))
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(name) as source, target.open("xb") as output:
                shutil.copyfileobj(source, output)
    return launch.verify_extracted(root)


def smoke(server) -> None:
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        for method, path, expected in (
            ("GET", "/", 200), ("GET", "/launch.py", 404),
            ("POST", "/api/compare", 405),
        ):
            connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            try:
                connection.request(method, path)
                response = connection.getresponse()
                if response.status != expected:
                    raise RuntimeError(f"{method} {path}: unexpected status {response.status}")
                response.read()
            finally:
                connection.close()
    finally:
        server.shutdown()
        thread.join(3)


def launch_embedded(payload: Path, expected_sha: str, revision: str, *, test=False,
                    no_browser=False) -> None:
    with tempfile.TemporaryDirectory(prefix="noticebridge-showcase-") as temporary:
        root = Path(temporary)
        manifest = extract_payload(payload, root, expected_sha, revision)
        with launch.open_server(root, manifest) as server:
            if test:
                smoke(server)
            else:
                url = f"http://127.0.0.1:{server.server_port}/"
                print(f"Fictional, offline showcase only: {url}", flush=True)
                print("No upload API. Press Ctrl+C to stop.", flush=True)
                if not no_browser:
                    webbrowser.open(url)
                server.serve_forever()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--no-browser", action="store_true")
    options = parser.parse_args(argv)
    if not getattr(sys, "frozen", False):
        print("Build this entrypoint using build_native.py; it is not a Python launcher.",
              file=sys.stderr)
        return 2
    from native_identity import PAYLOAD_SHA256, SOURCE_REVISION

    try:
        payload = Path(sys._MEIPASS) / "payload" / "showcase.zip"
        launch_embedded(payload, PAYLOAD_SHA256, SOURCE_REVISION, test=options.self_test,
                        no_browser=options.no_browser)
        if options.self_test:
            print(f"NOTICEBRIDGE_NATIVE_SMOKE_OK {SOURCE_REVISION}", flush=True)
    except KeyboardInterrupt:
        return 0
    except (OSError, ValueError, RuntimeError, zipfile.BadZipFile) as error:
        print(f"NoticeBridge native showcase: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
