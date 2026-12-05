"""Math of aligned blocks: formulas, symbols, scripts (see :mod:`olp_pdfcheck.mathdiff`).

Findings
    ``math-diff``        the math of a block differs (one finding per block,
                         with the number of differences and the first ones);
    ``math-style``       a letter is math on one side and an upright text
                         letter on the other (same symbol, other font);
    ``math-systematic``  the same replacement (``-x +y``) in many blocks,
                         reported once with its count (informative, low).
                         A repeated replacement is not a change of notation
                         as a rule: it is often one correction made in
                         every copy of a repeated passage.  Its occurrences
                         stay in the ``math-diff`` finding of each block.

The comparison is a multiset one at block level, so differences of reading
order (diagrams, derivation trees, scripts and primes) give no finding.
Tables: ``math-substitutions.tsv`` (every replacement, its count and
blocks) and ``math-changes.tsv`` (every individual change, one per row,
with its block, pages and context on both sides: the ``math-diff`` detail
shows only the first ones).
"""

from __future__ import annotations

from collections import Counter, OrderedDict
from typing import Any, Dict, List, Tuple

from .. import mathdiff as md
from .. import sentences
from ..align import BlockPair
from . import _pairutil as pu
from . import check, page_ref


#: Changes listed in a finding's detail before "... +n more".
DETAIL_MAX = 4


def weak_letters(ctx) -> frozenset:
    """Letters that either document uses as one-letter words."""
    return frozenset(ctx.src.layout.get("one_letter_words", "")) | frozenset(ctx.tgt.layout.get("one_letter_words", ""))


def pair_changes(ctx) -> List[Tuple[BlockPair, List[md.Change]]]:
    """Math changes of every aligned block pair (computed once per context)."""
    cached = getattr(ctx, "_math_changes", None)
    if cached is not None:
        return cached
    weak = weak_letters(ctx)
    ms, mt = md.footnote_mark_rects(ctx.src), md.footnote_mark_rects(ctx.tgt)
    pairs = ctx.alignment.matched()
    maths = [(md.block_math(ctx.src, p.src, weak, ms), md.block_math(ctx.tgt, p.tgt, weak, mt)) for p in pairs]
    residues = [md.residue(a.tokens, b.tokens) for a, b in maths]
    cancel = md.cancel_displaced(
        residues,
        window=int(ctx.threshold("math_displaced_window", 8)),
        min_size=int(ctx.threshold("math_displaced_min_tokens", 2)),
        min_share=float(ctx.threshold("math_displaced_min_share", 0.8)),
    )
    out = []
    for pair, (a, b), (cs, ct) in zip(pairs, maths, cancel):
        # a letter joined to a word by a hyphen on one side ("n-place") may be math on the other
        cs = cs + Counter(t.ch for t in b.soft)
        ct = ct + Counter(t.ch for t in a.soft)
        changes = md.compare_tokens(a.tokens, b.tokens, src_shadows=a.shadows, tgt_shadows=b.shadows,
                                    cancel_src=cs, cancel_tgt=ct)
        if changes:
            out.append((pair, changes))
    ctx._math_changes = out
    return out


def sentence_at(doc, block, token: md.Token, limit: int = 300) -> str:
    """The sentence of the paragraph text around a token (at most ``limit`` characters)."""
    return sentences.excerpt_at(doc, block, token.para, token.line, token.frag, limit)


def _detail(changes: List[md.Change]) -> str:
    kinds = OrderedDict()
    for c in changes:
        kinds[c.kind] = kinds.get(c.kind, 0) + 1
    head = f"n={len(changes)} " + ",".join(f"{k}:{v}" for k, v in kinds.items())
    parts = [f"{c.kind} {c.key} {c.src_context}->{c.tgt_context}" for c in changes[:DETAIL_MAX]]
    if len(changes) > DETAIL_MAX:
        parts.append(f"... +{len(changes) - DETAIL_MAX} more")
    return head + " | " + " | ".join(parts)


def _locate(ctx, pair: BlockPair, change: md.Change) -> Tuple[str, str, Any, Any]:
    """Excerpts for one change, falling back to the nearest token on the side without tokens."""
    weak = weak_letters(ctx)
    out_t, out_p = [], []
    for side, doc, block, toks, pos in (("src", ctx.src, pair.src, change.removed, change.src_pos),
                                         ("tgt", ctx.tgt, pair.tgt, change.added, change.tgt_pos)):
        tok = toks[0] if toks else None
        if tok is None:
            stream = md.block_math(doc, block, weak).tokens
            tok = stream[min(pos, len(stream) - 1)] if stream else None
        if tok is None:
            out_t.append(block.paragraphs[0].text if block.paragraphs else "")
            out_p.append(None)
        else:
            out_t.append(sentence_at(doc, block, tok))
            out_p.append(doc.lines[tok.line]["page"])
    return out_t[0], out_t[1], out_p[0], out_p[1]


