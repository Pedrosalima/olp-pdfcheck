"""Text volumes per part and per chapter, in both PDFs (``volumes.tsv``).

A row is a part or a chapter of the source PDF; the target figures are
those of the target part or chapter that the alignment pairs with it (by
the matched blocks it contains).  Parts and chapters of the target that
pair with nothing get rows of their own, after the others.

Columns: level, part, chapter (printed numbers, or titles of unnumbered
chapters), then blocks, paragraphs, words and characters (non-blank) in
each PDF, and the target/source ratios of words and characters.
"""

from __future__ import annotations

from collections import OrderedDict
from typing import Any, Dict, List, Tuple

from .checks import table
from .prose import word_count

VOLUME_HEADER = ["level", "part", "chapter",
                 "blocks_source", "blocks_target", "paragraphs_source", "paragraphs_target",
                 "words_source", "words_target", "chars_source", "chars_target",
                 "ratio_words", "ratio_chars"]

PATH_SEPARATOR = " \u203a "


def _part(block) -> str:
    if block.kind == "part":
        return block.number or block.title or ""
    parts = (block.path or "").split(PATH_SEPARATOR)
    return parts[0] if len(parts) > 1 else ""


def _keys(block) -> Tuple[Tuple[str, str], Tuple[str, str]]:
    """(part key, chapter key) of a block; front matter is chapter "(front)"."""
    part = _part(block)
    chapter = block.chapter or ("(front)" if block.kind == "front" or not block.path else "")
    return (part, ""), (part, chapter)


def _volumes(doc) -> "OrderedDict[Tuple[str, str], Dict[str, int]]":
    out: "OrderedDict[Tuple[str, str], Dict[str, int]]" = OrderedDict()
    for block in doc.blocks:
        words = sum(word_count(p.text) for p in block.paragraphs)
        chars = sum(len("".join(p.text.split())) for p in block.paragraphs)
        for key in _keys(block):
            if key == ("", ""):
                continue
            v = out.setdefault(key, {"blocks": 0, "paragraphs": 0, "words": 0, "chars": 0})
            v["blocks"] += block.kind != "front"
            v["paragraphs"] += len(block.paragraphs)
            v["words"] += words
            v["chars"] += chars
    return out


def _mapping(alignment) -> Dict[Tuple[str, str], Tuple[str, str]]:
    """Target key -> source key, by the matched blocks (first match wins)."""
    out: Dict[Tuple[str, str], Tuple[str, str]] = {}
    for pair in alignment.matched():
        for ks, kt in zip(_keys(pair.src), _keys(pair.tgt)):
            out.setdefault(kt, ks)
    return out


def _ratio(a: int, b: int) -> str:
    return f"{b / a:.3f}" if a else ""


def volume_rows(src, tgt, alignment) -> List[List[Any]]:
    vs, vt = _volumes(src), _volumes(tgt)
    to_src = _mapping(alignment)
    merged: "OrderedDict[Tuple[str, str], Dict[str, int]]" = OrderedDict()
    extra: "OrderedDict[Tuple[str, str], Dict[str, int]]" = OrderedDict()
    for kt, v in vt.items():
        ks = to_src.get(kt)
        if ks is None or ks not in vs:
            extra[kt] = v
            continue
        m = merged.setdefault(ks, {"blocks": 0, "paragraphs": 0, "words": 0, "chars": 0})
        for name in m:
            m[name] += v[name]
    zero = {"blocks": 0, "paragraphs": 0, "words": 0, "chars": 0}
    rows: List[List[Any]] = []

    def row(key, a, b, mark=""):
        level = "part" if not key[1] else "chapter"
        rows.append([level, key[0], key[1] + mark,
                     a["blocks"], b["blocks"], a["paragraphs"], b["paragraphs"],
                     a["words"], b["words"], a["chars"], b["chars"],
                     _ratio(a["words"], b["words"]), _ratio(a["chars"], b["chars"])])

    for key, a in vs.items():
        row(key, a, merged.get(key, zero))
    for key, b in extra.items():
        row(key, zero, b)
    return rows


@table("volumes.tsv", scope="pair")
def volumes_table(src, tgt, alignment) -> Tuple[List[str], List[List[Any]]]:
    """Blocks, paragraphs, words and characters per part and chapter, side by side."""
    return list(VOLUME_HEADER), volume_rows(src, tgt, alignment)
