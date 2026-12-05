"""Conservative filtering for repeated PDF page-navigation furniture."""

import pymupdf as fitz

from noticebridge.extract import extract_pdf


def _pdf(pages: list[list[tuple[tuple[float, float], str]]]) -> bytes:
    document = fitz.open()
    for entries in pages:
        page = document.new_page(width=595, height=842)
        for position, text in entries:
            page.insert_text(position, text, fontsize=11)
    payload = document.tobytes()
    document.close()
    return payload


def test_footer_page_numbers_do_not_become_comparison_evidence():
    payload = _pdf(
        [
            [((50, 90), "Application deadline: 13 December 2026"), ((290, 825), "1")],
            [((50, 90), "Application fee: Rs. 500"), ((260, 825), "Page 2 of 2")],
        ]
    )
    result = extract_pdf(payload, document_id="original", filename="notice.pdf")
    assert [line.text for line in result.lines] == [
        "Application deadline: 13 December 2026",
        "Application fee: Rs. 500",
    ]
    assert result.summary.line_count == 2
    assert result.summary.pages_without_text == []


def test_page_with_only_navigation_is_reported_as_without_substantive_text():
    payload = _pdf([[((270, 825), "Page 1 of 1")]])
    result = extract_pdf(payload, document_id="revised", filename="notice.pdf")
    assert result.lines == []
    assert result.summary.pages_with_text == 0
    assert result.summary.pages_without_text == [1]


def test_central_numeric_table_value_is_not_dropped_as_page_number():
    payload = _pdf([[((250, 400), "1")]])
    result = extract_pdf(payload, document_id="original", filename="table.pdf")
    assert [line.text for line in result.lines] == ["1"]
    assert result.summary.pages_with_text == 1


def test_mismatched_navigation_number_is_preserved_for_manual_context():
    payload = _pdf([[((260, 825), "Page 9 of 9")]])
    result = extract_pdf(payload, document_id="original", filename="notice.pdf")
    assert [line.text for line in result.lines] == ["Page 9 of 9"]


def test_unicode_page_digits_are_normalized_by_navigation_filter():
    from noticebridge.extract import _page_navigation_line

    assert _page_navigation_line(
        "Page १ of २",
        (250.0, 815.0, 345.0, 830.0),
        page_number=1,
        page_count=2,
        width=595.0,
        height=842.0,
        rotation=0,
    )


def test_standalone_page_word_number_is_preserved_as_ambiguous_content():
    payload = _pdf([[((260, 825), "Page 1")]])
    result = extract_pdf(payload, document_id="original", filename="notice.pdf")
    assert [line.text for line in result.lines] == ["Page 1"]
