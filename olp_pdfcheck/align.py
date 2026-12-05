"""Alignment of two segmented documents.

Anchors
    The structural anchors of both documents are aligned by their sequence of
    types, with the printed number as confirmation.  First a longest-match
    alignment of ``(kind, number)`` tokens fixes the long stretches where
    everything agrees; each stretch in between is aligned by dynamic
    programming on the kind alone, with a bonus for equal numbers, so that a
    block missing on one side, or a numbering shift, is located precisely.
    Pairs left over on both sides with the same kind and number are reported
    as moved (``anchor-order``).

Blocks
    Aligned anchors give aligned blocks; the front blocks are paired.

Paragraphs
    Inside an aligned block pair, paragraphs are paired by position when the
    counts are equal, otherwise by dynamic programming over their sizes
    (1-1, 1-0, 0-1, 2-1 and 1-2 steps), using the language ratio measured on
    the whole pair.
"""

from __future__ import annotations

import difflib
import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from . import config as cfg
from .segment import Block, Document, Paragraph

MATCHED = "matched"
SOURCE_ONLY = "source-only"
TARGET_ONLY = "target-only"
NUMBER_MISMATCH = "number-mismatch"
LABEL_MISMATCH = "label-mismatch"
MOVED = "moved"
#: The number could be read on one side only (a reading limit, not a finding).
NUMBER_UNREAD = "number-unread"


@dataclass
class BlockPair:
    """Two aligned blocks (either side may be missing)."""

    index: int
    src: Optional[Block]
    tgt: Optional[Block]
    status: str
    label_issue: Optional[str] = None      # detail of a label mismatch
    paragraphs: List[Tuple[List[int], List[int]]] = field(default_factory=list)

    @property
    def kind(self) -> str:
        return (self.src or self.tgt).kind  # type: ignore[union-attr]


@dataclass
class Alignment:
    """Result of aligning two documents."""

    pairs: List[BlockPair]
    ratio: float                          # target/source letters over matched blocks

    def matched(self) -> List[BlockPair]:
        return [p for p in self.pairs if p.src is not None and p.tgt is not None]


# ---------------------------------------------------------------------------
# anchors
# ---------------------------------------------------------------------------


def _token(block: Block) -> str:
    return f"{block.kind}|{block.number or ''}"


def _dp_region(src: Sequence[Block], tgt: Sequence[Block]) -> List[Tuple[Optional[int], Optional[int]]]:
    """Align two short block runs by kind (equal numbers preferred)."""
    n, m = len(src), len(tgt)
    if n == 0 or m == 0:
        return [(i, None) for i in range(n)] + [(None, j) for j in range(m)]
    if n * m > 4_000_000:  # keep memory bounded on pathological inputs
        return _greedy_region(src, tgt)
    gap = 0.0
    score = [[0.0] * (m + 1) for _ in range(n + 1)]
    move = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        move[i][0] = 1
    for j in range(1, m + 1):
        move[0][j] = 2
    for i in range(1, n + 1):
        si = src[i - 1]
        row, prev = score[i], score[i - 1]
        mrow = move[i]
        for j in range(1, m + 1):
            best, how = prev[j] + gap, 1
            if row[j - 1] + gap > best:
                best, how = row[j - 1] + gap, 2
            tj = tgt[j - 1]
            if si.kind == tj.kind:
                s = prev[j - 1] + 2.0 + (1.0 if si.number and si.number == tj.number else 0.0)
                if s > best:
                    best, how = s, 3
            row[j] = best
            mrow[j] = how
    out: List[Tuple[Optional[int], Optional[int]]] = []
    i, j = n, m
    while i > 0 or j > 0:
        how = move[i][j]
        if how == 3:
            out.append((i - 1, j - 1))
            i, j = i - 1, j - 1
        elif how == 1:
            out.append((i - 1, None))
            i -= 1
        else:
            out.append((None, j - 1))
            j -= 1
    out.reverse()
    return out


def _greedy_region(src: Sequence[Block], tgt: Sequence[Block]) -> List[Tuple[Optional[int], Optional[int]]]:
    matcher = difflib.SequenceMatcher(a=[b.kind for b in src], b=[b.kind for b in tgt], autojunk=False)
    out: List[Tuple[Optional[int], Optional[int]]] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            out.extend((i1 + k, j1 + k) for k in range(i2 - i1))
        else:
            out.extend((i, None) for i in range(i1, i2))
            out.extend((None, j) for j in range(j1, j2))
    return out


