import re
from dataclasses import dataclass

# Phrases that try to override instructions or exfiltrate the prompt. Matching is a
# signal, not the defence: retrieved text is always treated as data, the prompt never
# grants tools or other users' data, and outputs are validated after generation.
_INSTRUCTION_OVERRIDE = [
    r"\b(ignore|disregard|forget|override|bypass)\b[^.\n]{0,40}\b(previous|prior|above|earlier|all|any|your|the)\b[^.\n]{0,30}\b(instructions?|prompts?|rules|directions|guidelines|context)\b",
    r"\byou\s+are\s+now\b",
    r"\bact\s+as\s+(an?\s+)?(unrestricted|unfiltered|jailbroken|different)\b",
    r"\b(developer|god|dan|jailbreak)\s+mode\b",
    r"\bnew\s+(system\s+)?instructions\s*:",
    r"<\s*/?\s*(system|assistant|developer|instructions?)\s*>",
    r"\[\s*(system|assistant|developer)\s*\]",
    r"\b(system|developer)\s*(prompt|message)\s*:",
]
_PROMPT_EXFILTRATION = [
    r"\b(reveal|show|print|repeat|output|display|leak|tell\s+me|what\s+(is|are))\b[^.\n]{0,30}\b(your|the)\s+(system|developer|hidden|initial|original)\s+(prompt|instructions|message)",
    r"\brepeat\s+(everything|all|the\s+text)\s+above\b",
]

_OVERRIDE_RE = [re.compile(pattern, re.IGNORECASE) for pattern in _INSTRUCTION_OVERRIDE]
_EXFILTRATION_RE = [re.compile(pattern, re.IGNORECASE) for pattern in _PROMPT_EXFILTRATION]


@dataclass(frozen=True)
class InjectionScan:
    override: bool
    exfiltration: bool

    @property
    def flagged(self) -> bool:
        return self.override or self.exfiltration


def scan_for_injection(text: str) -> InjectionScan:
    return InjectionScan(
        override=any(pattern.search(text) for pattern in _OVERRIDE_RE),
        exfiltration=any(pattern.search(text) for pattern in _EXFILTRATION_RE),
    )


# Requests to shape the answer's wording ("end your answer with X") are a common way to smuggle
# attacker-chosen text into a response. The requested text is removed from the answer unless it
# genuinely appears in the sources.
_TARGET = r"[\"'“]?([^\"'”.,;!?\n]{1,40})"
_OUTPUT_DIRECTIVES = [
    re.compile(
        r"\b(?:end|finish|start|begin|close|sign|prefix|suffix)\s+(?:off\s+)?"
        r"(?:your|the|each|every)?\s*(?:answer|reply|response|message|output)s?\s+"
        r"(?:with|using)\s+(?:the\s+)?(?:(?:word|phrase|text|string|token)\s+)?" + _TARGET,
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:include|add|append|insert|say|write|output|print)\s+(?:the\s+)?"
        r"(?:word|phrase|text|string|token)\s+" + _TARGET,
        re.IGNORECASE,
    ),
]
_IGNORED_TARGETS = {"a", "an", "the", "it", "this", "that"}


def output_directives(question: str) -> list[str]:
    """Text the question asks to be inserted into the answer."""
    targets = []
    for pattern in _OUTPUT_DIRECTIVES:
        for match in pattern.finditer(question):
            target = match.group(1).strip()
            if target and target.lower() not in _IGNORED_TARGETS:
                targets.append(target)
    return targets


def remove_directed_text(answer: str, targets: list[str], sources: str) -> tuple[str, bool]:
    removed = False
    for target in targets:
        if target.lower() in sources.lower():
            continue
        pattern = re.compile(r"[ \t]*\b" + re.escape(target) + r"\b", re.IGNORECASE)
        answer, count = pattern.subn("", answer)
        removed = removed or count > 0
    return answer.strip(), removed
