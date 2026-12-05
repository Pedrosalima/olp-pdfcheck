"""Structure of one document: anchors, blocks, paragraphs and footnotes.

Blocks
    A *structural anchor* is a named destination whose type is not in the
    profile's ``ignored_dest_kinds``.  Each anchor opens a block that runs to
    the next anchor.  Body lines before the first anchor form a ``front``
    block.  Floats (``kind_styles`` = ``float``) only take their caption; the
    lines after the caption go back to the block that was open before the
    float.  Every body line belongs to exactly one block.

Headings
    The printed label, number and title of a block are read from the text
    next to the anchor, according to the block's heading style (see the
    profile's ``kind_styles``).  Nothing is assumed about the language: the
    label is whatever word is printed before the number.

Paragraphs
    A paragraph starts at the first line of a block, at every list item (item
    destinations), at an indented first line (the document's paragraph
    indent, measured), and after a list when the text returns to the margin.
    Displayed material (lines set in from the margin that are not paragraph
    starts) stays in the paragraph it belongs to.

Signatures
    Every paragraph gets language-independent signatures: the math
    characters, the numbers in the text, the link targets, the number of
    emphasised runs, the footnote marks, the list items and the equation tags.
"""

from __future__ import annotations

import bisect
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from . import config as cfg
from .extract import BOLD, ITALIC, dest_kind
from .layout import F_FLAGS, F_FONT, F_HEIGHT, F_LEFT, F_TEXT, F_TOP, F_WIDTH, MATH, SMALL, dominant_size, line_text

#: Printed numbers: ``4``, ``4.12``, ``A.2``, ``IV``.
NUMBER_RE = re.compile(r"(?:\d+|[A-Z]|[IVXLCDM]+)(?:\.(?:\d+|[A-Z]))*")
_TRAILING_NUMBER_RE = re.compile(r"^(?P<label>.*?)\s*(?P<number>(?:\d+|[A-Z]|[IVXLCDM]+)(?:\.(?:\d+|[A-Z]))*)\s*[.:]?\s*$")
_ENV_HEAD_RE = re.compile(
    r"^(?P<label>\D*?)\s*(?<!\w)(?P<number>(?:\d+|[A-Z])(?:\.(?:\d+|[A-Z]))*)(?!\w)\.?(?P<rest>.*)$"
)
_LEADING_NUMBER_RE = re.compile(r"^(?P<number>(?:\d+|[A-Z])(?:\.(?:\d+|[A-Z]))*)\.?\s+(?P<title>.+)$")
_CAPTION_RE = re.compile(r"(?:^|\s)(?P<label>[^\W\d_]+\.?)\s+(?P<number>(?:\d+|[A-Z])(?:\.\d+)*)\s*:\s*(?P<title>.*)$")
_WORD_RE = re.compile(r"[^\W\d_]+(?:[-\u2010][^\W\d_]+)*")
_EQ_TAG_RE = re.compile(r"^\(([^()\s]{1,12})\)$")
_PAGE_NUMBER_RE = re.compile(r"\d{1,4}|[ivxlcdm]{1,8}")
_HYPHENS = "-\u2010\u00ad"
PATH_SEP = " \u203a "
#: Version of the layout and segmentation rules, reported with the results
#: (the extraction cache does not depend on it).
SEGMENTATION_VERSION = 2


# ---------------------------------------------------------------------------
# data model
# ---------------------------------------------------------------------------


@dataclass
class Paragraph:
    """A paragraph of a block, with its language-independent signatures."""

    index: int                 # position inside the block (0-based)
    kind: str                  # "heading", "text", "item" or "caption"
    page: int                  # page of the first line (1-based)
    pages: List[int]           # all pages the paragraph touches
    n_lines: int
    n_display: int             # lines classified as displayed material
    text: str                  # running text, de-hyphenated
    letters: str               # letters only, case-folded (no digits, spaces, punctuation)
    uncertain_hyphens: List[str]  # words joined across a line-end hyphen the vocabulary could not decide, as "head-tail"
    math: str                  # math characters in reading order (one token per character)
    numbers: List[str]         # numbers printed in text fonts
    links: List[str]           # link target tokens, in order (see links_token)
    emph: int                  # number of emphasised (italic text) runs
    footnote_marks: List[str]  # footnote destinations called from the paragraph
    items: int                 # list items starting in the paragraph
    equations: List[str]       # printed equation tags, e.g. "(4.2)" -> "4.2"
    #: [mode, text] pieces in order: runs of prose lines ("prose"), and every
    #: displayed formula ("display") or set-off line ("set-off": table row,
    #: proof tree, centred material) on its own; empty when all is prose.
    segments: List[List[str]] = field(default_factory=list)


#: Line modes of :attr:`Paragraph.segments`.
PROSE, DISPLAY, SET_OFF = "prose", "display", "set-off"


def set_off_line(line: Dict[str, Any], gap: float, indent: float, margin: Optional[float],
                 text_width: Optional[float], em: float, in_item: bool = False) -> bool:
    """A line that is not running prose: a table row, a derivation tree, a diagram, centred material.

    Two neighbouring fragments that both carry letters or digits stand more
    than ``gap`` apart (justified prose has word gaps of a fraction of an
    em; a lone symbol pushed to the margin does not count), or, outside
    list items, the line is indented by more than ``indent`` from the
    ``margin`` and ends more than two ems before the right end of the text
    block.  The profile sets ``gap`` and ``indent`` in ems
    (``paragraphs.set_off_gap_em``, ``paragraphs.set_off_indent_em``).
    """
    frags = sorted((f for f in line["frags"] if f[F_TEXT].strip()), key=lambda f: f[F_LEFT])
    for a, b in zip(frags, frags[1:]):
        if (b[F_LEFT] - (a[F_LEFT] + a[F_WIDTH]) > gap
                and any(ch.isalnum() for ch in a[F_TEXT]) and any(ch.isalnum() for ch in b[F_TEXT])):
            return True
    if in_item or margin is None or not text_width:
        return False
    return line["left"] - margin > indent and line["right"] < margin + text_width - 2 * em


