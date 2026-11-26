"""Pattern-based detection and redaction of personal and secret identifiers.

Regex detection is a pragmatic baseline: it catches well-formed identifiers (validated
with checksums where they exist) but not names, addresses or free-text personal data.
"""

import re
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass


def _luhn_valid(candidate: str) -> bool:
    digits = [int(d) for d in re.sub(r"\D", "", candidate)]
    if not 13 <= len(digits) <= 19 or len(set(digits)) == 1:
        return False
    total = 0
    for index, digit in enumerate(reversed(digits)):
        if index % 2:
            digit *= 2
            digit -= 9 if digit > 9 else 0
        total += digit
    return total % 10 == 0


def _iban_valid(candidate: str) -> bool:
    compact = candidate.replace(" ", "").upper()
    if not 15 <= len(compact) <= 34:
        return False
    rearranged = compact[4:] + compact[:4]
    numeric = "".join(str(int(ch, 36)) for ch in rearranged)
    return int(numeric) % 97 == 1


def _enough_phone_digits(candidate: str) -> bool:
    return 9 <= len(re.sub(r"\D", "", candidate)) <= 15


@dataclass(frozen=True)
class PiiType:
    name: str
    label: str
    pattern: re.Pattern[str]
    high_risk: bool
    validator: Callable[[str], bool] | None = None


PII_TYPES = [
    PiiType(
        "private_key",
        "PRIVATE KEY",
        re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
        high_risk=True,
    ),
    PiiType(
        "secret",
        "SECRET",
        re.compile(
            r"\b(?:sk|rk)-(?:proj-|live-|test-)?[A-Za-z0-9_-]{20,}"
            r"|\bAKIA[0-9A-Z]{16}\b"
            r"|\bgh[pousr]_[A-Za-z0-9]{30,}\b"
            r"|\bxox[abpr]-[A-Za-z0-9-]{10,}"
        ),
        high_risk=True,
    ),
    PiiType(
        "payment_card",
        "CARD NUMBER",
        re.compile(r"(?<![\d-])(?:\d[ -]?){12,18}\d(?![\d-])"),
        high_risk=True,
        validator=_luhn_valid,
    ),
    PiiType(
        "us_ssn",
        "SSN",
        re.compile(r"\b(?!000|666|9\d\d)\d{3}-(?!00)\d{2}-(?!0000)\d{4}\b"),
        high_risk=True,
    ),
    PiiType(
        "iban",
        "IBAN",
        re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,4})?\b"),
        high_risk=True,
        validator=_iban_valid,
    ),
    PiiType(
        "email",
        "EMAIL",
        re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b"),
        high_risk=False,
    ),
    PiiType(
        "phone",
        "PHONE",
        re.compile(
            r"(?<![\w+])\+\d{1,3}[ .-]?(?:\(\d{1,4}\)[ .-]?)?\d{1,4}(?:[ .-]\d{2,4}){1,4}(?![\w-])"
            r"|(?<!\w)\(\d{3}\)[ .-]?\d{3}[ .-]\d{4}(?![\w-])"
            r"|\b\d{3}[.-]\d{3}[.-]\d{4}\b"
            r"|\b0\d{2,4}[ -]\d{3,4}[ -]\d{3,4}\b"
        ),
        high_risk=False,
        validator=_enough_phone_digits,
    ),
]

HIGH_RISK = frozenset(t.name for t in PII_TYPES if t.high_risk)
ALL_TYPES = frozenset(t.name for t in PII_TYPES)


def _matches(text: str, types: Iterable[PiiType]) -> list[tuple[int, int, PiiType]]:
    spans: list[tuple[int, int, PiiType]] = []
    for pii_type in types:
        for match in pii_type.pattern.finditer(text):
            if pii_type.validator and not pii_type.validator(match.group()):
                continue
            start, end = match.span()
            if any(start < s_end and end > s_start for s_start, s_end, _ in spans):
                continue
            spans.append((start, end, pii_type))
    return sorted(spans, key=lambda span: span[0])


def detect_pii(text: str, kinds: Iterable[str] = ALL_TYPES) -> Counter[str]:
    wanted = set(kinds)
    return Counter(t.name for _, _, t in _matches(text, [t for t in PII_TYPES if t.name in wanted]))


def redact_pii(text: str, kinds: Iterable[str] = HIGH_RISK) -> tuple[str, Counter[str]]:
    """Replace matches with a labelled placeholder; returns the new text and counts by type."""
    wanted = set(kinds)
    spans = _matches(text, [t for t in PII_TYPES if t.name in wanted])
    if not spans:
        return text, Counter()
    parts, last = [], 0
    for start, end, pii_type in spans:
        parts.append(text[last:start])
        parts.append(f"[REDACTED {pii_type.label}]")
        last = end
    parts.append(text[last:])
    return "".join(parts), Counter(t.name for _, _, t in spans)
