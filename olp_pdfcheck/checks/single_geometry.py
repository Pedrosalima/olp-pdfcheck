"""Checks on one PDF by geometry: lines, headings and running heads outside the text box.

The text box is measured on the PDF itself (see the segmenter's margins):
the most common left edge of body lines on odd and on even pages, and the
most common width of full lines.  A line *overflows* when its right edge is
more than a threshold (points) beyond the box.  Punctuation at the end of a
line may hang into the margin on purpose (character protrusion), so the
width of trailing punctuation is not counted.

``overfull-line``
    a body or footnote line beyond the right edge (or before the left edge)
    of the box (``overfull_line_pt``); one object that sticks out of
    several consecutive lines (a tall brace) gives one finding;
``heading-overflow``
    a heading line (part, chapter, section title) beyond the box
    (``heading_overflow_pt``);
``running-head-overflow``
    a running head or foot beyond the box, or whose pieces overlap or come
    closer than ``running_head_gap_pt`` (the page number running into the
    title);
``toc-overflow``
    a line of the table of contents whose title runs into its page number,
    or whose entry number runs into its title (``toc_gap_pt``);
``stranded-heading``
    a section heading that is the last body line of its page, below text
    of that page (a heading alone on its page is a title page).
"""

from __future__ import annotations

import re
from typing import Iterable, List, Optional, Set

from ..layout import F_FONT, F_HEIGHT, F_LEFT, F_TEXT, F_TOP, F_WIDTH
from ..segment import letters_only
from ..singlescan import PROTRUDING, find, index
from . import check

_PAGE_NUMBER_RE = re.compile(r"(?:\d{1,4}|[ivxlcdm]{1,8})$")
_ENTRY_NUMBER_RE = re.compile(r"^(?:[A-Z]|\d+|[IVXLC]+)(?:\.\d+)*")
#: A part number in Roman numerals run into a capitalised title ("XVIIIHistory").
_ROMAN_INTO_TITLE_RE = re.compile("^[IVXLC]+(?=[A-Z\u00c0-\u00de][a-z\u00df-\u00ff])")
_LEADER_RE = re.compile(r"^[.\s\u00b7]+")


def _visible(line) -> List[list]:
    return [f for f in line["frags"] if f[F_TEXT].strip()]


def effective_right(line) -> float:
    """Right edge of a line without the trailing punctuation that may protrude."""
    frags = _visible(line)
    if not frags:
        return line["right"]
    last = max(frags, key=lambda f: f[F_LEFT] + f[F_WIDTH])
    text = last[F_TEXT].rstrip()
    n = 0
    while n < min(2, len(text)) and text[len(text) - 1 - n] in PROTRUDING:
        n += 1
    per_char = last[F_WIDTH] / max(1, len(last[F_TEXT]))
    return last[F_LEFT] + last[F_WIDTH] - n * per_char


def effective_left(line) -> float:
    """Left edge of a line without leading punctuation that may protrude."""
    frags = _visible(line)
    if not frags:
        return line["left"]
    first = min(frags, key=lambda f: f[F_LEFT])
    text = first[F_TEXT]
    stripped = text.lstrip()
    n = 0
    while n < min(2, len(stripped)) and stripped[n] in PROTRUDING:
        n += 1
    per_char = first[F_WIDTH] / max(1, len(text))
    return first[F_LEFT] + (len(text) - len(stripped) + n) * per_char


def toc_blocks(doc) -> List:
    """Blocks whose title is one of the language file's words for the table of contents."""
    words = {letters_only(w) for w in doc.lang.get("words", {}).get("contents", []) if w}
    return [b for b in doc.blocks if b.title and letters_only(b.title) in words]


def toc_lines(doc) -> Set[int]:
    out: Set[int] = set()
    for block in toc_blocks(doc):
        out.update(block.lines)
    return out


def heading_line_set(idx) -> Set[int]:
    out: Set[int] = set()
    for block in idx.doc.blocks:
        out.update(idx.heading_lines(block))
    return out


def _outside_pieces(line, side: str, edge: float, limit: float) -> List[tuple]:
    """Left, top, bottom and font of the visible fragments of a line outside the box on ``side``."""
    out = []
    for f in _visible(line):
        if (side == "right" and f[F_LEFT] + f[F_WIDTH] - edge > limit) or (side == "left" and edge - f[F_LEFT] > limit):
            out.append((f[F_LEFT], f[F_TOP], f[F_TOP] + f[F_HEIGHT], f[F_FONT]))
    return out


def _same_object(above: List[tuple], below: List[tuple], max_gap: float) -> bool:
    """True when a fragment outside the box on one line continues one on the line above.

    A tall object built from pieces stacked line by line (a big brace)
    sticks out of every line it crosses: same horizontal position, same
    font, and pieces less than ``max_gap`` (a line pitch) apart vertically
    (the reported height of a piece is often smaller than the glyph).
    """
    return any(fa == fb and abs(xa - xb) <= 1.0 and tb - ba <= max_gap
               for xa, _, ba, fa in above for xb, tb, _, fb in below)


