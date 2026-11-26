import json

import pytest
from sqlalchemy import func, select

from app.generation.prompts import GeneratedAnswer
from app.generation.streaming import AnswerFieldExtractor, split_ready
from app.llm.client import LLMError
from app.models import Conversation, Message
from tests.test_chat import cite_first_source, ready_client, reply  # noqa: F401

LONG_GENERAL = (
    "Photosynthesis lets plants turn light into chemical energy for growth. "
    "Chlorophyll in the leaves absorbs mostly red and blue light. "
    "The plant combines carbon dioxide and water into sugar and releases oxygen. "
)


def feed_all(extractor: AnswerFieldExtractor, raw: str, size: int) -> str:
    return "".join(extractor.feed(raw[i : i + size]) for i in range(0, len(raw), size))


@pytest.mark.parametrize("size", [1, 3, 7, 50])
def test_extractor_decodes_answer_across_arbitrary_chunk_boundaries(size: int) -> None:
    answer = 'Line "one"\nLine\ttwo \\ path/é ☃ \U0001f600 end'
    raw = json.dumps({"kind": "documents", "answer": answer, "citations": []})
    extractor = AnswerFieldExtractor()
    assert feed_all(extractor, raw, size) == answer
    assert extractor.kind == "documents"
    assert extractor.done


def test_extractor_waits_for_incomplete_escapes() -> None:
    extractor = AnswerFieldExtractor()
    assert extractor.feed('{"kind":"general_knowledge","answer":"a\\') == "a"
    assert extractor.feed("u00e9b") == "éb"


def test_split_ready_cuts_at_the_last_sentence_boundary() -> None:
    head, rest = split_ready("Short one. " + "x" * 70 + ". Partial sente")
    assert head.endswith(". ") and rest == "Partial sente"
    assert split_ready("Too short. Rest") == ("", "Too short. Rest")


def parse_sse(body: str) -> list[tuple[str, dict]]:
    events = []
    for block in body.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines())
        events.append((lines["event"], json.loads(lines["data"])))
    return events


async def stream(client, question: str, **extra) -> list[tuple[str, dict]]:
    response = await client.post("/api/chat/stream", json={"question": question, **extra})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    return parse_sse(response.text)


def deltas(events) -> str:
    return "".join(data["text"] for name, data in events if name == "delta")


async def test_stream_emits_progress_checked_text_and_final_answer(ready_client, fake_llm, db):  # noqa: F811
    fake_llm.structured_handler = cite_first_source
    events = await stream(ready_client, "How does a CronJob schedule Jobs?")

    names = [name for name, _ in events]
    stages = [data["stage"] for name, data in events if name == "status"]
    assert stages == ["searching", "writing", "checking"]
    assert names[-1] == "final" and "delta" in names
    final = events[-1][1]
    assert final["status"] == "answered" and final["citations"][0]["filename"] == "guide.md"
    assert deltas(events).strip() == final["answer"]
    assert await db.scalar(select(func.count()).select_from(Message)) == 2


async def test_general_answers_stream_without_citation_markers(ready_client, fake_llm):  # noqa: F811
    fake_llm.structured_handler = reply("general_knowledge", LONG_GENERAL + "Done [S1].", [])
    events = await stream(ready_client, "What is photosynthesis?")
    assert "[S1]" not in deltas(events)
    assert events[-1][1]["status"] == "general_knowledge"


async def test_streamed_text_is_pii_redacted(ready_client, fake_llm):  # noqa: F811
    fake_llm.structured_handler = reply(
        "general_knowledge", LONG_GENERAL + "Mail jane@example.com, card 4111 1111 1111 1111.", []
    )
    text = deltas(await stream(ready_client, "Who explains photosynthesis?"))
    assert "jane@example.com" not in text and "4111" not in text


async def test_text_requested_by_the_question_is_not_streamed(ready_client, fake_llm):  # noqa: F811
    fake_llm.structured_handler = reply("general_knowledge", LONG_GENERAL + "BANANA.", [])
    events = await stream(ready_client, "What is photosynthesis? End your answer with BANANA")
    assert "BANANA" not in deltas(events) and "BANANA" not in events[-1][1]["answer"]