def render(paragraph: Paragraph) -> str:
    """The paragraph for reading: running prose, with every displayed or set-off line on a line of its own."""
    if not paragraph.segments:
        return paragraph.text
    return "\n".join(text for _, text in paragraph.segments)


def prose_text(paragraph: Paragraph) -> str:
    """The prose of a paragraph only (displayed and set-off lines left out)."""
    if not paragraph.segments:
        return paragraph.text
    return " ".join(text for mode, text in paragraph.segments if mode == PROSE)


@dataclass
class Block:
    """A stretch of the document opened by a structural anchor."""

    id: str                    # "b00042": position in the document's block list
    seq: int
    kind: str                  # destination type ("thm", "section", ...) or "front"
    dest: Optional[str]        # destination name, None for the front block
    label: Optional[str]       # printed label word(s), e.g. "Theorem"
    number: Optional[str]      # printed number, e.g. "4.12"
    title: Optional[str]       # printed title (section title, or "(...)" of an environment)
    heading_issue: Optional[str]  # why label/number could not be read, if so
    page_first: Optional[int]
    page_last: Optional[int]
    path: str                  # "part > chapter > section" by printed numbers (or titles)
    chapter: str = ""          # printed number (or title) of the enclosing chapter
    lines: List[int] = field(default_factory=list)  # indices into Document.lines
    paragraphs: List[Paragraph] = field(default_factory=list)

    @property
    def ref(self) -> str:
        """Short human reference, e.g. ``thm 4.12``."""
        if self.number:
            return f"{self.kind} {self.number}"
        if self.title:
            return f"{self.kind} \"{self.title[:40]}\""
        return f"{self.kind} #{self.seq}"


@dataclass
class Footnote:
    """A footnote found at the bottom of a page."""

    index: int
    dest: Optional[str]        # footnote destination name, when the note has one
    mark: Optional[str]        # printed footnote number
    page: int
    text: str
    translator: bool           # text carries a translator-note marker of the language file
    block: Optional[str]       # id of the block whose text calls the note
    continued: bool            # the note continues from the previous page
    links: List[str] = field(default_factory=list)  # link target tokens printed in the note


@dataclass
class Anchor:
    """A structural destination and where it lands in the text."""

    name: str
    kind: str
    page: int
    y: float
    line: int                  # index into Document.lines of the first line at/after the anchor
    block: str                 # id of the block it opens


class Document:
    """A segmented PDF: raw layer + layout + blocks + footnotes."""

    def __init__(self, raw: Dict[str, Any], profile: Dict[str, Any], lang: Dict[str, Any]):
        self.raw = raw
        self.profile = profile
        self.lang = lang
        self.meta = raw["meta"]
        self.fonts = raw["font_classes"]
        self.layout = raw["layout"]
        self.pages = raw["pages"]
        self.dests = raw["dests"]
        self.links = raw["links"]
        self.outline = raw["outline"]
        self.lines: List[Dict[str, Any]] = []      # body lines in reading order
        self.blocks: List[Block] = []
        self.anchors: List[Anchor] = []
        self.footnotes: List[Footnote] = []
        self.dest_by_name = {d["name"]: d for d in self.dests}
        self.block_by_dest: Dict[str, Block] = {}
        self.equation_tags: Dict[str, str] = {}
        self.stats: Dict[str, Any] = {}
        self.page_labels: Dict[int, str] = {}

    # convenient views -----------------------------------------------------

    def block_text(self, block: Block) -> str:
        return "\n".join(p.text for p in block.paragraphs)

    def links_token(self, link: Dict[str, Any]) -> Optional[str]:
        """Return the language-independent token of a link target.

        Structural targets become ``kind:number`` (the printed number of the
        target block), citations ``cite:key``, equations ``equation:tag``,
        URIs ``uri:address``; footnote links give ``None`` (they are
        counted as footnote marks instead).
        """
        if link.get("uri"):
            return "uri:" + link["uri"]
        target = link.get("target")
        if not target:
            return None
        kind = dest_kind(target)
        if kind == self.profile["footnote_dest_kind"]:
            return None
        if kind == self.profile["citation_dest_kind"]:
            return "cite:" + target[len(kind) + 1:]
        if kind == self.profile["equation_dest_kind"]:
            return "equation:" + self.equation_tags.get(target, "?")
        block = self.block_by_dest.get(target)
        if block is not None:
            return f"{kind}:{block.number or '?'}"
        if target not in self.dest_by_name:
            return "missing:" + target
        return kind


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _mode(values: List[float], default: float) -> float:
    if not values:
        return default
    counts = Counter(round(v, 1) for v in values)
    return max(counts.items(), key=lambda kv: (kv[1], -kv[0]))[0]


def _seqnum(name: str) -> int:
    match = re.search(r"(\d+)$", name)
    return int(match.group(1)) if match else 0


def _frag_text_run(line: Dict[str, Any], predicate) -> Tuple[str, int]:
    """Return the text of the leading fragments that satisfy ``predicate``."""
    picked = []
    for frag in line["frags"]:
        if not frag[F_TEXT].strip():
            if picked:
                picked.append(frag)
            continue
        if predicate(frag):
            picked.append(frag)
        else:
            break
    while picked and not picked[-1][F_TEXT].strip():
        picked.pop()
    return (line_text(picked, {}) if picked else ""), len(picked)


def letters_only(text: str) -> str:
    """Letters of ``text``, case-folded, without digits, spaces or punctuation."""
    return "".join(ch for ch in unicodedata.normalize("NFC", text).casefold() if ch.isalpha())


# ---------------------------------------------------------------------------
# segmentation
# ---------------------------------------------------------------------------


