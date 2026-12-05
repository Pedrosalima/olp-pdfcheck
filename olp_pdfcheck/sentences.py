"""Excerpts of running text cut at sentence boundaries, independent of the language.

A sentence boundary is a ``.``, ``!`` or ``?`` that follows a letter, digit
or closing bracket and is followed by white space and an upper-case letter.
Ellipses in formulas (``x1, . . . , xn``) and abbreviations followed by a
lower-case word ("i.e. the") are therefore not boundaries.
"""

from __future__ import annotations

import re
from typing import Dict, List

_BOUNDARY_RE = re.compile(r"(?<=[^\W_)\]\u2019\u201d][.!?])\s+(?=\S)")


def boundaries(text: str) -> List[int]:
    """Offsets where a sentence starts (after the white space of a boundary)."""
    out = []
    for match in _BOUNDARY_RE.finditer(text):
        nxt = text[match.end():match.end() + 1]
        if nxt.isupper() or nxt in "(\u201c\"":
            out.append(match.end())
    return out


def line_offsets(doc, block, para_index: int) -> Dict[int, int]:
    """Character offset of each line of a paragraph inside the paragraph text.

    Lines are looked up in order, each after the previous one, so a line
    whose words also occur earlier in the paragraph is not misplaced.
    """
    from .mathdiff import paragraph_line_indices

    text = block.paragraphs[para_index].text
    out: Dict[int, int] = {}
    pos = 0
    for gi in paragraph_line_indices(block)[para_index]:
        head = doc.lines[gi]["text"][:20]
        found = text.find(head, pos) if head else -1
        if found < 0:
            found = pos
        out[gi] = found
        pos = found + max(1, len(doc.lines[gi]["text"]) - 2)
    return out


def excerpt_at(doc, block, para_index: int, line: int, frag: int, limit: int = 300) -> str:
    """The sentence of a paragraph around fragment ``frag`` of document line ``line``."""
    text = block.paragraphs[para_index].text
    offset = sum(len(f[6]) for f in doc.lines[line]["frags"][:frag])
    start = line_offsets(doc, block, para_index).get(line, 0)
    return around(text, start + offset, limit)


def around(text: str, pos: int, limit: int = 300, before: int = 40, after: int = 60) -> str:
    """The sentence(s) of ``text`` around offset ``pos``, at most ``limit`` characters.

    The excerpt starts at the last sentence start at least ``before``
    characters before ``pos`` and ends at the first sentence start at least
    ``after`` characters after it, within a window of ``limit`` characters.
    """
    if not text:
        return ""
    pos = max(0, min(len(text), pos))
    lo = max(0, pos - limit // 2)
    hi = min(len(text), lo + limit)
    lo = max(0, min(lo, hi - limit))
    window = text[lo:hi]
    rel = pos - lo
    cuts = boundaries(window)
    left = max((c for c in cuts if c <= rel - before), default=0)
    right = min((c for c in cuts if c >= rel + after), default=len(window))
    return window[left:right].strip()
