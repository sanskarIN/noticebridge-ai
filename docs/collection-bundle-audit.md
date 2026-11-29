# Local collection bundle verification

This offline workflow inventories exported native collection artifacts and runs the existing independent Python auditors against the same pinned bytes. It does not rerun native extraction or retrieval, establish publisher authority, authenticate a manifest, establish independent labels, or certify answer accuracy or release readiness.

Place the relevant exports in a private local directory, using the following fixed filenames. The command does not walk subdirectories or copy arbitrary files.

| File | Meaning |
| --- | --- |
| `snapshot.json` | Native collection snapshot (required) |
| `packet.json` | Collection review packet |
| `quality.json` | Native quality diagnostic report |
| `references.json` | Printed-reference index |
| `overlap.json` | Literal overlap report |
| `usage.json` | Citation usage report |
| `question-brief.json` | Question brief (optional) |
| `question-difference.json` | Part difference (optional) |
| `labels.json` | Retrieval labels (optional) |
| `evaluation.json` | Retrieval evaluation (requires labels) |
| `variants.json` | Question variants (requires labels) |

From the repository's `backend` directory:

```sh
python -m noticebridge.chat_collection_bundle_cli pin ./private-bundle --output ./manifest.json
python -m noticebridge.chat_collection_bundle_cli verify ./private-bundle ./manifest.json --output ./bundle-audit.json --pdf ./original.pdf --pdf ./revision.pdf
python -m noticebridge.chat_collection_bundle_cli diff ./manifest.json ./revised-manifest.json --output ./manifest-difference.json
```

Keep the printed manifest SHA-256 separately if you intend to verify the exact previously pinned inventory. Provide it using `--expect-manifest-sha256`. Matching this value is not a digital signature. Changes to an artifact require a new manifest. A diff compares inventory claims only, and indicates which downstream checks require re-evaluation if their dependencies changed. Always run verification on the revised bundle; never reuse an earlier audit as proof of a new bundle.

Verification reports omit document quotes, question strings, annotations and local filenames, but contain content fingerprints and inventory metadata. Treat them as private unless you have independently assessed disclosure risk. The artifact files themselves may contain personal or confidential text. Use trusted local directories, do not run the command on concurrently writable untrusted directories, and do not commit private exports or PDFs.

Verification requires all baseline audits to reach `structurally_consistent`: snapshot, packet, quality, references and usage; overlap is also required for multiple documents. Quality and reference checks must cover all sources, and overlap must cover all sources and pages at minimum length one. A PDF byte-set match and at least one recorded question turn are required. These are structural workflow checks, not a coverage guarantee for all questions or pages. Optional labels without an evaluation report are identified as incomplete. Known native coverage limitations, unresolved review annotations, diagnostic flags and unmatched searches are surfaced separately.

| Exit | Interpretation |
| --- | --- |
| 0 | Pin/diff written, or structural verification completed without identified review flags |
| 2 | Invalid input, failed audit or output publication error; no new report |
| 3 | Audit written; supplied PDF fingerprints do not match |
| 4 | Audit written; required checks missing or limited |
| 5 | Audit written; structural checks consistent but review flags remain |

Reports are published through the existing no-clobber CLI helper. Pinning rejects special files, symlinks and oversized artifacts. Actual reads are bounded and hashes are checked before recomputation. This is not a sandbox and cannot guarantee an atomic filesystem-wide snapshot under concurrent adversarial changes. PDF bytes are checked with the existing PDF fingerprint helper, not parsed or re-extracted.

## Saved audit receipts

A saved `bundle-audit.json` can be checked for exact manifest binding, strict fields,
valid types, and internally consistent status/role summaries without opening PDFs:

```sh
python -m noticebridge.chat_collection_bundle_cli check-receipt ./bundle-audit.json ./manifest.json --output ./receipt-check.json
```

This does **not** validate the saved observations. A fabricated but internally
consistent receipt can pass. To repeat the real audit, use:

