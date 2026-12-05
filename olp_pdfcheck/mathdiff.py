"""Order-robust comparison of the math of two aligned blocks.

Tokens
    Every character of a math fragment is a token (the characters of the
    paragraph ``math`` signature), with where it comes from: paragraph,
    line, fragment, whether it is set small (a subscript or superscript),
    and whether it is *weak*.  A weak token is a letter whose reading as math
    is uncertain: a single letter standing alone between words that one of
    the documents also uses as a one-letter word ("a", "e"), or letters
    glued to an apostrophe ("['s").  Small text-font fragments with a
    run of four or more letters are words (a note set small), not scripts.

    *Shadow* tokens are single upright letters set in a text font, which
    are not read as math: a symbol such as a theory name may be set upright
    on one side and italic on the other.

Comparison
    The math of two blocks is compared as a multiset: tokens that appear on
    both sides cancel, whatever their order or the paragraph they fall in
    (reading order of diagrams, derivation trees, primes and scripts is not
    stable between two typesettings).  What is left over is located by a
    sequence alignment of the two token streams, so that each difference can
    be shown with its neighbours and classified:

    ``swap``     one or more tokens replaced by others (``-A +E``);
    ``script``   the same, but only subscripts/superscripts are involved;
    ``word``     a run of letters inside a formula differs (``-rank +...``);
    ``missing``  tokens of the source have no counterpart in the target;
    ``extra``    tokens of the target have no counterpart in the source;
    ``style``    a letter read as math on one side is an upright text
                 letter on the other.

Weak tokens left over are dropped.
"""

from __future__ import annotations

import difflib
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any, Dict, FrozenSet, Iterable, List, Optional, Sequence, Tuple

from .layout import F_FLAGS, F_FONT, F_HEIGHT, F_LEFT, F_TEXT, F_TOP, F_WIDTH, MATH, SMALL

_APOSTROPHES = "'\u2019"
_LONG_WORD_RE = re.compile(r"[^\W\d_]{4,}")
_WORD_RE = re.compile(r"[^\W\d_]{2,}")
#: A single letter joined by a hyphen to a word ("n-place", "k-ary").
_HYPHEN_LETTER_RE = re.compile(r"(?<![^\W_])([^\W\d_])[-\u2010](?=[^\W\d_]{2,})")


@dataclass
class Token:
    """One math character of a block."""

    ch: str
    para: int          # paragraph index inside the block
    line: int          # index into Document.lines
    frag: int          # fragment index inside the line
    script: str = ""   # "" (base line), "_" (subscript) or "^" (superscript)
    weak: bool = False  # uncertain math reading (possible one-letter word, glued to an apostrophe)
    word: bool = False  # part of a run of two or more letters inside one fragment


@dataclass
class BlockMath:
    """Math tokens and shadow letters of one block."""

    tokens: List[Token]
    shadows: List[Token]      # single upright text letters (a symbol set in a text font)
    soft: List[Token] = None  # letters before a hyphen in text ("n-place"): may be math on the other side

    def __post_init__(self):
        if self.soft is None:
            self.soft = []


@dataclass
class Change:
    """One located difference: source tokens replaced by target tokens."""

    kind: str                  # swap, script, word, missing, extra, style
    removed: List[Token]
    added: List[Token]
    src_context: str           # source tokens around the change, the change in brackets
    tgt_context: str           # target tokens around the change
    src_pos: int               # index in the source stream where the change sits
    tgt_pos: int

    @property
    def key(self) -> str:
        """Machine-readable form ``-abc +xyz``."""
        rem = "".join(t.ch for t in self.removed)
        add = "".join(t.ch for t in self.added)
        return " ".join(x for x in ((f"-{rem}" if rem else ""), (f"+{add}" if add else "")) if x)


# ---------------------------------------------------------------------------
# tokens
# ---------------------------------------------------------------------------


def paragraph_line_indices(block) -> List[List[int]]:
    """Line indices of each paragraph of a block.

    Paragraphs are consecutive runs of the block's lines, in order, so the
    lines are recovered from the paragraphs' line counts.
    """
    out: List[List[int]] = []
    pos = 0
    for para in block.paragraphs:
        out.append(list(block.lines[pos:pos + para.n_lines]))
        pos += para.n_lines
    return out


