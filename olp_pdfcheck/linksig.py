"""Links of a block with their position and printed text.

This module is the one place where the links of the text are read: the
paragraph signature ``links`` of :mod:`olp_pdfcheck.segment`, the links of
footnotes and the cross checks all use :func:`merged_links`.  Footnote
calls are left out (they are footnote marks).

One link, one item
    A reference or a citation can be printed as more than one link
    annotation with the same target: a link broken across a line end gets
    one annotation per line (also after a hyphen: "Coro-" / "llary"), and an
    author-year citation "Author (2001)" has one annotation on the author
    and one on the year ("(Author, 2001)" too).  Consecutive annotations
    with the same target count as one link when what is printed between
    them is only white space, brackets, hyphens, a comma or a line break,
    whether they are on the same line or not.  So "Author (2001)" and
    "(Author, 2001)" are one citation each, on one line or across two, and
    a change between the two forms is not a change of citations.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Callable, Dict, Hashable, List, Optional, Sequence, Tuple

from .extract import dest_kind
from .layout import F_LEFT, F_TEXT, F_WIDTH

_WORD_RE = re.compile(r"[^\W\d_][^\W\d_.]*\.?")
#: What may stand between two annotations of one link.
_JOINER_RE = re.compile(r"[\s()\[\],\-\u2010\u00ad]*")


@dataclass
class LinkItem:
    """A link of a block: its token, where it is and the words printed in and before it."""

    value: str
    para: int
    line: int
    frag: int
    inner: str = ""    # text printed inside the link rectangle
    before: str = ""   # last word printed before the link on its line (or the previous line)
    after: str = ""    # first word printed after the link on its line


def _line_at(lines: List[dict], cy: float) -> Optional[dict]:
    for ln in lines:
        if ln["ink_top"] - 1 <= cy <= ln["ink_bottom"] + 1:
            return ln
    return None


def _chars(line: Dict[str, Any]) -> List[Tuple[float, str]]:
    """Every character of a line with the horizontal centre of its share of the fragment."""
    out: List[Tuple[float, str]] = []
    for frag in line["frags"]:
        text = frag[F_TEXT]
        if not text:
            continue
        step = frag[F_WIDTH] / len(text)
        for i, ch in enumerate(text):
            out.append((frag[F_LEFT] + step * (i + 0.5), ch))
    return out


#: A few letters (and a hyphen) that a fragment of the word a link ends or
#: starts in can show outside the link at a line end or a line start:
#: character positions are estimated from the fragment width.
_WORD_PIECE_RE = re.compile(r"[^\W_]{1,3}[-\u2010\u00ad]?")


def _between(prev: Tuple[Dict[str, Any], Dict[str, Any]], cur: Tuple[Dict[str, Any], Dict[str, Any]],
             next_line: Callable[[Dict[str, Any]], Optional[Dict[str, Any]]]) -> Optional[str]:
    """Text printed between two link annotations, or None when they are not on the same or consecutive lines.

    Across a line end, the end of the first line after the first link and
    the start of the next line before the second; a piece of a word glued to
    the link there (see ``_WORD_PIECE_RE``) counts as part of the link.
    """
    (link_a, line_a), (link_b, line_b) = prev, cur
    x1, x0 = link_a["rect"][2], link_b["rect"][0]
    if line_a is line_b:
        return "".join(ch for x, ch in _chars(line_a) if x1 < x < x0)
    if next_line(line_a) is not line_b:
        return None
    chars_a, chars_b = _chars(line_a), _chars(line_b)
    tail = "".join(ch for x, ch in chars_a if x > x1)
    head = "".join(ch for x, ch in chars_b if x < x0)
    last_in = [ch for x, ch in chars_a if x <= x1][-1:]
    first_in = [ch for x, ch in chars_b if x >= x0][:1]
    if last_in and last_in[0].isalnum() and _WORD_PIECE_RE.fullmatch(tail):
        tail = tail[-1] if tail[-1] in "-\u2010\u00ad" else ""
    if first_in and first_in[0].isalnum() and _WORD_PIECE_RE.fullmatch(head):
        head = ""
    return tail + " " + head


def merged_links(links: Sequence[Dict[str, Any]], lines: Sequence[Dict[str, Any]], footnote_kind: str,
                 group: Optional[Callable[[Dict[str, Any]], Hashable]] = None) -> List[Tuple[Dict[str, Any], Dict[str, Any]]]:
    """Links printed on ``lines``, in reading order, with the line of each; one entry per link.

    ``lines`` are in reading order; a link belongs to the line whose ink
    band holds the centre of its rectangle.  Footnote calls are left out.
    Consecutive annotations with the same target are merged as described
    in the module docstring; with ``group``, only annotations whose lines
    fall in the same group (a paragraph) are merged.
    """
    order = {id(ln): i for i, ln in enumerate(lines)}
    by_page: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
    for ln in lines:
        by_page[ln["page"]].append(ln)
    placed = []
    for link in links:
        target = link.get("target")
        if target and dest_kind(target) == footnote_kind:
            continue
        x0, y0, x1, y1 = link["rect"]
        if x1 - x0 < 3 or y1 - y0 < 3:
            continue  # an empty rectangle: nothing is printed in it
        line = _line_at(by_page.get(link["page"], []), (y0 + y1) / 2)
        if line is not None:
            placed.append((order[id(line)], x0, link, line))
    placed.sort(key=lambda t: (t[0], t[1]))

    def next_line(line):
        i = order[id(line)] + 1
        return lines[i] if i < len(lines) else None

    def tall(link, line):
        """A link over a picture or a whole box, not over a run of text."""
        return link["rect"][3] - link["rect"][1] > 2 * (line["ink_bottom"] - line["ink_top"]) + 2

    out: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
    tail: Optional[Tuple[Dict[str, Any], Dict[str, Any]]] = None  # last annotation of the last text link
    for _, _, link, line in placed:
        if tall(link, line):
            out.append((link, line))  # listed, but it does not break a link that goes on around it
            continue
        if tail is not None:
            prev_link, prev_line = tail
            same = (prev_link.get("target"), prev_link.get("uri")) == (link.get("target"), link.get("uri"))
            if same and (group is None or group(prev_line) == group(line)):
                between = _between(tail, (link, line), next_line)
                if between is not None and _JOINER_RE.fullmatch(between):
                    tail = (link, line)  # the first annotation stands for the link
                    continue
        out.append((link, line))
        tail = (link, line)
    return out


def doc_links(doc) -> Dict[str, List[LinkItem]]:
    """Links of every block of a document (block id -> links in reading order)."""
    cached = getattr(doc, "_block_links", None)
    if cached is not None:
        return cached
    from .mathdiff import paragraph_line_indices

    fkind = doc.profile["footnote_dest_kind"]
    block_of: Dict[int, object] = {}
    para_of: Dict[int, int] = {}
    for block in doc.blocks:
        for p_idx, gis in enumerate(paragraph_line_indices(block)):
            for gi in gis:
                block_of[gi] = block
                para_of[gi] = p_idx
    out: Dict[str, List[LinkItem]] = defaultdict(list)
    for link, line in merged_links(doc.links, doc.lines, fkind,
                                   group=lambda ln: (id(block_of.get(ln["gi"])), para_of.get(ln["gi"]))):
        gi = line["gi"]
        block = block_of.get(gi)
        if block is None:
            continue
        token = doc.links_token(link)
        if not token:
            continue
        x0, x1 = link["rect"][0], link["rect"][2]
        inner, before, after, f_idx = [], "", "", 0
        for i, frag in enumerate(line["frags"]):
            cx = frag[F_LEFT] + frag[F_WIDTH] / 2
            if x0 - 1 <= cx <= x1 + 1:
                if not inner:
                    f_idx = i
                inner.append(frag[F_TEXT])
            elif cx < x0:
                words = _WORD_RE.findall(frag[F_TEXT])
                if words:
                    before = words[-1]
            elif not after:
                words = _WORD_RE.findall(frag[F_TEXT])
                if words and frag[F_TEXT].lstrip()[:1].isalpha():
                    after = words[0]
        if not before and gi > 0 and line["frags"] and x0 <= line["left"] + 3:
            prev_words = _WORD_RE.findall(doc.lines[gi - 1]["text"])
            before = prev_words[-1] if prev_words else ""
        out[block.id].append(LinkItem(token, para_of[gi], gi, f_idx, " ".join(inner).strip(), before, after))
    doc._block_links = out
    return out
