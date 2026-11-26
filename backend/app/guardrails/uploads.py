import io
import re
import unicodedata
import zipfile
from dataclasses import dataclass
from pathlib import PurePosixPath, PureWindowsPath

EXTENSION_TYPES = {
    ".pdf": "pdf",
    ".docx": "docx",
    ".html": "html",
    ".htm": "html",
    ".md": "md",
    ".markdown": "md",
    ".txt": "txt",
}
ALLOWED_EXTENSIONS = tuple(sorted(EXTENSION_TYPES))

MAX_DOCX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024
MAX_DOCX_ENTRIES = 2000
_TEXT_SNIFF_BYTES = 8192
_UNSAFE_FILENAME_CHARS = re.compile(r"[^\w\-. ()\[\]]+")


class UploadRejected(Exception):
    """Raised with a message that is safe to show to the uploader."""


@dataclass(frozen=True)
class ValidatedUpload:
    filename: str
    file_type: str


def sanitize_filename(raw: str | None) -> str:
    name = PureWindowsPath(PurePosixPath(raw or "").name).name
    name = unicodedata.normalize("NFKC", name)
    name = _UNSAFE_FILENAME_CHARS.sub("_", name).strip(" .")
    if len(name) > 200:
        stem, dot, ext = name.rpartition(".")
        name = f"{stem[: 200 - len(ext) - 1]}.{ext}" if dot else name[:200]
    return name


def validate_upload(raw_filename: str | None, data: bytes, max_bytes: int) -> ValidatedUpload:
    filename = sanitize_filename(raw_filename)
    if not filename:
        raise UploadRejected("A file name is required.")

    extension = PurePosixPath(filename.lower()).suffix
    file_type = EXTENSION_TYPES.get(extension)
    if file_type is None:
        raise UploadRejected(f"Unsupported file type. Allowed: {', '.join(ALLOWED_EXTENSIONS)}.")

    if not data:
        raise UploadRejected("The file is empty.")
    if len(data) > max_bytes:
        raise UploadRejected(f"The file exceeds the {max_bytes // (1024 * 1024)} MB limit.")

    if file_type == "pdf":
        _check_pdf(data)
    elif file_type == "docx":
        _check_docx(data)
    else:
        _check_text(data)

    return ValidatedUpload(filename=filename, file_type=file_type)


def _check_pdf(data: bytes) -> None:
    if not data[:1024].lstrip().startswith(b"%PDF-"):
        raise UploadRejected("The file does not look like a PDF.")


def _check_docx(data: bytes) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            if len(entries) > MAX_DOCX_ENTRIES:
                raise UploadRejected("The DOCX file has too many internal parts.")
            if sum(entry.file_size for entry in entries) > MAX_DOCX_UNCOMPRESSED_BYTES:
                raise UploadRejected("The DOCX file expands to an unsafe size.")
            if "word/document.xml" not in archive.namelist():
                raise UploadRejected("The file does not look like a Word (.docx) document.")
    except zipfile.BadZipFile as exc:
        raise UploadRejected("The file does not look like a Word (.docx) document.") from exc


def _check_text(data: bytes) -> None:
    sample = data[:_TEXT_SNIFF_BYTES]
    is_utf16 = sample[:2] in (b"\xff\xfe", b"\xfe\xff")
    if not is_utf16 and b"\x00" in sample:
        raise UploadRejected("The file appears to be binary, not text.")