def footnote_mark_rects(doc) -> Dict[int, List[List[float]]]:
    """Rectangles of the footnote-call links, by page."""
    kind = doc.profile["footnote_dest_kind"]
    out: Dict[int, List[List[float]]] = {}
    for link in doc.links:
        target = link.get("target") or ""
        if re.split(r"[.:]", target, 1)[0] == kind:
            out.setdefault(link["page"], []).append(link["rect"])
    return out


def _inside(frag: list, rects: Sequence[Sequence[float]]) -> bool:
    cx = frag[F_LEFT] + frag[F_WIDTH] / 2
    cy = frag[F_TOP] + frag[F_HEIGHT] / 2
    return any(r[0] - 1 <= cx <= r[2] + 1 and r[1] - 2 <= cy <= r[3] + 2 for r in rects)


def _script_level(frag: list, line: Dict[str, Any]) -> str:
    """``_`` or ``^`` for small fragments below or above the middle of the line."""
    if not frag[F_FLAGS] & SMALL:
        return ""
    middle = (line["top"] + line["bottom"]) / 2
    centre = frag[F_TOP] + frag[F_HEIGHT] / 2
    return "_" if centre > middle else "^"


def _lone(frags: List[list], i: int) -> bool:
    """True when fragment i is set off by spaces (or a line end) on both sides."""
    frag = frags[i]
    text = frag[F_TEXT]
    size = max(frag[F_HEIGHT], 1.0)
    left = (i == 0 or text[:1].isspace() or frags[i - 1][F_TEXT][-1:].isspace()
            or frag[F_LEFT] - (frags[i - 1][F_LEFT] + frags[i - 1][F_WIDTH]) > 0.15 * size)
    right = (i == len(frags) - 1 or text[-1:].isspace() or frags[i + 1][F_TEXT][:1].isspace()
             or frags[i + 1][F_TEXT][:1] in _CLOSING_PUNCT
             or frags[i + 1][F_LEFT] - (frag[F_LEFT] + frag[F_WIDTH]) > 0.15 * size)
    return left and right


_CLOSING_PUNCT = ",.;:!?)"
_BRACKETS = "()[]{}\u27e8\u27e9|"


def _footnote_like(frag: list, frags: List[list], i: int, line: Dict[str, Any]) -> bool:
    """A raised small number glued to the end of a word: a footnote call without a link."""
    body = frag[F_TEXT].strip()
    if not body.isdigit() or _script_level(frag, line) != "^" or i == 0:
        return False
    prev = frags[i - 1]
    glued = frag[F_LEFT] - (prev[F_LEFT] + prev[F_WIDTH]) < 0.15 * max(frag[F_HEIGHT], 1.0)
    return glued and not prev[F_FLAGS] & MATH and prev[F_TEXT][-1:].isalpha()


def _small_print(lines: List[Dict[str, Any]]) -> bool:
    """True for a paragraph set mostly in small type (a caption, a note read as body text).

    There, small text is not a subscript or superscript.
    """
    total = sum(len(f[F_TEXT].strip()) for ln in lines for f in ln["frags"]) or 1
    small = sum(len(f[F_TEXT].strip()) for ln in lines for f in ln["frags"] if f[F_FLAGS] & SMALL)
    return small / total >= 0.5


def _bracket_shadows(body: str, frags: List[list], i: int) -> str:
    """Brackets of a text-font fragment that touch a math fragment ("$(x$)")."""
    out = ""
    if i > 0 and frags[i - 1][F_FLAGS] & MATH:
        lead = len(body) - len(body.lstrip(_BRACKETS))
        out += body[:lead]
    if i + 1 < len(frags) and frags[i + 1][F_FLAGS] & MATH:
        trail = len(body) - len(body.rstrip(_BRACKETS))
        out += body[len(body) - trail:] if trail else ""
    return out


def _after_apostrophe(frags: List[list], i: int) -> bool:
    if i == 0:
        return False
    return frags[i - 1][F_TEXT][-1:] in _APOSTROPHES or frags[i][F_TEXT].lstrip()[:1] in _APOSTROPHES


