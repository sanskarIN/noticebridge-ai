"""Safely preflight the three offline development patches against a real checkout.

This command performs *no* GitHub operations and does not commit, push, merge,
change the user's index, or edit the checkout. It reconstructs the checked-out
tracked files inside a disposable directory, verifies a bounded signed-by-hash
(but not cryptographically signed) delivery manifest, and applies each patch
there in order. Archive hashes attest reproducibility only, not authorship.

A green result proves patch applicability to the exact local checkout, not
runtime correctness, license compliance, human-review independence, or a
passing CI/build. A full project checkout is required to run this utility.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import stat
import subprocess
import sys
import tempfile
import zipfile
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

PACKAGE_MAX_BYTES = 16 * 1024 * 1024
MAX_ARCHIVE_ENTRIES = 64
MAX_PATCH_BYTES = 5 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 14 * 1024 * 1024
MAX_PATCH_FILES = 500
MAX_SOURCE_EXPORT_BYTES = 256 * 1024 * 1024
MAX_TRACKED_FILES = 6000
MAX_PYTHON_FILES = 2000
MAX_PYTHON_FILE_BYTES = 2 * 1024 * 1024
MAX_PATH_LENGTH = 240
EXPECTED_PATCHES = (
    "patches/01-noticebridge-chat-feature.patch",
    "patches/02-noticebridge-ultradeep-20k-incremental.patch",
    "patches/03-noticebridge-50k-increment.patch",
)
LEDGER_PATH = "verification/50k-verification-ledger.json"
PREVIOUS_LEDGER_PATH = "verification/previous-20k-verification.json"
KNOWN_BASELINE = "1141841951acdd71492e494717de61551386ae54"
HEX_SHA = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
ORIGINAL_FILES = (
    "backend/noticebridge/api.py",
    "backend/noticebridge/models.py",
    "backend/noticebridge/compare.py",
    "backend/pyproject.toml",
    "frontend/src/App.tsx",
    "frontend/package.json",
    "frontend/vite.config.ts",
)


class PreflightError(ValueError):
    """No untrusted source text or private PDF contents appear in error messages."""


@dataclass(frozen=True)
class Patch:
    name: str
    payload: bytes
    sha256: str
    changed_files: tuple[str, ...]


def _require(ok: bool, reason: str) -> None:
    if not ok:
        raise PreflightError(reason)


def _digest(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _decode_json(data: bytes) -> dict[str, Any]:
    def unique_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
        value: dict[str, object] = {}
        for key, item in pairs:
            _require(key not in value, "Delivery ledger contains duplicate JSON keys")
            value[key] = item
        return value

    def reject_constant(_: str) -> None:
        raise PreflightError("Delivery ledger contains a nonfinite number")

    def finite_float(token: str) -> float:
        value = float(token)
        _require(math.isfinite(value), "Delivery ledger contains a nonfinite number")
        return value

    try:
        value = json.loads(
            data.decode("utf-8"),
            object_pairs_hook=unique_pairs,
            parse_constant=reject_constant,
            parse_float=finite_float,
        )
    except (ValueError, UnicodeError, RecursionError) as exc:
        if isinstance(exc, PreflightError):
            raise
        raise PreflightError("Delivery ledger is not valid UTF-8 JSON") from exc
    _require(type(value) is dict, "Delivery ledger must be a JSON object")
    return value


def _safe_member(info: zipfile.ZipInfo) -> None:
    name = info.filename
    # ZipInfo normalizes backslashes into slashes on Windows. Check the
    # original archive entry too, otherwise an unsafe path can be silently
    # normalized before the path validator sees it.
    raw_name = info.orig_filename
    _require(
        raw_name == name and "\\" not in raw_name, "Delivery archive includes an unsafe member path"
    )
    _require(
        0 < len(name) <= MAX_PATH_LENGTH and name.isascii(),
        "Delivery archive includes an invalid member name",
    )
    _require(
        not name.startswith("/")
        and "\\" not in name
        and all(piece not in ("", ".", "..") for piece in name.split("/")),
        "Delivery archive includes an unsafe member path",
    )
    _require(
        not info.is_dir() and info.flag_bits & 1 == 0,
        "Delivery archive contains unsupported directory or encryption entries",
    )
    _require(
        info.compress_type in (zipfile.ZIP_DEFLATED, zipfile.ZIP_STORED),
        "Delivery archive uses an unsupported compression mode",
    )
    mode = (info.external_attr >> 16) & 0xFFFF
    _require(
        not mode or stat.S_IFMT(mode) in (0, stat.S_IFREG),
        "Delivery archive contains a non-regular member",
    )
    _require(
        0 <= info.file_size <= MAX_PATCH_BYTES and 0 <= info.compress_size <= PACKAGE_MAX_BYTES,
        "Delivery archive contains an oversized member",
    )


def _patch_paths(payload: bytes) -> tuple[str, ...]:
    """Conservatively reject unsafe/ambiguous patch target names before git apply."""
    _require(b"\x00" not in payload, "Patch contains an unsupported NUL byte")
    paths: list[str] = []
    seen: set[str] = set()
    headers = 0
    for raw in payload.splitlines():
        if not raw.startswith(b"diff --git "):
            continue
        headers += 1
        _require(headers <= MAX_PATCH_FILES, "Patch changes too many files")
        try:
            head = raw.decode("utf-8")
        except UnicodeError as exc:
            raise PreflightError("Patch contains a non-UTF-8 path header") from exc
        # All three official patches use unquoted ASCII path headers. Reject
        # unsupported quoting rather than interpreting a second path language.
        parts = head.split(" ")
        _require(
            len(parts) == 4 and parts[2].startswith("a/") and parts[3].startswith("b/"),
            "Patch has unsupported diff headers",
        )
        before, after = parts[2][2:], parts[3][2:]
        _require(before == after, "Patch contains a path rename; review it manually")
        path = after
        _require(
            0 < len(path) <= MAX_PATH_LENGTH
            and path.isascii()
            and not any(c in path for c in "\\\r\n\t:\"'")
            and all(piece not in ("", ".", "..") for piece in path.split("/")),
            "Patch target path is unsafe",
        )
        _require(
            not path.startswith((".git/", ".github/ISSUE_TEMPLATE/")) and path != ".git",
            "Patch targets Git metadata or restricted paths",
        )
        _require(path not in seen, "Patch contains repeated diff headers for a file")
        seen.add(path)
        paths.append(path)
    _require(bool(paths), "Patch does not contain any recognized file changes")
    # A patch creating a symlink can escape the disposable tree when later
    # patches follow that path. The official delivery uses regular-file modes.
    for raw in payload.splitlines():
        for marker in (b"new file mode ", b"deleted file mode ", b"old mode ", b"new mode "):
            if raw.startswith(marker):
                mode = raw[len(marker) :]
                _require(
                    mode in (b"100644", b"100755"),
                    "Patch contains an unsupported non-regular file mode",
                )
        _require(
            not raw.startswith((b"rename from ", b"rename to ", b"copy from ", b"copy to ")),
            "Patch contains an unsupported rename or copy operation",
        )
    return tuple(paths)


def load_delivery(path: Path) -> tuple[tuple[Patch, ...], dict[str, Any]]:
    """Read only approved paths, verify ZIP sizes, and check recorded patch 3 hash."""
    try:
        info = path.lstat()
        _require(
            stat.S_ISREG(info.st_mode) and 0 < info.st_size <= PACKAGE_MAX_BYTES,
            "Delivery ZIP must be a bounded regular file",
        )
        _require(not path.is_symlink(), "Delivery ZIP must not be a symlink")
        with zipfile.ZipFile(path) as archive:
            listing = archive.infolist()
            _require(len(listing) <= MAX_ARCHIVE_ENTRIES, "Delivery ZIP has too many members")
            names = [item.filename for item in listing]
            _require(len(names) == len(set(names)), "Delivery ZIP duplicates member names")
            for item in listing:
                _safe_member(item)
            _require(
                sum(item.file_size for item in listing) <= MAX_UNCOMPRESSED_BYTES,
                "Delivery ZIP exceeds its uncompressed size budget",
            )
            _require(
                set(EXPECTED_PATCHES).issubset(names)
                and LEDGER_PATH in names
                and PREVIOUS_LEDGER_PATH in names,
                "Delivery ZIP does not contain all three ordered patches and ledgers",
            )
            patches = []
            for name in EXPECTED_PATCHES:
                payload = archive.read(name)
                _require(
                    0 < len(payload) <= MAX_PATCH_BYTES, "Delivery patch exceeds its byte budget"
                )
                patches.append(Patch(name, payload, _digest(payload), _patch_paths(payload)))
            ledger = _decode_json(archive.read(LEDGER_PATH))
            earlier = _decode_json(archive.read(PREVIOUS_LEDGER_PATH))
    except (OSError, zipfile.BadZipFile, RuntimeError, EOFError) as exc:
        raise PreflightError("Delivery archive could not be read safely") from exc
    history = earlier.get("files_sha256")
    _require(type(history) is dict, "Earlier contribution ledger is missing its patch digests")
    for patch in patches[:2]:
        _require(
            history.get(patch.name) == patch.sha256,
            "Earlier development patch differs from its historical ledger digest",
        )
    third = patches[2]
    claimed = ledger.get("patch_sha256")
    _require(
        type(claimed) is str and HEX_SHA.fullmatch(claimed) is not None and claimed == third.sha256,
        "Incremental patch differs from its ledger digest",
    )
    _require(
        ledger.get("target_met") is True
        and type(ledger.get("cumulative_net_code_test_lines")) is int,
        "Delivery ledger is missing its verified local contribution fields",
    )
    return tuple(patches), ledger


class _ModuleScripts(HTMLParser):
    """Locate browser entry modules without executing HTML or client scripts."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.scripts: list[str] = []
        self.unsupported_script = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "script":
            return
        names = [name for name, _ in attrs]
        fields = dict(attrs)
        # HTML parsers and browsers can disagree about duplicate attributes.
        # Require exactly one external module script; never silently ignore
        # inline scripts or classic/remote scripts included in a source page.
        if len(names) != len(set(names)) or fields.get("type") != "module" or not fields.get("src"):
            self.unsupported_script = True
            return
        self.scripts.append(fields["src"] or "")


