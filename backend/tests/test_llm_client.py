import json

import httpx
import pytest
from openai import AsyncOpenAI
from pydantic import BaseModel

from app.config import Settings
from app.llm.client import LLMError, OpenAIService


class Answer(BaseModel):
    text: str


def make_service(handler, **overrides) -> tuple[OpenAIService, list[httpx.Request]]:
    requests: list[httpx.Request] = []

    def recording_handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return handler(request)

    settings = Settings(
        openai_api_key="sk-test",
        chat_model="test-model",
        chat_input_price=1.0,
        chat_output_price=10.0,
        embedding_price=0.5,
        embedding_batch_size=2,
        **overrides,
    )
    client = AsyncOpenAI(
        api_key="sk-test",
        base_url="https://api.test/v1",
        max_retries=1,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(recording_handler)),
    )
    return OpenAIService(settings, client=client), requests


def response_body(text: str, status: str = "completed", input_tokens=100, output_tokens=50):
    return {
        "id": "resp_1",
        "object": "response",
        "created_at": 0,
        "model": "test-model",
        "status": status,
        "output": [
            {
                "type": "message",
                "id": "msg_1",
                "role": "assistant",
                "status": "completed",
                "content": [{"type": "output_text", "text": text, "annotations": []}],
            }
        ],
        "parallel_tool_calls": False,
        "tool_choice": "auto",
        "tools": [],
        "usage": {
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "total_tokens": input_tokens + output_tokens,
            "input_tokens_details": {"cached_tokens": 0},
            "output_tokens_details": {"reasoning_tokens": 0},
        },
    }


async def test_structured_generation_parses_output_and_computes_cost() -> None:
    service, requests = make_service(
        lambda r: httpx.Response(200, json=response_body(json.dumps({"text": "hi"})))
    )
    parsed, usage = await service.generate_structured(
        instructions="be brief", prompt="say hi", schema=Answer
    )
    assert parsed == Answer(text="hi")
    assert (usage.input_tokens, usage.output_tokens) == (100, 50)
    assert usage.cost_usd == pytest.approx((100 * 1.0 + 50 * 10.0) / 1_000_000)

    sent = json.loads(requests[0].content)
    assert sent["model"] == "test-model"
    assert sent["store"] is False
    assert sent["text"]["format"]["type"] == "json_schema"
    assert sent["reasoning"] == {"effort": "low"}


async def test_reasoning_parameter_is_omitted_when_disabled() -> None:
    service, requests = make_service(
        lambda r: httpx.Response(200, json=response_body("ok")), chat_reasoning_effort=""
    )
    await service.generate_text(instructions="x", prompt="y")
    assert "reasoning" not in json.loads(requests[0].content)


async def test_incomplete_structured_output_raises_safe_error() -> None:
    service, _ = make_service(
        lambda r: httpx.Response(200, json=response_body('{"text": "trunc', status="incomplete"))
    )
    with pytest.raises(LLMError) as excinfo:
        await service.generate_structured(instructions="x", prompt="y", schema=Answer)
    assert excinfo.value.user_message == "The language model request failed."


@pytest.mark.parametrize("status", [429, 500, 503])
async def test_transient_errors_are_retried_then_reported_as_unavailable(status: int) -> None:
    service, requests = make_service(
        lambda r: httpx.Response(status, json={"error": {"message": "nope"}})
    )
    with pytest.raises(LLMError) as excinfo:
        await service.generate_text(instructions="x", prompt="y")
    assert excinfo.value.retryable
    assert "temporarily unavailable" in excinfo.value.user_message
    assert len(requests) == 2


async def test_timeout_is_reported_as_unavailable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    service, _ = make_service(handler)
    with pytest.raises(LLMError) as excinfo:
        await service.generate_text(instructions="x", prompt="y")
    assert excinfo.value.retryable


async def test_auth_error_is_not_retried_and_does_not_leak_details() -> None:
    service, requests = make_service(
        lambda r: httpx.Response(401, json={"error": {"message": "Incorrect API key sk-test"}})
    )
    with pytest.raises(LLMError) as excinfo:
        await service.generate_text(instructions="x", prompt="y")
    assert not excinfo.value.retryable
    assert "sk-test" not in excinfo.value.user_message
    assert len(requests) == 1


async def test_embeddings_are_batched_and_ordered() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        inputs = json.loads(request.content)["input"]
        data = [
            {"object": "embedding", "index": i, "embedding": [float(len(text))] * 3}
            for i, text in reversed(list(enumerate(inputs)))
        ]
        return httpx.Response(
            200,
            json={
                "object": "list",
                "data": data,
                "model": "emb",
                "usage": {"prompt_tokens": 10, "total_tokens": 10},
            },
        )

    service, requests = make_service(handler)
    vectors, usage = await service.embed(["a", "bb", "ccc"])
    assert [v[0] for v in vectors] == [1.0, 2.0, 3.0]
    assert len(requests) == 2
    assert json.loads(requests[0].content)["dimensions"] == 1536
    assert usage.input_tokens == 20
    assert usage.cost_usd == pytest.approx(20 * 0.5 / 1_000_000)


async def test_missing_api_key_reports_not_configured() -> None:
    service = OpenAIService(Settings(openai_api_key=""))
    with pytest.raises(LLMError, match="not configured"):
        await service.generate_text(instructions="x", prompt="y")


def moderation_body(flags: list[dict[str, bool]]) -> dict:
    names = ["illicit", "illicit/violent", "self-harm/intent", "sexual/minors", "violence"]
    return {
        "id": "modr_1",
        "model": "omni-moderation-latest",
        "results": [
            {
                "flagged": any(flag.values()),
                "categories": {name: flag.get(name, False) for name in names},
                "category_scores": {name: 0.9 if flag.get(name) else 0.01 for name in names},
                "category_applied_input_types": {name: ["text"] for name in names},
            }
            for flag in flags
        ],
    }


async def test_moderation_returns_flagged_category_names() -> None:
    service, requests = make_service(
        lambda r: httpx.Response(
            200, json=moderation_body([{"illicit": True, "illicit/violent": True}, {}])
        )
    )
    results = await service.moderate(["how are bombs made", "what is a pod"])
    assert results[0].flagged and {"illicit", "illicit/violent"} <= results[0].categories
    assert results[0].scores["illicit/violent"] == pytest.approx(0.9)
    assert not results[1].flagged and not results[1].categories
    sent = json.loads(requests[0].content)
    assert sent["model"] == "omni-moderation-latest"


async def test_moderation_outage_raises_retryable_error() -> None:
    service, _ = make_service(lambda r: httpx.Response(503, json={"error": {"message": "down"}}))
    with pytest.raises(LLMError) as excinfo:
        await service.moderate(["hello"])
    assert excinfo.value.retryable
