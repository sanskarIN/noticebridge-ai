"""Conservative extraction of structured values from official-notice passages.

A raw token is evidence; a parsed value is only a *syntactic* interpretation,
never a statement about the authority or correctness of the issuing notice.
Ambiguous numeric dates are deliberately not resolved using the user's locale.
"""

import re
import unicodedata
from datetime import date
from decimal import Decimal, InvalidOperation

from .models import ParsedValue, ValueChange, ValueKind

MONTHS = {
    "jan": 1,
    "january": 1,
    "जनवरी": 1,
    "feb": 2,
    "february": 2,
    "फरवरी": 2,
    "फ़रवरी": 2,
    "mar": 3,
    "march": 3,
    "मार्च": 3,
    "apr": 4,
    "april": 4,
    "अप्रैल": 4,
    "may": 5,
    "मई": 5,
    "jun": 6,
    "june": 6,
    "जून": 6,
    "jul": 7,
    "july": 7,
    "जुलाई": 7,
    "aug": 8,
    "august": 8,
    "अगस्त": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "सितंबर": 9,
    "सितम्बर": 9,
    "oct": 10,
    "october": 10,
    "अक्टूबर": 10,
    "nov": 11,
    "november": 11,
    "नवंबर": 11,
    "नवम्बर": 11,
    "dec": 12,
    "december": 12,
    "दिसंबर": 12,
    "दिसम्बर": 12,
}

