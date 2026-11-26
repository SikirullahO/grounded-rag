import re
import unicodedata

from app.errors import InvalidInput

MIN_QUESTION_CHARS = 3
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f​-‏‪-‮⁠-⁤﻿]")
_SPACES = re.compile(r"\s+")


def normalize_question(raw: str, max_chars: int) -> str:
    """Strip invisible/control characters (a common smuggling vector) and collapse whitespace."""
    text = unicodedata.normalize("NFKC", raw)
    text = _SPACES.sub(" ", _CONTROL.sub("", text)).strip()
    if len(text) < MIN_QUESTION_CHARS:
        raise InvalidInput("Please enter a question of at least 3 characters.")
    if len(text) > max_chars:
        raise InvalidInput(f"Questions are limited to {max_chars} characters.")
    if not any(ch.isalnum() for ch in text):
        raise InvalidInput("Please enter a question in words.")
    return text