@check("overfull-line", analysis="A", scope="single", types=["overfull-line"])
def overfull_line(ctx):
    """A body or footnote line that runs out of the text box.

    Consecutive lines of a page that stick out because of one object
    crossing them (a fragment outside the box at the same position and in
    the same font on each line) give one finding, with ``lines:N`` in the
    detail and the largest excess.
    """
    doc = ctx.doc
    idx = index(doc)
    limit = float(ctx.threshold("overfull_line_pt", 1.5))
    pitch = float(doc.layout.get("pitch") or 12.0)
    skip = toc_lines(doc) | heading_line_set(idx)
    gi_of = {id(ln): gi for gi, ln in enumerate(doc.lines)}
    for page in doc.pages:
        left_edge, right_edge = idx.text_box(page["number"])
        group = None  # [block, side, amount, first line, line count, last line position, pieces]
        for pos, ln in enumerate(page["lines"]):
            if ln["role"] not in ("body", "footnote"):
                continue
            gi = gi_of.get(id(ln))
            if gi is not None and gi in skip:
                continue
            block = idx.block_of_page_line(page["number"], ln)
            if block is not None and block.kind == "front":
                continue  # title pages are not set in the text box
            over = effective_right(ln) - right_edge
            under = left_edge - effective_left(ln)
            if over <= limit and under <= limit:
                continue
            side = "right" if over > limit else "left"
            amount = over if side == "right" else under
            pieces = _outside_pieces(ln, side, right_edge if side == "right" else left_edge, limit)
            if (group is not None and group[1] == side and group[5] == pos - 1
                    and _same_object(group[6], pieces, pitch)):
                group[2] = max(group[2], amount)
                group[4] += 1
                group[5] = pos
                group[6] = pieces
                continue
            if group is not None:
                yield _overfull_finding(ctx, page, group)
            group = [block, side, amount, ln, 1, pos, pieces]
        if group is not None:
            yield _overfull_finding(ctx, page, group)


def _overfull_finding(ctx, page, group):
    block, side, amount, first, count, _, _ = group
    detail = f"{side}:+{amount:.1f}pt role:{first['role']}"
    if count > 1:
        detail += f" lines:{count}"
    return find(ctx, "overfull-line", block=block, page=page["number"], text=first["text"], detail=detail)


@check("heading-overflow", analysis="A", scope="single", types=["heading-overflow"])
def heading_overflow(ctx):
    """A part, chapter or section heading that runs out of the text box."""
    doc = ctx.doc
    idx = index(doc)
    limit = float(ctx.threshold("heading_overflow_pt", 1.5))
    for block in doc.blocks:
        for gi in idx.heading_lines(block):
            ln = doc.lines[gi]
            left_edge, right_edge = idx.text_box(ln["page"])
            over = ln["right"] - right_edge
            under = left_edge - ln["left"]
            if over > limit or under > limit:
                side, amount = ("right", over) if over > limit else ("left", under)
                yield find(ctx, "heading-overflow", block=block, page=ln["page"], text=ln["text"],
                           detail=f"{side}:+{amount:.1f}pt kind:{block.kind}")


#: Accents that a font may draw as a glyph of their own over the next letter.
_ACCENT_GLYPHS = "\u00a8\u00b4\u02c6\u02dc\u02c7\u02d8\u02da\u02dd\u00b8\u02db\u02d9\u00af`"


def _overlaps(frags: List[list], min_gap: float, page_label: Optional[str]) -> Optional[str]:
    """Describe the first problem between neighbouring pieces of a running head.

    Pieces overlap when one starts before the previous one ends (an accent
    glyph drawn over the next letter is not an overlap).  The printed page
    number (``page_label``) must also keep ``min_gap`` from its neighbour.
    """
    frags = sorted(frags, key=lambda f: f[F_LEFT])
    for a, b in zip(frags, frags[1:]):
        ta, tb = a[F_TEXT].strip(), b[F_TEXT].strip()
        gap = b[F_LEFT] - (a[F_LEFT] + a[F_WIDTH])
        if ta[-1:] in _ACCENT_GLYPHS or tb[:1] in _ACCENT_GLYPHS:
            continue
        number = page_label is not None and (
            (ta == page_label and a is frags[0]) or (tb == page_label and b is frags[-1]))
        if number and gap < min_gap:
            return f"page-number-gap:{gap:.1f}pt between {ta[-20:]!r} and {tb[:20]!r}"
        if gap < -0.5:
            return f"overlap:{-gap:.1f}pt between {ta[-20:]!r} and {tb[:20]!r}"
    return None