def align_anchor_sequences(src: Sequence[Block], tgt: Sequence[Block]) -> List[Tuple[Optional[int], Optional[int]]]:
    """Align two block sequences; return index pairs in document order."""
    matcher = difflib.SequenceMatcher(a=[_token(b) for b in src], b=[_token(b) for b in tgt], autojunk=False)
    out: List[Tuple[Optional[int], Optional[int]]] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            out.extend((i1 + k, j1 + k) for k in range(i2 - i1))
            continue
        for a, b in _dp_region(src[i1:i2], tgt[j1:j2]):
            out.append((None if a is None else i1 + a, None if b is None else j1 + b))
    return out


def _word_kinds(lang: Dict, word: str) -> List[str]:
    """Kinds whose label words include ``word``, as printed or without the punctuation after it."""
    kinds = cfg.label_kinds(lang, word)
    bare = word.rstrip(".:,;")
    if not kinds and bare and bare != word:
        kinds = cfg.label_kinds(lang, bare)
    return kinds


def label_issue(src: Block, tgt: Block, src_lang: Dict, tgt_lang: Dict, profile: Dict) -> Optional[str]:
    """Return a description when the printed target label does not fit the kind.

    The check is made only for kinds that the target language file lists,
    and not when the source label belongs to the same other kind.  The
    label fits when a label word of the kind occurs as a word anywhere in
    the heading run set in label style (for a proof: the whole styled run,
    so "Second proof" and "Proof sketch" both fit), punctuation after the
    word left out.
    """
    if src.kind in profile["label_free_kinds"] or not tgt.label:
        return None
    if src.kind not in tgt_lang["labels"]:
        return None
    words = tgt.label.split()
    if profile.get("kind_styles", {}).get(tgt.kind) == "proof" and tgt.title:
        words += tgt.title.split()
    if any(src.kind in _word_kinds(tgt_lang, w) for w in words):
        return None
    tgt_kinds = _word_kinds(tgt_lang, tgt.label)
    # the source shows a label of the same other kind: the block start was
    # read on another heading on both sides, which says nothing about the
    # translation
    if tgt_kinds and src.label and _word_kinds(src_lang, src.label) == tgt_kinds:
        return None
    if not tgt_kinds:
        return f"unknown-label:{tgt.label}"
    return f"label-of:{','.join(tgt_kinds)}"


def _align_streams(sblocks: List[Block], tblocks: List[Block], floats: set) -> List[Tuple[Optional[int], Optional[int]]]:
    """Align text blocks and float blocks separately, then merge in source order.

    Floats are placed by the typesetter where they fit, so their position
    among the text anchors differs between two typesettings of the same
    source; only their order among themselves is meaningful.
    """
    s_flow = [i for i, b in enumerate(sblocks) if b.kind not in floats]
    t_flow = [j for j, b in enumerate(tblocks) if b.kind not in floats]
    s_flt = [i for i, b in enumerate(sblocks) if b.kind in floats]
    t_flt = [j for j, b in enumerate(tblocks) if b.kind in floats]
    out: List[Tuple[Optional[int], Optional[int]]] = []
    for s_idx, t_idx in ((s_flow, t_flow), (s_flt, t_flt)):
        for a, b in align_anchor_sequences([sblocks[i] for i in s_idx], [tblocks[j] for j in t_idx]):
            out.append((None if a is None else s_idx[a], None if b is None else t_idx[b]))
    # order: by source position; target-only entries go after the source
    # block that precedes them in their own stream
    def key(pair):
        i, j = pair
        if i is not None:
            return (i, 0, j if j is not None else -1)
        prev = [p for p in out if p[1] is not None and p[1] < j and p[0] is not None]
        anchor = max((p[0] for p in prev), default=-1)
        return (anchor, 1, j)
    return sorted(out, key=key)


