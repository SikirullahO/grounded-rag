import io
import zipfile

import pytest

from app.guardrails.uploads import UploadRejected, sanitize_filename, validate_upload
from tests.factories import make_docx, make_pdf

MB = 1024 * 1024


@pytest.mark.parametrize(
    ("name", "data", "file_type"),
    [
        ("report.PDF", make_pdf(["hello"]), "pdf"),
        ("notes.docx", make_docx([("p", "hello")]), "docx"),
        ("page.htm", b"<html><body>hi</body></html>", "html"),
        ("README.md", b"# Title", "md"),
        ("log.txt", b"plain text", "txt"),
    ],
)
def test_accepts_supported_types(name: str, data: bytes, file_type: str) -> None:
    assert validate_upload(name, data, max_bytes=MB).file_type == file_type


@pytest.mark.parametrize(
    "name", ["malware.exe", "archive.zip", "image.png", "noextension", "script.js"]
)
def test_rejects_unsupported_extensions(name: str) -> None:
    with pytest.raises(UploadRejected, match="Unsupported file type"):
        validate_upload(name, b"content", max_bytes=MB)


def test_rejects_empty_and_oversized_files() -> None:
    with pytest.raises(UploadRejected, match="empty"):
        validate_upload("a.txt", b"", max_bytes=MB)
    with pytest.raises(UploadRejected, match="exceeds"):
        validate_upload("a.txt", b"x" * (MB + 1), max_bytes=MB)


def test_rejects_content_that_does_not_match_extension() -> None:
    with pytest.raises(UploadRejected, match="PDF"):
        validate_upload("fake.pdf", b"MZ\x90\x00 executable", max_bytes=MB)
    with pytest.raises(UploadRejected, match="Word"):
        validate_upload("fake.docx", b"not a zip", max_bytes=MB)
    with pytest.raises(UploadRejected, match="binary"):
        validate_upload("fake.txt", b"\x00\x01\x02binary", max_bytes=MB)


def test_rejects_zip_without_word_document() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("hello.txt", "hi")
    with pytest.raises(UploadRejected, match="Word"):
        validate_upload("fake.docx", buffer.getvalue(), max_bytes=MB)


def test_rejects_docx_zip_bomb() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", "<w:document/>")
        archive.writestr("word/media/huge.bin", b"\x00" * (60 * MB))
    with pytest.raises(UploadRejected, match="unsafe size"):
        validate_upload("bomb.docx", buffer.getvalue(), max_bytes=MB)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("../../etc/passwd.txt", "passwd.txt"),
        ("C:\\Users\\me\\secret.pdf", "secret.pdf"),
        ("<script>x</script>.md", "script_.md"),
        ("bad:*?name.md", "bad_name.md"),
        ("  .hidden.txt ", "hidden.txt"),
        (None, ""),
    ],
)
def test_sanitize_filename(raw: str | None, expected: str) -> None:
    assert sanitize_filename(raw) == expected