#: Accents that some fonts set as a separate glyph ("f \u00a8ur" for "f\u00fcr").
_SPACING_ACCENTS = "\u00a8\u00b4\u02c6\u02dc\u02c7\u02d8\u02da`"


def _before_accent(frags: List[list], i: int) -> bool:
    """True when the next fragment starts with a spacing accent: the letter is part of a word."""
    return i + 1 < len(frags) and frags[i + 1][F_TEXT].lstrip()[:1] in _SPACING_ACCENTS


def block_math(doc, block, weak_letters: FrozenSet[str],
               marks: Optional[Dict[int, List[List[float]]]] = None) -> BlockMath:
    """Math tokens (and shadow letters) of a block, in reading order.

    The characters are those of the paragraph ``math`` signature: every
    non-space character of a math fragment, and only letters and digits of
    text-font fragments read as math (punctuation next to them belongs to
    the sentence).  Footnote marks are skipped.
    """
    if marks is None:
        marks = footnote_mark_rects(doc)
    tokens: List[Token] = []
    shadows: List[Token] = []
    soft: List[Token] = []
    for p_idx, gis in enumerate(paragraph_line_indices(block)):
        small_print = _small_print([doc.lines[gi] for gi in gis])
        for gi in gis:
            line = doc.lines[gi]
            page_marks = marks.get(line["page"], [])
            frags, fonts = line["frags"], doc.fonts
            for v_idx, frag in enumerate(frags):
                f_idx = v_idx
                body = frag[F_TEXT].strip()
                if not body:
                    continue
                flags = frag[F_FLAGS]
                font = fonts.get(frag[F_FONT])
                text_font = bool(font and font["class"] == "text")
                if flags & SMALL and page_marks and _inside(frag, page_marks):
                    continue
                if (flags & SMALL and text_font and not flags & MATH
                        and (small_print or _footnote_like(frag, frags, v_idx, line))):
                    continue
                is_math = bool(flags & MATH) or bool(flags & SMALL and text_font and not _LONG_WORD_RE.search(body)
                                                     and not _small_caps(frag, frags, fonts))
                if not is_math:
                    if not text_font:
                        continue
                    if len(body) == 1 and body.isalpha() and body.casefold() not in weak_letters and not flags & SMALL:
                        shadows.append(Token(body, p_idx, gi, f_idx))
                    for match in _HYPHEN_LETTER_RE.finditer(body):
                        soft.append(Token(match.group(1), p_idx, gi, f_idx))
                    for ch in _bracket_shadows(body, frags, v_idx):
                        soft.append(Token(ch, p_idx, gi, f_idx))
                    continue
                chars = [ch for ch in body if ch.isalnum()] if text_font else [ch for ch in body if not ch.isspace()]
                letters = [ch for ch in chars if ch.isalpha()]
                lone_letter = (text_font and len(chars) == 1 and len(letters) == 1
                               and letters[0].casefold() in weak_letters and _lone(frags, v_idx))
                glued = text_font and bool(letters) and (_after_apostrophe(frags, v_idx)
                                                         or _before_accent(frags, v_idx))
                word = bool(_WORD_RE.search(body))
                level = _script_level(frag, line)
                for ch in chars:
                    tokens.append(Token(ch, p_idx, gi, f_idx, level,
                                        lone_letter or (glued and ch.isalpha()), word and ch.isalpha()))
    return BlockMath(tokens, shadows, soft)


