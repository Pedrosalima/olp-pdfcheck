"""Mark findings on one PDF that the other PDF of the pair shares.

In a comparison, a defect found in the translated PDF may already be in the
source PDF (the translation inherited it) or be the translation's own.
:func:`mark_mirrored` looks, for every finding of a single-PDF check that
names its block, for a finding of the same type on the aligned block of the
other PDF, and appends ``mirrored=yes`` or ``mirrored=no`` to its detail
(``mirrored=unaligned`` when the block has no counterpart).

The comparison is per block, not per line: two findings of the same type in
aligned blocks count as mirrored even if they are on different lines.
"""

from __future__ import annotations

from typing import Dict, List, Optional, Set, Tuple

from .align import Alignment


def mark_mirrored(findings: List, alignment: Alignment, analysis: str = "A") -> List:
    """Append ``mirrored=...`` to the detail of single-PDF findings (in place); return the list."""
    to_tgt: Dict[str, str] = {}
    to_src: Dict[str, str] = {}
    for pair in alignment.pairs:
        if pair.src is not None and pair.tgt is not None:
            to_tgt[pair.src.id] = pair.tgt.id
            to_src[pair.tgt.id] = pair.src.id
    present: Set[Tuple[str, str, str]] = set()
    for f in findings:
        block = getattr(f, "block_id", None)
        if f.analysis == analysis and block:
            present.add((f.scope, f.type, block))
    for f in findings:
        block = getattr(f, "block_id", None)
        if f.analysis != analysis or not block or f.scope not in ("source", "target"):
            continue
        other_side = "target" if f.scope == "source" else "source"
        other: Optional[str] = (to_tgt if f.scope == "source" else to_src).get(block)
        if other is None:
            state = "unaligned"
        else:
            state = "yes" if (other_side, f.type, other) in present else "no"
        f.detail = (f.detail + " " if f.detail else "") + f"mirrored={state}"
    return findings
