import pytest

from app.ingestion.parsers import DocumentParseError, clean_text, parse_document
from tests.factories import make_docx, make_pdf


def test_pdf_keeps_page_numbers_and_title() -> None:
    data = make_pdf(
        ["CronJobs run Jobs on a schedule.", "A Job creates Pods."], title="Batch Guide"
    )
    parsed = parse_document(data, "pdf", max_pages=10)
    assert parsed.title == "Batch Guide"
    assert parsed.page_count == 2
    assert [(s.page, s.text) for s in parsed.sections] == [
        (1, "CronJobs run Jobs on a schedule."),
        (2, "A Job creates Pods."),
    ]


def test_pdf_page_limit_is_enforced() -> None:
    data = make_pdf(["one", "two", "three"])
    with pytest.raises(DocumentParseError, match="limit is 2"):
        parse_document(data, "pdf", max_pages=2)


def test_pdf_without_text_is_rejected() -> None:
    with pytest.raises(DocumentParseError, match="Scanned"):
        parse_document(make_pdf([""]), "pdf", max_pages=10)


def test_corrupted_pdf_is_rejected() -> None:
    with pytest.raises(DocumentParseError):
        parse_document(b"%PDF-1.4\nthis is not really a pdf", "pdf", max_pages=10)


def test_docx_sections_follow_headings_and_keep_tables_in_order() -> None:
    data = make_docx(
        [
            ("title", "Kubernetes Jobs"),
            ("h1", "Overview"),
            ("p", "A Job runs Pods to completion."),
            ("h1", "Cleanup"),
            ("p", "Use ttlSecondsAfterFinished."),
        ],
        table=[["Field", "Meaning"], ["backoffLimit", "Retries before failure"]],
    )
    parsed = parse_document(data, "docx", max_pages=10)
    assert parsed.title == "Kubernetes Jobs"
    headings = [s.heading for s in parsed.sections]
    assert headings == ["Overview", "Cleanup"]
    assert "A Job runs Pods to completion." in parsed.sections[0].text
    assert "backoffLimit | Retries before failure" in parsed.sections[-1].text


def test_html_strips_scripts_and_splits_on_headings() -> None:
    html = b"""<html><head><title>HPA Guide</title><script>alert('x')</script>
    <style>p{color:red}</style></head><body><nav>Home | Docs</nav>
    <h1>Autoscaling</h1><p>The HPA scales replicas.</p>
    <h2>Metrics</h2><p>It uses the metrics API.</p></body></html>"""
    parsed = parse_document(html, "html", max_pages=10)
    full_text = " ".join(s.text for s in parsed.sections)
    assert parsed.title == "HPA Guide"
    assert "alert" not in full_text and "color" not in full_text and "Home | Docs" not in full_text
    assert [s.heading for s in parsed.sections] == ["Autoscaling", "Metrics"]


def test_markdown_headings_create_sections() -> None:
    data = b"# Guide\n\nIntro text.\n\n## Install\n\nRun the installer.\n"
    parsed = parse_document(data, "md", max_pages=10)
    assert parsed.title == "Guide"
    assert [s.heading for s in parsed.sections] == ["Guide", "Install"]


def test_plain_text_is_a_single_untitled_section() -> None:
    parsed = parse_document("Héllo wörld\r\n\r\n\r\nSecond   para".encode(), "txt", max_pages=10)
    assert parsed.title is None
    assert parsed.sections[0].text == "Héllo wörld\n\nSecond para"


def test_empty_text_document_is_rejected() -> None:
    with pytest.raises(DocumentParseError):
        parse_document(b"   \n\n  ", "txt", max_pages=10)


def test_clean_text_removes_control_characters() -> None:
    assert clean_text("a\x00b\x07c  d") == "abc d"


def test_markdown_comments_inside_code_fences_are_not_headings() -> None:
    data = (
        b"# CronJob\n\nSchedule syntax:\n\n```\n# minute (0 - 59)\n# * * * * *\n```\n\nMore text.\n"
    )
    parsed = parse_document(data, "md", max_pages=10)
    assert [s.heading for s in parsed.sections] == ["CronJob"]
    assert "# minute (0 - 59)" in parsed.sections[0].text


def test_indentation_is_preserved_for_code_blocks() -> None:
    data = b'# Spec\n\n```yaml\nspec:\n  schedule:   "* * * * *"\n    nested: true\n```\n'
    text = parse_document(data, "md", max_pages=10).sections[0].text
    assert '\n  schedule: "* * * * *"\n    nested: true' in text
