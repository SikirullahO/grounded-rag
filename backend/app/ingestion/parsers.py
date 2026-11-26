import io
import re
from dataclasses import dataclass, field

from bs4 import BeautifulSoup
from docx import Document as DocxDocument
from docx.table import Table
from docx.text.paragraph import Paragraph
from pypdf import PdfReader
from pypdf.errors import PdfReadError


class DocumentParseError(Exception):
    """Raised with a message that is safe to show to the uploader."""


@dataclass
class Section:
    text: str
    heading: str | None = None
    page: int | None = None


@dataclass
class ParsedDocument:
    sections: list[Section]
    title: str | None = None
    page_count: int | None = None
    metadata: dict = field(default_factory=dict)

    @property
    def is_empty(self) -> bool:
        return not any(section.text.strip() for section in self.sections)


_WHITESPACE = re.compile(r"[ \t\f\v ]+")
_BLANK_LINES = re.compile(r"\n{3,}")
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _clean_line(line: str) -> str:
    """Collapse internal whitespace but keep indentation, which carries meaning in code/YAML."""
    stripped = line.strip()
    if not stripped:
        return ""
    indent = len(line.expandtabs(4)) - len(line.expandtabs(4).lstrip())
    return " " * indent + _WHITESPACE.sub(" ", stripped)


def clean_text(text: str) -> str:
    text = _CONTROL_CHARS.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))
    lines = [_clean_line(line) for line in text.split("\n")]
    return _BLANK_LINES.sub("\n\n", "\n".join(lines)).strip("\n").rstrip()


def parse_pdf(data: bytes, max_pages: int) -> ParsedDocument:
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise DocumentParseError("Encrypted PDFs are not supported.")
        page_count = len(reader.pages)
        if page_count > max_pages:
            raise DocumentParseError(f"PDF has {page_count} pages; the limit is {max_pages}.")
        sections = []
        for number, page in enumerate(reader.pages, start=1):
            text = clean_text(page.extract_text() or "")
            if text:
                sections.append(Section(text=text, page=number))
        title = (reader.metadata.title if reader.metadata else None) or None
    except DocumentParseError:
        raise
    except (PdfReadError, ValueError, KeyError, TypeError) as exc:
        raise DocumentParseError("The PDF could not be read; it may be corrupted.") from exc

    parsed = ParsedDocument(sections=sections, title=_clean_title(title), page_count=page_count)
    if parsed.is_empty:
        raise DocumentParseError(
            "No extractable text was found. Scanned (image-only) PDFs are not supported."
        )
    return parsed


def parse_docx(data: bytes) -> ParsedDocument:
    try:
        document = DocxDocument(io.BytesIO(data))
    except Exception as exc:
        raise DocumentParseError("The DOCX file could not be read; it may be corrupted.") from exc

    builder = _SectionBuilder()
    title = _clean_title(document.core_properties.title)

    for block in document.iter_inner_content():
        if isinstance(block, Paragraph):
            text = clean_text(block.text)
            if not text:
                continue
            style = (block.style.name if block.style is not None else "") or ""
            if style == "Title" or style.startswith("Heading"):
                title = title or (text if style == "Title" else None)
                builder.start(text)
            else:
                builder.add(text)
        elif isinstance(block, Table):
            for row in block.rows:
                cells = [clean_text(cell.text) for cell in row.cells]
                if any(cells):
                    builder.add(" | ".join(cells))

    return _finish(builder, title)


_HEADING_MARKER = "␞H␞"


def parse_html(data: bytes) -> ParsedDocument:
    soup = BeautifulSoup(decode_text(data), "html.parser")
    for tag in soup(
        ["script", "style", "noscript", "template", "svg", "iframe", "form", "nav", "footer"]
    ):
        tag.decompose()

    title = soup.title.get_text(strip=True) if soup.title else None
    if soup.title:
        soup.title.decompose()

    for heading in soup.find_all(["h1", "h2", "h3", "h4"]):
        heading_text = clean_text(heading.get_text(" "))
        heading.replace_with(f"\n{_HEADING_MARKER}{heading_text}\n" if heading_text else "")

    builder = _SectionBuilder()
    for line in clean_text(soup.get_text("\n")).split("\n"):
        if line.startswith(_HEADING_MARKER):
            heading_text = line.removeprefix(_HEADING_MARKER).strip()
            title = title or heading_text
            builder.start(heading_text)
        elif line:
            builder.add(line)
    return _finish(builder, _clean_title(title))


_MARKDOWN_HEADING = re.compile(r"^(#{1,4})\s+(.+?)\s*#*$")
_CODE_FENCE = re.compile(r"^\s*(```|~~~)")


def parse_text(data: bytes, markdown: bool) -> ParsedDocument:
    builder = _SectionBuilder()
    title = None
    in_code = False
    for line in clean_text(decode_text(data)).split("\n"):
        if markdown and _CODE_FENCE.match(line):
            in_code = not in_code
        match = _MARKDOWN_HEADING.match(line) if markdown and not in_code else None
        if match:
            heading_text = match.group(2).strip()
            title = title or heading_text
            builder.start(heading_text)
        else:
            builder.add(line)
    return _finish(builder, _clean_title(title))


def parse_document(data: bytes, file_type: str, max_pages: int) -> ParsedDocument:
    match file_type:
        case "pdf":
            return parse_pdf(data, max_pages)
        case "docx":
            return parse_docx(data)
        case "html":
            return parse_html(data)
        case "md":
            return parse_text(data, markdown=True)
        case "txt":
            return parse_text(data, markdown=False)
    raise DocumentParseError(f"Unsupported file type: {file_type}")


def decode_text(data: bytes) -> str:
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", errors="replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


class _SectionBuilder:
    def __init__(self) -> None:
        self.sections: list[Section] = []
        self._heading: str | None = None
        self._lines: list[str] = []

    def start(self, heading: str) -> None:
        self._flush()
        self._heading = heading[:500]
        self._lines = [heading]

    def add(self, line: str) -> None:
        self._lines.append(line)

    def _flush(self) -> None:
        text = clean_text("\n".join(self._lines))
        if text and text != self._heading:
            self.sections.append(Section(text=text, heading=self._heading))
        self._lines = []

    def build(self) -> list[Section]:
        self._flush()
        return self.sections


def _finish(builder: _SectionBuilder, title: str | None) -> ParsedDocument:
    parsed = ParsedDocument(sections=builder.build(), title=title)
    if parsed.is_empty:
        raise DocumentParseError("No readable text was found in the document.")
    return parsed


def _clean_title(title: str | None) -> str | None:
    if not title:
        return None
    title = clean_text(str(title)).replace("\n", " ")
    return title[:500] or None
