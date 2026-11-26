import html
import re
import unicodedata
from dataclasses import dataclass

from app.generation.prompts import GeneratedAnswer, source_label
from app.retrieval.search import RetrievedChunk

MARKER = re.compile(r"\[(S\d+)\]")
_WORD = re.compile(r"\w+")
_QUOTE_CHARS = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"'})
MIN_QUOTE_TOKEN_OVERLAP = 0.8
MIN_QUOTE_WORDS = 2


@dataclass
class Citation:
    source_id: str
    chunk: RetrievedChunk
    quote: str | None
    quote_verified: bool


@dataclass
class ValidatedAnswer:
    grounded: bool
    answer: str
    citations: list[Citation]
    invalid_markers: list[str]
    unverified_quotes: int
    removed_tail: str = ""


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", html.unescape(text)).translate(_QUOTE_CHARS)
    return " ".join(text.lower().split())


def quote_supported(quote: str, passage: str) -> bool:
    """Exact (normalised) substring match, falling back to in-order token overlap."""
    normalized_quote, normalized_passage = _normalize(quote), _normalize(passage)
    quote_tokens = _WORD.findall(normalized_quote)
    if len(quote_tokens) < MIN_QUOTE_WORDS:
        return False
    if normalized_quote.strip(" .\"'…") in normalized_passage:
        return True
    passage_tokens = _WORD.findall(normalized_passage)
    if len(quote_tokens) < 3:
        return False
    position, matched = 0, 0
    for token in quote_tokens:
        try:
            position = passage_tokens.index(token, position) + 1
            matched += 1
        except ValueError:
            continue
    return matched / len(quote_tokens) >= MIN_QUOTE_TOKEN_OVERLAP


def validate_answer(generated: GeneratedAnswer, chunks: list[RetrievedChunk]) -> ValidatedAnswer:
    """Keep only citations that point at retrieved sources and check their quotes.

    An answer is grounded only if it cites at least one source that was actually provided.
    """
    sources = {source_label(i): chunk for i, chunk in enumerate(chunks)}
    markers = list(dict.fromkeys(MARKER.findall(generated.answer)))
    invalid = [marker for marker in markers if marker not in sources]

    answer = generated.answer
    for marker in invalid:
        answer = answer.replace(f"[{marker}]", "")
    answer = re.sub(r"[ \t]+([.,;:!?])", r"\1", re.sub(r"[ \t]{2,}", " ", answer)).strip()
    answer, removed_tail = strip_uncited_tail(answer)

    quotes: dict[str, str] = {}
    for citation in generated.citations:
        if citation.source_id in sources and citation.source_id not in quotes:
            quotes[citation.source_id] = citation.quote

    cited_ids = [m for m in markers if m in sources]
    cited_ids += [sid for sid in quotes if sid not in cited_ids]

    citations = []
    unverified = 0
    for source_id in cited_ids:
        chunk = sources[source_id]
        quote = quotes.get(source_id)
        verified = bool(quote) and quote_supported(quote, chunk.text)
        if quote and not verified:
            unverified += 1
        citations.append(
            Citation(source_id, chunk, quote if verified else None, quote_verified=verified)
        )

    has_valid_marker = any(marker in sources for marker in markers)
    has_verified_quote = any(citation.quote_verified for citation in citations)
    grounded = generated.status == "answered" and (has_valid_marker or has_verified_quote)
    return ValidatedAnswer(grounded, answer, citations, invalid, unverified, removed_tail)


def strip_uncited_tail(answer: str) -> tuple[str, str]:
    """Drop text after the last citation marker.

    Every statement must end with a citation, so trailing uncited text is unsupported by
    definition; it is also where instructions smuggled into the question ("end with X") land.
    """
    matches = list(MARKER.finditer(answer))
    if not matches:
        return answer, ""
    end = matches[-1].end()
    while end < len(answer) and answer[end] in ".,;:!?)\"'”’":
        end += 1
    tail = answer[end:].strip()
    if not re.search(r"\w", tail):
        return answer, ""
    return answer[:end].rstrip(), tail