```sh
python -m noticebridge.chat_collection_bundle_cli replay ./private-bundle ./bundle-audit.json ./manifest.json --pdf ./original.pdf --pdf ./revision.pdf --output ./replay.json
```

Repeat the PDF-selection mode of the original audit: supply PDF paths if the old
receipt checked PDF bytes, omit them if it did not. A repeated mismatch does not
prove that the same incorrect PDFs were selected. The replay reports exact typed
summary differences, not the validity of historical source selection. Exit 6
means a fresh audit differs from the saved observations; otherwise replay uses the
ordinary verification exit codes. `--expect-receipt-sha256` checks independently
recorded receipt bytes; `--expect-manifest-sha256` on replay separately checks
manifest bytes. Neither is a signature or an accuracy certification.

## Portable archives and offline verification

Archives are **private, unencrypted** stored ZIPs, not general-purpose ZIP inputs.
They contain exact pinned JSON artifacts, `manifest.json`, and optionally
`receipt.json`. They never automatically copy PDFs or unrelated files. Fixed
names, ordering, timestamps and permissions make encoding deterministic. The
reader rejects compressed, duplicate, noncanonical, extra or path-like members,
malformed central directories and mismatched hashes before creating any files.
The total archive size is bounded by the existing artifact budget plus metadata.

```sh
python -m noticebridge.chat_collection_bundle_archive_cli pack ./private-bundle ./manifest.json --receipt ./bundle-audit.json --output ./bundle.zip
python -m noticebridge.chat_collection_bundle_archive_cli inspect ./bundle.zip --output ./archive-inspection.json
python -m noticebridge.chat_collection_bundle_archive_cli unpack ./bundle.zip ./new-private-directory
python -m noticebridge.chat_collection_bundle_archive_cli verify ./bundle.zip --pdf ./original.pdf --pdf ./revision.pdf --output ./archive-audit.json
python -m noticebridge.chat_collection_bundle_archive_cli replay ./bundle.zip --pdf ./original.pdf --pdf ./revision.pdf --output ./archive-replay.json
```

`inspect` checks byte integrity and optional receipt structure; `verify` actually
runs the existing auditors on the in-memory pinned bytes, without extracting
files. `replay` also compares the saved observations and requires the original
PDF-selection mode. It returns the existing audit exit codes, including 6 for
changed observations. The archive audit embeds the ordinary receipt or replay
schema. An independently held `--expect-archive-sha256`,
`--expect-manifest-sha256` or `--expect-receipt-sha256` checks a specific byte
identity, not a digital signature. A newly repinned archive may contain an
invalid semantic report: always run verification before relying on it.

`unpack` requires a new directory in a trusted parent and never overwrites an
existing destination. It removes its own files after ordinary write errors;
it is not a crash-atomic transaction. Output publication uses an exclusive
hard link in the selected output directory; unsupported filesystems fail
closed. Unix file modes do not guarantee Windows access-control policies.
Keep both archives and reports private; no network service is required.

## Multi-version archive history

Place successive portable archives in a local directory as `version-001.zip`,
`version-002.zip`, and so on through `version-016.zip`, without gaps. Identical
archives cannot appear twice. Files outside these fixed names are ignored.
The aggregate archive budget is 256 MiB; versions are validated sequentially.
The index includes exact archive, manifest and optional receipt fingerprints,
and each version's preceding archive fingerprint. The order is user-selected,
not an independently verified chronology or authenticated chain.

```sh
python -m noticebridge.chat_collection_bundle_history_cli pin ./history --output ./history-index.json
python -m noticebridge.chat_collection_bundle_history_cli verify ./history ./history-index.json --output ./history-audit.json
python -m noticebridge.chat_collection_bundle_history_cli prefix ./old-index.json ./new-index.json --output ./history-prefix.json
```

`verify` checks every pinned archive and reports adjacent inventory changes and
all dependent artifacts requiring rechecks. Receipt status fields are explicitly
historical claims; no prior audit is reused, even if the inventory is identical.
`prefix` compares index claims only, and returns exit 7 for a truncation or
rewrite. Keep an independently recorded index digest and pass
`--expect-history-sha256` to check the intended exact history. Neither a prefix
match nor a successful inventory audit establishes authenticity, completeness,
chronology, source authority or retrieval accuracy.

