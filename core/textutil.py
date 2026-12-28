"""Small text helpers shared by the parts that put user-written text into model prompts."""
from __future__ import annotations

import math
import re
import unicodedata

# C0/C1 control characters and the Unicode line/paragraph separators. Newlines and tabs are
# handled separately because multi-line messages are meaningful.
_CONTROL = re.compile(r'[\x00-\x08\x0b-\x1f\x7f-\x9f\u2028\u2029]')
_BLANK_RUNS = re.compile(r'\n{3,}')
_SPACE_RUNS = re.compile(r'[ \t]+')

ELLIPSIS = '\u2026'


def normalise_text(value, max_chars: int | None = None, *, single_line: bool = True) -> str:
    """Tidy text for a prompt: NFKC, no control characters, collapsed whitespace, bounded.

    ``single_line`` folds every run of whitespace (newlines included) into one space, which is
    what short facts and labels need. With ``single_line=False`` line breaks survive (message
    history) but runs of blank lines and spaces are collapsed.
    """
    text = unicodedata.normalize('NFKC', '' if value is None else str(value))
    text = text.replace('\r\n', '\n').replace('\r', '\n')
    if single_line:
        text = _CONTROL.sub(' ', text)
        text = ' '.join(text.split())
    else:
        text = _CONTROL.sub(' ', text.replace('\t', ' '))
        text = '\n'.join(_SPACE_RUNS.sub(' ', line).strip() for line in text.split('\n'))
        text = _BLANK_RUNS.sub('\n\n', text).strip()
    return truncate(text, max_chars)


def truncate(text: str, max_chars: int | None) -> str:
    if max_chars is None or len(text) <= max_chars:
        return text
    return text[: max(0, max_chars - 1)].rstrip() + ELLIPSIS


def estimate_tokens(text: str) -> int:
    """A deliberately pessimistic token estimate (no tokenizer dependency).

    About 3.5 characters per token for ASCII and two tokens per other character (accented
    letters, non-Latin scripts and emoji all cost more than English). The budgets built on
    it sit far below the model's context window, so being a little high only costs a few
    messages of context, never a failed request.
    """
    if not text:
        return 0
    ascii_chars = sum(1 for ch in text if ord(ch) < 128)
    other = len(text) - ascii_chars
    return max(1, math.ceil(ascii_chars / 3.5) + 2 * other)
