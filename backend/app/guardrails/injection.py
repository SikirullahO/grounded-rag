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