def _small_caps(frag: list, frags: List[list], fonts: Dict[int, Dict[str, Any]]) -> bool:
    """True for an upright run of small capitals sitting on the baseline (a rule name such as "MP").

    Subscripts sit below the baseline and superscripts above it; small
    capitals share the baseline of the normal-size text of the line.
    """
    letters = [ch for ch in frag[F_TEXT] if ch.isalpha()]
    font = fonts.get(frag[F_FONT])
    if len(letters) < 2 or not all(ch.isupper() for ch in letters) or (font and font["italic"]):
        return False
    bottoms = sorted(f[F_TOP] + f[F_HEIGHT] for f in frags
                     if not f[F_FLAGS] & (SMALL | MATH) and f[F_TEXT].strip()
                     and (fonts.get(f[F_FONT]) or {}).get("class") == "text")
    if not bottoms:
        return False
    base = bottoms[len(bottoms) // 2]
    return base - 1.5 <= frag[F_TOP] + frag[F_HEIGHT] <= base + 0.3


# ---------------------------------------------------------------------------
# comparison
# ---------------------------------------------------------------------------


def residue(src: Sequence[Token], tgt: Sequence[Token]) -> Tuple[Counter, Counter]:
    """Multiset difference of two token streams: (only in source, only in target)."""
    a = Counter(t.ch for t in src)
    b = Counter(t.ch for t in tgt)
    return a - b, b - a


def _context(tokens: Sequence[Token], start: int, end: int, width: int) -> str:
    left = "".join(t.ch for t in tokens[max(0, start - width):start])
    mid = "".join(t.ch for t in tokens[start:end])
    right = "".join(t.ch for t in tokens[end:end + width])
    return f"{left}[{mid}]{right}"


def _classify(removed: List[Token], added: List[Token]) -> str:
    both = removed + added
    many_letters = (sum(t.ch.isalpha() for t in removed) >= 2 or sum(t.ch.isalpha() for t in added) >= 2)
    if any(t.word for t in both) and many_letters:
        return "word"
    if all(t.script for t in both):
        return "script"
    if removed and added:
        return "swap"
    return "missing" if removed else "extra"


def _merge(changes: List["_Raw"], gap: int) -> List["_Raw"]:
    """Join changes that touch each other on both sides (one edit split by the aligner)."""
    out: List[_Raw] = []
    for ch in sorted(changes, key=lambda c: (c.s0, c.t0)):
        if out and ch.s0 - out[-1].s1 <= gap and ch.t0 - out[-1].t1 <= gap:
            last = out[-1]
            last.rem += ch.rem
            last.add += ch.add
            last.s1 = max(last.s1, ch.s1)
            last.t1 = max(last.t1, ch.t1)
        else:
            out.append(ch)
    return out


@dataclass
class _Raw:
    rem: List[int]
    add: List[int]
    s0: int
    s1: int
    t0: int
    t1: int


def compare_tokens(src: Sequence[Token], tgt: Sequence[Token], width: int = 4,
                   src_shadows: Sequence[Token] = (), tgt_shadows: Sequence[Token] = (),
                   cancel_src: Optional[Counter] = None, cancel_tgt: Optional[Counter] = None,
                   merge_gap: int = 1) -> List[Change]:
    """Differences between two token streams that do not come from order alone.

    The multiset residue fixes how many tokens of each character are really
    missing or extra; ``cancel_src`` / ``cancel_tgt`` remove from it tokens
    accounted for elsewhere (material that fell into a neighbouring block).
    A sequence alignment says where the rest sits.  Within the changed
    stretches, replacements are served first (they are the likely real
    edits), then pure deletions and insertions.  Weak tokens are dropped;
    leftover letters that match a shadow letter of the other side become
    ``style`` changes.
    """
    only_src, only_tgt = residue(src, tgt)
    if cancel_src:
        only_src = only_src - cancel_src
    if cancel_tgt:
        only_tgt = only_tgt - cancel_tgt
    if not only_src and not only_tgt:
        return []
    matcher = difflib.SequenceMatcher(None, [t.ch for t in src], [t.ch for t in tgt], autojunk=False)
    ops = [op for op in matcher.get_opcodes() if op[0] != "equal"]
    ops.sort(key=lambda op: (op[0] != "replace", op[1], op[3]))
    budget_s = Counter(only_src)
    budget_t = Counter(only_tgt)
    raws: List[_Raw] = []
    for tag, i1, i2, j1, j2 in ops:
        rem_idx = []
        for i in range(i1, i2):
            if budget_s[src[i].ch] > 0:
                budget_s[src[i].ch] -= 1
                rem_idx.append(i)
        add_idx = []
        for j in range(j1, j2):
            if budget_t[tgt[j].ch] > 0:
                budget_t[tgt[j].ch] -= 1
                add_idx.append(j)
        rem_idx = [i for i in rem_idx if not src[i].weak]
        add_idx = [j for j in add_idx if not tgt[j].weak]
        if not rem_idx and not add_idx:
            continue
        raws.append(_Raw(rem_idx, add_idx,
                         rem_idx[0] if rem_idx else i1, rem_idx[-1] + 1 if rem_idx else i1,
                         add_idx[0] if add_idx else j1, add_idx[-1] + 1 if add_idx else j1))
    raws = _merge(raws, merge_gap)
    shadow_t = Counter(t.ch for t in tgt_shadows)
    shadow_s = Counter(t.ch for t in src_shadows)
    changes: List[Change] = []
    for raw in raws:
        rem = [src[i] for i in raw.rem]
        add = [tgt[j] for j in raw.add]
        # a lone letter missing on one side that the other side sets as an upright text letter
        if len(rem) == 1 and not add and shadow_t[rem[0].ch] > 0:
            shadow_t[rem[0].ch] -= 1
            kind = "style"
        elif len(add) == 1 and not rem and shadow_s[add[0].ch] > 0:
            shadow_s[add[0].ch] -= 1
            kind = "style"
        else:
            kind = _classify(rem, add)
        changes.append(Change(kind, rem, add, _context(src, raw.s0, raw.s1, width),
                              _context(tgt, raw.t0, raw.t1, width), raw.s0, raw.t0))
    return changes


def cancel_displaced(residues: List[Tuple[Counter, Counter]], window: int = 3, min_size: int = 3,
                     min_share: float = 0.8) -> List[Tuple[Counter, Counter]]:
    """Tokens of a block residue found in the opposite residue of a nearby block.

    Text of a drawing or table stays in the text block where it falls on the
    page, which depends on the pagination: a diagram may land in block ``i``
    on one side and in block ``i+1`` on the other.  When at least
    ``min_share`` of a residue of at least ``min_size`` tokens is found in the
    opposite residue of a block within ``window``, the common tokens are
    cancelled on both blocks.  Returns, per block, the counters to cancel
    (source side, target side).
    """
    rest = [[Counter(s), Counter(t)] for s, t in residues]
    cancel = [(Counter(), Counter()) for _ in residues]
    order = sorted(range(len(rest)), key=lambda i: -(sum(rest[i][0].values()) + sum(rest[i][1].values())))
    for i in order:
        for side in (0, 1):
            mine = rest[i][side]
            size = sum(mine.values())
            if size < min_size:
                continue
            for j in sorted(range(max(0, i - window), min(len(rest), i + window + 1)), key=lambda j: abs(j - i)):
                if j == i:
                    continue
                other = rest[j][1 - side]
                common = mine & other
                if sum(common.values()) >= min_share * size:
                    cancel[i][side].update(common)
                    cancel[j][1 - side].update(common)
                    rest[i][side] = mine - common
                    rest[j][1 - side] = other - common
                    break
    return cancel


# ---------------------------------------------------------------------------
# systematic substitutions
# ---------------------------------------------------------------------------


def swap_key(change: Change) -> Optional[str]:
    """Key of a replacement that may repeat across blocks (``-x +y``); None otherwise."""
    if change.removed and change.added and change.kind != "style":
        return change.key
    return None


def substitution_table(changes_by_block: Iterable[Tuple[Any, List[Change]]]) -> Dict[str, Dict[str, Any]]:
    """Every replacement with its number of occurrences and the blocks it occurs in."""
    count: Counter = Counter()
    blocks: Dict[str, List[Any]] = {}
    for ref, changes in changes_by_block:
        for change in changes:
            key = swap_key(change)
            if key is None:
                continue
            count[key] += 1
            seen = blocks.setdefault(key, [])
            if ref not in seen:
                seen.append(ref)
    return {k: {"count": count[k], "blocks": blocks[k]} for k in count}


def systematic_keys(table: Dict[str, Dict[str, Any]], min_blocks: int, min_count: int) -> List[str]:
    """Replacements seen in at least ``min_blocks`` blocks and ``min_count`` times."""
    return sorted(k for k, v in table.items() if len(v["blocks"]) >= min_blocks and v["count"] >= min_count)
