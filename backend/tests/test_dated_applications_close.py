import pytest

from noticebridge.classification import category_for


@pytest.mark.parametrize("text", [
    "Applications close on 14 January 2027 at 17:00 IST.",
    "APPLICATIONS CLOSE BY 16 January 2027.",
])
def test_dated_plural_application_closing_is_deadline(text):
    assert category_for(text) == "deadline"


@pytest.mark.parametrize("text", [
    "Applications close to completion are listed below.",
    "Applications close on short notice.",
    "Applications close on holidays. Printed 16 January 2027.",
    "Applications close by another arrangement.",
    "Applications close on 31 February 2027.",
    "Applications close on 14 January 2027 or 16 January 2027.",
])
def test_unclear_application_closing_is_not_reclassified(text):
    assert category_for(text) == "general"
