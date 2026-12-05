# Deterministic change-impact summaries

NoticeBridge AI treats examination dates as a first-class comparison category and
emits structured impact summaries for confirmed, native-text field deltas.

## Scope

The impact layer quantifies only changes that the deterministic matcher already marked
as `confirmed_change` and whose parsed values are unambiguous:

- deadline and examination-date shifts in days when only the calendar date changes;
- combined deadline/examination timestamp shifts in minutes when date and time both change;
- INR fee increases or decreases;
- deadline, examination and schedule time shifts in minutes.

Each impact record carries the originating finding ID plus the original/revised file
names and page numbers. The ordinary finding still contains the exact quoted evidence.

The layer deliberately does **not** infer whether an eligibility rule became stricter,
whether an instruction became legally binding, or whether the revised upload is more
authoritative. Date-plus-clock changes are combined into one timestamp impact so a
23:00-to-01:00 move across the next calendar day is measured correctly. Clock-only
changes that appear to cross midnight are reported as changed without guessing
earlier/later direction.

## JSON shape

`ComparisonReport.impact_summaries` contains category, value kind, direction,
optional magnitude/unit, a short English summary, source values, filenames and source
pages. Existing saved reports remain loadable because the field defaults to an empty
list when absent.

The browser review surface shows the summary directly above raw parsed values so a
reviewer can prioritize consequential changes while retaining source-page context.