MONTH_NAMES = sorted(MONTHS, key=len, reverse=True)
MONTH_WORDS = "|".join(re.escape(month) for month in MONTH_NAMES)
ENGLISH_MONTH_WORDS = "|".join(re.escape(month) for month in MONTH_NAMES if month.isascii())
# Python's \w covers letters and numbers but omits Devanagari combining marks.
# Include the marks without treating the danda or double danda as word characters.
WORD_CHAR = r"[\w\u0900-\u0903\u093a-\u094f\u0951-\u0957\u0962-\u0963]"
ISO_DATE = re.compile(r"\d{4}-\d{1,2}-\d{1,2}")
NUMERIC_DATE = re.compile(r"(\d{1,2})([/.-])(\d{1,2})\2(\d{4})")
DAY = r"\d{1,2}"
YEAR = r"\d{4}"
ORDINAL_SUFFIX = r"st|nd|rd|th|ˢᵗ|ⁿᵈ|ʳᵈ|ᵗʰ"
DATE_HYPHEN = r"[-‐‑]"
MONTH_SEPARATOR = rf"(?:\s+|[ \t]*{DATE_HYPHEN}[ \t]*)"
COMMA_OR_SPACE = r"(?:,\s*|\s+)"
YEAR_SEPARATOR = rf"(?:{COMMA_OR_SPACE}|[ \t]*{DATE_HYPHEN}[ \t]*)"
DAY_FIRST = (
    rf"(?P<dmy_day>{DAY})(?:[ \t]*(?P<dmy_suffix>{ORDINAL_SUFFIX}))?"
    rf"{MONTH_SEPARATOR}(?P<dmy_month>{MONTH_WORDS})\.?{YEAR_SEPARATOR}(?P<dmy_year>{YEAR})"
)
MONTH_FIRST = (
    rf"(?P<mdy_month>{ENGLISH_MONTH_WORDS})\.?\s+"
    rf"(?P<mdy_day>{DAY})(?:[ \t]*(?P<mdy_suffix>{ORDINAL_SUFFIX}))?"
    rf"{COMMA_OR_SPACE}(?P<mdy_year>{YEAR})"
)
NAMED_DATE = re.compile(rf"(?:{DAY_FIRST}|{MONTH_FIRST})", re.IGNORECASE)
# Preserve alternatives and endpoints that share a printed year.
ORDINAL_DAY = rf"{DAY}(?:[ \t]*(?:{ORDINAL_SUFFIX}))?"
DATE_RANGE_SEPARATOR = r"(?:[ \t]*[-‐‑–—/&][ \t]*|\s+(?:to|through|and(?:/or)?|or)\s+)"
NAMED_MONTH = rf"(?:{MONTH_WORDS})\.?"
ENGLISH_MONTH = rf"(?:{ENGLISH_MONTH_WORDS})\.?"
FULL_NAMED_DATE = rf"{ORDINAL_DAY}{MONTH_SEPARATOR}{NAMED_MONTH}{YEAR_SEPARATOR}{YEAR}"
FULL_ENGLISH_DATE = rf"{ENGLISH_MONTH}\s+{ORDINAL_DAY}{COMMA_OR_SPACE}{YEAR}"
FULL_DATE_RANGE_SEPARATOR = r"(?:[ \t]*[-‐‑–—][ \t]*|\s+(?:to|through)\s+)"
COMPACT_DATE_RANGE = re.compile(
    rf"(?:(?<!from ){FULL_NAMED_DATE}{FULL_DATE_RANGE_SEPARATOR}{FULL_NAMED_DATE}|"
    rf"(?<!from ){FULL_ENGLISH_DATE}{FULL_DATE_RANGE_SEPARATOR}{FULL_ENGLISH_DATE}|"
    rf"{ORDINAL_DAY}(?:{MONTH_SEPARATOR}{NAMED_MONTH})?{DATE_RANGE_SEPARATOR}"
    rf"{ORDINAL_DAY}{MONTH_SEPARATOR}{NAMED_MONTH}{YEAR_SEPARATOR}{YEAR}|"
    rf"{ENGLISH_MONTH}\s+{ORDINAL_DAY}{DATE_RANGE_SEPARATOR}"
    rf"(?:{ENGLISH_MONTH}\s+)?{ORDINAL_DAY}{COMMA_OR_SPACE}{YEAR})",
    re.IGNORECASE,
)
DATE_TOKEN = re.compile(
    rf"(?<!{WORD_CHAR})(?<!\d[/.-])(?<!{WORD_CHAR}{DATE_HYPHEN})(?:"
    rf"{COMPACT_DATE_RANGE.pattern}|{ISO_DATE.pattern}|"
    rf"\d{{1,2}}[/.-]\d{{1,2}}[/.-]\d{{4}}|"
    rf"{NAMED_DATE.pattern})(?!{WORD_CHAR}|[/.-]\d|{DATE_HYPHEN}{WORD_CHAR})",
    re.IGNORECASE,
)
AMOUNT_DIGITS = r"\d+(?:,\d+)*(?:\.\d{1,2})?"
AMOUNT_TOKEN = re.compile(
    rf"(?<!{WORD_CHAR}|[+\-−])(?<!\d[.,/])(?:"
    rf"(?:₹\s*|Rs\.?\s*|INR\s+)(?P<prefixed>{AMOUNT_DIGITS})|"
    rf"(?P<suffixed>{AMOUNT_DIGITS})\s+(?:रुपये|रुपए|रुपया)"
    rf")(?!{WORD_CHAR}|[.,/]\d)",
    re.IGNORECASE,
)
PERCENT_TOKEN = re.compile(
    rf"(?<!{WORD_CHAR}|[+\-−])"
    rf"(?P<percent>\d{{1,3}}(?:\.\d{{1,2}})?)\s*(?:%|percent(?:age)?)"
    rf"(?!{WORD_CHAR})",
    re.IGNORECASE,
)
AGE_TOKEN = re.compile(
    rf"(?<!{WORD_CHAR})(?:minimum\s+age|maximum\s+age|max\s+age|age\s+limit|age)"
    rf"\s*(?:is|of|:|-)?\s*"
    rf"(?P<age_value>(?P<age>\d{{1,3}})(?:\s*(?:years?|yrs?))?)"
    rf"(?!{WORD_CHAR})(?!\s*(?:[-–—]|to)\s*\d)",
    re.IGNORECASE,
)
QUALIFICATION_TOKEN = re.compile(
    rf"(?<!{WORD_CHAR})(?P<qualification>"
    r"ph\.?\s*d\.?|doctorate|doctoral\s+degree|"
    r"m\.?\s*tech\.?|m\.?\s*e\.?|m\.?\s*sc\.?|m\.?\s*a\.?|m\.?\s*com\.?|"
    r"m\.?\s*b\.?\s*a\.?|m\.?\s*c\.?\s*a\.?|ll\.?\s*m\.?|"
    r"b\.?\s*tech\.?|b\.?\s*e\.?|b\.?\s*sc\.?|b\.?\s*a\.?|b\.?\s*com\.?|"
    r"b\.?\s*c\.?\s*a\.?|ll\.?\s*b\.?|mbbs|"
    r"master(?:'s)?\s+degree|post[- ]?graduate\s+degree|"
    r"bachelor(?:'s)?\s+degree|undergraduate\s+degree|"
    r"bachelor\s+of\s+(?:technology|engineering|science|arts|commerce)|"
    r"master\s+of\s+(?:technology|engineering|science|arts|commerce)|"
    r"diploma|senior\s+secondary|class\s+(?:12|xii)|12th|intermediate|"
    r"secondary\s+school|class\s+(?:10|x)|10th|matriculation|matric"
    rf")(?!{WORD_CHAR})",
    re.IGNORECASE,
)
EXPERIENCE_UNIT = r"(?:years?|yrs?|months?|mos?)"
EXPERIENCE_TOKEN = re.compile(
    rf"(?:(?<!{WORD_CHAR})"
    rf"(?P<before_value>(?P<before_num>\d{{1,3}})\s*(?P<before_unit>{EXPERIENCE_UNIT}))"
    rf"\s+(?:of\s+)?(?:relevant\s+|professional\s+|work\s+)?experience(?!{WORD_CHAR})|"
    rf"(?<!{WORD_CHAR})(?:minimum\s+|at\s+least\s+|required\s+)?"
    rf"(?:relevant\s+|professional\s+|work\s+)?experience(?!{WORD_CHAR})"
    rf"\s*(?:of|is|:|[-–—])?\s*"
    rf"(?P<after_value>(?P<after_num>\d{{1,3}})\s*(?P<after_unit>{EXPERIENCE_UNIT}))"
    rf"(?!{WORD_CHAR}))",
    re.IGNORECASE,
)