def _systematic(ctx) -> Tuple[Dict[str, Dict[str, Any]], set]:
    cached = getattr(ctx, "_math_systematic", None)
    if cached is not None:
        return cached
    changes = pair_changes(ctx)
    table = md.substitution_table((p.index, ch) for p, ch in changes)
    keys = set(md.systematic_keys(table, int(ctx.threshold("math_systematic_min_blocks", 3)),
                                  int(ctx.threshold("math_systematic_min_count", 3))))
    ctx._math_systematic = (table, keys)
    return table, keys


CHANGES_HEADER = ["pair", "anchor", "page_source", "page_target", "kind", "removed", "added",
                  "repeated", "context_source", "context_target"]


def _token_page(ctx, doc, block, toks: List[md.Token], pos: int):
    """Page of the first token of a change; on the side without tokens, of the token at the change's place."""
    tok = toks[0] if toks else None
    if tok is None:
        stream = md.block_math(doc, block, weak_letters(ctx)).tokens
        tok = stream[min(pos, len(stream) - 1)] if stream else None
    return doc.lines[tok.line]["page"] if tok is not None else block.page_first


def _change_rows(ctx, systematic: set) -> List[List[Any]]:
    """One row per individual math change of every block (style changes left out), nothing truncated."""
    rows = []
    for pair, changes in pair_changes(ctx):
        for c in changes:
            if c.kind == "style":
                continue
            rows.append([
                pair.index, pair.src.ref,
                page_ref(ctx.src, _token_page(ctx, ctx.src, pair.src, c.removed, c.src_pos)),
                page_ref(ctx.tgt, _token_page(ctx, ctx.tgt, pair.tgt, c.added, c.tgt_pos)),
                c.kind, "".join(t.ch for t in c.removed), "".join(t.ch for t in c.added),
                "yes" if md.swap_key(c) in systematic else "no", c.src_context, c.tgt_context,
            ])
    return rows


@check("math-diff", analysis="B", scope="pair", types=["math-diff", "math-style"])
def math_diff(ctx):
    """The math of an aligned block differs (order-independent; one finding per block).

    Every change of the block counts, repeated replacements included (they
    are corrections made in several places as often as changes of
    notation).  All changes, one per row, go to ``math-changes.tsv``.
    """
    if not pu.extracted(ctx):
        return
    table, systematic = _systematic(ctx)
    ctx.add_table("math-changes.tsv", CHANGES_HEADER, _change_rows(ctx, systematic))
    for pair, changes in pair_changes(ctx):
        kept = [c for c in changes if c.kind != "style"]
        style = [c for c in changes if c.kind == "style"]
        for ftype, group in (("math-diff", kept), ("math-style", style)):
            if not group:
                continue
            ts, tt, ps, pt = _locate(ctx, pair, group[0])
            yield ctx.finding(ftype, pair=pair, page_source=ps, page_target=pt,
                              text_source=ts, text_target=tt, detail=_detail(group))


@check("math-systematic", analysis="B", scope="pair", types=["math-systematic"])
def math_systematic(ctx):
    """The same math replacement occurs in many blocks (informative; each block keeps its math-diff)."""
    if not pu.extracted(ctx):
        return
    table, systematic = _systematic(ctx)
    by_index = {p.index: (p, ch) for p, ch in pair_changes(ctx)}
    rows = []
    for key in sorted(table, key=lambda k: (-table[k]["count"], k)):
        info = table[key]
        refs = [by_index[i][0].src.ref for i in info["blocks"]]
        rows.append([key, info["count"], len(info["blocks"]), "yes" if key in systematic else "no", ", ".join(refs)])
    ctx.add_table("math-substitutions.tsv", ["substitution", "occurrences", "blocks", "systematic", "anchors"], rows)
    for key in sorted(systematic, key=lambda k: (-table[k]["count"], k)):
        info = table[key]
        pair, changes = by_index[info["blocks"][0]]
        first = next(c for c in changes if md.swap_key(c) == key)
        ts, tt, ps, pt = _locate(ctx, pair, first)
        refs = [by_index[i][0].src.ref for i in info["blocks"]]
        shown = ", ".join(refs[:6]) + (f", ... +{len(refs) - 6}" if len(refs) > 6 else "")
        yield ctx.finding("math-systematic", pair=pair, page_source=ps, page_target=pt,
                          text_source=ts, text_target=tt,
                          detail=f"{key} occurrences={info['count']} blocks={len(info['blocks'])} "
                                 f"see:math-substitutions.tsv in: {shown}")