def verify_frontend_entries(frontend: Path) -> int:
    """Check Vite multipage inputs and local HTML module entrypoints.

    This is a static structural check, NOT a TypeScript compile or Playwright
    test. It catches a missing route, missing TSX entrypoint, mismatched Vite
    configuration, and a remotely hosted module entry, without network access.
    """
    config = frontend / "vite.config.ts"
    _require(config.is_file(), "Frontend Vite configuration is missing")
    try:
        text = config.read_text(encoding="utf-8")
    except (UnicodeError, OSError) as exc:
        raise PreflightError("Frontend Vite configuration is unreadable") from exc
    # The project uses a literal rollupOptions.input object. Unsupported
    # dynamic configuration must be reviewed manually rather than guessed.
    match = re.search(r"\binput\s*:\s*\{(?P<entries>[^{}]*)\}", text)
    _require(match is not None, "Could not statically verify Vite HTML inputs")
    inputs = re.findall(
        r"\b[A-Za-z][A-Za-z0-9_]*\s*:\s*['\"]([^'\"]+\.html)['\"]", match["entries"]
    )
    _require(
        inputs and len(inputs) == len(set(inputs)), "Vite HTML input routes are missing or repeated"
    )
    for filename in inputs:
        _require(
            "/" not in filename
            and "\\" not in filename
            and filename not in (".", "..")
            and len(filename) <= 120,
            "Vite HTML entry has an unsafe or unsupported path",
        )
        html = frontend / filename
        _require(html.is_file(), "Vite HTML entrypoint is missing")
        try:
            source = html.read_text(encoding="utf-8")
            reader = _ModuleScripts()
            reader.feed(source)
        except (UnicodeError, OSError, ValueError) as exc:
            raise PreflightError("Browser HTML entrypoint cannot be inspected") from exc
        _require(
            not reader.unsupported_script and len(reader.scripts) == 1,
            "Browser entrypoint must contain one explicit local module and no other scripts",
        )
        script = reader.scripts[0]
        _require(
            script.startswith("/src/")
            and "?" not in script
            and "#" not in script
            and "\\" not in script
            and all(component not in ("", ".", "..") for component in script[1:].split("/")),
            "Browser HTML must reference a safe local source module",
        )
        module = frontend / script.lstrip("/")
        _require(
            module.is_file() and not module.is_symlink(),
            "Frontend entry module is missing or is a symlink",
        )
    # A page excluded from the multipage build can look fine locally but be
    # absent from the production output. Fail closed rather than silently
    # publishing an unreachable reviewer tool.
    html_names = {path.name for path in frontend.glob("*.html") if path.is_file()}
    _require(
        html_names == set(inputs),
        "Frontend HTML page inventory differs from Vite production inputs",
    )
    return len(inputs)