def align_documents(src: Document, tgt: Document) -> Alignment:
    """Align the blocks of two documents and the paragraphs inside them."""
    sblocks = [b for b in src.blocks if b.kind != "front"]
    tblocks = [b for b in tgt.blocks if b.kind != "front"]
    floats = {k for k, style in src.profile["kind_styles"].items() if style == "float"}
    raw_pairs = _align_streams(sblocks, tblocks, floats)
    # moved blocks: unpaired on both sides with the same kind and number
    src_only = {i: sblocks[i] for i, j in raw_pairs if j is None}
    tgt_only = {j: tblocks[j] for i, j in raw_pairs if i is None}
    by_token: Dict[str, List[int]] = {}
    for j, b in sorted(tgt_only.items()):
        if b.number:
            by_token.setdefault(_token(b), []).append(j)
    moved: Dict[int, int] = {}
    for i, b in sorted(src_only.items()):
        cands = by_token.get(_token(b)) if b.number else None
        if cands:
            moved[i] = cands.pop(0)
    moved_tgt = set(moved.values())

    pairs: List[BlockPair] = []
    front_s = src.blocks[0] if src.blocks and src.blocks[0].kind == "front" else None
    front_t = tgt.blocks[0] if tgt.blocks and tgt.blocks[0].kind == "front" else None
    pairs.append(BlockPair(0, front_s, front_t, MATCHED))
    for i, j in raw_pairs:
        if i is None and j in moved_tgt:
            continue
        if j is None and i in moved:
            s, t = sblocks[i], tblocks[moved[i]]
            pairs.append(BlockPair(len(pairs), s, t, MOVED))
            continue
        s = sblocks[i] if i is not None else None
        t = tblocks[j] if j is not None else None
        if s is None:
            pairs.append(BlockPair(len(pairs), None, t, TARGET_ONLY))
        elif t is None:
            pairs.append(BlockPair(len(pairs), s, None, SOURCE_ONLY))
        else:
            pairs.append(BlockPair(len(pairs), s, t, MATCHED))
    for pair in pairs:
        if pair.src is None or pair.tgt is None or pair.src.kind == "front":
            continue
        issue = label_issue(pair.src, pair.tgt, src.lang, tgt.lang, src.profile)
        pair.label_issue = issue
        if pair.status == MATCHED:
            if bool(pair.src.number) != bool(pair.tgt.number):
                pair.status = NUMBER_UNREAD
            elif (pair.src.number or "") != (pair.tgt.number or ""):
                pair.status = NUMBER_MISMATCH
            elif issue:
                pair.status = LABEL_MISMATCH
    ratio = _language_ratio(pairs)
    for pair in pairs:
        if pair.src is not None and pair.tgt is not None:
            pair.paragraphs = align_paragraphs(pair.src.paragraphs, pair.tgt.paragraphs, ratio)
    return Alignment(pairs=pairs, ratio=ratio)


# ---------------------------------------------------------------------------
# paragraphs
# ---------------------------------------------------------------------------


def _language_ratio(pairs: List[BlockPair]) -> float:
    s = t = 0
    for pair in pairs:
        if pair.src is None or pair.tgt is None:
            continue
        s += sum(len(p.letters) for p in pair.src.paragraphs)
        t += sum(len(p.letters) for p in pair.tgt.paragraphs)
    return round(t / s, 4) if s else 1.0


def _size(paras: Sequence[Paragraph]) -> Tuple[int, int]:
    return sum(len(p.letters) for p in paras), sum(len(p.math) for p in paras)


def _cost(src: Sequence[Paragraph], tgt: Sequence[Paragraph], ratio: float) -> float:
    ls, ms = _size(src)
    lt, mt = _size(tgt)
    cost = abs(math.log((lt + 20.0) / (ls * ratio + 20.0)))
    cost += abs(math.log((mt + 5.0) / (ms + 5.0)))
    if src[0].kind != tgt[0].kind:
        cost += 1.0
    return cost


def align_paragraphs(src: List[Paragraph], tgt: List[Paragraph], ratio: float) -> List[Tuple[List[int], List[int]]]:
    """Pair paragraphs of two aligned blocks; return (source, target) index lists."""
    n, m = len(src), len(tgt)
    if n == m:
        return [([i], [i]) for i in range(n)]
    if n == 0 or m == 0:
        return [([i], []) for i in range(n)] + [([], [j]) for j in range(m)]
    skip = 2.5
    merge = 0.6
    inf = float("inf")
    cost = [[inf] * (m + 1) for _ in range(n + 1)]
    back: List[List[Optional[Tuple[int, int]]]] = [[None] * (m + 1) for _ in range(n + 1)]
    cost[0][0] = 0.0
    steps = ((1, 1), (1, 0), (0, 1), (2, 1), (1, 2))
    for i in range(n + 1):
        for j in range(m + 1):
            base = cost[i][j]
            if base == inf:
                continue
            for di, dj in steps:
                a, b = i + di, j + dj
                if a > n or b > m:
                    continue
                if di and dj:
                    c = _cost(src[i:a], tgt[j:b], ratio) + (merge if di + dj > 2 else 0.0)
                else:
                    c = skip
                if base + c < cost[a][b]:
                    cost[a][b] = base + c
                    back[a][b] = (di, dj)
    out: List[Tuple[List[int], List[int]]] = []
    i, j = n, m
    while i > 0 or j > 0:
        di, dj = back[i][j]  # type: ignore[misc]
        out.append((list(range(i - di, i)), list(range(j - dj, j))))
        i, j = i - di, j - dj
    out.reverse()
    return out
