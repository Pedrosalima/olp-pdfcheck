"""Numbers printed in the text of aligned blocks (years, quantities, numerals).

``number-diff``: the multiset of numbers of a block differs.  Numbers inside
links (references, page numbers) and in math are not counted here (see
:mod:`olp_pdfcheck.pairsig`).  Differences that come from the typesetting
or from the conventions of the language give no finding:

* numbers that moved to a nearby block (text of figures and boxes);
* a number written in digits on one side and spelt out on the other, when
  the language file lists the word (``numbers.words``);
* a Roman numeral after a word listed in ``numbers.roman_after`` (a century
  written "XVII" in one language and "17th" in the other).

The front block (title page: build revision and date) is not compared.
"""

from __future__ import annotations

from collections import Counter

from .. import mathdiff as md
from .. import pairsig
from .cross_math import weak_letters
from . import _pairutil as pu
from . import check


def _spelt(block, lang) -> Counter:
    text = " ".join(p.text for p in block.paragraphs)
    return Counter(pairsig.number_word_counts(text, lang))


@check("number-diff", analysis="B", scope="pair", types=["number-diff"])
def number_diff(ctx):
    """The numbers printed in the text of an aligned block differ."""
    if not pu.extracted(ctx):
        return
    rs = pairsig.link_rects(ctx.src)[1]
    rt = pairsig.link_rects(ctx.tgt)[1]
    pairs = [p for p in ctx.alignment.matched() if p.src.kind != "front"]
    items = [(pairsig.block_numbers(ctx.src, p.src, rs), pairsig.block_numbers(ctx.tgt, p.tgt, rt)) for p in pairs]
    res = pu.residues(items)
    moved = pu.displaced(res, int(ctx.threshold("number_displaced_window", 8)), long_len=2)
    for pair, (a, b), (only_s, only_t), (ms, mt) in zip(pairs, items, res, moved):
        only_s = only_s - ms
        only_t = only_t - mt
        if not only_s and not only_t:
            continue
        # a number in digits on one side may be spelt out on the other
        only_s = only_s - _spelt(pair.tgt, ctx.tgt.lang)
        only_t = only_t - _spelt(pair.src, ctx.src.lang)
        if not only_s and not only_t:
            continue
        # or set in a math font on the other side ("n = 0" with an upright text zero)
        weak = weak_letters(ctx)
        dm_s = Counter(pairsig.math_digit_runs(md.block_math(ctx.src, pair.src, weak).tokens))
        dm_t = Counter(pairsig.math_digit_runs(md.block_math(ctx.tgt, pair.tgt, weak).tokens))
        only_s = only_s - (dm_t - dm_s)
        only_t = only_t - (dm_s - dm_t)
        if not only_s and not only_t:
            continue
        removed = pu.leftover(a, only_s, b)
        added = pu.leftover(b, only_t, a)
        ts, tt, ps, pt = pu.excerpts(ctx, pair, removed, added, a, b)
        yield ctx.finding("number-diff", pair=pair, page_source=ps, page_target=pt,
                          text_source=ts, text_target=tt, detail=pu.counter_detail(removed, added))