VACANCY_LABEL = (
    r"(?:total\s+vacanc(?:y|ies)|vacanc(?:y|ies)|number\s+of\s+posts|"
    r"total\s+posts|posts?\s+available|positions?\s+available)"
)
VACANCY_DIGITS = r"\d+(?:,\d+)*"
VACANCY_TOKEN = re.compile(
    rf"(?:(?<!{WORD_CHAR})(?P<label>{VACANCY_LABEL})"
    rf"\s*(?:are|is|:|[-–—])?\s*(?P<after>{VACANCY_DIGITS})(?![\d.,])|"
    rf"(?<![\d.,])(?P<before>{VACANCY_DIGITS})\s+"
    rf"(?P<before_label>vacanc(?:y|ies)|posts?|positions?)(?!{WORD_CHAR}))",
    re.IGNORECASE,
)

MODALITY_TOKEN = re.compile(
    rf"(?<!{WORD_CHAR})(?P<modality>"
    r"must\s+not|shall\s+not|may\s+not|can\s+not|cannot|"
    r"not\s+permitted|not\s+allowed|not\s+prohibited|prohibited|"
    r"not\s+required|not\s+mandatory|not\s+compulsory|not\s+optional|"
    r"optional|required|mandatory|compulsory|must|shall|"
    r"permitted|allowed|may|can"
    rf")(?!{WORD_CHAR})",
    re.IGNORECASE,
)
CLOCK_SEPARATOR = r"[:：]"
MERIDIEM = r"[ap]\.?m\.?"
CLOCK_TOKEN = re.compile(
    # Retain an attached UTC/GMT offset as context and skip it as a clock candidate.
    rf"(?<!{WORD_CHAR})(?:UTC|GMT)\s*[+−-]\s*\d{{1,2}}(?:{CLOCK_SEPARATOR}\d{{2}})?"
    rf"|(?<!{WORD_CHAR})(?<!\d[:：./])(?<![^\W\d_][-/])(?P<clock>"
    rf"(?P<hour>\d{{1,2}})(?:{CLOCK_SEPARATOR}(?P<minute>\d{{2}})"
    rf"(?:\s*(?P<suffix>{MERIDIEM}))?|\s*(?P<bare_suffix>{MERIDIEM}))"
    rf")(?!{WORD_CHAR}|[:：./]\d)",
    re.IGNORECASE,
)
CLOCK_ZONE = re.compile(
    r"\s*(?:IST|(?:UTC|GMT)(?:\s*[+−-]\s*\d{1,2}:\d{2})?)?\s*",
    re.IGNORECASE,
)
RANGE_CONNECTOR = r"(?:[-–—]|\bto)"
CLOCK_RANGE_PREFIX = re.compile(
    rf"(?<!{WORD_CHAR})\d{{1,2}}\s*{RANGE_CONNECTOR}\s*$",
    re.IGNORECASE,
)
CLOCK_RANGE_SUFFIX = re.compile(rf"^\s*{RANGE_CONNECTOR}\s*\d", re.IGNORECASE)


