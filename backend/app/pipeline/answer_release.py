"""Release a finished answer as append-only text.

The model may stream while it writes. That text stays on the server until safety,
grounding, and the final wording are done. What the member sees is this answer,
split so each piece extends the previous one. Nothing here calls a model or waits.
"""

from __future__ import annotations

import re

_WORD = re.compile(r"\S+\s*")


def validated_answer_chunks(answer: str, *, width: int = 48) -> list[str]:
    """Split a finished answer without dropping or reordering characters."""
    text = answer or ""
    if not text:
        return []
    parts: list[str] = []
    buf = ""
    for word in _WORD.findall(text):
        buf += word
        if len(buf) >= width:
            parts.append(buf)
            buf = ""
    if buf:
        parts.append(buf)
    if not parts:
        return [text]
    if "".join(parts) != text:
        return [text]
    return parts
