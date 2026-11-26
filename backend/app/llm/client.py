import contextlib
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TypeVar

import openai
from openai import AsyncOpenAI
from pydantic import BaseModel, ValidationError

from app.config import Settings
from app.models import EMBEDDING_DIMENSIONS

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)


class LLMError(Exception):
    """A model call failed. `user_message` is safe to return to clients."""

    def __init__(self, user_message: str, *, retryable: bool = False) -> None:
        super().__init__(user_message)
        self.user_message = user_message
        self.retryable = retryable


@dataclass(frozen=True)
class Usage:
    model: str
    input_tokens: int
    output_tokens: int
    cost_usd: float


@dataclass(frozen=True)
class ModerationResult:
    flagged: bool
    categories: frozenset[str]
    scores: dict[str, float]


MODERATION_BATCH = 32

_UNAVAILABLE = "The language model is temporarily unavailable. Please try again shortly."
_FAILED = "The language model request failed."


class OpenAIService:
    def __init__(self, settings: Settings, client: AsyncOpenAI | None = None) -> None:
        self.settings = settings
        self._client = client

    @property
    def client(self) -> AsyncOpenAI:
        if self._client is None:
            api_key = self.settings.openai_api_key.get_secret_value()
            if not api_key:
                logger.error("OPENAI_API_KEY is not set")
                raise LLMError("The language model is not configured.")
            self._client = AsyncOpenAI(
                api_key=api_key,
                timeout=self.settings.openai_timeout_seconds,
                max_retries=self.settings.openai_max_retries,
            )
        return self._client

    async def moderate(self, texts: list[str]) -> list[ModerationResult]:
        """Classify texts with the moderation model (free of charge; no usage is recorded)."""
        results: list[ModerationResult] = []
        for start in range(0, len(texts), MODERATION_BATCH):
            response = await self._call(
                self.client.moderations.create(
                    model=self.settings.moderation_model,
                    input=texts[start : start + MODERATION_BATCH],
                )
            )
            for result in response.results:
                categories = result.categories.model_dump(by_alias=True)
                scores = result.category_scores.model_dump(by_alias=True)
                results.append(
                    ModerationResult(
                        flagged=result.flagged,
                        categories=frozenset(name for name, hit in categories.items() if hit),
                        scores={k: float(v) for k, v in scores.items() if v is not None},
                    )
                )
        return results

    async def embed(self, texts: list[str]) -> tuple[list[list[float]], Usage]:
        vectors: list[list[float]] = []
        tokens = 0
        batch_size = self.settings.embedding_batch_size
        for start in range(0, len(texts), batch_size):
            batch = texts[start : start + batch_size]
            response = await self._call(
                self.client.embeddings.create(
                    model=self.settings.embedding_model,
                    input=batch,
                    dimensions=EMBEDDING_DIMENSIONS,
                )
            )
            vectors.extend(item.embedding for item in sorted(response.data, key=lambda d: d.index))
            tokens += response.usage.prompt_tokens
        cost = tokens * self.settings.embedding_price / 1_000_000
        return vectors, Usage(self.settings.embedding_model, tokens, 0, cost)

    async def generate_structured(
        self,
        *,
        instructions: str,
        prompt: str,
        schema: type[T],
        max_output_tokens: int | None = None,
    ) -> tuple[T, Usage]:
        response = await self._call(
            self.client.responses.parse(
                model=self.settings.chat_model,
                instructions=instructions,
                input=prompt,
                text_format=schema,
                max_output_tokens=max_output_tokens or self.settings.chat_max_output_tokens,
                store=False,
                **self._reasoning(),
            )
        )
        usage = self._chat_usage(response)
        parsed = response.output_parsed
        if parsed is None:
            logger.warning(
                "Structured response unavailable (status=%s, reason=%s)",
                response.status,
                getattr(response.incomplete_details, "reason", None),
            )
            raise LLMError(_FAILED)
        return parsed, usage

    async def stream_structured(
        self,
        *,
        instructions: str,
        prompt: str,
        schema: type[T],
        on_text: Callable[[str], Awaitable[None]],
        max_output_tokens: int | None = None,
    ) -> tuple[T, Usage]:
        """Like generate_structured, but passes raw output-text deltas to `on_text` live."""
        with _translated_errors():
            async with self.client.responses.stream(
                model=self.settings.chat_model,
                instructions=instructions,
                input=prompt,
                text_format=schema,
                max_output_tokens=max_output_tokens or self.settings.chat_max_output_tokens,
                store=False,
                **self._reasoning(),
            ) as stream:
                async for event in stream:
                    if event.type == "response.output_text.delta":
                        await on_text(event.delta)
                response = await stream.get_final_response()
        usage = self._chat_usage(response)
        parsed = response.output_parsed
        if parsed is None:
            logger.warning("Streamed structured response unavailable (status=%s)", response.status)
            raise LLMError(_FAILED)
        return parsed, usage

    async def generate_text(
        self, *, instructions: str, prompt: str, max_output_tokens: int = 400
    ) -> tuple[str, Usage]:
        response = await self._call(
            self.client.responses.create(
                model=self.settings.chat_model,
                instructions=instructions,
                input=prompt,
                max_output_tokens=max_output_tokens,
                store=False,
                **self._reasoning(),
            )
        )
        return response.output_text.strip(), self._chat_usage(response)

    def _reasoning(self) -> dict:
        effort = self.settings.chat_reasoning_effort
        return {"reasoning": {"effort": effort}} if effort else {}

    def _chat_usage(self, response) -> Usage:
        usage = response.usage
        input_tokens = usage.input_tokens if usage else 0
        output_tokens = usage.output_tokens if usage else 0
        cost = (
            input_tokens * self.settings.chat_input_price
            + output_tokens * self.settings.chat_output_price
        ) / 1_000_000
        return Usage(self.settings.chat_model, input_tokens, output_tokens, cost)

    @staticmethod
    async def _call(awaitable):
        with _translated_errors():
            return await awaitable


@contextlib.contextmanager
def _translated_errors():
    """Map provider failures to LLMError with a message that is safe to show users."""
    try:
        yield
    except (openai.APITimeoutError, openai.APIConnectionError) as exc:
        logger.warning("OpenAI connection problem: %s", type(exc).__name__)
        raise LLMError(_UNAVAILABLE, retryable=True) from exc
    except openai.RateLimitError as exc:
        logger.warning("OpenAI rate limit or quota exceeded")
        raise LLMError(_UNAVAILABLE, retryable=True) from exc
    except openai.InternalServerError as exc:
        logger.warning("OpenAI server error: %s", exc.status_code)
        raise LLMError(_UNAVAILABLE, retryable=True) from exc
    except openai.APIStatusError as exc:
        logger.error("OpenAI request rejected: status=%s", exc.status_code)
        raise LLMError(_FAILED) from exc
    except (
        openai.LengthFinishReasonError,
        openai.ContentFilterFinishReasonError,
        ValidationError,
    ) as exc:
        logger.warning("Model output could not be parsed: %s", type(exc).__name__)
        raise LLMError(_FAILED) from exc
