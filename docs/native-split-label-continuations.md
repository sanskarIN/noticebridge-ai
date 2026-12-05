# Native split-label continuation extraction

Some official-notice PDFs place a field label on one native text line and its value on
the next line, for example:

```text
Application deadline:
13 December 2026
```

Treating those lines independently can hide a real change because the value has no
descriptive context. NoticeBridge now has a deliberately narrow native-text continuation
rule for this layout.

## Join requirements

Two adjacent extracted lines are joined only when all of these conditions hold:

- both are native PDF text, never OCR;
- neither is already marked review-only;
- the first line ends with a colon and classifies as deadline, examination date,
  eligibility, fee or time;
- the second line is otherwise a general passage and consists entirely of one supported
  value for that category;
- the source boxes are on the same PDF page, closely vertically adjacent and similarly
  left-aligned;
- the combined quote remains within the existing extraction size budget.

Supported bare values are one unambiguous calendar date, one INR fee, one percentage,
one explicit age such as `21 years`, or one clock with an optional recognized zone.

## False-positive boundaries

The rule does not join:

- OCR lines;
- distant or strongly indented lines;
- labels without a trailing colon;
- generic labels such as `Reference number:`;
- ambiguous date ranges or multiple values;
- a second line that is itself another consequential labeled statement.

The resulting evidence keeps the union of the two original source boxes and the same
filename, page, extraction method, page dimensions and rotation. It does not infer
issuer authority or whether the printed value applies to a particular person.
