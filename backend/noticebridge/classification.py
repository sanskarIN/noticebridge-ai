"""Shared passage classification and normalization for matching and extraction."""

import re
import unicodedata

from .facts import DATE_TOKEN, WORD_CHAR, date_tokens, experience_tokens

SPACE = re.compile(r"\s+")
DATED_APPLICATIONS_CLOSE = re.compile(
    rf"(?<!{WORD_CHAR})applications close (?:on|by) "
)


CATEGORIES = (
    (
        "correction_window",
        (
            "correction window",
            "correction period",
            "correction deadline",
            "last date for correction",
            "duration for correction",
            "edit window",
            "editing window",
            "rectification window",
        ),
    ),
    (
        "exam_date",
        (
            "exam date",
            "exam dates",
            "examination date",
            "examination dates",
            "date of examination",
            "date of exam",
            "test date",
            "test dates",
            "date of test",
            "assessment date",
            "assessment dates",
            "date of assessment",
        ),
    ),
    (
        "deadline",
        (
            "deadline",
            "last date",
            "closing date",
            "due date",
            "apply by",
            "submit by",
            "register by",
            "last day to apply",
            "last day for submission",
            "final date for submission",
            "application closes",
            "registration closes",
            "submission closes",
            "अंतिम तिथि",
            "अंतिम तारीख",
        ),
    ),
    (
        "vacancy",
        (
            "vacancy",
            "vacancies",
            "total vacancy",
            "total vacancies",
            "number of posts",
            "total posts",
            "post available",
            "posts available",
            "position available",
            "positions available",
        ),
    ),
    (
        "eligibility",
        (
            "eligib",
            "ineligib",
            "qualification",
            "qualifications",
            "required degree",
            "minimum experience",
            "required experience",
            "work experience",
            "professional experience",
            "relevant experience",
            "experience:",
            "minimum age",
            "maximum age",
            "max age",
            "age limit",
            "minimum percentage",
            "minimum marks",
            "qualifying marks",
            "पात्रता",
            "योग्यता",
        ),
    ),
    ("fee", ("application fee", "fees", "fee", "payment", "शुल्क", "फीस")),
    (
        "time",
        (
            "exam time",
            "reporting time",
            "interview time",
            "time of",
            "closing time",
            "gate closes at",
            "entry closes at",
            "exam starts at",
            "interview starts at",
            "reporting starts at",
            "exam start time",
            "test start time",
            "examination time",
            "समय",
        ),
    ),
    (
        "instruction",
        (
            "must",
            "shall",
            "submit",
            "required",
            "mandatory",
            "compulsory",
            "optional",
            "prohibited",
            "permitted",
            "not permitted",
            "not allowed",
            "instruction",
            "अनिवार्य",
            "जमा करें",
        ),
    ),
)


def normalize(value: str) -> str:
    return SPACE.sub(" ", unicodedata.normalize("NFKC", value).casefold()).strip()


# A raw substring test would classify "coffee" as a fee or "repayment" as payment evidence.
CATEGORY_MATCHERS = tuple(
    (
        category,
        tuple(
            re.compile(
                rf"(?<!{WORD_CHAR}){re.escape(term)}"
                + (rf"{WORD_CHAR}*" if term in {"eligib", "ineligib"} else rf"(?!{WORD_CHAR})")
            )
            for term in terms
        ),
    )
    for category, terms in CATEGORIES
)


def category_for(text: str) -> str:
    value = normalize(text)
    # Duration parsing requires explicit experience wording, so it is a safer
    # eligibility signal than a broad substring match on the word "experience".
    # Evaluate it before instruction terms such as "required".
    if experience_tokens(value):
        return "eligibility"
    for category, expressions in CATEGORY_MATCHERS:
        if any(expression.search(value) for expression in expressions):
            return category
    # A date is required so unrelated uses of "applications close" are not promoted.
    close = DATED_APPLICATIONS_CLOSE.search(value)
    if close and DATE_TOKEN.match(value, close.end()):
        dates = date_tokens(value)
        if len(dates) == 1 and dates[0].canonical is not None:
            return "deadline"
    return "general"