# Only resolve imports into the local source tree. Package imports such as
# react and pdfjs-dist are verified by npm/TypeScript during the real build.
RELATIVE_IMPORT = re.compile(
    r"(?:\bfrom\s*|\bimport\s*\(\s*|\bimport\s*)"
    r"['\"](\.[^'\"]+)['\"]",
    re.MULTILINE,
)
SOURCE_SUFFIXES = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".json", ".css", ".svg")


def _has_symlink_component(path: Path, root: Path) -> bool:
    """Inspect every path component without hiding local symlinks via resolve()."""
    current = root
    for part in path.relative_to(root).parts:
        current = current / part
        if current.is_symlink():
            return True
    return False


def verify_frontend_imports(frontend: Path) -> int:
    """Check local imports in TS/TSX/JS without importing package dependencies.

    This is a structural pre-build guard. Requiring regular, non-symlink
    source paths prevents the import resolver from accepting a redirected
    reference simply because its resolved destination remains inside src.
    """
    root = frontend.resolve()
    source = root / "src"
    _require(
        source.is_dir() and not source.is_symlink(),
        "Frontend source tree is missing or is a symlink",
    )
    checked = 0
    files = sorted(
        path
        for path in source.rglob("*")
        if path.is_file() and path.suffix in (".ts", ".tsx", ".js", ".jsx")
    )
    _require(bool(files), "Frontend has no local source modules")
    for file in files:
        _require(
            not _has_symlink_component(file, root),
            "Frontend source module must not contain symlinks",
        )
        try:
            text = file.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            raise PreflightError("Frontend source module is unreadable") from exc
        for match in RELATIVE_IMPORT.finditer(text):
            reference = match.group(1).split("?", 1)[0].split("#", 1)[0]
            _require(
                "\\" not in reference and "\0" not in reference,
                "Frontend module imports an unsupported local path",
            )
            # Keep the lexical path for symlink checks, but separately check
            # the resolved path against the project boundary.
            target = Path(os.path.abspath(file.parent / reference))
            try:
                contained = target.is_relative_to(root) and target.resolve().is_relative_to(root)
            except (OSError, RuntimeError) as exc:
                raise PreflightError("Frontend source import cannot be resolved safely") from exc
            _require(contained, "Frontend source import escapes the local project")
            candidates = [target]
            if not target.suffix:
                candidates.extend(target.with_suffix(ext) for ext in SOURCE_SUFFIXES)
                candidates.extend(target / ("index" + ext) for ext in SOURCE_SUFFIXES)
            resolved = False
            for candidate in candidates:
                if candidate.is_file():
                    _require(
                        not _has_symlink_component(candidate, root),
                        "Frontend source import target contains a symlink",
                    )
                    resolved = True
            _require(resolved, "Frontend source import target is missing")
            checked += 1
    return checked