@check("running-head-overflow", analysis="A", scope="single", types=["running-head-overflow"])
def running_head_overflow(ctx):
    """A running head or foot out of the text box, or running into the page number."""
    doc = ctx.doc
    idx = index(doc)
    limit = float(ctx.threshold("running_head_overflow_pt", 1.5))
    min_gap = float(ctx.threshold("running_head_gap_pt", 3.0))
    for page in doc.pages:
        left_edge, right_edge = idx.text_box(page["number"])
        for ln in page["lines"]:
            if ln["role"] not in ("header", "footer"):
                continue
            problems = []
            if ln["right"] - right_edge > limit:
                problems.append(f"right:+{ln['right'] - right_edge:.1f}pt")
            if left_edge - ln["left"] > limit:
                problems.append(f"left:+{left_edge - ln['left']:.1f}pt")
            touch = _overlaps(_visible(ln), min_gap, doc.page_labels.get(page["number"]))
            if touch:
                problems.append(touch)
            if problems:
                yield find(ctx, "running-head-overflow", block=idx.block_at_page(page["number"]),
                           page=page["number"], text=ln["text"],
                           detail=" ".join(problems) + f" role:{ln['role']}")


def _toc_problem(line, size: float, min_gap: float) -> Optional[str]:
    """Why a table-of-contents line is broken: title into page number, or entry number into title."""
    frags = sorted(_visible(line), key=lambda f: f[F_LEFT])
    if not frags:
        return None
    text = line["text"]
    m = re.search(r"(\S+)$", text)
    tail = m.group(1) if m else ""
    if _PAGE_NUMBER_RE.fullmatch(tail) and len(text) > len(tail):
        before = text[: len(text) - len(tail)]
        if not before[-1:].isspace() and before[-1:] not in (".", "\u00b7"):
            return f"title-into-page-number:{before[-15:].strip()}|{tail}"
        # separate pieces: the piece before the number must end before it starts
        last = frags[-1]
        if len(frags) >= 2 and _PAGE_NUMBER_RE.fullmatch(last[F_TEXT].strip()):
            prev = frags[-2]
            if not _LEADER_RE.fullmatch(prev[F_TEXT]):
                gap = last[F_LEFT] - (prev[F_LEFT] + prev[F_WIDTH])
                if gap < min_gap:
                    return f"title-into-page-number:gap:{gap:.1f}pt"
    head = _ENTRY_NUMBER_RE.match(text)
    if head and head.end() < len(text) and text[head.end()].isalpha() and head.group(0)[-1:].isdigit():
        return f"number-into-title:{text[:head.end() + 10]}"
    roman = _ROMAN_INTO_TITLE_RE.match(text)
    if roman:
        return f"number-into-title:{text[:roman.end() + 10]}"
    if len(frags) >= 2 and _ENTRY_NUMBER_RE.fullmatch(frags[0][F_TEXT].strip()):
        gap = frags[1][F_LEFT] - (frags[0][F_LEFT] + frags[0][F_WIDTH])
        if gap < min_gap:
            return f"number-into-title:gap:{gap:.1f}pt"
    return None


@check("toc-overflow", analysis="A", scope="single", types=["toc-overflow"])
def toc_overflow(ctx):
    """A table-of-contents line whose title runs into its page number (or its number into the title)."""
    doc = ctx.doc
    idx = index(doc)
    min_gap = float(ctx.threshold("toc_gap_pt", 1.0))
    size = float(doc.layout.get("body_size") or 10.0)
    limit = float(ctx.threshold("overfull_line_pt", 1.5))
    for block in toc_blocks(doc):
        for gi in block.lines:
            ln = doc.lines[gi]
            if gi in idx.heading_lines(block):
                continue
            why = _toc_problem(ln, size, min_gap)
            _, right_edge = idx.text_box(ln["page"])
            if why is None and ln["right"] - right_edge > limit:
                why = f"page-number-beyond-margin:+{ln['right'] - right_edge:.1f}pt"
            if why:
                yield find(ctx, "toc-overflow", block=block, page=ln["page"], text=ln["text"], detail=why)


@check("stranded-heading", analysis="A", scope="single", types=["stranded-heading"])
def stranded_heading(ctx):
    """A section heading printed as the last body line of its page."""
    doc = ctx.doc
    idx = index(doc)
    kinds = {k for k, v in doc.profile.get("kind_styles", {}).items() if v in ("section", "title")}
    for block in doc.blocks:
        if block.kind not in kinds:
            continue
        heads = idx.heading_lines(block)
        if not heads:
            continue
        last = heads[-1]
        page = doc.lines[last]["page"]
        first = heads[0]
        if first == 0 or doc.lines[first - 1]["page"] != page:
            continue  # the heading is all the page holds: a title page (a part), not a stranded heading
        nxt = last + 1
        if nxt < len(doc.lines) and doc.lines[nxt]["page"] != page:
            yield find(ctx, "stranded-heading", block=block, page=page, text=doc.lines[last]["text"],
                       detail=f"next-line-page:{doc.lines[nxt]['page']}")
