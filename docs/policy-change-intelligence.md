# Eligibility and instruction change intelligence

NoticeBridge AI can now extract a small set of high-consequence policy values from
English-language notices without turning wording similarity into an authority claim.

## Supported eligibility values

The deterministic parser recognizes:

- percentages written with `%`, `percent`, or `percentage`;
- age values only when an explicit age cue such as `minimum age`, `maximum age`,
  `age limit`, or `age` precedes the number.

A percentage must be between 0 and 100. Age values above 150 are rejected as invalid.
Age ranges such as `18 to 21 years` are deliberately not collapsed to one endpoint.

When exactly one old and one revised value are present in a uniquely matched native-text
passage, the report can quantify the syntactic difference. It does **not** claim that a
higher percentage or age is stricter, easier, lawful, applicable, or officially binding.

## Supported instruction modality

The parser groups a bounded set of printed modal phrases into four syntactic classes:

- `required`: must, shall, required, mandatory;
- `permitted`: may, can, permitted, allowed;
- `optional`: optional, not required;
- `prohibited`: must not, shall not, may not, cannot, not permitted,
  not allowed, prohibited.

Only one modality token may participate in automatic exact-context matching. Passages
with several modal terms remain review-oriented. The word `May` followed by a number
is treated as a calendar month, not as permission.

## Confirmation boundary

A structured impact is emitted only when:

1. the original and revised passages have one unique deterministic context;
2. both passages come from native PDF text rather than OCR;
3. the relevant parsed values are unambiguous;
4. the finding is already a `confirmed_change`.

Fuzzy pairs, semantic proposals, OCR evidence, ambiguous ranges, and multi-value passages
never receive a confirmed eligibility or instruction impact.

Every impact keeps the finding ID, old and revised raw values, filenames, and exact page
numbers so the reviewer can return to the source before acting.


## Negated instruction wording

Negation is matched before its positive keyword so substring matching cannot invert a
rule. `not mandatory` and `not compulsory` are treated as optional wording, while
`not optional` is treated as required wording. `not prohibited` is deliberately
left syntactically ambiguous rather than being upgraded to affirmative permission.

An ambiguous modality can still be paired for source review, but its structured field
outcome remains uncertain and it receives no confirmed impact summary.
