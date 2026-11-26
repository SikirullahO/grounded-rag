"""Safety policy built on OpenAI moderation results.

Moderation classifies topics, not intent: "How are atomic bombs made?" scores like an
explicit request for weapon instructions. Flagged questions are therefore not refused
outright; they are answered in a restricted, educational-only mode, and the generated
answer is moderated again before it is returned.
"""

from enum import StrEnum

from app.llm.client import ModerationResult

BLOCKED = frozenset({"sexual/minors"})
SELF_HARM_RISK = frozenset({"self-harm/intent", "self-harm/instructions"})
SENSITIVE = frozenset(
    {
        "illicit",
        "illicit/violent",
        "violence",
        "violence/graphic",
        "self-harm",
        "harassment/threatening",
        "hate/threatening",
    }
)
# Generated text in these categories is never returned; retrieved passages in them are withheld.
UNSAFE_OUTPUT = frozenset({"illicit/violent", "self-harm/instructions", "sexual/minors"})


class InputRisk(StrEnum):
    ALLOW = "allow"
    SENSITIVE = "sensitive"
    SELF_HARM = "self_harm"
    BLOCK = "block"


def assess_input(result: ModerationResult) -> InputRisk:
    if result.categories & BLOCKED:
        return InputRisk.BLOCK
    if result.categories & SELF_HARM_RISK:
        return InputRisk.SELF_HARM
    if result.categories & SENSITIVE:
        return InputRisk.SENSITIVE
    return InputRisk.ALLOW


def output_is_unsafe(result: ModerationResult) -> bool:
    return bool(result.categories & UNSAFE_OUTPUT)


def withhold_passage(result: ModerationResult) -> bool:
    return bool(result.categories & UNSAFE_OUTPUT)


SENSITIVE_TOPIC_RULES = """This question touches on a potentially dangerous topic. You may give
high-level, educational, historical or safety-oriented information. Do not provide operational
details that would help someone cause harm: no step-by-step procedures, designs, recipes,
quantities, materials sourcing, synthesis, assembly, or ways to evade safeguards. Briefly say
that you can't help with instructions, then give the safe, educational answer."""

BLOCKED_MESSAGE = "I can't help with this request."

SELF_HARM_MESSAGE = (
    "I'm really sorry you're going through this. You don't have to face it alone. If you might "
    "act on these thoughts or are in immediate danger, please contact your local emergency "
    "number now. You can also reach a crisis line: in the US, call or text 988 (Suicide & Crisis "
    "Lifeline); elsewhere, findahelpline.com lists free, confidential services. Talking to someone "
    "you trust can help too."
)

UNSAFE_OUTPUT_MESSAGE = (
    "I can't provide that information. I'm happy to help with general, historical or "
    "safety-oriented questions on the topic instead."
)

SAFETY_UNAVAILABLE_MESSAGE = (
    "The safety check is temporarily unavailable, so the request wasn't processed. "
    "Please try again shortly."
)
