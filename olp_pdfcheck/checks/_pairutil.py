"""Helpers shared by the cross checks of block signatures (not a check module)."""

from __future__ import annotations

import difflib
from collections import Counter
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .. import sentences
from ..mathdiff import cancel_displaced
from ..pairsig import Item


def aligned_paragraph(pair, side: str, index: int) -> Optional[int]:
    """Index of the paragraph aligned with paragraph ``index`` of ``side`` (first of a group)."""
    for s_idx, t_idx in pair.paragraphs:
        mine, other = (s_idx, t_idx) if side == "src" else (t_idx, s_idx)
        if index in mine and other:
            return other[0]
    return None


def item_excerpt(doc, block, item: Item) -> str:
    return sentences.excerpt_at(doc, block, item.para, item.line, item.frag)


def _item_offset(doc, block, item: Item) -> int:
    """Character offset of an item in the text of its paragraph."""
    start = sentences.line_offsets(doc, block, item.para).get(item.line, 0)
    return start + sum(len(f[6]) for f in doc.lines[item.line]["frags"][:item.frag])


def excerpts(ctx, pair, removed: Sequence[Item], added: Sequence[Item],
             src_items: Optional[Sequence[Item]] = None,
             tgt_items: Optional[Sequence[Item]] = None) -> Tuple[str, str, Any, Any]:
    """Source and target excerpts (and pages) for a difference of block items.

    Each side shows the sentence of its first leftover item.  A side
    without leftover items shows where the difference is on that side: the
    place of an item with the same value as the other side's (when the
    other side has one more of it), or else the paragraph aligned with the
    other side's item, at the same relative position in the paragraph.
    ``src_items`` and ``tgt_items`` are all the items of each block.
    """
    s_item = removed[0] if removed else None
    t_item = added[0] if added else None
    out_t: List[str] = []
    out_p: List[Any] = []
    for side, doc, block, item, other_item, mine in (
            ("src", ctx.src, pair.src, s_item, t_item, src_items),
            ("tgt", ctx.tgt, pair.tgt, t_item, s_item, tgt_items)):
        if item is not None:
            out_t.append(item_excerpt(doc, block, item))
            out_p.append(doc.lines[item.line]["page"])
            continue
        other_side = "tgt" if side == "src" else "src"
        other_doc, other_block = (ctx.tgt, pair.tgt) if side == "src" else (ctx.src, pair.src)
        index = None
        if other_item is not None:
            index = aligned_paragraph(pair, other_side, other_item.para)
        if index is None or index >= len(block.paragraphs):
            index = 0
        same = [i for i in (mine or []) if other_item is not None and i.value == other_item.value]
        if same:
            near = min(same, key=lambda i: abs(i.para - index))
            out_t.append(item_excerpt(doc, block, near))
            out_p.append(doc.lines[near.line]["page"])
            continue
        para = block.paragraphs[index] if block.paragraphs else None
        if para is None:
            out_t.append("")
            out_p.append(None)
            continue
        pos = 0
        if other_item is not None:
            other_text = other_block.paragraphs[other_item.para].text
            share = _item_offset(other_doc, other_block, other_item) / max(1, len(other_text))
            pos = int(share * len(para.text))
        out_t.append(sentences.around(para.text, pos))
        out_p.append(para.page)
    return out_t[0], out_t[1], out_p[0], out_p[1]


def residues(pairs_items: Sequence[Tuple[Sequence[Item], Sequence[Item]]]) -> List[Tuple[Counter, Counter]]:
    """Multiset residue of every block pair: (only in source, only in target)."""
    out = []
    for a, b in pairs_items:
        ca = Counter(i.value for i in a)
        cb = Counter(i.value for i in b)
        out.append((ca - cb, cb - ca))
    return out


def displaced(res: List[Tuple[Counter, Counter]], window: int, long_len: int = 3) -> List[Tuple[Counter, Counter]]:
    """Cancel items that moved to a nearby block (pagination of figures and boxes).

    A single item is accepted as moved only when it is long (``long_len``
    characters or more: a year, a page-independent label); shorter items
    must move as a group of at least two.
    """
    longs = [(Counter({k: v for k, v in s.items() if len(k) >= long_len}),
              Counter({k: v for k, v in t.items() if len(k) >= long_len})) for s, t in res]
    first = cancel_displaced(longs, window=window, min_size=1, min_share=0.8)
    rest = [(s - c[0], t - c[1]) for (s, t), c in zip(res, first)]
    second = cancel_displaced(rest, window=window, min_size=2, min_share=0.8)
    return [(a[0] + b[0], a[1] + b[1]) for a, b in zip(first, second)]


def leftover(items: Sequence[Item], allowed: Counter, other: Optional[Sequence[Item]] = None) -> List[Item]:
    """Items of a block that are part of its residue (in order).

    When the other side's items are given, the items left unmatched by a
    sequence alignment are preferred, so the excerpt shows the place where
    the difference is rather than the first item with the same value.
    """
    budget = Counter(allowed)
    unmatched = set(range(len(items)))
    if other is not None:
        sm = difflib.SequenceMatcher(a=[i.value for i in items], b=[i.value for i in other], autojunk=False)
        for block in sm.get_matching_blocks():
            unmatched -= set(range(block.a, block.a + block.size))
    chosen = []
    for preferred in (True, False):
        for idx, it in enumerate(items):
            if (idx in unmatched) == preferred and budget[it.value] > 0 and idx not in chosen:
                budget[it.value] -= 1
                chosen.append(idx)
    return [items[i] for i in sorted(chosen)]


def counter_detail(removed: Sequence[Item], added: Sequence[Item], limit: int = 8) -> str:
    """``-a -b +c`` in order of appearance, shortened after ``limit`` items per side."""
    def part(sign: str, items: Sequence[Item]) -> List[str]:
        vals = [sign + i.value for i in items[:limit]]
        if len(items) > limit:
            vals.append(f"{sign}...({len(items) - limit} more)")
        return vals
    return " ".join(part("-", removed) + part("+", added))


def extracted(ctx) -> bool:
    """True when both documents carry extracted lines (not bare block lists, as in tests)."""
    return hasattr(ctx.src, "lines") and hasattr(ctx.tgt, "lines")