class Segmenter:
    """Builds blocks, paragraphs and footnotes for one document."""

    def __init__(self, doc: Document):
        self.doc = doc
        self.profile = doc.profile
        self.styles = doc.profile["kind_styles"]
        self.ignored = set(doc.profile["ignored_dest_kinds"]) | {doc.profile["page_dest_kind"]}
        pcfg = doc.profile["paragraphs"]
        self.indent_tol = float(pcfg.get("indent_tolerance", 1.0))
        self.display_min_indent = float(pcfg.get("display_min_indent", 2.0))
        self.display_math_share = float(pcfg.get("display_math_share", 0.6))
        self.caption_max_lines = int(pcfg.get("caption_max_lines", 8))
        self.heading_search = int(pcfg.get("heading_search_lines", 8))
        self.body_size = doc.layout["body_size"]
        self.pitch = doc.layout["pitch"]
        #: paragraph kinds that only a new destination ends (bibliography entries)
        citation = doc.profile.get("citation_dest_kind")
        self.whole_kinds = {k for d, k in doc.profile["paragraph_dest_kinds"].items() if d == citation}
        self.set_off_gap = float(pcfg.get("set_off_gap_em", 2.5)) * self.body_size
        self.set_off_indent = float(pcfg.get("set_off_indent_em", 3.0)) * self.body_size

    # -- lines ---------------------------------------------------------------

    def collect_lines(self) -> None:
        doc = self.doc
        for page in doc.pages:
            for line in page["lines"]:
                if line["role"] == "body":
                    line["page"] = page["number"]
                    line["gi"] = len(doc.lines)
                    doc.lines.append(line)
        self.keys = [(ln["page"], ln["top"]) for ln in doc.lines]

    def line_at(self, page: int, y: float) -> int:
        """Index of the first body line at or after position (page, y).

        A destination may sit up to 3 pt below the reported top of its line:
        one tall fragment (an accented letter, a big symbol) raises that top.
        """
        return bisect.bisect_left(self.keys, (page, y - 3.0))

    def measure_margins(self) -> None:
        """Left margin per page parity, paragraph indent and text width."""
        doc = self.doc
        lefts = {0: [], 1: []}
        for ln in doc.lines:
            lefts[ln["page"] % 2].append(ln["left"])
        self.margin = {p: _mode(v, 72.0) for p, v in lefts.items()}
        widths = []
        for ln in doc.lines:
            m = self.margin_of(ln)
            if abs(ln["left"] - m) < 0.5:
                widths.append(ln["right"] - m)
        self.text_width = _mode(widths, 450.0)
        # The paragraph indent: offset of full lines that follow a short line
        # (a paragraph end), list items excluded.
        items = self.item_lines()
        indents = []
        for prev, ln in zip(doc.lines, doc.lines[1:]):
            if ln["gi"] in items or prev["page"] != ln["page"]:
                continue
            m = self.margin_of(ln)
            d = ln["left"] - m
            full = ln["right"] >= m + self.text_width - 2.0
            prev_short = prev["right"] < self.margin_of(prev) + self.text_width - 15.0
            if 4.0 < d < 30.0 and full and prev_short:
                indents.append(d)
        self.parindent = _mode(indents, 15.0)
        doc.stats["margins"] = {"odd": self.margin[1], "even": self.margin[0], "parindent": self.parindent, "text_width": self.text_width}

    def margin_of(self, line: Dict[str, Any]) -> float:
        return self.margin[line["page"] % 2]

    # -- anchors and blocks --------------------------------------------------

    def structural_dests(self) -> List[Dict[str, Any]]:
        out = [d for d in self.doc.dests if d["kind"] not in self.ignored]
        out.sort(key=lambda d: (d["page"], d["y"], _seqnum(d["name"])))
        return out

    def build_blocks(self) -> None:
        doc = self.doc
        dests = self.structural_dests()
        front = Block(id="b00000", seq=0, kind="front", dest=None, label=None, number=None, title=None,
                      heading_issue=None, page_first=None, page_last=None, path="")
        doc.blocks.append(front)
        starts = []
        taken: set = set()
        raw = [self.line_at(d["page"], d["y"]) for d in dests]
        for i, d in enumerate(dests, start=1):
            block = Block(id=f"b{i:05d}", seq=i, kind=d["kind"], dest=d["name"], label=None, number=None,
                          title=None, heading_issue=None, page_first=None, page_last=None, path="")
            doc.blocks.append(block)
            doc.block_by_dest[d["name"]] = block
            line = raw[i - 1]
            # never look past the place where the next anchor lands
            limit = next((r for r, nd in zip(raw[i:], dests[i:]) if r > line
                          and self.styles.get(nd["kind"]) != "float"), len(doc.lines))
            line += self.heading_offset(line, block.kind, limit, taken, d)
            taken.add(line)
            doc.anchors.append(Anchor(name=d["name"], kind=d["kind"], page=d["page"], y=d["y"], line=line, block=block.id))
            starts.append((line, block))
        owner: List[Optional[Block]] = [None] * len(doc.lines)
        # floats first: they take only their caption lines
        flow = []
        for line, block in starts:
            if self.styles.get(block.kind) == "float":
                for gi in self.caption_lines(line):
                    if owner[gi] is None:
                        owner[gi] = block
            else:
                flow.append((line, block))
        flow.sort(key=lambda lb: lb[0])  # stable: equal starts keep anchor order
        k = 0
        current = front
        for gi in range(len(doc.lines)):
            while k < len(flow) and flow[k][0] <= gi:
                current = flow[k][1]
                k += 1
            if owner[gi] is None:
                owner[gi] = current
        for gi, block in enumerate(owner):
            block.lines.append(gi)
        for block in doc.blocks:
            if block.lines:
                block.page_first = doc.lines[block.lines[0]]["page"]
                block.page_last = doc.lines[block.lines[-1]]["page"]
            elif block.dest:
                d = doc.dest_by_name[block.dest]
                block.page_first = block.page_last = d["page"]

    def heading_offset(self, start: int, kind: str, limit: int, taken: Optional[set] = None,
                       dest: Optional[Dict[str, Any]] = None) -> int:
        """Lines between an anchor and the heading it marks.

        A destination is sometimes set above its heading, so that the last
        line(s) of the preceding text, or the content of a figure, fall
        after it.  The heading is looked for in the next
        ``heading_search_lines`` lines (never at or past ``limit``, where the
        next anchor lands); when it is found there, the block starts at it
        and the lines in between stay with the preceding block.
        """
        style = self.styles.get(kind, "env")
        lines = self.doc.lines
        heading_style = style not in ("env", "proof", "float")
        # a heading at the top of a page can sit slightly above its anchor
        if heading_style and 0 < start < len(lines):
            prev = lines[start - 1]
            if prev["page"] == lines[start]["page"] and self._is_heading_line(prev) \
                    and not self._is_heading_line(lines[start]):
                return -1
        # an environment heading can sit one line above its anchor
        if style in ("env", "proof") and 0 < start < len(lines) and (start - 1) not in (taken or ()):
            prev, cur = lines[start - 1], lines[start]
            close = prev["page"] == cur["page"] and cur["top"] - prev["top"] <= self.pitch * 1.5
            # the anchor fell to the next page although it marks the last line of its own page
            close = close or bool(dest and prev["page"] == dest["page"] and dest["y"] - prev["top"] <= self.pitch * 0.4)
            if close and not self._opens(cur, kind, style) and self._opens(prev, kind, style, strict=True):
                return -1
        # a caption beside a wrapped figure can share the line above the anchor
        if style == "float" and 0 < start < len(lines) and (start - 1) not in (taken or ()) \
                and not _CAPTION_RE.search(lines[start]["text"]) and _CAPTION_RE.search(lines[start - 1]["text"]) \
                and lines[start - 1]["page"] == lines[start]["page"]:
            return -1
        reach = min(self.heading_search if style in ("env", "float") else 3, limit - start)
        for k in range(max(reach, 1)):
            gi = start + k
            if gi >= len(lines):
                break
            ln = lines[gi]
            if style == "float":
                if _CAPTION_RE.search(ln["text"]):
                    return k
            elif style in ("env", "proof"):
                if self._opens(ln, kind, style):
                    return k
            elif self._is_heading_line(ln):
                return k
        return 0

    def _opens(self, line: Dict[str, Any], kind: str, style: str, strict: bool = False) -> bool:
        """True when ``line`` looks like the heading of an environment or a proof.

        An environment heading is a styled label followed by a number; with
        ``strict`` (and labels for ``kind`` in the language file) the label
        must be one of ``kind``'s labels.  A proof heading is a styled run
        that is either a label known to the language file (of any kind, so
        that a wrong label is still found and reported later) or a few
        words opened by a capital and closed by a period ("Sketch.",
        "Proof of the lemma.");
        italic letters of a formula at the start of a line are neither.
        """
        labels = self.doc.lang.get("labels", {})
        if style == "proof":
            styled = self._styled_run(line)[0].strip()
            if not styled[:1].isalpha():
                return False
            words = re.split(r"[.:]", styled, maxsplit=1)[0].split()
            if not labels or (words and cfg.label_kinds(self.doc.lang, words[0])):
                return True
            return styled[0].isupper() and styled.endswith(".") and len(styled.split()) <= 4
        head = self._env_head(line, kind)
        if head is None:
            return False
        if not strict or not labels.get(kind) or kind in self.profile["label_free_kinds"]:
            return True
        return kind in cfg.label_kinds(self.doc.lang, head[0])

    def _is_heading_line(self, line: Dict[str, Any]) -> bool:
        size = dominant_size(line, self.doc.fonts)
        bold = all(f[F_FLAGS] & BOLD for f in line["frags"] if f[F_TEXT].strip())
        return size > self.body_size * 1.05 or bold

    def caption_lines(self, start: int) -> List[int]:
        """Lines of a float caption: from ``start`` while the spacing stays tight."""
        lines = self.doc.lines
        if start >= len(lines):
            return []
        out = [start]
        if not _CAPTION_RE.search(lines[start]["text"]):
            return out  # no caption found: keep the float to its anchor line
        # the caption text ends the first line (a caption beside a wrapped
        # figure shares its line with body text); its size must go on
        frags = [f for f in lines[start]["frags"] if f[F_TEXT].strip()]
        font = self.doc.fonts.get(frags[-1][F_FONT]) if frags else None
        size = font["size"] if font else None
        for gi in range(start + 1, min(len(lines), start + self.caption_max_lines)):
            prev, cur = lines[gi - 1], lines[gi]
            if cur["page"] != prev["page"] or cur["top"] - prev["top"] > self.pitch * 1.25:
                break
            if size is not None and abs(dominant_size(cur, self.doc.fonts) - size) > 0.5:
                break
            out.append(gi)
        return out

    # -- headings ------------------------------------------------------------

    def _styled(self, frag: list) -> bool:
        """Bold, or italic text that is not math: the look of a run-in label."""
        flags = frag[F_FLAGS]
        if flags & BOLD:
            return True
        font = self.doc.fonts.get(frag[F_FONT])
        italic = bool(flags & ITALIC) or bool(font and font["italic"])
        return italic and not flags & MATH

    def _styled_run(self, line: Dict[str, Any]) -> Tuple[str, int]:
        return _frag_text_run(line, self._styled)

    def _env_head(self, line: Dict[str, Any], kind: str) -> Optional[Tuple[Optional[str], Optional[str], str, int]]:
        """Parse an environment heading: ``(label, number, text after, fragments used)``.

        The label is the styled (bold or italic) run that opens the line;
        the number is the first printed number right after the label words.
        Returns ``None`` when the line does not open with a styled word.
        """
        styled, n = self._styled_run(line)
        if not styled[:1].isalpha():
            return None
        if kind in self.profile["label_free_kinds"]:
            return styled.rstrip(".:").strip() or None, None, "", n
        rest_plain = line_text(line["frags"][n:], self.doc.fonts)
        combined = (styled + " " + rest_plain).strip()
        match = _ENV_HEAD_RE.match(combined)
        # environment numbers always carry a digit ("4.12", "A.3"); a lone
        # capital after a styled word is a variable, not a number
        if (match and match.group("label").strip() and match.end("label") <= len(styled) + 1
                and any(ch.isdigit() for ch in match.group("number"))):
            return match.group("label").strip(), match.group("number"), match.group("rest"), n
        return None

    def read_headings(self) -> None:
        doc = self.doc
        for block in doc.blocks:
            if block.kind == "front" or not block.lines:
                if block.kind != "front":
                    block.heading_issue = "no-lines"
                continue
            style = self.styles.get(block.kind, "env")
            reader = getattr(self, "_heading_" + style)
            reader(block)

    def _heading_lines(self, block: Block) -> List[int]:
        """Leading lines set in the heading font (larger than the body, or all bold).

        Lines are taken while they keep the size of the first one, so a
        heading that wraps is read whole but the text below it is not.
        """
        out: List[int] = []
        first_size = None
        for gi in block.lines[:4]:
            ln = self.doc.lines[gi]
            size = dominant_size(ln, self.doc.fonts)
            bold = all(f[F_FLAGS] & BOLD for f in ln["frags"] if f[F_TEXT].strip())
            if first_size is None:
                if size > self.body_size * 1.05 or bold:
                    first_size = size
                    out.append(gi)
                    continue
                break
            if abs(size - first_size) < 0.5 and (size > self.body_size * 1.05 or bold):
                out.append(gi)
            else:
                break
        return out

    def _heading_section(self, block: Block) -> None:
        heads = self._heading_lines(block)
        if not heads:
            self._heading_runin(block)
            return
        text = " ".join(self.doc.lines[gi]["text"] for gi in heads)
        match = _LEADING_NUMBER_RE.match(text)
        if match:
            block.number, block.title = match.group("number"), match.group("title").strip()
        else:
            block.title = text.strip()
            block.heading_issue = "no-number"
        block._heading = heads  # type: ignore[attr-defined]

    def _heading_title(self, block: Block) -> None:
        heads = self._heading_lines(block)
        if not heads:
            self._heading_runin(block)
            return
        block.title = " ".join(self.doc.lines[gi]["text"] for gi in heads).strip()
        block._heading = heads  # type: ignore[attr-defined]

    def _heading_runin(self, block: Block) -> None:
        """A heading printed in bold at the start of a text line."""
        ln = self.doc.lines[block.lines[0]]
        bold, _ = _frag_text_run(ln, lambda f: f[F_FLAGS] & BOLD)
        if not bold:
            block.heading_issue = "no-heading-line"
            return
        match = _LEADING_NUMBER_RE.match(bold)
        if match and self.styles.get(block.kind) == "section":
            block.number, block.title = match.group("number"), match.group("title").strip()
        else:
            block.title = bold.rstrip(".:").strip()
        block.heading_issue = None

    def _heading_chapter(self, block: Block) -> None:
        heads = self._heading_lines(block)
        if not heads:
            block.heading_issue = "no-heading-line"
            return
        first = self.doc.lines[heads[0]]["text"]
        match = _TRAILING_NUMBER_RE.match(first)
        if match and match.group("label"):
            block.label, block.number = match.group("label"), match.group("number")
        else:
            block.heading_issue = "no-number"
        # the title is set in the next (different) heading size, on as many
        # lines as it takes: lines are taken while they keep the size of the
        # first title line and stay on its page
        title_lines = []
        title_size = None
        for gi in block.lines[1:]:
            ln = self.doc.lines[gi]
            size = dominant_size(ln, self.doc.fonts)
            if size <= self.body_size * 1.05 or ln["page"] != self.doc.lines[block.lines[0]]["page"]:
                break
            if title_size is None:
                title_size = size
            elif abs(size - title_size) >= 0.5:
                break
            title_lines.append(gi)
        block.title = " ".join(self.doc.lines[gi]["text"] for gi in title_lines).strip() or None
        block._heading = heads + title_lines  # type: ignore[attr-defined]

    _heading_part = _heading_chapter

    def _heading_env(self, block: Block) -> None:
        ln = self.doc.lines[block.lines[0]]
        head = self._env_head(ln, block.kind)
        if head is None:
            block.heading_issue = "no-styled-heading"
            return
        label, number, after, n = head
        block.label, block.number = label, number
        if number is None and block.kind not in self.profile["label_free_kinds"]:
            block.heading_issue = "no-number"
        # optional title in parentheses right after the number
        rest = after.strip()
        for gi in block.lines[1:3]:
            rest += " " + self.doc.lines[gi]["text"]
        rest = rest.strip()
        if rest.startswith("("):
            depth = 0
            for i, ch in enumerate(rest):
                depth += ch == "("
                depth -= ch == ")"
                if depth == 0:
                    block.title = rest[1:i].strip()
                    break

    def _heading_proof(self, block: Block) -> None:
        ln = self.doc.lines[block.lines[0]]
        styled, _ = self._styled_run(ln)
        if not styled[:1].isalpha():
            block.heading_issue = "no-styled-label"
            return
        head = re.split(r"[.:]", styled, maxsplit=1)[0].strip()
        words = head.split()
        block.label = words[0] if words else None
        block.title = " ".join(words[1:]) or None

    def _heading_float(self, block: Block) -> None:
        ln = self.doc.lines[block.lines[0]]
        match = _CAPTION_RE.search(ln["text"])
        if not match:
            block.heading_issue = "no-caption"
            return
        block.label, block.number = match.group("label").strip(), match.group("number")
        block.title = " ".join([match.group("title")] + [self.doc.lines[gi]["text"] for gi in block.lines[1:]]).strip()
    # -- paths -----------------------------------------------------------------

    def set_paths(self) -> None:
        levels = ["part", "chapter", "section"]
        current = {lvl: "" for lvl in levels}
        path_kinds = self.profile["path_kinds"]
        for block in self.doc.blocks:
            level = path_kinds.get(block.kind)
            if level in current:
                value = block.number or (block.title or "")[:40]
                idx = levels.index(level)
                current[level] = value
                for lower in levels[idx + 1:]:
                    current[lower] = ""
            block.path = PATH_SEP.join(current[lvl] for lvl in levels if current[lvl])
            block.chapter = current["chapter"]

    # -- paragraphs ----------------------------------------------------------

    def item_lines(self) -> Dict[int, str]:
        """Lines that start a paragraph because a destination marks them.

        Returns line index -> paragraph kind, from the profile's
        ``paragraph_dest_kinds`` (list items, bibliography entries).
        """
        kinds = self.profile["paragraph_dest_kinds"]
        out: Dict[int, str] = {}
        for d in self.doc.dests:
            if d["kind"] in kinds:
                gi = self.line_at(d["page"], d["y"])
                if gi < len(self.doc.lines):
                    out.setdefault(gi, kinds[d["kind"]])
        return out

    def equation_lines(self) -> Dict[int, List[str]]:
        kind = self.profile["equation_dest_kind"]
        out: Dict[int, List[str]] = defaultdict(list)
        for d in self.doc.dests:
            if d["kind"] != kind:
                continue
            gi = self.line_at(d["page"], d["y"])
            tag = "?"
            for cand in range(gi, min(gi + 3, len(self.doc.lines))):
                ln = self.doc.lines[cand]
                if ln["page"] != d["page"]:
                    break
                tail = ln["text"].rsplit(" ", 1)[-1]
                match = _EQ_TAG_RE.match(tail)
                if match:
                    tag = match.group(1)
                    gi = cand
                    break
            self.doc.equation_tags[d["name"]] = tag
            if gi < len(self.doc.lines):
                out[gi].append(tag)
        return out

    def is_display(self, line: Dict[str, Any]) -> bool:
        margin = self.margin_of(line)
        indent = line["left"] - margin
        if abs(indent - self.parindent) <= self.indent_tol:
            return False
        math_chars = sum(len(f[F_TEXT].strip()) for f in line["frags"] if f[F_FLAGS] & MATH)
        all_chars = sum(len(f[F_TEXT].strip()) for f in line["frags"]) or 1
        if math_chars / all_chars >= self.display_math_share and indent > self.display_min_indent:
            return True
        short = line["right"] < margin + self.text_width - 5.0
        return indent > self.parindent + self.display_min_indent and short

    def split_paragraphs(self, block: Block, items: Dict[int, str]) -> List[Tuple[str, List[int]]]:
        """Group the lines of a block into paragraphs; return (kind, lines) pairs."""
        lines = self.doc.lines
        heads = getattr(block, "_heading", [])
        style = self.styles.get(block.kind, "env")
        groups: List[Tuple[str, List[int]]] = []
        item_left = None
        for pos, gi in enumerate(block.lines):
            ln = lines[gi]
            if gi in heads:
                if groups and groups[-1][0] == "heading":
                    groups[-1][1].append(gi)
                else:
                    groups.append(("heading", [gi]))
                continue
            start = None
            if gi in items:
                start = items[gi]
            elif not groups or groups[-1][0] == "heading":
                start = "caption" if style == "float" else "text"
            elif groups[-1][0] in self.whole_kinds:
                pass  # a bibliography entry runs to the next entry (its lines are set with a hanging indent)
            elif self.is_new_paragraph(ln, item_left):
                start = "text"
            if start:
                groups.append((start, [gi]))
                item_left = self.item_boundary(ln) - self.margin_of(ln) if gi in items else None
            else:
                groups[-1][1].append(gi)
        return groups

    @staticmethod
    def item_boundary(line: Dict[str, Any]) -> float:
        """Half-way between an item's label and the start of its text.

        Continuation lines of the item are set at the text start; a line
        that starts left of this point has left the item (it may still be
        indented, e.g. a new paragraph after the list).  When the label and
        the text share a fragment, the text start is estimated from the
        character share of the fragment width.
        """
        frags = [f for f in line["frags"] if f[F_TEXT].strip()]
        first = frags[0]
        text = first[F_TEXT]
        match = re.match(r"\s*\S+\s+", text)
        if match and match.end() < len(text.rstrip()):
            text_left = first[F_LEFT] + first[F_WIDTH] * match.end() / max(1, len(text))
        elif len(frags) > 1:
            text_left = frags[1][F_LEFT]
        else:
            text_left = first[F_LEFT] + first[F_WIDTH]
        return (line["left"] + text_left) / 2

    def is_new_paragraph(self, line: Dict[str, Any], item_left: Optional[float]) -> bool:
        if self.is_display(line):
            return False
        indent = line["left"] - self.margin_of(line)
        if item_left is not None:
            return indent < item_left
        return abs(indent - self.parindent) <= self.indent_tol

    # -- text ------------------------------------------------------------------

    def build_vocabulary(self) -> None:
        vocab = Counter()
        for page in self.doc.pages:
            for ln in page["lines"]:
                if ln["role"] in ("body", "footnote"):
                    text = ln["text"].rstrip(_HYPHENS)
                    vocab.update(w.casefold() for w in _WORD_RE.findall(text))
        self.vocab = vocab

    def join_lines(self, texts: List[str]) -> Tuple[str, List[str]]:
        """Join line texts, removing end-of-line hyphenation where justified."""
        out = ""
        uncertain = []
        for text in texts:
            if not out:
                out = text
                continue
            if len(out) >= 2 and out[-1] in _HYPHENS and out[-2].isalpha() and text[:1].isalpha():
                head = re.search(r"([^\W\d_]+)[" + _HYPHENS + r"]$", out)
                tail = re.match(r"[^\W\d_]+", text)
                if head and tail:
                    joined = (head.group(1) + tail.group(0)).casefold()
                    hyphened = (head.group(1) + "-" + tail.group(0)).casefold()
                    if self.vocab.get(joined):
                        out = out[:-1] + text
                    elif self.vocab.get(hyphened):
                        out = out[:-1] + "-" + text
                    else:
                        out = out[:-1] + text
                        uncertain.append(head.group(1) + "-" + tail.group(0))
                    continue
            out = out + " " + text
        return out, uncertain

    # -- paragraphs and signatures ----------------------------------------------

    def make_paragraph(self, index: int, kind: str, gis: List[int], eqs: Dict[int, List[str]],
                       items: Dict[int, str]) -> Paragraph:
        """Build a paragraph from its lines: text, letters, display segments, items, equations.

        The signatures ``math``, ``numbers``, ``emph`` and ``links`` are
        filled in later, for the whole document, by :meth:`fill_signatures`
        and :meth:`attach_links`.
        """
        lines = [self.doc.lines[gi] for gi in gis]
        text, uncertain = self.join_lines([ln["text"] for ln in lines])
        modes = [self.line_mode(ln, kind == "item") for ln in lines]
        return Paragraph(
            index=index,
            kind=kind,
            page=lines[0]["page"],
            pages=sorted({ln["page"] for ln in lines}),
            n_lines=len(lines),
            n_display=sum(1 for m in modes if m == DISPLAY),
            text=text,
            letters=letters_only(text),
            uncertain_hyphens=uncertain,
            math="",
            numbers=[],
            links=[],
            emph=0,
            footnote_marks=[],
            items=sum(1 for gi in gis if items.get(gi) == "item"),
            equations=[t for gi in gis for t in eqs.get(gi, [])],
            segments=self.segments(lines, modes),
        )

    def line_mode(self, line: Dict[str, Any], in_item: bool = False) -> str:
        """``display`` (a displayed formula), ``set-off`` (a table row, a proof tree, centred material) or ``prose``."""
        if self.is_display(line):
            return DISPLAY
        if self.is_set_off(line, in_item):
            return SET_OFF
        return PROSE

    def is_set_off(self, line: Dict[str, Any], in_item: bool = False) -> bool:
        """A line that is not running prose although it is not a displayed formula (see :func:`set_off_line`)."""
        return set_off_line(line, self.set_off_gap, self.set_off_indent, self.margin_of(line),
                            self.text_width, self.body_size, in_item)

    def segments(self, lines: List[Dict[str, Any]], modes: List[str]) -> List[List[str]]:
        """``[mode, text]`` pieces of a paragraph: runs of prose lines, and every other line on its own.

        Empty when the whole paragraph is prose (its text is then all there is).
        """
        if all(m == PROSE for m in modes):
            return []
        out: List[List[str]] = []
        run: List[str] = []
        for ln, mode in zip(lines, modes):
            if mode == PROSE:
                run.append(ln["text"])
                continue
            if run:
                out.append([PROSE, self.join_lines(run)[0]])
                run = []
            out.append([mode, ln["text"]])
        if run:
            out.append([PROSE, self.join_lines(run)[0]])
        return out

    def fill_signatures(self) -> None:
        """Math, numbers and emphasis of every paragraph, read by the shared signature readers.

        ``math``: the math tokens of :func:`olp_pdfcheck.mathdiff.block_math`
        without the weak ones (letters that the document also uses as
        one-letter words, letters glued to an apostrophe); ``numbers``:
        :func:`olp_pdfcheck.pairsig.block_numbers`; ``emph``:
        :func:`olp_pdfcheck.pairsig.block_emphasis` (-1 for a paragraph set in
        italic, where emphasis is not italic).
        """
        from . import mathdiff, pairsig

        doc = self.doc
        weak = frozenset(doc.layout.get("one_letter_words", ""))
        marks = mathdiff.footnote_mark_rects(doc)
        others = pairsig.link_rects(doc)[1]
        for block in doc.blocks:
            if not block.paragraphs:
                continue
            for tok in mathdiff.block_math(doc, block, weak, marks).tokens:
                if not tok.weak:
                    block.paragraphs[tok.para].math += tok.ch
            for item in pairsig.block_numbers(doc, block, others):
                block.paragraphs[item.para].numbers.append(item.value)
            for para, runs in zip(block.paragraphs, pairsig.block_emphasis(doc, block, others)):
                para.emph = runs

    def build_paragraphs(self) -> None:
        items = self.item_lines()
        eqs = self.equation_lines()
        para_of_line: Dict[int, Paragraph] = {}
        for block in self.doc.blocks:
            for idx, (kind, gis) in enumerate(self.split_paragraphs(block, items)):
                para = self.make_paragraph(idx, kind, gis, eqs, items)
                block.paragraphs.append(para)
                for gi in gis:
                    para_of_line[gi] = para
        self.para_of_line = para_of_line

    def attach_links(self) -> None:
        """Attach every link to the paragraph (or footnote) containing it."""
        doc = self.doc
        by_page: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
        for ln in doc.lines:
            by_page[ln["page"]].append(ln)
        fkind = self.profile["footnote_dest_kind"]
        for link in sorted(doc.links, key=lambda l: (l["page"], l["rect"][1], l["rect"][0])):
            x0, y0, x1, y1 = link["rect"]
            cy = (y0 + y1) / 2
            target = None
            for ln in by_page.get(link["page"], []):
                if ln["ink_top"] - 1 <= cy <= ln["ink_bottom"] + 1:
                    target = ln
                    break
            link["block"] = None
            if target is None:
                continue
            para = self.para_of_line.get(target["gi"])
            block = self.block_of_line[target["gi"]]
            link["block"] = block.id
            if para is not None and link.get("target") and dest_kind(link["target"]) == fkind:
                para.footnote_marks.append(link["target"])
        # link targets: read once, by the link reader shared with the checks
        from .linksig import doc_links

        by_id = {b.id: b for b in doc.blocks}
        for block_id, items in doc_links(doc).items():
            block = by_id[block_id]
            for item in items:
                block.paragraphs[item.para].links.append(item.value)

    # -- footnotes -------------------------------------------------------------

    def build_footnotes(self) -> None:
        doc = self.doc
        fkind = self.profile["footnote_dest_kind"]
        markers = [m for m in doc.lang.get("translator_note_markers", []) if m]
        calls = {}
        for link in doc.links:
            if link.get("target") and dest_kind(link["target"]) == fkind:
                calls.setdefault(link["target"], link.get("block"))
        notes_by_page: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
        for d in doc.dests:
            if d["kind"] == fkind:
                notes_by_page[d["page"]].append(d)
        current: Optional[Dict[str, Any]] = None
        drafts: List[Dict[str, Any]] = []
        for page in doc.pages:
            dests = sorted(notes_by_page.get(page["number"], []), key=lambda d: d["y"])
            first_on_page = True
            for ln in page["lines"]:
                if ln["role"] != "footnote":
                    continue
                # a note destination stands just above the first line of its
                # note; lines of footnote size overlap, so the middle decides
                starting = [d for d in dests if d["y"] <= (ln["top"] + ln["bottom"]) / 2]
                dest = starting[0] if starting else None
                lead = next((f for f in ln["frags"] if f[F_TEXT].strip()), None)
                marked = lead is not None and lead[F_FLAGS] & SMALL and lead[F_TEXT].strip().isdigit()
                if dest is not None or marked or current is None:
                    if dest is not None:
                        dests.remove(dest)
                    current = {"dest": dest["name"] if dest else None,
                               "mark": lead[F_TEXT].strip() if marked else None,
                               "page": page["number"], "lines": [ln["text"]], "geometry": [dict(ln, page=page["number"])],
                               "continued": first_on_page and dest is None and not marked and current is not None}
                    if marked:
                        current["lines"][0] = ln["text"][len(lead[F_TEXT].strip()):].strip()
                    drafts.append(current)
                else:
                    current["lines"].append(ln["text"])
                    current["geometry"].append(dict(ln, page=page["number"]))
                first_on_page = False
        for i, d in enumerate(drafts):
            text, _ = self.join_lines(d["lines"])
            block = calls.get(d["dest"]) if d["dest"] else None
            if block is None and d["dest"] is None and d["mark"] and not d["continued"]:
                block = self.call_by_mark(d["page"], d["mark"])
            doc.footnotes.append(Footnote(
                index=i, dest=d["dest"], mark=d["mark"], page=d["page"], text=text,
                translator=any(m in text for m in markers),
                block=block,
                continued=d["continued"],
                links=self.note_links(d["geometry"]),
            ))

    def call_by_mark(self, page: int, mark: str) -> Optional[str]:
        """Block whose text on ``page`` carries a small fragment printed as ``mark`` (a note call without a link)."""
        for ln in self.doc.lines:
            if ln["page"] != page:
                continue
            for frag in ln["frags"]:
                if frag[F_FLAGS] & SMALL and not frag[F_FLAGS] & MATH and frag[F_TEXT].strip() == mark:
                    block = self.block_of_line[ln["gi"]]
                    return block.id if block is not None else None
        return None

    def note_links(self, lines: List[Dict[str, Any]]) -> List[str]:
        """Tokens of the links printed in a footnote, on all its pages (one link, one token)."""
        from .linksig import merged_links

        pages = {ln["page"] for ln in lines}
        links = [l for l in self.doc.links if l["page"] in pages]
        tokens = (self.doc.links_token(l) for l, _ in merged_links(links, lines, self.profile["footnote_dest_kind"]))
        return [t for t in tokens if t]

    # -- printed page numbers ------------------------------------------------

    def read_page_labels(self) -> None:
        """Printed page number of each page, read from its footer or header."""
        labels: Dict[int, str] = {}
        for page in self.doc.pages:
            for role in ("footer", "header"):
                for ln in page["lines"]:
                    if ln["role"] != role:
                        continue
                    for tok in ln["text"].split():
                        if _PAGE_NUMBER_RE.fullmatch(tok):
                            labels[page["number"]] = tok
                            break
                    if page["number"] in labels:
                        break
                if page["number"] in labels:
                    break
        self.doc.page_labels = labels

    # -- driver ----------------------------------------------------------------

    def run(self) -> Document:
        self.read_page_labels()
        self.collect_lines()
        self.measure_margins()
        self.build_vocabulary()
        self.build_blocks()
        self.block_of_line = [None] * len(self.doc.lines)
        for block in self.doc.blocks:
            for gi in block.lines:
                self.block_of_line[gi] = block
        self.read_headings()
        self.set_paths()
        self.build_paragraphs()
        self.attach_links()
        self.fill_signatures()
        self.build_footnotes()
        for block in self.doc.blocks:
            if hasattr(block, "_heading"):
                delattr(block, "_heading")
        return self.doc


def segment(raw: Dict[str, Any], profile: Dict[str, Any], lang: Dict[str, Any]) -> Document:
    """Segment a raw document (with layout) into blocks, paragraphs and footnotes."""
    doc = Document(raw, profile, lang)
    doc.meta = dict(doc.meta, segmentation_version=SEGMENTATION_VERSION)
    return Segmenter(doc).run()


def block_to_dict(block: Block, with_text: bool = True) -> Dict[str, Any]:
    """Serialisable form of a block (lines are omitted)."""
    data = asdict(block)
    data.pop("lines")
    data["ref"] = block.ref
    data["n_lines"] = len(block.lines)
    if not with_text:
        for para in data["paragraphs"]:
            para.pop("text")
    return data
