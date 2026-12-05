"""Inventory of the structure of one document (counts by element and by chapter)."""

from __future__ import annotations

from collections import Counter, OrderedDict
from typing import Any, Dict, List

from .extract import dest_kind
from .segment import Document


def inventory(doc: Document) -> "OrderedDict[str, int]":
    """Counts of the structural elements of a document, in a fixed order.

    Keys: ``pages``, ``body_lines``, ``blocks``, ``paragraphs``,
    ``block:<kind>`` for every block kind, ``dest:<kind>`` for every
    destination type, ``footnotes``, ``translator_notes``, ``links``,
    ``link:<target kind>``, ``outline:level<n>``, ``heading_unread``.
    """
    profile = doc.profile
    out: "OrderedDict[str, int]" = OrderedDict()
    out["pages"] = len(doc.pages)
    out["body_lines"] = len(doc.lines)
    out["blocks"] = sum(1 for b in doc.blocks if b.kind != "front")
    out["paragraphs"] = sum(len(b.paragraphs) for b in doc.blocks)
    kinds = Counter(b.kind for b in doc.blocks if b.kind != "front")
    for kind in sorted(kinds):
        out[f"block:{kind}"] = kinds[kind]
    dests = Counter(d["kind"] for d in doc.dests)
    for kind in sorted(dests):
        out[f"dest:{kind}"] = dests[kind]
    out["list_items"] = dests.get(profile["item_dest_kind"], 0)
    out["equations"] = dests.get(profile["equation_dest_kind"], 0)
    out["bibliography_entries"] = dests.get(profile["citation_dest_kind"], 0)
    out["footnotes"] = sum(1 for f in doc.footnotes if not f.continued)
    out["translator_notes"] = sum(1 for f in doc.footnotes if f.translator and not f.continued)
    out["links"] = len(doc.links)
    link_kinds = Counter(
        "uri" if link.get("uri") else (dest_kind(link["target"]) if link.get("target") else "other")
        for link in doc.links
    )
    for kind in sorted(link_kinds):
        out[f"link:{kind}"] = link_kinds[kind]
    levels = Counter(item["level"] for item in doc.outline)
    out["outline"] = len(doc.outline)
    for level in sorted(levels):
        out[f"outline:level{level}"] = levels[level]
    out["heading_unread"] = sum(
        1 for b in doc.blocks if b.kind != "front" and b.heading_issue and not b.heading_issue.startswith("heading-after")
    )
    return out


def chapters(doc: Document) -> "OrderedDict[str, Dict[str, Any]]":
    """Per-chapter counts: blocks, paragraphs, letters and footnote calls."""
    out: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
    for block in doc.blocks:
        key = block.chapter or "(none)"
        entry = out.setdefault(key, {"blocks": 0, "paragraphs": 0, "letters": 0, "footnote_calls": 0})
        if block.kind != "front":
            entry["blocks"] += 1
        entry["paragraphs"] += len(block.paragraphs)
        entry["letters"] += sum(len(p.letters) for p in block.paragraphs)
        entry["footnote_calls"] += sum(len(p.footnote_marks) for p in block.paragraphs)
    return out


def side_by_side(src: Dict[str, int], tgt: Dict[str, int]) -> List[List[Any]]:
    """Rows ``[key, source, target]`` over the union of keys (source order first)."""
    keys = list(src) + [k for k in tgt if k not in src]
    return [[k, src.get(k, 0), tgt.get(k, 0)] for k in keys]
