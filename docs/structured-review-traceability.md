# Structured intelligence in review exports and independent evaluation

NoticeBridge keeps machine comparison output separate from independent human labels, but
new comparison categories must still survive the private coordinator and release-scoring
protocols without being silently collapsed.

## Examination dates in the review protocol

`exam_date` is now a supported machine category in the private coordinator key and a
distinct human change kind in the independent-review form. The blinded reviewer packet
still omits the machine category, status, similarity and match method.

Reviewers may independently choose **Examination date** only after selecting a material
change and directly inspecting both PDF roles. This is a human label, not acceptance of
the engine's category.

Reconciliation and release validation accept the category while continuing to reject
unknown categories, authority claims, one-sided material changes and unsupported
machine metadata.

## CSV traceability

The local review CSV now includes two additional machine-readable columns:

- `field_changes_json` — parsed old/revised values and their deterministic outcome;
- `impact_summaries_json` — the source-linked impact records associated with the finding.

The ordinary quoted evidence, PDF fingerprints, filenames and page numbers remain in
the same row. Impact data is grouped by finding ID, so a finding with no supported
structured impact exports an empty JSON list rather than an invented value.

CSV formula-injection protection remains in force for untrusted PDF quotations.

## Separation of responsibilities

The CSV is a reviewer handoff, not ground truth. The independent-review packet remains
blinded and does not expose these machine fields. Release evaluation continues to
require independently supplied human labels over the pinned source PDFs.


## Drift and replay compatibility

The private comparison-drift analyzer now recognizes `exam_date` plus the newer
`percentage`, `age`, and `modality` parsed-value kinds. Identical saved evidence
therefore remains reproducibly comparable after these structured intelligence features
are enabled. Unknown categories or value kinds still fail closed.


## Timeline and multi-revision compatibility

The non-authoritative change timeline now accepts examination dates plus percentage,
age and instruction-modality value changes. These remain review events: examination
dates do not become an official calendar, eligibility values do not establish whether
a rule is stricter or easier, and modal wording does not establish legal force.

Explicit revision-chain scopes can also map these value kinds after human source
inspection. Percentage chains use exact decimal percentage-point differences, age
chains report numeric year differences, and modality chains record only the first and
last printed class while explicitly refusing to infer policy effect.