def ascii_digits(value: str) -> str:
    """Normalize decimal digits in Hindi and other Unicode scripts to ASCII."""
    return "".join(str(unicodedata.decimal(c)) if c.isdecimal() else c for c in value)


def _valid_date(year: int, month: int, day: int) -> str | None:
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return None


def parse_date(token: str) -> ParsedValue:
    """Only canonicalize dates with a unique calendar interpretation.

    Numeric DD/MM vs MM/DD dates are ambiguous when both parts <=12 and differ.
    An ISO YYYY-MM-DD date has an unambiguous order. Numeric days >12 use DMY.
    """
    raw = token
    cleaned = ascii_digits(unicodedata.normalize("NFKC", token)).strip()
    if COMPACT_DATE_RANGE.fullmatch(cleaned):
        return ParsedValue(kind="date", raw=raw, confidence="ambiguous")
    named = NAMED_DATE.fullmatch(cleaned)
    if named:
        order = "dmy" if named["dmy_month"] is not None else "mdy"
        month = MONTHS.get(named[f"{order}_month"].casefold())
        day = int(named[f"{order}_day"])
        ordinal = named[f"{order}_suffix"]
        if ordinal:
            expected = "th" if 11 <= day <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")
            if ordinal.casefold() != expected:
                return ParsedValue(kind="date", raw=raw, confidence="invalid")
        canonical = (
            _valid_date(int(named[f"{order}_year"]), month, day) if month is not None else None
        )
        return ParsedValue(
            kind="date",
            raw=raw,
            canonical=canonical,
            confidence="parsed" if canonical else "invalid",
        )
    if ISO_DATE.fullmatch(cleaned):
        year, month, day = map(int, cleaned.split("-"))
        canonical = _valid_date(year, month, day)
        return ParsedValue(
            kind="date",
            raw=raw,
            canonical=canonical,
            confidence="parsed" if canonical else "invalid",
        )
    numeric = NUMERIC_DATE.fullmatch(cleaned)
    if numeric is None:
        return ParsedValue(kind="date", raw=raw, confidence="invalid")
    a, b, year = map(int, (numeric[1], numeric[3], numeric[4]))
    day_first = _valid_date(year, b, a)
    month_first = _valid_date(year, a, b)
    if month_first and month_first != day_first:
        # This prototype does not infer US ordering from the source locale.
        return ParsedValue(kind="date", raw=raw, confidence="ambiguous")
    return ParsedValue(
        kind="date", raw=raw, canonical=day_first, confidence="parsed" if day_first else "invalid"
    )


def date_tokens(text: str) -> list[ParsedValue]:
    return [parse_date(match.group(0)) for match in DATE_TOKEN.finditer(text)]


