"""Integration preflight never mutates the real checkout or trusts package metadata."""

from __future__ import annotations

import hashlib
import io
import json
import os
import subprocess
import zipfile
from pathlib import Path

import pytest

from noticebridge.integration_preflight import (
    EXPECTED_PATCHES,
    LEDGER_PATH,
    ORIGINAL_FILES,
    PREVIOUS_LEDGER_PATH,
    PreflightError,
    _decode_json,
    _patch_paths,
    _safe_member,
    load_delivery,
    main,
    preflight,
    verify_frontend_entries,
    verify_frontend_imports,
    verify_python_syntax,
)


def git(repo: Path, *args: str) -> bytes:
    completed = subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)
    return completed.stdout


def write(repo: Path, name: str, content: str) -> None:
    target = repo / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")


def package_bytes(
    patches: list[bytes], *, ledger: dict | None = None, extra: dict[str, bytes] | None = None
) -> bytes:
    assert len(patches) == len(EXPECTED_PATCHES)
    record = (
        ledger
        if ledger is not None
        else {
            "patch_sha256": hashlib.sha256(patches[-1]).hexdigest(),
            "target_met": True,
            "cumulative_net_code_test_lines": 50_100,
        }
    )
    with io.BytesIO() as output:
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for name, patch in zip(EXPECTED_PATCHES, patches, strict=True):
                archive.writestr(name, patch)
            archive.writestr(LEDGER_PATH, json.dumps(record))
            archive.writestr(
                PREVIOUS_LEDGER_PATH,
                json.dumps(
                    {
                        "files_sha256": {
                            name: hashlib.sha256(patch).hexdigest()
                            for name, patch in zip(EXPECTED_PATCHES[:2], patches[:2], strict=True)
                        },
                    }
                ),
            )
            for name, payload in (extra or {}).items():
                archive.writestr(name, payload)
        return output.getvalue()


