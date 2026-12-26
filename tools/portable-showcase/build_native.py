"""Build and smoke-test a native, unsigned showcase candidate on its target OS."""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
import platform
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

import launch

BUILD_PYTHON = (3, 14, 11)
PYINSTALLER = "6.22.3"
NATIVE_NAME = "NoticeBridge-Showcase"
TARGETS = {("Windows", "x86_64"): "windows-x64", ("Linux", "x86_64"): "linux-x64",
           ("Darwin", "x86_64"): "macos-x64", ("Darwin", "arm64"): "macos-arm64"}
PYTHON_LICENSE_SHA256 = "b0e25a78cffb43f4d92de8b61ccfa1f1f98ecbc22330b54b5251e7b6ba010231"


def host_target() -> str:
    machine = platform.machine().lower()
    machine = {"amd64": "x86_64", "aarch64": "arm64"}.get(machine, machine)
    target = TARGETS.get((platform.system(), machine))
    if target is None or struct.calcsize("P") != 8:
        raise ValueError("unsupported native build host/interpreter architecture")
    return target


def executable_target(path: Path) -> str:
    with path.open("rb") as source:
        header = source.read(64)
        if header.startswith(b"MZ") and len(header) == 64:
            offset = struct.unpack_from("<I", header, 60)[0]
            if not 64 <= offset <= 1024 * 1024:
                raise ValueError("invalid PE header offset")
            source.seek(offset)
            pe = source.read(6)
            if pe == b"PE\x00\x00\x64\x86":
                return "windows-x64"
        if header.startswith(b"\x7fELF\x02\x01") and len(header) >= 20:
            if struct.unpack_from("<H", header, 18)[0] == 62:
                return "linux-x64"
        if header.startswith(b"\xcf\xfa\xed\xfe") and len(header) >= 8:
            cpu = struct.unpack_from("<I", header, 4)[0]
            if cpu in (0x01000007, 0x0100000C):
                return "macos-x64" if cpu == 0x01000007 else "macos-arm64"
    raise ValueError("not a supported single-architecture native executable")


def digest(path: Path) -> str:
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def write_candidate(archive: Path, stage: dict, manifest: dict) -> None:
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as out:
        for name, path in sorted(stage.items()):
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            mode = 0o755 if name.startswith(NATIVE_NAME) else 0o644
            info.external_attr = (stat.S_IFREG | mode) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            with path.open("rb") as source, out.open(info, "w") as output:
                shutil.copyfileobj(source, output)
        out.writestr("NATIVE-CANDIDATE.json", json.dumps(manifest, indent=2, sort_keys=True) + "\n")


def build(payload: Path, output: Path, expected_target: str, revision: str) -> str:
    if host_target() != expected_target:
        raise ValueError("refusing to build on the wrong target OS or architecture")
    if sys.version_info[:3] != BUILD_PYTHON:
        raise ValueError("native recipe requires the pinned CPython version")
    if importlib.metadata.version("pyinstaller") != PYINSTALLER:
        raise ValueError("native recipe requires the hash-pinned PyInstaller release")
    if output.exists() or output.suffix.lower() != ".zip" or not output.parent.is_dir():
        raise ValueError("expected a new .zip in an existing output directory")
    manifest = launch.verify_zip(payload)
    if manifest["source_revision"] != revision:
        raise ValueError("portable input does not match the requested source revision")
    payload_hash = digest(payload)
    here = Path(__file__).resolve().parent
    python_license = here / "CPython-LICENSE.txt"
    if digest(python_license) != PYTHON_LICENSE_SHA256:
        raise ValueError("CPython runtime notice does not match the pinned license")
    suffix = ".exe" if expected_target == "windows-x64" else ""
    name = NATIVE_NAME + suffix
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".noticebridge-native-") as temp:
        work = Path(temp)
        shutil.copyfile(payload, work / "showcase.zip")
        verified_copy = launch.verify_zip(work / "showcase.zip")
        if verified_copy != manifest or digest(work / "showcase.zip") != payload_hash:
            raise ValueError("portable input changed while being copied")
        for module in ("launch.py", "native_launch.py"):
            shutil.copyfile(here / module, work / module)
        identity = f"PAYLOAD_SHA256 = {payload_hash!r}\nSOURCE_REVISION = {revision!r}\n"
        (work / "native_identity.py").write_text(identity, encoding="ascii")
        env = dict(os.environ, PYTHONHASHSEED="0", SOURCE_DATE_EPOCH="315532800")
        command = [
            sys.executable, "-I", "-m", "PyInstaller", "--noconfirm", "--clean",
            "--noupx", "--onefile", "--console", "--name", NATIVE_NAME,
            "--add-data", "showcase.zip:payload", "native_launch.py",
        ]
        subprocess.run(command, cwd=work, env=env, check=True, timeout=600)
        binary = work / "dist" / name
        if executable_target(binary) != expected_target:
            raise ValueError("native artifact header does not match target")
        proof = subprocess.run([str(binary), "--self-test"], cwd=work, env=env, check=True,
                               text=True, capture_output=True, timeout=45)
        sentinel = f"NOTICEBRIDGE_NATIVE_SMOKE_OK {revision}"
        if proof.stdout.strip() != sentinel:
            raise ValueError("native executable did not report the exact runtime smoke evidence")
        stage = {
            name: binary, "CPython-LICENSE.txt": python_license,
            "NOTICEBRIDGE-LICENSE.txt": here.parents[1] / "LICENSE",
            "README-UNSIGNED-CANDIDATE.md": here / "README-native.md",
        }
        evidence = {
            "schema": 1, "edition": "fictional-offline-showcase", "publication": "ci-only-unsigned",
            "target": expected_target, "source_revision": revision,
            "python": platform.python_version(), "pyinstaller": PYINSTALLER,
            "build_host": platform.platform(), "payload_sha256": payload_hash,
            "runtime_smoke": sentinel,
            "files": {filename: {"sha256": digest(path), "length": path.stat().st_size}
                      for filename, path in stage.items()},
        }
        staged_zip = work / "native.zip"
        write_candidate(staged_zip, stage, evidence)
        with zipfile.ZipFile(staged_zip) as result:
            if result.testzip() is not None:
                raise ValueError("native ZIP integrity check failed")
            for filename, entry in evidence["files"].items():
                with result.open(filename) as source:
                    if (result.getinfo(filename).file_size != entry["length"]
                            or hashlib.file_digest(source, "sha256").hexdigest() != entry["sha256"]):
                        raise ValueError("native ZIP digest closure mismatch")
        checksum = digest(staged_zip)
        if os.name == "nt":
            os.rename(staged_zip, output)
        else:
            os.link(staged_zip, output)
        return checksum


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("payload", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--target", choices=sorted(TARGETS.values()), required=True)
    parser.add_argument("--source-revision", required=True)
    options = parser.parse_args(argv)
    if not launch.REVISION.fullmatch(options.source_revision):
        parser.error("source revision must be a full lowercase Git commit ID")
    try:
        result = build(options.payload.resolve(), options.output.resolve(),
                       options.target, options.source_revision)
        print(f"{result}  {options.output.name}")
        return 0
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError,
            importlib.metadata.PackageNotFoundError, zipfile.BadZipFile) as error:
        print(f"NoticeBridge native build: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