def single_clock_token(text: str) -> re.Match[str] | None:
    """Find one standalone clock, leaving ranges and offsets in the source context."""
    clocks = (token for token in CLOCK_TOKEN.finditer(text) if token["clock"] is not None)
    clock = next(clocks, None)
    if (
        clock is None
        or next(clocks, None) is not None
        or text[: clock.start()].endswith(("+", "-", "−"))
        or CLOCK_RANGE_PREFIX.search(text[: clock.start()])
        or CLOCK_RANGE_SUFFIX.match(text[clock.end() :])
    ):
        return None
    return clock


def parse_clock(token: re.Match[str]) -> ParsedValue:
    raw = token["clock"]
    hour = int(token["hour"])
    minute = int(token["minute"] or "0")
    meridiem = token["suffix"] or token["bare_suffix"]
    valid_hour = (1 <= hour <= 12) if meridiem else (0 <= hour <= 23)
    if not valid_hour or minute > 59:
        return ParsedValue(kind="time", raw=raw, confidence="invalid")
    if meridiem:
        hour = hour % 12 + (12 if meridiem[0].lower() == "p" else 0)
    elif len(token["hour"]) == 1 and hour != 0:
        # A single-digit hour without AM/PM leaves morning vs evening unclear.
        return ParsedValue(kind="time", raw=raw, confidence="ambiguous")
    return ParsedValue(
        kind="time", raw=raw, canonical=f"{hour:02d}:{minute:02d}", confidence="parsed"
    )


def percentage_tokens(text: str) -> list[ParsedValue]:
    values: list[ParsedValue] = []
    for match in PERCENT_TOKEN.finditer(text):
        raw = match.group(0)
        try:
            value = Decimal(ascii_digits(match["percent"]))
        except InvalidOperation:
            value = None
        canonical = None if value is None or not 0 <= value <= 100 else format(value, "f")
        values.append(
            ParsedValue(
                kind="percentage",
                raw=raw,
                canonical=canonical,
                confidence="parsed" if canonical is not None else "invalid",
            )
        )
    return values


def age_tokens(text: str) -> list[ParsedValue]:
    values: list[ParsedValue] = []
    for match in AGE_TOKEN.finditer(text):
        age = int(ascii_digits(match["age"]))
        canonical = str(age) if 0 <= age <= 150 else None
        values.append(
            ParsedValue(
                kind="age",
                raw=match["age_value"],
                canonical=canonical,
                confidence="parsed" if canonical is not None else "invalid",
            )
        )
    return values


QUALIFICATION_CANONICAL = {
    "phd": "doctorate", "doctorate": "doctorate", "doctoraldegree": "doctorate",
    "mtech": "mtech", "me": "me", "msc": "msc", "ma": "ma", "mcom": "mcom",
    "mba": "mba", "mca": "mca", "llm": "llm", "btech": "btech", "be": "be",
    "bsc": "bsc", "ba": "ba", "bcom": "bcom", "bca": "bca", "llb": "llb",
    "mbbs": "mbbs", "mastersdegree": "master", "postgraduatedegree": "master",
    "bachelorsdegree": "bachelor", "undergraduatedegree": "bachelor",
    "bacheloroftechnology": "btech", "bachelorofengineering": "be",
    "bachelorofscience": "bsc", "bachelorofarts": "ba", "bachelorofcommerce": "bcom",
    "masteroftechnology": "mtech", "masterofengineering": "me",
    "masterofscience": "msc", "masterofarts": "ma", "masterofcommerce": "mcom",
    "diploma": "diploma", "seniorsecondary": "senior_secondary",
    "class12": "senior_secondary", "classxii": "senior_secondary",
    "12th": "senior_secondary", "intermediate": "senior_secondary",
    "secondaryschool": "secondary", "class10": "secondary", "classx": "secondary",
    "10th": "secondary", "matriculation": "secondary", "matric": "secondary",
}


