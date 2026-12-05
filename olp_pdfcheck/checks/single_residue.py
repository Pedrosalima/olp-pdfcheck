"""Source-language residue in one PDF, from the language file.

The single-PDF version of ``source-language-residue``: the marker words
are the ``residue_words`` of the PDF's language file (words of the source
language that do not occur in this language) instead of being computed
from two PDFs.  Windows, thresholds and finding types are those of the
cross version (:mod:`.cross_text`).

In ``compare`` the cross version, with markers learned from both PDFs,
replaces this one, so the check only runs in ``inspect``.
"""

from __future__ import annotations

from . import check
from .. import prose
from .cross_length import bibliography_paragraph_kinds
from .cross_text import _excerpt, _residue_params, residue_findings, scan_units


@check("residue-words", analysis="A", scope="single",
       types=["source-language-residue", "residue-in-title", "residue-in-bibliography"])
def residue_words(ctx):
    """Windows dense in the language file's residue words (inspect only)."""
    if getattr(ctx, "partner", None) is not None:
        return
    markers = {prose.nfc(w).casefold(): 1.0 for w in ctx.lang.get("residue_words", []) if w.strip()}
    if not markers:
        return
    skip = bibliography_paragraph_kinds(ctx.profile)
    for kind, unit, a, b, toks in residue_findings(scan_units(ctx.doc), markers, skip, _residue_params(ctx)):
        if unit.block is not None:
            anchor, path = f"{unit.block.ref} {unit.where}", unit.block.path
        else:
            anchor, path = f"{unit.where} p.{unit.page}", ""
        detail = f"markers={len(toks)} words={','.join(sorted(set(toks)))}"
        if unit.count > 1:
            detail += f" pages={unit.count}"
        yield ctx.finding(kind, anchor=anchor, path=path, page=unit.page,
                          text=_excerpt(prose.nfc(unit.text), a, b), detail=detail)