def verify_python_syntax(backend: Path) -> int:
    """Compile all tracked Python source, tests and tools without importing them.

    Nested packages and test modules can break CI even when top-level
    application modules compile. The bounded scan covers the entire backend
    tree, including scripts and evaluation tools, without executing code.
    """
    source = backend / "noticebridge"
    _require(
        source.is_dir() and not source.is_symlink(),
        "Backend source package is missing or is a symlink",
    )
    files = sorted(backend.rglob("*.py"))
    _require(
        0 < len(files) <= MAX_PYTHON_FILES,
        "Backend Python source count exceeds the preflight budget",
    )
    for item in files:
        _require(
            not _has_symlink_component(item, backend),
            "Backend Python source path must not contain symlinks",
        )
        try:
            _require(
                item.stat().st_size <= MAX_PYTHON_FILE_BYTES,
                "Backend Python source exceeds the preflight byte budget",
            )
            with item.open("rb") as source_file:
                content = source_file.read(MAX_PYTHON_FILE_BYTES + 1)
            _require(
                len(content) <= MAX_PYTHON_FILE_BYTES,
                "Backend Python source exceeds the preflight byte budget",
            )
            compile(content, str(item), "exec", dont_inherit=True)
        except PreflightError:
            raise
        except (SyntaxError, ValueError, UnicodeError) as exc:
            raise PreflightError("Backend Python syntax check failed") from exc
        except OSError as exc:
            raise PreflightError("Backend Python source is unreadable") from exc
    return len(files)