@pytest.fixture
def delivery(tmp_path):
    repo = tmp_path / "checkout"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "config", "user.name", "Temporary local test author")
    git(repo, "config", "user.email", "local@example.invalid")
    for name in ORIGINAL_FILES:
        write(repo, name, "# Original baseline file\n")
    write(repo, "README.md", "base\n")
    write(repo, "frontend/index.html", '<script type="module" src="/src/main.tsx"></script>\n')
    write(repo, "frontend/src/main.tsx", "export {};\n")
    write(repo, "frontend/vite.config.ts", "const config = { input: { main: 'index.html' } };\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "Local test baseline")
    head = git(repo, "rev-parse", "HEAD").decode().strip()
    patches = []
    for i in range(1, 4):
        write(repo, "README.md", f"step {i}\n")
        patches.append(git(repo, "diff", "--", "README.md"))
        git(repo, "add", "README.md")
        git(repo, "commit", "-qm", f"Local test patch {i}")
    git(repo, "switch", "--quiet", "--detach", head)
    package = tmp_path / "delivery.zip"
    package.write_bytes(package_bytes(patches))
    return repo, package, patches, head


def test_real_three_patch_delivery_parses_and_matches_supplied_ledger():
    package = Path("/mnt/data/noticebridge-next50k/noticebridge-50k-complete-development.zip")
    if not package.exists():
        pytest.skip("Previous local delivery is not mounted here")
    patches, ledger = load_delivery(package)
    assert len(patches) == 3
    assert len(patches[0].changed_files) > 0
    assert len(patches[1].changed_files) > 0
    assert len(patches[2].changed_files) > len(patches[0].changed_files)
    assert patches[-1].sha256 == ledger["patch_sha256"]
    assert ledger["cumulative_net_code_test_lines"] == 50100


def test_clean_original_checkout_passes_only_in_scratch_space(delivery, tmp_path):
    repo, package, _, head = delivery
    before = git(repo, "status", "--porcelain=v1")
    data = preflight(repo, package, expected_head=head, scratch_root=tmp_path)
    after = git(repo, "status", "--porcelain=v1")
    assert before == after == b""
    assert (repo / "README.md").read_text() == "base\n"
    assert data["checkout_head"] == head
    assert data["patch_count"] == 3
    assert [item["order"] for item in data["patches"]] == [1, 2, 3]
    assert data["scratch_application_passed"] is True
    assert data["checkout_modified"] is False
    assert data["full_project_build_verified"] is False
    assert data["release_approved"] is False
    assert data["frontend_html_entrypoints_verified"] == 1
    assert data["backend_python_files_syntax_checked"] >= 3
    assert data["frontend_local_imports_verified"] == 0
    assert not list(tmp_path.glob("noticebridge-preflight-*"))


def test_cli_reports_quote_free_json_and_does_not_push(delivery, capsys):
    repo, package, _, _ = delivery
    assert main(["--checkout", str(repo), "--package", str(package)]) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["patch_count"] == 3
    assert output["github_mutation_performed"] is False
    assert output["cumulative_local_code_test_lines_claimed"] == 50100
    assert "Temporary local test author" not in json.dumps(output)


def test_expected_head_mismatch_does_not_write_to_checkout(delivery):
    repo, package, _, _ = delivery
    with pytest.raises(PreflightError, match="HEAD differs"):
        preflight(repo, package, expected_head="a" * 40)
    assert git(repo, "status", "--porcelain=v1") == b""


@pytest.mark.parametrize("input_sha", ["abc", "A" * 40, "f" * 39, "0" * 65])
def test_malformed_expected_head_rejected(delivery, input_sha):
    repo, package, _, _ = delivery
    with pytest.raises(PreflightError, match="malformed"):
        preflight(repo, package, expected_head=input_sha)


def test_dirty_checkout_does_not_get_silent_patch_overwrite(delivery):
    repo, package, _, _ = delivery
    write(repo, "README.md", "I have uncommitted work\n")
    with pytest.raises(PreflightError, match="local changes"):
        preflight(repo, package)
    assert (repo / "README.md").read_text() == "I have uncommitted work\n"


def test_untracked_private_local_file_blocks_preflight(delivery):
    repo, package, _, _ = delivery
    write(repo, "private-review.json", '{"note":"private"}\n')
    with pytest.raises(PreflightError, match="local changes"):
        preflight(repo, package)
    assert (repo / "private-review.json").exists()


def test_nested_checkout_path_is_rejected(delivery):
    repo, package, _, _ = delivery
    with pytest.raises(PreflightError, match="repository root"):
        preflight(repo / "backend", package)


def test_missing_original_checkout_is_rejected(delivery):
    repo, package, _, _ = delivery
    git(repo, "rm", "-q", "backend/noticebridge/api.py")
    git(repo, "commit", "-qm", "Local test removal")
    with pytest.raises(PreflightError, match="incomplete"):
        preflight(repo, package)


def test_missing_patch_rejected(delivery, tmp_path):
    repo, _, patches, _ = delivery
    out = tmp_path / "missing.zip"
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr(EXPECTED_PATCHES[0], patches[0])
        archive.writestr(LEDGER_PATH, "{}")
    with pytest.raises(PreflightError, match="all three"):
        preflight(repo, out)


def test_wrong_patch_digest_rejected_before_git_apply(delivery, tmp_path):
    repo, _, patches, _ = delivery
    archive = tmp_path / "wrong.zip"
    archive.write_bytes(
        package_bytes(
            patches,
            ledger={
                "patch_sha256": "0" * 64,
                "target_met": True,
                "cumulative_net_code_test_lines": 50100,
            },
        )
    )
    with pytest.raises(PreflightError, match="ledger digest"):
        preflight(repo, archive)


def test_patch_three_conflict_prevents_partial_real_checkout_changes(delivery, tmp_path):
    repo, _, patches, _ = delivery
    broken = patches[2].replace(b"-step 2", b"-different source")
    package = tmp_path / "conflicting.zip"
    package.write_bytes(package_bytes([*patches[:2], broken]))
    with pytest.raises(PreflightError, match="Patch 3 does not apply"):
        preflight(repo, package)
    assert (repo / "README.md").read_text() == "base\n"
    assert git(repo, "status", "--porcelain=v1") == b""


@pytest.mark.parametrize(
    "raw",
    [
        b"diff --git a/../../token.txt b/../../token.txt\n",
        b"diff --git a/.git/config b/.git/config\n",
        b"diff --git a/source.txt b/target.txt\n",
        b"diff --git a/x\\y b/x\\y\n",
        b"diff --git a/valid\x00 b/valid\x00\n",
        b"diff --git a/unexpected name b/unexpected name\n",
        b"diff --git a/x b/x\ndiff --git a/x b/x\n",
        b"No changes at all\n",
    ],
)
def test_unsafe_and_ambiguous_patch_headers_fail_closed(raw):
    with pytest.raises(PreflightError):
        _patch_paths(raw)


def test_safe_new_file_diff_is_accepted():
    names = _patch_paths(b"diff --git a/backend/new.py b/backend/new.py\n")
    assert names == ("backend/new.py",)


def test_duplicate_manifest_json_fields_are_not_accepted():
    with pytest.raises(PreflightError, match="duplicate"):
        _decode_json(b'{"patch_sha256":"x","patch_sha256":"y"}')


@pytest.mark.parametrize("number", [b"NaN", b"Infinity", b"1e999"])
def test_nonfinite_ledger_number_is_rejected(number):
    with pytest.raises(PreflightError, match="nonfinite"):
        _decode_json(b'{"value":' + number + b"}")


def test_symlink_archive_member_is_rejected():
    member = zipfile.ZipInfo("patches/test.patch")
    member.create_system = 3
    member.external_attr = 0o120777 << 16
    with pytest.raises(PreflightError, match="non-regular"):
        _safe_member(member)


@pytest.mark.parametrize(
    "name",
    [
        "/absolute.patch",
        "../escape.patch",
        "a/./b.patch",
        "a//b.patch",
        "a\\b.patch",
        "a/../b.patch",
    ],
)
def test_archive_unsafe_paths_rejected(name):
    with pytest.raises(PreflightError, match="unsafe"):
        _safe_member(zipfile.ZipInfo(name))


def test_duplicate_zip_names_rejected(delivery, tmp_path):
    repo, _, patches, _ = delivery
    out = tmp_path / "duplicate.zip"
    with zipfile.ZipFile(out, "w") as archive:
        for name, patch in zip(EXPECTED_PATCHES, patches, strict=True):
            archive.writestr(name, patch)
        archive.writestr(EXPECTED_PATCHES[1], patches[1])
        archive.writestr(LEDGER_PATH, "{}")
    with pytest.raises(PreflightError, match="duplicates"):
        load_delivery(out)


def test_package_symlink_is_rejected(delivery, tmp_path):
    _, archive, _, _ = delivery
    link = tmp_path / "link.zip"
    try:
        link.symlink_to(archive)
    except (NotImplementedError, OSError):
        pytest.skip("Filesystem does not support symlinks")
    with pytest.raises(PreflightError, match="regular file"):
        load_delivery(link)


def test_preflight_entrypoint_returns_nonzero_on_invalid_checkout(delivery, capsys):
    repo, package, _, _ = delivery
    write(repo, "README.md", "unsaved\n")
    assert main(["--checkout", str(repo), "--package", str(package)]) == 1
    assert "Preflight blocked" in capsys.readouterr().err


def test_successful_preflight_does_not_leave_scratch_files(delivery, tmp_path):
    repo, package, _, _ = delivery
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    preflight(repo, package, scratch_root=scratch)
    assert list(scratch.iterdir()) == []


@pytest.mark.parametrize(
    "module",
    [
        "/src/missing.tsx",
        "https://example.invalid/evil.js",
        "/src/../other.tsx",
        "/src/main.tsx?x=1",
        "//other.site/src/main.tsx",
    ],
)
def test_frontend_entrypoint_missing_or_remote_module_fails_closed(delivery, module):
    repo, _, _, _ = delivery
    write(repo, "frontend/index.html", f'<script type="module" src="{module}"></script>')
    with pytest.raises(PreflightError, match="module"):
        verify_frontend_entries(repo / "frontend")


def test_unlisted_browser_route_cannot_disappear_from_production(delivery):
    repo, _, _, _ = delivery
    write(repo, "frontend/human-review.html", '<script type="module" src="/src/main.tsx"></script>')
    with pytest.raises(PreflightError, match="inventory"):
        verify_frontend_entries(repo / "frontend")


def test_declared_vite_route_must_exist(delivery):
    repo, _, _, _ = delivery
    write(
        repo,
        "frontend/vite.config.ts",
        "const config = { input: { main: 'index.html', review: 'missing.html' } };",
    )
    with pytest.raises(PreflightError, match="entrypoint is missing"):
        verify_frontend_entries(repo / "frontend")


def test_malformed_backend_module_does_not_count_as_compiled(delivery):
    repo, _, _, _ = delivery
    write(repo, "backend/noticebridge/crash.py", "def broken(:\n    pass\n")
    with pytest.raises(PreflightError, match="syntax"):
        verify_python_syntax(repo / "backend")


def test_existing_dev_workbench_routes_are_structurally_valid():
    frontend = Path("/mnt/data/noticebridge-next50k/work/frontend")
    if not frontend.is_dir():
        pytest.skip("Previous local worktree is not mounted")
    # Its original index.html was intentionally not reconstructed, but the
    # 16 added browser routes must each refer to a real local module.
    from noticebridge.integration_preflight import _ModuleScripts

    pages = list(frontend.glob("*.html"))
    assert len(pages) >= 12
    for page in pages:
        parser = _ModuleScripts()
        parser.feed(page.read_text())
        assert len(parser.scripts) == 1
        assert (frontend / parser.scripts[0].lstrip("/")).is_file()


@pytest.mark.parametrize("mode", [b"120777", b"160000", b"040000"])
def test_patch_symlink_submodule_or_directory_mode_is_rejected(mode):
    patch = b"diff --git a/backend/unsafe b/backend/unsafe\nnew file mode " + mode + b"\n"
    with pytest.raises(PreflightError, match="non-regular"):
        _patch_paths(patch)


def test_first_delivery_patch_tampering_detected_even_when_final_ledger_matches(delivery, tmp_path):
    _, _, patches, _ = delivery
    altered = [patches[0] + b"\n# Changed upstream payload\n", patches[1], patches[2]]
    archive = tmp_path / "tampered-first.zip"
    archive.write_bytes(package_bytes(altered))
    # Rebuild the archive with a copied, unchanged historical ledger.
    # The current final ledger can be trivially updated, but it must not
    # authorize silent replacement of an earlier patch.
    legitimate = package_bytes(patches)
    with zipfile.ZipFile(io.BytesIO(legitimate)) as origin:
        historic = origin.read(PREVIOUS_LEDGER_PATH)
    with io.BytesIO() as output:
        with zipfile.ZipFile(output, "w") as target:
            for name, patch in zip(EXPECTED_PATCHES, altered, strict=True):
                target.writestr(name, patch)
            target.writestr(
                LEDGER_PATH,
                json.dumps(
                    {
                        "patch_sha256": hashlib.sha256(patches[-1]).hexdigest(),
                        "target_met": True,
                        "cumulative_net_code_test_lines": 50100,
                    }
                ),
            )
            target.writestr(PREVIOUS_LEDGER_PATH, historic)
        archive.write_bytes(output.getvalue())
    with pytest.raises(PreflightError, match="historical ledger digest"):
        load_delivery(archive)


def test_standalone_preflight_requires_no_installed_noticebridge_package(delivery):
    repo, package, _, _ = delivery
    script = Path(__file__).parents[1] / "noticebridge" / "integration_preflight.py"
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    result = subprocess.run(
        [
            os.sys.executable,
            str(script),
            "--checkout",
            str(repo),
            "--package",
            str(package),
        ],
        env=env,
        check=False,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["checkout_modified"] is False
    assert payload["patch_count"] == 3


@pytest.mark.parametrize(
    "path",
    [
        "./does-not-exist",
        "../hidden-secret",
        "../../outside-the-repo",
    ],
)
def test_missing_relative_typescript_import_blocks_integrated_worktree(delivery, path):
    repo, _, _, _ = delivery
    write(repo, "frontend/src/main.tsx", f"import {{ unsupported }} from '{path}';\n")
    with pytest.raises(PreflightError, match="import"):
        verify_frontend_imports(repo / "frontend")


def test_relative_import_resolution_handles_tsx_css_json_and_dynamic_import(delivery):
    repo, _, _, _ = delivery
    write(
        repo,
        "frontend/src/main.tsx",
        """
import Widget from './Widget';
import './style.css';
import { settings } from './config.json';
export async function load() { return import('./other'); }
export { message } from './message';
""",
    )
    write(repo, "frontend/src/Widget.tsx", "export default function Widget() { return null; }\n")
    write(repo, "frontend/src/style.css", "body { margin: 0 }\n")
    write(repo, "frontend/src/config.json", '{"settings": 1}\n')
    write(repo, "frontend/src/other.ts", "export const result = true;\n")
    write(repo, "frontend/src/message/index.ts", 'export const message = "ok";\n')
    assert verify_frontend_imports(repo / "frontend") == 5


def test_frontend_import_symlink_escape_is_rejected(delivery, tmp_path):
    repo, _, _, _ = delivery
    external = tmp_path / "confidential.ts"
    external.write_text('export const key = "private";')
    try:
        (repo / "frontend/src/leak.ts").symlink_to(external)
    except (NotImplementedError, OSError):
        pytest.skip("Filesystem does not support symlinks")
    write(repo, "frontend/src/main.tsx", "import { key } from './leak';\n")
    with pytest.raises(PreflightError, match="missing|escapes|symlink"):
        verify_frontend_imports(repo / "frontend")


def test_frontend_local_import_check_does_not_require_node_modules(delivery):
    repo, _, _, _ = delivery
    write(
        repo,
        "frontend/src/main.tsx",
        """
import React from 'react';
import { getDocument } from 'pdfjs-dist';
import './style.css';
""",
    )
    write(repo, "frontend/src/style.css", "/* Local file */")
    assert verify_frontend_imports(repo / "frontend") == 1


def test_preflight_never_executes_checkout_smudge_filter(delivery, tmp_path):
    """Read tracked Git objects directly; do not run arbitrary configured filters."""
    repo, package, _, _ = delivery
    marker = tmp_path / "unsafe-filter-was-run"
    write(repo, ".gitattributes", "frontend/src/main.tsx filter=untrusted\n")
    git(repo, "add", ".gitattributes")
    git(repo, "commit", "-qm", "Local test attributes")
    # Filter definitions can invoke programs and even remote URLs on checkout.
    # This preflight must not use checkout-index or execute the filter.
    git(repo, "config", "filter.untrusted.smudge", f'sh -c "touch {marker}; cat"')
    git(repo, "config", "filter.untrusted.clean", "cat")
    result = preflight(repo, package)
    assert result["patch_count"] == 3
    assert result["tracked_source_files_copied"] >= len(ORIGINAL_FILES)
    assert not marker.exists()


def test_tracked_symlink_is_not_followed_into_scratch_space(delivery, tmp_path):
    repo, package, _, _ = delivery
    external = tmp_path / "confidential.txt"
    external.write_text("private source material")
    link = repo / "disallowed-link"
    try:
        link.symlink_to(external)
    except (NotImplementedError, OSError):
        pytest.skip("Filesystem does not support tracked symbolic links")
    git(repo, "add", "disallowed-link")
    git(repo, "commit", "-qm", "Local test symbolic link")
    with pytest.raises(PreflightError, match="unsupported Git file mode"):
        preflight(repo, package)
    assert link.is_symlink()
    assert external.read_text() == "private source material"


def test_scratch_export_preserves_exact_working_tree_line_endings(delivery, tmp_path):
    """Check checked-out bytes, not normalized blob bytes, to catch CRLF conflicts."""
    from noticebridge.integration_preflight import _export_tracked_files

    repo, _, _, _ = delivery
    (repo / "README.md").write_bytes(b"base\r\n")
    scratch = tmp_path / "read-only-copy"
    scratch.mkdir()
    count = _export_tracked_files(repo, scratch)
    assert count >= len(ORIGINAL_FILES)
    assert (scratch / "README.md").read_bytes() == b"base\r\n"
    assert (repo / "README.md").read_bytes() == b"base\r\n"


def test_nested_backend_package_syntax_error_is_rejected(delivery):
    repo, _, _, _ = delivery
    write(repo, "backend/noticebridge/nested/feature.py", "def invalid(:\n    pass\n")
    with pytest.raises(PreflightError, match="syntax"):
        verify_python_syntax(repo / "backend")


def test_backend_tests_and_scripts_are_syntax_checked(delivery):
    repo, _, _, _ = delivery
    write(repo, "backend/tests/test_hidden_regression.py", "def broken(:\n")
    with pytest.raises(PreflightError, match="syntax"):
        verify_python_syntax(repo / "backend")
    (repo / "backend/tests/test_hidden_regression.py").unlink()
    write(repo, "backend/scripts/inspect.py", "async def invalid(\n")
    with pytest.raises(PreflightError, match="syntax"):
        verify_python_syntax(repo / "backend")


def test_valid_nested_backend_package_is_compiled(delivery):
    repo, _, _, _ = delivery
    write(repo, "backend/noticebridge/nested/__init__.py", "VALUE = 5\n")
    write(repo, "backend/noticebridge/nested/feature.py", "def calculate(): return 42\n")
    assert verify_python_syntax(repo / "backend") >= 5


def test_backend_syntax_checker_rejects_symlink_to_legal_nested_file(delivery):
    repo, _, _, _ = delivery
    write(repo, "backend/noticebridge/valid.py", "VALUE = 1\n")
    try:
        (repo / "backend/noticebridge/link.py").symlink_to("valid.py")
    except (NotImplementedError, OSError):
        pytest.skip("Filesystem does not support symlinks")
    with pytest.raises(PreflightError, match="symlink"):
        verify_python_syntax(repo / "backend")


def test_frontend_import_rejects_symlink_within_project_even_when_resolved(delivery):
    repo, _, _, _ = delivery
    write(repo, "frontend/src/actual.ts", "export const answer = 42;\n")
    try:
        (repo / "frontend/src/alias").symlink_to("actual.ts")
    except (NotImplementedError, OSError):
        pytest.skip("Filesystem does not support symlinks")
    write(repo, "frontend/src/main.tsx", "import { answer } from './alias';\n")
    with pytest.raises(PreflightError, match="symlink"):
        verify_frontend_imports(repo / "frontend")


def test_frontend_import_rejects_symlinked_subdirectory_within_project(delivery):
    repo, _, _, _ = delivery
    write(repo, "frontend/src/actual/widget.ts", "export const answer = 42;\n")
    try:
        (repo / "frontend/src/alias").symlink_to("actual", target_is_directory=True)
    except (NotImplementedError, OSError):
        pytest.skip("Filesystem does not support symlinks")
    write(repo, "frontend/src/main.tsx", "import { answer } from './alias/widget';\n")
    with pytest.raises(PreflightError, match="symlink"):
        verify_frontend_imports(repo / "frontend")


@pytest.mark.parametrize(
    "script",
    [
        '<script src="https://example.invalid/third-party.js"></script>',
        '<script type="module">import "https://example.invalid/evil.js"</script>',
        '<script type="module" src="https://example.invalid/evil.js" src="/src/main.tsx"></script>',
        '<script type="module" src="/src/main.tsx" src="https://example.invalid/evil.js"></script>',
    ],
)
def test_frontend_page_rejects_extra_and_duplicate_script_attributes(delivery, script):
    repo, _, _, _ = delivery
    write(
        repo, "frontend/index.html", '<script type="module" src="/src/main.tsx"></script>' + script
    )
    with pytest.raises(PreflightError, match="module|scripts"):
        verify_frontend_entries(repo / "frontend")


def test_frontend_import_symlink_loop_fails_without_raw_traceback(delivery):
    repo, _, _, _ = delivery
    try:
        (repo / "frontend/src/loop").symlink_to("loop")
    except (NotImplementedError, OSError):
        pytest.skip("Filesystem does not support symlinks")
    write(repo, "frontend/src/main.tsx", "import './loop';\n")
    with pytest.raises(PreflightError, match="resolved safely|missing"):
        verify_frontend_imports(repo / "frontend")


def test_python_syntax_scan_has_bounded_file_reads(delivery):
    repo, _, _, _ = delivery
    write(repo, "backend/scripts/oversized.py", "x = 1\n" * 500_000)
    with pytest.raises(PreflightError, match="byte budget"):
        verify_python_syntax(repo / "backend")