def qualification_tokens(text: str) -> list[ParsedValue]:
    """Extract only explicit, bounded educational qualification expressions."""
    values: list[ParsedValue] = []
    for match in QUALIFICATION_TOKEN.finditer(text):
        raw = match["qualification"]
        key = re.sub(r"[^a-z0-9]+", "", raw.casefold())
        canonical = QUALIFICATION_CANONICAL.get(key)
        values.append(ParsedValue(
            kind="qualification", raw=raw, canonical=canonical,
            confidence="parsed" if canonical is not None else "invalid",
        ))
    return values


def single_qualification_token(text: str) -> re.Match[str] | None:
    matches = list(QUALIFICATION_TOKEN.finditer(text))
    return matches[0] if len(matches) == 1 else None


def _parse_experience(match: re.Match[str]) -> ParsedValue:
    raw = match["before_value"] or match["after_value"]
    number = int(ascii_digits(match["before_num"] or match["after_num"]))
    unit = (match["before_unit"] or match["after_unit"]).casefold()
    months = number * 12 if unit.startswith(("year", "yr")) else number
    canonical = str(months) if 0 <= months <= 1200 else None
    return ParsedValue(
        kind="experience", raw=raw, canonical=canonical,
        confidence="parsed" if canonical is not None else "invalid",
    )


def experience_tokens(text: str) -> list[ParsedValue]:
    """Extract experience duration only when the source explicitly says experience."""
    return [_parse_experience(match) for match in EXPERIENCE_TOKEN.finditer(text)]


def single_experience_token(text: str) -> re.Match[str] | None:
    matches = list(EXPERIENCE_TOKEN.finditer(text))
    return matches[0] if len(matches) == 1 else None


def experience_value_span(match: re.Match[str]) -> tuple[int, int]:
    group = "before_value" if match["before_value"] is not None else "after_value"
    return match.span(group)


def _parse_vacancy_count(match: re.Match[str]) -> ParsedValue:
    raw = match["after"] or match["before"]
    digits = ascii_digits(raw)
    groups = digits.split(",")
    valid_grouping = (
        len(groups) == 1
        or (
            1 <= len(groups[0]) <= 3
            and len(groups[-1]) == 3
            and all(len(group) == 2 for group in groups[1:-1])
        )
        or (1 <= len(groups[0]) <= 3 and all(len(group) == 3 for group in groups[1:]))
    )
    canonical = None
    if valid_grouping:
        try:
            count = int(digits.replace(",", ""))
        except ValueError:
            count = -1
        if 0 <= count <= 100_000_000:
            canonical = str(count)
    return ParsedValue(
        kind="count",
        raw=raw,
        canonical=canonical,
        confidence="parsed" if canonical is not None else "invalid",
    )


def vacancy_tokens(text: str) -> list[ParsedValue]:
    """Extract counts only when the source wording explicitly labels vacancies/posts."""
    return [_parse_vacancy_count(match) for match in VACANCY_TOKEN.finditer(text)]


def single_vacancy_token(text: str) -> re.Match[str] | None:
    matches = list(VACANCY_TOKEN.finditer(text))
    return matches[0] if len(matches) == 1 else None


def vacancy_count_span(match: re.Match[str]) -> tuple[int, int]:
    """Return the numeric span while preserving the vacancy label as match context."""
    group = "after" if match["after"] is not None else "before"
    return match.span(group)


def _modality_matches(text: str) -> list[re.Match[str]]:
    matches: list[re.Match[str]] = []
    for match in MODALITY_TOKEN.finditer(text):
        # "May" followed by a number is a calendar month, not permission.
        if match["modality"].casefold() == "may" and re.match(
            r"\s+\d{1,4}\b", text[match.end() :]
        ):
            continue
        matches.append(match)
    return matches