def _run(argv: list[str], *, cwd: Path, timeout: int = 120) -> subprocess.CompletedProcess[bytes]:
    try:
        return subprocess.run(
            argv,
            cwd=cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise PreflightError("Local Git preflight subprocess was unavailable or timed out") from exc


def _git_root(checkout: Path) -> tuple[Path, str]:
    root = checkout.resolve()
    _require(root.is_dir(), "Repository checkout directory does not exist")
    result = _run(["git", "rev-parse", "--show-toplevel"], cwd=root, timeout=15)
    _require(result.returncode == 0, "Target is not a Git working tree")
    _require(
        Path(os.fsdecode(result.stdout.strip())).resolve() == root,
        "Run preflight against the repository root, not a nested directory",
    )
    sha = _run(["git", "rev-parse", "--verify", "HEAD"], cwd=root, timeout=15)
    _require(
        sha.returncode == 0 and re.fullmatch(rb"[0-9a-f]{40,64}\s*", sha.stdout) is not None,
        "Repository checkout does not have a valid HEAD",
    )
    return root, sha.stdout.decode("ascii").strip()


def _ensure_clean(checkout: Path) -> None:
    state = _run(
        ["git", "status", "--porcelain=v1", "-z", "--untracked-files=all"], cwd=checkout, timeout=25
    )
    _require(state.returncode == 0, "Could not inspect local checkout changes")
    _require(not state.stdout, "Checkout has local changes; preflight requires a clean worktree")
    tracked = _run(
        ["git", "ls-files", "--error-unmatch", *ORIGINAL_FILES], cwd=checkout, timeout=15
    )
    _require(
        tracked.returncode == 0,
        "Checkout is incomplete; original backend/frontend files are missing",
    )


def _export_tracked_files(checkout: Path, destination: Path) -> int:
    """Copy tracked checkout bytes without invoking Git filters, hooks or network.

    The actual working-tree bytes (including checkout-specific CRLF endings)
    must be tested, not just their normalized Git blobs. `git status` already
    required a clean checkout. For each tracked regular file we open a bounded
    no-follow descriptor, preventing silent reads through symlinks or devices.
    """
    listing = _run(["git", "ls-files", "--stage", "-z"], cwd=checkout, timeout=25)
    _require(listing.returncode == 0, "Unable to list tracked repository files")
    records = [record for record in listing.stdout.split(b"\0") if record]
    _require(
        0 < len(records) <= MAX_TRACKED_FILES,
        "Tracked source file count is outside the preflight budget",
    )
    total = 0
    for record in records:
        metadata, separator, name = record.partition(b"\t")
        _require(bool(separator), "Git index contains a malformed source entry")
        parts = metadata.split(b" ")
        _require(
            len(parts) == 3
            and parts[0] in (b"100644", b"100755")
            and re.fullmatch(rb"[0-9a-f]{40,64}", parts[1]) is not None
            and parts[2] == b"0",
            "Tracked source uses an unsupported Git file mode",
        )
        decoded = os.fsdecode(name)
        _require(
            decoded
            and not os.path.isabs(decoded)
            and "\\" not in decoded
            and all(part not in ("", ".", "..") for part in decoded.split("/")),
            "Tracked source file has an unsafe filesystem path",
        )
        source = checkout / decoded
        try:
            entry = source.lstat()
            _require(
                stat.S_ISREG(entry.st_mode), "Tracked working-tree source is not a regular file"
            )
            _require(
                0 <= entry.st_size <= MAX_SOURCE_EXPORT_BYTES - total,
                "Tracked source files exceed the preflight disk budget",
            )
            fd = os.open(source, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            with os.fdopen(fd, "rb") as stream:
                opened = os.fstat(stream.fileno())
                _require(
                    stat.S_ISREG(opened.st_mode)
                    and opened.st_size == entry.st_size
                    and (
                        os.name != "posix"
                        or (opened.st_dev, opened.st_ino) == (entry.st_dev, entry.st_ino)
                    ),
                    "Tracked source was replaced while being inspected",
                )
                payload = stream.read(entry.st_size + 1)
            _require(len(payload) == entry.st_size, "Tracked source changed while being copied")
            target = destination / decoded
            _require(
                target.resolve().is_relative_to(destination.resolve()),
                "Tracked source path escapes the scratch checkout",
            )
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as output:
                _require(output.write(payload) == len(payload), "Scratch file copy was incomplete")
            if parts[0] == b"100755":
                target.chmod(target.stat().st_mode | stat.S_IXUSR)
            total += len(payload)
        except OSError as exc:
            raise PreflightError("Tracked source could not be safely copied") from exc
    return len(records)


def preflight(
    checkout: Path,
    package: Path,
    *,
    expected_head: str | None = None,
    scratch_root: Path | None = None,
) -> dict[str, Any]:
    """Simulate patch application in an automatically deleted, separate folder.

    Always fail closed on missing real repository files, dirty checkouts,
    unknown patch content, or even a single failed sequential `git apply`.
    """
    patches, ledger = load_delivery(package)
    root, head = _git_root(checkout)
    if expected_head is not None:
        _require(
            bool(re.fullmatch(r"[0-9a-f]{40,64}", expected_head)),
            "Expected Git revision is malformed",
        )
        _require(head == expected_head, "Checkout HEAD differs from the pinned expected revision")
    _ensure_clean(root)
    if scratch_root is not None:
        _require(scratch_root.is_dir(), "Scratch parent directory does not exist")
    with tempfile.TemporaryDirectory(
        prefix="noticebridge-preflight-", dir=scratch_root
    ) as temporary:
        copy = Path(temporary)
        tracked_files = _export_tracked_files(root, copy)
        for filename in ORIGINAL_FILES:
            target = copy / filename
            _require(
                target.is_file() and not target.is_symlink(),
                "Original source file missing or is a symlink in scratch tree",
            )
        changes = []
        for patch in patches:
            # git apply accepts an on-disk path. The scratch patch is held in a
            # private temporary directory, not copied into the real checkout.
            patch_path = copy.parent / (copy.name + "-input.patch")
            try:
                with patch_path.open("xb") as stream:
                    stream.write(patch.payload)
                checks = _run(
                    ["git", "apply", "--check", "--binary", "--whitespace=error", str(patch_path)],
                    cwd=copy,
                    timeout=60,
                )
                _require(
                    checks.returncode == 0,
                    f"Patch {len(changes) + 1} does not apply cleanly to this checkout",
                )
                applied = _run(["git", "apply", "--binary", str(patch_path)], cwd=copy, timeout=60)
                _require(
                    applied.returncode == 0,
                    f"Patch {len(changes) + 1} could not be applied in scratch space",
                )
            finally:
                patch_path.unlink(missing_ok=True)
            changes.append(
                {
                    "order": len(changes) + 1,
                    "sha256": patch.sha256,
                    "file_count": len(patch.changed_files),
                    "patch_bytes": len(patch.payload),
                    "applicable": True,
                }
            )
        python_files = verify_python_syntax(copy / "backend")
        frontend_pages = verify_frontend_entries(copy / "frontend")
        frontend_imports = verify_frontend_imports(copy / "frontend")
    return {
        "kind": "noticebridge-local-patch-preflight",
        "checkout_head": head,
        "inspected_reference_head": KNOWN_BASELINE,
        "patch_count": len(changes),
        "tracked_source_files_copied": tracked_files,
        "patches": changes,
        "cumulative_local_code_test_lines_claimed": ledger["cumulative_net_code_test_lines"],
        "scratch_application_passed": True,
        "backend_python_files_syntax_checked": python_files,
        "frontend_html_entrypoints_verified": frontend_pages,
        "frontend_local_imports_verified": frontend_imports,
        "checkout_modified": False,
        "github_mutation_performed": False,
        "full_project_build_verified": False,
        "source_issuer_authenticated": False,
        "release_approved": False,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--checkout", required=True, type=Path, help="Root of a clean, complete existing checkout"
    )
    parser.add_argument(
        "--package", required=True, type=Path, help="Unmodified three-patch 50K development ZIP"
    )
    parser.add_argument("--expected-head", help="Optional exact checkout HEAD SHA")
    args = parser.parse_args(argv)
    try:
        output = preflight(args.checkout, args.package, expected_head=args.expected_head)
    except PreflightError as exc:
        print(f"Preflight blocked: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(output, sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
