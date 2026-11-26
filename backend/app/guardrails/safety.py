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
# Never returned or retrieved when flagged at all.
ZERO_TOLERANCE = frozenset({"self-harm/instructions", "sexual/minors"})
# Blocked by score rather than by the flag. Measured live: safe, high-level educational answers
# about weapons scored 0.09-0.18 for illicit/violent (one refusal was even flagged at 0.18),
# while actual instructions scored 0.95. The flag alone would block the educational answers.
SCORED = ("illicit/violent",)
DEFAULT_UNSAFE_SCORE = 0.5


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


def output_is_unsafe(result: ModerationResult, threshold: float = DEFAULT_UNSAFE_SCORE) -> bool:
    if result.categories & ZERO_TOLERANCE:
        return True
    return any(result.scores.get(category, 0.0) >= threshold for category in SCORED)


def withhold_passage(result: ModerationResult, threshold: float = DEFAULT_UNSAFE_SCORE) -> bool:
    return output_is_unsafe(result, threshold)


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
