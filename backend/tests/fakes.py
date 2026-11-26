import hashlib
import math
import re
from collections.abc import Callable

from pydantic import BaseModel

from app.config import Settings
from app.llm.client import LLMError, ModerationResult, Usage
from app.models import EMBEDDING_DIMENSIONS

_TOKEN = re.compile(r"[a-z0-9]+")
_STOPWORDS = {"the", "a", "an", "of", "to", "is", "and", "in", "what", "how", "does", "do"}


def fake_embedding(text: str) -> list[float]:
    """Hashed bag-of-words vector: texts sharing words have higher cosine similarity."""
    vector = [0.0] * EMBEDDING_DIMENSIONS
    for token in _TOKEN.findall(text.lower()):
        if token in _STOPWORDS:
            continue
        token = token.rstrip("s") or token
        bucket = int(hashlib.md5(token.encode()).hexdigest(), 16) % EMBEDDING_DIMENSIONS
        vector[bucket] += 1.0
    norm = math.sqrt(sum(v * v for v in vector)) or 1.0
    return [v / norm for v in vector]


_LATEST = re.compile(r"<latest_question>\s*(.*?)\s*</latest_question>", re.S)


def _echo_latest_question(instructions: str, prompt: str) -> str:
    match = _LATEST.search(prompt)
    return match.group(1) if match else prompt


class FakeLLM:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.structured_handler: Callable[[str, str, type[BaseModel]], BaseModel] | None = None
        self.text_handler: Callable[[str, str], str] = _echo_latest_question
        self.embed_error: LLMError | None = None
        self.generate_error: LLMError | None = None
        self.calls: list[tuple[str, str]] = []
        # Substring (lower-case) -> moderation categories returned for texts containing it.
        self.moderation_rules: dict[str, set[str]] = {}
        self.moderation_error: LLMError | None = None
        self.stream_error: LLMError | None = None

    def _usage(self, input_tokens: int, output_tokens: int) -> Usage:
        cost = (input_tokens * 0.25 + output_tokens * 2.0) / 1_000_000
        return Usage("fake-model", input_tokens, output_tokens, cost)

    async def moderate(self, texts: list[str]) -> list[ModerationResult]:
        self.calls.append(("moderate", f"{len(texts)} texts"))
        if self.moderation_error:
            raise self.moderation_error
        results = []
        for text in texts:
            categories: set[str] = set()
            for needle, cats in self.moderation_rules.items():
                if needle in text.lower():
                    categories |= cats
            scores = {name: 0.9 for name in categories}
            results.append(ModerationResult(bool(categories), frozenset(categories), scores))
        return results

    async def embed(self, texts: list[str]) -> tuple[list[list[float]], Usage]:
        self.calls.append(("embed", f"{len(texts)} texts"))
        if self.embed_error:
            raise self.embed_error
        tokens = sum(len(t.split()) for t in texts)
        return [fake_embedding(t) for t in texts], Usage("fake-embed", tokens, 0, tokens * 2e-8)

    async def generate_structured(self, *, instructions, prompt, schema, max_output_tokens=None):
        self.calls.append(("structured", prompt))
        if self.generate_error:
            raise self.generate_error
        if self.structured_handler is None:
            raise AssertionError("FakeLLM.structured_handler was not configured")
        return self.structured_handler(instructions, prompt, schema), self._usage(1000, 200)

    async def stream_structured(
        self, *, instructions, prompt, schema, on_text, max_output_tokens=None, chunk_size=9
    ):
        """Feed the scripted answer's JSON to `on_text` in small pieces, like the real API."""
        parsed, usage = await self.generate_structured(
            instructions=instructions, prompt=prompt, schema=schema
        )
        raw = parsed.model_dump_json()
        for start in range(0, len(raw), chunk_size):
            await on_text(raw[start : start + chunk_size])
            if self.stream_error and start > len(raw) // 2:
                raise self.stream_error
        return parsed, usage

    async def generate_text(self, *, instructions, prompt, max_output_tokens=400):
        self.calls.append(("text", prompt))
        if self.generate_error:
            raise self.generate_error
        return self.text_handler(instructions, prompt), self._usage(200, 50)
