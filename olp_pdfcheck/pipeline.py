"""Load a PDF all the way to a segmented :class:`~olp_pdfcheck.segment.Document`,
and run the checks of ``inspect`` and ``compare`` on loaded documents."""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import checks, extract, layout, poppler, segment
from .align import Alignment, align_documents
from .mirror import mark_mirrored


class InputError(RuntimeError):
    """Raised when a PDF cannot be used (for example: no named destinations)."""


def load_document(
    pdf: Path,
    profile: Dict[str, Any],
    lang: Dict[str, Any],
    tool: poppler.Tool,
    cache_dir: Optional[Path] = None,
    use_cache: bool = True,
    stats: Optional[Dict[str, Any]] = None,
) -> segment.Document:
    """Extract (or load from cache), lay out and segment one PDF."""
    stats = stats if stats is not None else {}
    raw = extract.load_raw(Path(pdf), tool, cache_dir, use_cache, stats)
    structural = [d for d in raw["dests"] if d["kind"] not in set(profile["ignored_dest_kinds"])]
    if not structural:
        raise InputError(
            f"{Path(pdf).name} has no structural named destinations. The tool needs PDFs "
            "compiled with hyperref (named destinations for sections, theorems, ...)."
        )
    t0 = time.perf_counter()
    layout.build_layout(raw, profile)
    t1 = time.perf_counter()
    doc = segment.segment(raw, profile, lang)
    t2 = time.perf_counter()
    stats["layout_seconds"] = round(t1 - t0, 2)
    stats["segment_seconds"] = round(t2 - t1, 2)
    doc.stats["load"] = dict(stats)
    return doc


@dataclass
class RunResult:
    """Everything a run of the checks produces (the reports are written from it)."""

    findings: List[checks.Finding]
    tables: checks.Tables
    alignment: Optional[Alignment] = None


def _document_tables(ctx: checks.SingleContext) -> None:
    for name in sorted(checks.DOCUMENT_TABLES):
        ctx.add_table(name, [], checks.DOCUMENT_TABLES[name](ctx.doc))


def run_inspect(doc: segment.Document, profile: Dict[str, Any],
                only: Optional[List[str]] = None) -> RunResult:
    """Run the single-PDF checks on one document; build its tables; give ids."""
    checks.load_builtin_checks()
    tables = checks.Tables()
    ctx = checks.SingleContext(doc, "source", profile, tables=tables)
    findings = checks.run_checks("single", ctx, profile, only)
    _document_tables(ctx)
    return RunResult(checks.assign_ids(findings), tables)


def run_compare(src: segment.Document, tgt: segment.Document, profile: Dict[str, Any],
                only: Optional[List[str]] = None, glossary: Optional[Path] = None) -> RunResult:
    """The whole comparison after loading.

    Align the two documents; run the single-PDF checks on each side (each
    knowing its partner), then the pair checks; mark the single-PDF
    findings that the other side shares; give the findings their ids.
    """
    checks.load_builtin_checks()
    src.glossary_path = glossary
    alignment = align_documents(src, tgt)
    tables = checks.Tables()
    findings: List[checks.Finding] = []
    for doc, side, partner in ((src, "source", tgt), (tgt, "target", src)):
        ctx = checks.SingleContext(doc, side, profile, partner, tables)
        findings += checks.run_checks("single", ctx, profile, only)
        _document_tables(ctx)
    pair_ctx = checks.PairContext(src, tgt, alignment, profile, tables)
    findings += checks.run_checks("pair", pair_ctx, profile, only)
    for name in sorted(checks.PAIR_TABLES):
        header, rows = checks.PAIR_TABLES[name](src, tgt, alignment)
        tables.add(name, header, rows)
    findings = checks.assign_ids(mark_mirrored(findings, alignment))
    return RunResult(findings, tables, alignment)