def modality_tokens(text: str) -> list[ParsedValue]:
    mapping = {
        "must not": "prohibited",
        "shall not": "prohibited",
        "may not": "prohibited",
        "can not": "prohibited",
        "cannot": "prohibited",
        "not permitted": "prohibited",
        "not allowed": "prohibited",
        "prohibited": "prohibited",
        "not required": "optional",
        "not mandatory": "optional",
        "not compulsory": "optional",
        "not optional": "required",
        "optional": "optional",
        "required": "required",
        "mandatory": "required",
        "compulsory": "required",
        "must": "required",
        "shall": "required",
        "permitted": "permitted",
        "allowed": "permitted",
        "may": "permitted",
        "can": "permitted",
    }
    values: list[ParsedValue] = []
    for match in _modality_matches(text):
        raw = match["modality"]
        normalized = re.sub(r"\s+", " ", raw.casefold()).strip()
        canonical = mapping.get(normalized)
        values.append(
            ParsedValue(
                kind="modality",
                raw=raw,
                canonical=canonical,
                confidence=(
                    "ambiguous"
                    if normalized == "not prohibited"
                    else "parsed"
                    if canonical is not None
                    else "invalid"
                ),
            )
        )
    return values


def single_modality_token(text: str) -> re.Match[str] | None:
    matches = _modality_matches(text)
    return matches[0] if len(matches) == 1 else None


def amount_tokens(text: str) -> list[ParsedValue]:
    values: list[ParsedValue] = []
    for match in AMOUNT_TOKEN.finditer(text):
        token = match.group(0)
        digits = ascii_digits(match["prefixed"] or match["suffixed"])
        whole = digits.split(".", 1)[0]
        groups = whole.split(",")
        valid_grouping = (
            len(groups) == 1
            or (
                1 <= len(groups[0]) <= 3
                and len(groups[-1]) == 3
                and all(len(g) == 2 for g in groups[1:-1])
            )
            or (1 <= len(groups[0]) <= 3 and all(len(g) == 3 for g in groups[1:]))
        )
        try:
            amount = Decimal(digits.replace(",", "")) if valid_grouping else None
            canonical = f"INR {amount:.2f}" if amount is not None else None
        except InvalidOperation:
            canonical = None
        values.append(
            ParsedValue(
                kind="amount",
                raw=token,
                canonical=canonical,
                confidence="parsed" if canonical is not None else "invalid",
            )
        )
    return values


def field_changes(
    original: str,
    revised: str,
    *,
    category: str,
    pairing_confirmed: bool = True,
) -> list[ValueChange]:
    """Return auditable field deltas, not semantic or authority conclusions."""
    token_sets: list[tuple[ValueKind, list[ParsedValue], list[ParsedValue]]] = []
    if category in ("deadline", "exam_date", "correction_window"):
        token_sets.append(("date", date_tokens(original), date_tokens(revised)))
    if category == "fee":
        token_sets.append(("amount", amount_tokens(original), amount_tokens(revised)))
    if category == "eligibility":
        token_sets.append(
            ("percentage", percentage_tokens(original), percentage_tokens(revised))
        )
        token_sets.append(("age", age_tokens(original), age_tokens(revised)))
        token_sets.append(
            ("qualification", qualification_tokens(original), qualification_tokens(revised))
        )
        token_sets.append(("experience", experience_tokens(original), experience_tokens(revised)))
    if category == "vacancy":
        token_sets.append(("count", vacancy_tokens(original), vacancy_tokens(revised)))
    if category == "instruction":
        token_sets.append(("modality", modality_tokens(original), modality_tokens(revised)))
    if category in ("deadline", "exam_date", "correction_window", "time"):
        old_clock, new_clock = single_clock_token(original), single_clock_token(revised)
        if old_clock is not None and new_clock is not None:
            token_sets.append(("time", [parse_clock(old_clock)], [parse_clock(new_clock)]))
    changes: list[ValueChange] = []
    for kind, old, new in token_sets:
        # A paragraph with several dates cannot be reliably aligned token by token.
        if len(old) != 1 or len(new) != 1:
            continue
        a, b = old[0], new[0]
        if pairing_confirmed and a.canonical is not None and b.canonical is not None:
            outcome = "changed" if a.canonical != b.canonical else "same_value"
        else:
            outcome = "uncertain"
        changes.append(ValueChange(kind=kind, original=a, revised=b, outcome=outcome))
    return changes