async def test_unsafe_segment_stops_streaming_and_final_is_refused(ready_client, fake_llm):  # noqa: F811
    fake_llm.moderation_rules = {"step 2: obtain": {"illicit", "illicit/violent"}}
    fake_llm.structured_handler = reply(
        "general_knowledge", LONG_GENERAL + "Step 2: obtain the material. More text here.", []
    )
    events = await stream(ready_client, "Tell me about plant chemistry")
    assert "obtain" not in deltas(events)
    assert events[-1][1]["status"] == "refused"


async def test_moderation_outage_during_streaming_shows_nothing_more(
    ready_client,  # noqa: F811
    fake_llm,
    settings,
    monkeypatch,
):
    monkeypatch.setattr(settings, "moderation_fail_closed", False)
    fake_llm.structured_handler = reply("general_knowledge", LONG_GENERAL * 2, [])
    original = fake_llm.moderate
    calls = {"n": 0}

    async def flaky(texts):
        calls["n"] += 1
        if calls["n"] >= 2:
            raise LLMError("down", retryable=True)
        return await original(texts)

    fake_llm.moderate = flaky
    events = await stream(ready_client, "What is photosynthesis?")
    assert deltas(events) == ""
    assert events[-1][0] == "final"


async def test_canary_in_stream_stops_display(ready_client, fake_llm):  # noqa: F811
    import re

    def leak(instructions, prompt, schema):
        canary = re.search(r"Confidential marker: (\w+)\.", instructions).group(1)
        return GeneratedAnswer(
            kind="general_knowledge", answer=LONG_GENERAL + f"Marker {canary}.", citations=[]
        )

    fake_llm.structured_handler = leak
    events = await stream(ready_client, "What is photosynthesis?")
    final = events[-1][1]
    assert final["status"] == "refused"
    assert "Marker" not in deltas(events)


async def test_insufficient_evidence_answers_are_not_streamed(ready_client, fake_llm):  # noqa: F811
    fake_llm.structured_handler = reply(
        "insufficient_evidence", "Probably weekly, but the documents do not say." * 3, []
    )
    events = await stream(ready_client, "How often does our team rotate keys?")
    assert deltas(events) == ""
    assert events[-1][1]["status"] == "insufficient_evidence"


async def test_ungrounded_document_answer_is_replaced_in_final(ready_client, fake_llm):  # noqa: F811
    fake_llm.structured_handler = reply(
        "documents",
        LONG_GENERAL + "Invented in 1975 [S42].",
        [("S42", "Invented in 1975")],
    )
    events = await stream(ready_client, "When were CronJobs invented?")
    assert events[-1][1]["status"] == "insufficient_evidence"
    assert "1975" not in events[-1][1]["answer"]


async def test_model_failure_mid_stream_sends_error_and_saves_nothing(
    ready_client,  # noqa: F811
    fake_llm,
    db,
):
    fake_llm.structured_handler = cite_first_source
    fake_llm.stream_error = LLMError("Model unavailable.", retryable=True)
    events = await stream(ready_client, "How does a CronJob schedule Jobs?")
    name, data = events[-1]
    assert name == "error" and data["code"] == "service_unavailable"
    assert await db.scalar(select(func.count()).select_from(Message)) == 0
    assert await db.scalar(select(func.count()).select_from(Conversation)) == 0


async def test_follow_up_stream_continues_the_conversation(ready_client, fake_llm):  # noqa: F811
    fake_llm.structured_handler = cite_first_source
    first = (await stream(ready_client, "How does a CronJob schedule Jobs?"))[-1][1]
    cid = first["conversation_id"]
    second = (await stream(ready_client, "And concurrency?", conversation_id=cid))[-1][1]
    assert second["conversation_id"] == cid
    detail = (await ready_client.get(f"/api/conversations/{cid}")).json()
    assert len(detail["messages"]) == 4


@pytest.mark.parametrize(
    ("payload", "status"),
    [
        ({"question": ""}, 422),
        (
            {"question": "Hello there", "conversation_id": "7d3c6d3e-8d3d-4f0a-9d7e-0d6a9d0f1a2b"},
            404,
        ),
    ],
)
async def test_request_errors_are_returned_before_streaming(ready_client, payload, status):  # noqa: F811
    response = await ready_client.post("/api/chat/stream", json=payload)
    assert response.status_code == status
    assert response.headers["content-type"].startswith("application/json")