## Fresh history audits and append-only workflow

Use `chat_collection_bundle_history_ops_cli audit` with a pinned history index,
`--verify VERSION` for a fresh audit, or `--replay VERSION` to compare a fresh
receipt with the historical one. Assign PDFs explicitly with `--pdf VERSION PATH`.
Every archive is checked, even when its auditors are not selected. The `append`
subcommand creates a separate directory containing the verified old archives,
the new candidate archive, the extended index and an audit report. It leaves
existing directories unchanged; it is not a crash-atomic transaction.

## Evidence relocation and fresh review

`chat_collection_relocation_cli plan` takes two native snapshots, explicitly
paired source fingerprints (`--pair OLD_SHA256 NEW_SHA256`), and an optional
old packet and/or evaluation labels. It finds exact literal candidate text in
the paired source. The report contains coordinates and hashes rather than
quotes, questions, or private notes. No semantic equivalence or official source
identity is inferred. `verify` recomputes the plan against the same artifacts.

Open `tools/relocation-workbench/index.html` locally, or serve that directory on
a trusted loopback-only HTTP server. Load the two exact native snapshots and the
plan. The browser checks byte pins and recomputes the literal candidate rows;
packet and evaluation label admission is independently checked by the Python
adapter. Optional local PDF fingerprint checks establish byte identity only.
Select candidate coordinates or explicitly skip rows, and export the decisions.
Do not upload private artifacts to a public instance. The workbench uses no
network calls or persistent browser storage for the artifacts.

`chat_collection_relocation_review_cli queue` recomputes the plan and validates
the selection before creating a new output directory with a review JSON and
audit. `--existing-review` preserves admitted target annotations; new entries
are `needs_followup` with empty notes. `reconcile` accepts two selection files
and retains only matching, noncolliding decisions. Neither operation confirms
reviewer independence, copies old approvals, or certifies the revised notice.

## Fresh labels and independent retrieval

`chat_collection_relabel_cli plan` and `template` prepare new labeling decisions
against two explicit snapshot versions. Edit the template with newly reviewed
questions, scope and selected target evidence, or explicit skips. `apply`
creates new labels only for confirmed decisions; `verify` recomputes the result.
Negative labels also require explicit fresh decisions. No old score is copied.
`chat_collection_relabel_comparison_cli compare` checks the old and new retrieval
reports against their respective labels and the relabel audit. Its metric
changes are descriptive; changed questions, source fingerprints, labels or
coverage prevent treating them as controlled retrieval improvements.

`chat_collection_retrieval_baseline_cli run` performs independent English
lexical BM25 retrieval over pinned native text, emits the existing evaluation
schema and a bounded diagnostic report, and uses labels only for scoring.
`verify` reruns the same profile; `compare` checks an alternative recorded
retrieval report but does not execute the alternative browser ranker.
`chat_collection_retrieval_experiment_cli run` compares only predeclared profiles
on development labels and evaluates the selected profile on held-out inputs.
Claimed PDF fingerprints must be disjoint across development and held-out
snapshots. This does not prove that the events or human labeling are independent.
These experiments do not verify extraction completeness, answer accuracy or
issuer authority. Use `--help` for positional arguments and resource limits.

## Verification of these extensions

Run the repository backend tests and Ruff, the Node workbench core suite,
and the existing frontend Playwright tests, including the relocation workbench:

```sh
python -m pytest -q backend/tests
python -m ruff check backend
node --test tools/relocation-workbench/core.test.cjs
cd frontend
npm run build
npx playwright test pdfChatRelocationWorkbench.spec.ts
```

The integration tests depend on the actual repository's existing collection
packet, label, and evaluation auditors. Passing the isolated pure-core tests is
not a substitute for those integration tests or cross-platform browser CI.
