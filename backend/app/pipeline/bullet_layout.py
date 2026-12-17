"""The last layout step: every ordinary answer is read as an opening line and bullet points.

The prompt asks the model for bullets. This makes it certain, including for short answers and for text
CURA wrote itself. It only moves whole sentences onto their own lines. No word or number changes.
Urgent messages never come here: they stay plain sentences with the action first.
"""

from __future__ import annotations

import re

_LIST = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+")
_FIXED = re.compile(r"^\s*(?:#{1,6}\s|\||>|```)")
_LABEL = re.compile(r"^\s*\*\*[^*]+\*\*:?\s*$")
_ENDS = re.compile(r"[.!?\u0964][\"'\u201d\u2019)*]*$")
_BREAK = re.compile(r"(?<=[.!?\u0964])([\"'\u201d\u2019)*]*)\s+(?=[\"'\u201c\u2018(*]*[A-Z0-9\u0900-\u0DFF])")
_ABBREVIATION = re.compile(r"(?:\b(?:e\.g|i\.e|etc|vs|approx|Dr|Mr|Mrs|Ms|Prof|St|No)|\b[A-Z])\.$")

# A sentence that opens like this needs the one before it, so the two share a bullet.
_LEANS = re.compile(
    r"^[\"'\u201c\u2018(*]*(?:This|That|These|Those|It|Its|They|Their|He|She|Both|Neither|However|But|So|Also|Instead|Then|"
    r"Because of (?:this|that)|For example|As a result)\b"
)


def _ideas(parts: list[str]) -> list[str]:
    out: list[str] = []
    for part in parts:
        if out and _LEANS.match(part):
            out[-1] += f" {part}"
        else:
            out.append(part)
    return out


def sentences(text: str) -> list[str]:
    out: list[str] = []
    start = 0
    for match in _BREAK.finditer(text):
        end = match.end(1)
        if _ABBREVIATION.search(text[start:match.start(1)]):
            continue
        out.append(text[start:end].strip())
        start = match.end()
    out.append(text[start:].strip())
    return [item for item in out if item]


def as_bullets(text: str) -> str:
    blocks = [block.strip("\n") for block in re.split(r"\n\s*\n", text or "") if block.strip()]
    if not blocks:
        return text
    out: list[str] = []
    opened = False
    for index, block in enumerate(blocks):
        lines = block.split("\n")
        following = blocks[index + 1] if index + 1 < len(blocks) else ""
        leads_a_list = bool(_LIST.match(following)) and (not _ENDS.search(block) or block.rstrip().endswith(":"))
        if any(_LIST.match(line) or _FIXED.match(line) for line in lines) or _LABEL.match(block) or leads_a_list:
            out.append(block)
            opened = opened or not _FIXED.match(block)
            continue
        parts = sentences(" ".join(line.strip() for line in lines))
        if not opened:
            opened = True
            out.append(parts[0])
            parts = parts[1:]
        if parts:
            out.append("\n".join(f"- {idea}" for idea in _ideas(parts)))
    # Bullets that now sit together become one list.
    joined = out[0]
    for before, block in zip(out, out[1:]):
        same_list = before.lstrip().startswith("- ") and block.lstrip().startswith("- ")
        joined += ("\n" if same_list else "\n\n") + block
    return joined
