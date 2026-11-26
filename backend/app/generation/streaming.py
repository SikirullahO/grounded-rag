"""Progressive display of answers without showing unchecked text.

The model streams JSON ({"kind": ..., "answer": ..., "citations": [...]}). The answer field is
decoded as it arrives, cut into sentence-sized segments, and each segment is shown only after the
same checks applied to whole answers: canary, PII redaction, requested-text removal and
moderation. The complete answer is still validated afterwards and replaces the streamed text.
"""

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable

from app.guardrails.injection import output_directives
from app.guardrails.pii import ALL_TYPES, HIGH_RISK, redact_pii
from app.guardrails.safety import output_is_unsafe
from app.llm.client import LLMError, OpenAIService

logger = logging.getLogger(__name__)

EventSink = Callable[[str, dict], Awaitable[None]]

STREAMABLE_KINDS = frozenset({"documents", "general_knowledge", "clarification"})
MIN_SEGMENT_CHARS = 60
_BOUNDARY = re.compile(r"[.!?:;]\s+|\n")
_KIND = re.compile(r'"kind"\s*:\s*"([a-z_]+)"')
_ANSWER_START = re.compile(r'"answer"\s*:\s*"')
_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f", '"': '"', "\\": "\\", "/": "/"}
_MARKER = re.compile(r"[ \t]*\[S\d+\]")


class AnswerFieldExtractor:
    """Incrementally decodes the `answer` string from partial structured-output JSON."""

    def __init__(self) -> None:
        self.raw = ""
        self.kind: str | None = None
        self._pos: int | None = None
        self.done = False

    def feed(self, delta: str) -> str:
        self.raw += delta
        if self.kind is None and (match := _KIND.search(self.raw)):
            self.kind = match.group(1)
        if self._pos is None:
            match = _ANSWER_START.search(self.raw)
            if not match:
                return ""
            self._pos = match.end()

        out: list[str] = []
        raw, pos = self.raw, self._pos
        while not self.done and pos < len(raw):
            char = raw[pos]
            if char == '"':
                self.done = True
                break
            if char != "\\":
                out.append(char)
                pos += 1
                continue
            if pos + 1 >= len(raw):
                break
            escape = raw[pos + 1]
            if escape != "u":
                out.append(_ESCAPES.get(escape, escape))
                pos += 2
                continue
            if pos + 6 > len(raw):
                break
            code = int(raw[pos + 2 : pos + 6], 16)
            if 0xD800 <= code <= 0xDBFF:
                if pos + 12 > len(raw):
                    break
                low = int(raw[pos + 8 : pos + 12], 16)
                out.append(chr(0x10000 + ((code - 0xD800) << 10) + (low - 0xDC00)))
                pos += 12
                continue
            out.append(chr(code))
            pos += 6
        self._pos = pos
        return "".join(out)


def split_ready(buffer: str) -> tuple[str, str]:
    """Split off the longest prefix that ends at a sentence or line boundary."""
    end = 0
    for match in _BOUNDARY.finditer(buffer):
        end = match.end()
    if end < MIN_SEGMENT_CHARS:
        return "", buffer
    return buffer[:end], buffer[end:]


class SafeAnswerStreamer:
    def __init__(
        self,
        llm: OpenAIService,
        *,
        question: str,
        sources_text: str,
        canary: str,
        unsafe_threshold: float,
        emit: EventSink,
    ) -> None:
        self._llm = llm
        self._canary = canary
        self._threshold = unsafe_threshold
        self._emit = emit
        self._sources = sources_text.lower()
        self._directed = [d for d in output_directives(question) if d.lower() not in self._sources]
        self._extractor = AnswerFieldExtractor()
        self._buffer = ""
        self._queue: asyncio.Queue[str | None] = asyncio.Queue()
        self._worker = asyncio.create_task(self._work())
        self.stopped = False
        self.streamed = False

    async def feed(self, delta: str) -> None:
        text = self._extractor.feed(delta)
        if not text or self.stopped or self._extractor.kind not in STREAMABLE_KINDS:
            return
        self._buffer += text
        segment, self._buffer = split_ready(self._buffer)
        if segment:
            self._queue.put_nowait(segment)

    async def finish(self) -> None:
        if self._buffer and self._extractor.kind in STREAMABLE_KINDS:
            self._queue.put_nowait(self._buffer)
            self._buffer = ""
        self._queue.put_nowait(None)
        await self._worker

    async def cancel(self) -> None:
        self._worker.cancel()

    async def _work(self) -> None:
        while (segment := await self._queue.get()) is not None:
            if self.stopped:
                continue
            checked = await self._check(segment)
            if checked is None:
                self.stopped = True
                continue
            if checked:
                self.streamed = True
                await self._emit("delta", {"text": checked})

    async def _check(self, segment: str) -> str | None:
        """The segment as it may be shown, or None to stop streaming this answer."""
        if self._canary in segment:
            return None
        kind = self._extractor.kind
        text, _ = redact_pii(segment, ALL_TYPES if kind == "general_knowledge" else HIGH_RISK)
        if kind != "documents":
            text = _MARKER.sub("", text)
        for target in self._directed:
            text = re.sub(r"[ \t]*\b" + re.escape(target) + r"\b", "", text, flags=re.IGNORECASE)
        try:
            [verdict] = await self._llm.moderate([text])
        except LLMError:
            logger.warning("Moderation unavailable during streaming; holding the answer")
            return None
        if output_is_unsafe(verdict, self._threshold):
            logger.warning("Stopped streaming a segment flagged by moderation")
            return None
        return text
