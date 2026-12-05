"""Indexes and text scans shared by the checks on one PDF (analysis A).

The segmented :class:`~olp_pdfcheck.segment.Document` keeps lines, blocks
and paragraphs; the checks on one PDF also need to go back from a paragraph
to its lines, from a line to its block, from a page to its lines of every
role, and to read only the text set in text fonts.  :func:`index` builds
these views once per document and keeps them on the document.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .extract import dest_kind
from .layout import F_FLAGS, F_FONT, F_LEFT, F_TEXT, F_WIDTH, MATH, dominant_size
from .segment import Block, Paragraph, letters_only

#: Characters that stand for "something that is not text-font text here".
GAP = "\u0000"

#: A whitespace-delimited token that looks like a URL, a path or an e-mail address.
URL_TOKEN_RE = re.compile(r"(?:https?:|ftp:|www\.|[\w.-]+@[\w-]+\.|\S*[/=&?]\S*[\w~_]|\S*_\S*\.\w{2,4}\b)", re.I)

#: Punctuation that may hang into the margin (character protrusion) at the end of a line.
PROTRUDING = set(".,;:!?-\u2010\u2013\u2014\u201d\u2019\u201c\u2018\"')]")


class Index:
    """Lookup tables over one document, built once."""

    def __init__(self, doc):
        self.doc = doc
        self.block_by_id: Dict[str, Block] = {b.id: b for b in doc.blocks}
        self.block_of_line: List[Optional[Block]] = [None] * len(doc.lines)
        for block in doc.blocks:
            for gi in block.lines:
                self.block_of_line[gi] = block
        # lines of each paragraph: paragraphs take consecutive runs of block.lines
        self.para_lines: Dict[Tuple[str, int], List[int]] = {}
        self.para_of_line: Dict[int, Tuple[Block, Paragraph]] = {}
        for block in doc.blocks:
            pos = 0
            for para in block.paragraphs:
                gis = block.lines[pos:pos + para.n_lines]
                pos += para.n_lines
                self.para_lines[(block.id, para.index)] = gis
                for gi in gis:
                    self.para_of_line[gi] = (block, para)
        self.body_by_page: Dict[int, List[int]] = {}
        for gi, ln in enumerate(doc.lines):
            self.body_by_page.setdefault(ln["page"], []).append(gi)
        self.margins = doc.stats.get("margins", {})
        self.monospace = [re.compile(p) for p in doc.profile.get("monospace_font_patterns", [])]
        self.uri_rects: Dict[int, List[List[float]]] = {}
        for link in doc.links:
            if link.get("uri"):
                self.uri_rects.setdefault(link["page"], []).append(link["rect"])
        self._first_block_cache: Dict[int, Optional[Block]] = {}

    # -- geometry -----------------------------------------------------------

    def text_box(self, page: int) -> Tuple[float, float]:
        """Left and right edges of the text block on ``page`` (by page parity)."""
        left = self.margins.get("odd" if page % 2 else "even", 72.0)
        return left, left + self.margins.get("text_width", 450.0)

    # -- blocks -------------------------------------------------------------

    def block_at_page(self, page: int) -> Optional[Block]:
        """The block that owns the first body line of ``page`` (or the last one before it)."""
        if page in self._first_block_cache:
            return self._first_block_cache[page]
        found = None
        gis = self.body_by_page.get(page)
        if gis:
            found = self.block_of_line[gis[0]]
        else:
            for p in range(page - 1, 0, -1):
                if self.body_by_page.get(p):
                    found = self.block_of_line[self.body_by_page[p][-1]]
                    break
        self._first_block_cache[page] = found
        return found

    def block_of_page_line(self, page: int, line: Dict[str, Any]) -> Optional[Block]:
        """Block of any line of a page: the body line's own block, else the page's block."""
        gi = line.get("gi")
        if line.get("role") == "body" and gi is not None and gi < len(self.block_of_line) \
                and self.doc.lines[gi] is line:
            return self.block_of_line[gi]
        return self.block_at_page(page)

    def heading_lines(self, block: Block) -> List[int]:
        """Body-line indices of the heading paragraph of a block (empty when it has none)."""
        if block.paragraphs and block.paragraphs[0].kind == "heading":
            return self.para_lines[(block.id, 0)]
        return []

    # -- fonts --------------------------------------------------------------

    def font(self, frag: list) -> Optional[Dict[str, Any]]:
        return self.doc.fonts.get(frag[F_FONT])

    def is_monospace(self, frag: list) -> bool:
        font = self.font(frag)
        return bool(font and any(p.search(font["base"]) for p in self.monospace))

    def is_text_frag(self, frag: list) -> bool:
        """A fragment in a text font, not marked as math and not monospaced."""
        font = self.font(frag)
        return bool(font and font["class"] == "text" and not frag[F_FLAGS] & MATH and not self.is_monospace(frag))

    def in_uri_link(self, page: int, frag: list) -> bool:
        rects = self.uri_rects.get(page)
        if not rects:
            return False
        cx = frag[F_LEFT] + frag[F_WIDTH] / 2
        return any(r[0] - 1 <= cx <= r[2] + 1 for r in rects
                   if r[1] - 3 <= frag[1] + 1 <= r[3] + 3)

    def text_font_string(self, page: int, line: Dict[str, Any]) -> str:
        """The line's text with everything but plain text-font text replaced by :data:`GAP`.

        Fragments in math or monospaced fonts and fragments inside URI links
        become a single gap character, so that a pattern never matches
        across them.  Tokens that look like URLs are also blanked.
        """
        parts: List[str] = []
        prev = None
        for frag in line["frags"]:
            text = frag[F_TEXT]
            if prev is not None and frag[F_LEFT] - (prev[F_LEFT] + prev[F_WIDTH]) > 1.5 \
                    and not text.startswith(" ") and parts and not parts[-1].endswith(" "):
                parts.append(" ")
            if self.is_text_frag(frag) and not self.in_uri_link(page, frag):
                parts.append(text)
            else:
                parts.append(GAP)
            prev = frag
        joined = "".join(parts)
        return re.sub(r"\S+", lambda m: GAP * len(m.group(0)) if URL_TOKEN_RE.match(m.group(0).strip(GAP)) else m.group(0), joined)


def index(doc) -> Index:
    """Return the :class:`Index` of ``doc`` (built on first use and kept on the document)."""
    idx = getattr(doc, "_single_index", None)
    if idx is None:
        idx = Index(doc)
        doc._single_index = idx
    return idx


def find(ctx, type: str, block: Optional[Block] = None, **kwargs):
    """``ctx.finding`` that also records the block id (used to mark mirrored findings)."""
    finding = ctx.finding(type, block=block, **kwargs)
    finding.block_id = block.id if block is not None else None
    return finding


def norm_words(text: str) -> str:
    """Case-folded text with runs of white space made single (for exact comparisons)."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", text)).strip().casefold()


_WORD_RE = re.compile(r"[^\W\d_]{2,}")


def word_count(text: str) -> int:
    """Number of words of two or more letters."""
    return len(_WORD_RE.findall(text))


def window(text: str, start: int, end: int, width: int = 120) -> str:
    """A piece of ``text`` around ``[start, end)``, with an ellipsis where cut."""
    a = max(0, start - width)
    b = min(len(text), end + width)
    return ("\u2026" if a else "") + text[a:b] + ("\u2026" if b < len(text) else "")


def page_lines(doc, page: int, role: Optional[str] = None) -> Iterable[Dict[str, Any]]:
    for ln in doc.pages[page - 1]["lines"]:
        if role is None or ln["role"] == role:
            yield ln


def same_letters(a: str, b: str) -> bool:
    return letters_only(a) == letters_only(b)


def link_kind(link: Dict[str, Any]) -> Optional[str]:
    return dest_kind(link["target"]) if link.get("target") else None


def line_size(doc, line: Dict[str, Any]) -> float:
    return dominant_size(line, doc.fonts)
