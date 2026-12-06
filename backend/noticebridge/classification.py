"""Shared passage classification and normalization for matching and extraction."""

import re
import unicodedata

from .facts import WORD_CHAR

SPACE = re.compile(r"\s+")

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
            "required degree",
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
    for category, expressions in CATEGORY_MATCHERS:
        if any(expression.search(value) for expression in expressions):
            return category
    return "general"
