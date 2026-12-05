"""Anchor checks: blocks missing, renumbered, relabelled or moved between the PDFs.

These checks read the result of the anchor alignment (see
:mod:`olp_pdfcheck.align`); they do not align anything themselves.
"""

from __future__ import annotations

from ..align import MOVED, SOURCE_ONLY, TARGET_ONLY
from . import check


def _first_text(block) -> str:
    return block.paragraphs[0].text if block is not None and block.paragraphs else ""


def _heading(block) -> str:
    if block is None:
        return ""
    return " ".join(x for x in (block.label, block.number) if x) or block.kind


@check("anchor-source-only", analysis="B", scope="pair", types=["anchor-source-only"])
def anchor_source_only(ctx):
    """A block of the source PDF has no counterpart in the target PDF."""
    for pair in ctx.alignment.pairs:
        if pair.status == SOURCE_ONLY:
            yield ctx.finding("anchor-source-only", pair=pair, scope="source",
                              text_source=_first_text(pair.src),
                              detail=f"missing-in-target:{pair.src.kind} {pair.src.number or ''}".strip())


@check("anchor-target-only", analysis="B", scope="pair", types=["anchor-target-only"])
def anchor_target_only(ctx):
    """A block of the target PDF has no counterpart in the source PDF."""
    for pair in ctx.alignment.pairs:
        if pair.status == TARGET_ONLY:
            yield ctx.finding("anchor-target-only", pair=pair, scope="target",
                              text_target=_first_text(pair.tgt),
                              detail=f"extra-in-target:{pair.tgt.kind} {pair.tgt.number or ''}".strip())


@check("anchor-number-mismatch", analysis="B", scope="pair", types=["anchor-number-mismatch"])
def anchor_number_mismatch(ctx):
    """Aligned blocks print different numbers."""
    for pair in ctx.alignment.pairs:
        if pair.src is None or pair.tgt is None or pair.status == MOVED:
            continue
        if pair.src.number and pair.tgt.number and pair.src.number != pair.tgt.number:
            yield ctx.finding("anchor-number-mismatch", pair=pair,
                              text_source=_heading(pair.src), text_target=_heading(pair.tgt),
                              detail=f"-{pair.src.number or '?'} +{pair.tgt.number or '?'}")


@check("anchor-label-mismatch", analysis="B", scope="pair", types=["anchor-label-mismatch"])
def anchor_label_mismatch(ctx):
    """The printed label of a target block is not a word of its kind in the target language file."""
    for pair in ctx.alignment.pairs:
        if pair.label_issue:
            yield ctx.finding("anchor-label-mismatch", pair=pair,
                              text_source=_heading(pair.src), text_target=_heading(pair.tgt),
                              detail=f"{pair.kind}:{pair.label_issue}")


@check("anchor-order", analysis="B", scope="pair", types=["anchor-order"])
def anchor_order(ctx):
    """A block exists on both sides with the same kind and number but in a different position."""
    tgt_pos = {b.id: i for i, b in enumerate(ctx.tgt.blocks)}
    for pair in ctx.alignment.pairs:
        if pair.status == MOVED:
            yield ctx.finding("anchor-order", pair=pair,
                              text_source=_heading(pair.src), text_target=_heading(pair.tgt),
                              detail=f"source-block:{pair.src.id} target-block:{pair.tgt.id} "
                                     f"target-position:{tgt_pos.get(pair.tgt.id)}")

