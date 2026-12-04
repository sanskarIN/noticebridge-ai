# NoticeBridge AI — patch integration preflight

This command checks the three ordered development patches against a **clean,
complete local clone** of `sanskarIN/noticebridge-ai`, without applying them to
your checkout. It does not create a branch, commit, PR, release, issue comment,
or any remote activity. It does not require access to GitHub and uses only the
Python standard library plus a local `git` executable.

The full 50K delivery ZIP must be available locally. The new continuation
package includes `noticebridge-integration-preflight.py` as a standalone script;
you do not need to install any part of the new code to run the preflight.

## Windows PowerShell

```powershell
# Keep both paths outside the repository checkout.
$Package = "C:\Downloads\noticebridge-50k-complete-development.zip"
$Tool = "C:\Downloads\noticebridge-integration-preflight.py"
$Checkout = "E:\noticebridge-ai"

# This inspects the clone's committed HEAD, verifies packaged patch hashes,
# applies the patches to a disposable copy, compiles Python syntax there,
# and checks all Vite HTML module entrypoints.
python $Tool --checkout $Checkout --package $Package

# Optional: require the specific historical main SHA inspected previously.
python $Tool --checkout $Checkout --package $Package `
  --expected-head 1141841951acdd71492e494717de61551386ae54
```

Do not modify the repository just to make the preflight pass. It will reject an
incomplete checkout, any uncommitted or untracked files, missing original
backend/frontend files, and mismatched patch context. The full checkout is
required even if you already have a local reconstruction of the patches.

If the checkout's HEAD has moved, compare it with the original inspected main
SHA before integrating. A clean patch check can still reveal a source conflict
that requires manual reconciliation; **do not force the patches into place**.

## How the checks work

1. Reject ZIPs containing duplicate entries, symlink members, unsafe paths,
   unsupported member types, oversized contents or missing verification records.
2. Verify the first two patch SHA-256 fingerprints against the earlier delivery
   ledger, and the third against the final 50K ledger. These hashes establish
   byte-for-byte consistency with the packaged records; they are not publisher
   signatures or guarantees of source authenticity.
3. Require a clean, complete Git worktree with the original backend API and
   React frontend tracked in Git. Record the source HEAD SHA.
4. Copy only tracked **working-tree file bytes** to a disposable directory
   using bounded, no-symlink reads. This preserves platform-specific line
   endings without running checkout smudge filters, LFS downloads, or hooks.
   Run `git apply --check` followed by `git apply` for each patch
   **inside that directory only**.
5. Compile all Python source files in the resulting backend without importing
   them. Verify every Vite HTML page and module entrypoint, and check local
   TypeScript/TSX import targets for missing files or path escapes.
6. Delete temporary files and print a quote-free JSON result. On a conflict,
   exit nonzero and print a sanitized error without dumping PDF/source excerpts.

## What a green result does **not** prove

- The complete Python test suite or TypeScript production build passed.
- Playwright Chromium, Windows CI, CI dependency checks or accessibility tests
  passed.
- Synthetic fixtures generalize to genuine official notices.
- A document publisher, reviewer identity or release has been authenticated.
- A GitHub branch, PR or merge was created.

After a successful preflight, follow the **manual** patch instructions in the
50K delivery guide. Re-run Python tests, lint, Vite build, browser tests, and
Windows/Linux CI on the exact resulting code. Review any differences before
committing or pushing and preserve accurate attribution/disclosure.

### Troubleshooting

- **Dirty checkout:** Use a separate clean clone instead of discarding any work.
- **Missing original files:** This is a partial checkout, not a complete repo.
- **Patch does not apply cleanly:** Inspect the existing file and source commit;
  reconcile the affected patch manually rather than using `--force` or
  deleting unrelated branches.
- **Frontend entry module missing:** Reconcile the Vite build inputs and the
  actual HTML/TSX paths before running the full production build.
- **Python syntax check failed:** Inspect the candidate file in the scratch
  patch set; no package imports or external commands were executed to check
  Python syntax.

## Applying the additional quality patch

Once the **original three** patches have been applied to the checked-out
repository, use the separately delivered `noticebridge-post50k-quality.patch`:

```powershell
# Run in the repository root only after patches 01, 02, and 03 were applied.
$QualityPatch = "C:\Downloads\noticebridge-post50k-quality.patch"
git apply --check --binary --whitespace=error $QualityPatch
if ($LASTEXITCODE -ne 0) { throw "Quality patch conflict; stop and inspect." }
git apply --binary $QualityPatch
if ($LASTEXITCODE -ne 0) { throw "Quality patch failed; stop." }
git diff --check
```

This **does not** replace a full build. Run all repository tests and the
frontend build before manually deciding whether to commit or open a PR.

## Final-day integration hardening (30 November 2026)

This follow-up patch strengthens checks **before** the complete build and
browser tests. It does not change the comparison engine or claim official
source authentication.

- The Python syntax preflight now scans the **whole backend tree**, including
  nested packages, tests, benchmarks and scripts. It bounds both file count
  and per-file reads; failure cannot be misreported as a generic syntax error.
- Local browser module imports must resolve without symlink components, even
  when the link points to another file *inside* the frontend source tree.
  Symlink loops or out-of-project targets fail closed.
- Browser HTML routes must contain exactly one local module script, with no
  extra classic/inline scripts or duplicate attributes that different HTML
  parsers might interpret inconsistently.
- These structural checks do not replace TypeScript compilation, Vite builds,
  real Chromium execution, dependency scanning or human accessibility testing.
  Do **not** declare release readiness from a successful preflight.

The standalone preflight script shipped with the final-day package contains
these additional checks. Use it instead of the older standalone copy when
validating a clean repository checkout before applying patches.
