"""Per-document TSV tables written next to the findings.

Each table is a function ``doc -> list of dicts`` registered with
:func:`olp_pdfcheck.checks.table`; the rows of every PDF get a first column
``side`` (``source`` / ``target``) and the columns are the union of the
keys of all rows, in first-seen order.

Built-in tables:

``characters.tsv``
    every character outside plain ASCII letters, digits and common
    punctuation, by font: count, Unicode category and name, a flag for
    characters that are likely broken (replacement, private use, control,
    combining or spacing accents, ligatures, markup characters in a text
    font), and the first page where it occurs with its line;
``inventory-by-chapter.tsv``
    per chapter: pages, blocks of every kind, paragraphs, list items,
    numbered equations, bibliography entries, footnote calls, links and
    letters.
"""

from __future__ import annotations

import unicodedata
from collections import Counter, OrderedDict
from typing import Any, Dict, List, Tuple

from .checks import table
from .layout import F_FONT, F_TEXT

#: ASCII characters reported in characters.tsv (markup characters).
MARKUP_ASCII = set("\\{}$#~_^@|<>`")


# ---------------------------------------------------------------------------
# characters.tsv
# ---------------------------------------------------------------------------


def char_flag(ch: str, font_class: str) -> str:
    """Why a character may be a broken glyph ('' when nothing is suspicious)."""
    cat = unicodedata.category(ch)
    if ch == "\ufffd":
        return "replacement"
    if cat == "Co":
        return "private-use"
    if cat == "Cc":
        return "control"
    if cat == "Cn":
        return "unassigned"
    if "\ufb00" <= ch <= "\ufb4f":
        return "ligature"
    if cat == "Mn":
        return "combining"
    if cat == "Sk":
        return "spacing-accent"
    if ch in MARKUP_ASCII and font_class == "text":
        return "markup-char"
    return ""


def _reported(ch: str) -> bool:
    if ch.isascii():
        return ch in MARKUP_ASCII
    return True


@table("characters.tsv")
def characters(doc) -> List[Dict[str, Any]]:
    """Characters outside plain ASCII text, by font."""
    counts: Counter = Counter()
    first: Dict[Tuple[str, str], Tuple[int, str]] = {}
    classes: Dict[str, str] = {}
    for page in doc.pages:
        for ln in page["lines"]:
            for frag in ln["frags"]:
                font = doc.fonts.get(frag[F_FONT])
                base = font["base"] if font else "?"
                classes[base] = font["class"] if font else ""
                for ch in frag[F_TEXT]:
                    if not _reported(ch):
                        continue
                    key = (base, ch)
                    counts[key] += 1
                    if key not in first:
                        first[key] = (page["number"], ln["text"][:100])
    rows = []
    for (base, ch), n in sorted(counts.items(), key=lambda kv: (kv[0][0], ord(kv[0][1]))):
        page, example = first[(base, ch)]
        visible = ch if unicodedata.category(ch)[0] not in "CZ" else ""
        rows.append(OrderedDict([
            ("font", base), ("font_class", classes.get(base, "")), ("char", visible),
            ("codepoint", f"U+{ord(ch):04X}"), ("category", unicodedata.category(ch)),
            ("name", unicodedata.name(ch, "")), ("count", n), ("flag", char_flag(ch, classes.get(base, ""))),
            ("first_page", page), ("example", example),
        ]))
    return rows


# ---------------------------------------------------------------------------
# inventory-by-chapter.tsv
# ---------------------------------------------------------------------------


@table("inventory-by-chapter.tsv")
def inventory_by_chapter(doc) -> List[Dict[str, Any]]:
    """Counts of the structure of every chapter (blocks by kind, paragraphs, items, equations, notes, links)."""
    from .extract import dest_kind

    kinds = sorted({b.kind for b in doc.blocks if b.kind != "front"})
    order: List[str] = []
    data: Dict[str, Dict[str, Any]] = {}
    block_chapter: Dict[str, str] = {}
    path_kinds = doc.profile.get("path_kinds", {})
    for block in doc.blocks:
        # blocks outside chapters: the front matter, and part pages (keyed by the part)
        key = block.chapter or (f"part {block.path}" if block.path else "(front)")
        block_chapter[block.id] = key
        if key not in data:
            order.append(key)
            data[key] = OrderedDict([("chapter", key), ("title", ""), ("page_first", block.page_first or ""),
                                     ("page_last", block.page_last or "")])
            for k in kinds:
                data[key][f"block:{k}"] = 0
            for k in ("paragraphs", "list_items", "equations", "bibliography_entries", "footnote_calls",
                      "translator_notes", "links", "letters"):
                data[key][k] = 0
        row = data[key]
        if path_kinds.get(block.kind) == "chapter" and not row["title"]:
            row["title"] = block.title or ""
        if block.page_last:
            row["page_last"] = max(row["page_last"] or 0, block.page_last)
        if block.page_first and not row["page_first"]:
            row["page_first"] = block.page_first
        if block.kind != "front":
            row[f"block:{block.kind}"] += 1
        for para in block.paragraphs:
            row["paragraphs"] += 1
            row["list_items"] += para.items
            row["equations"] += len(para.equations)
            row["bibliography_entries"] += para.kind == "entry"
            row["footnote_calls"] += len(para.footnote_marks)
            row["letters"] += len(para.letters)
    for link in doc.links:
        key = block_chapter.get(link.get("block") or "")
        if key and not (link.get("target") and dest_kind(link["target"]) == doc.profile["footnote_dest_kind"]):
            data[key]["links"] += 1
    for note in doc.footnotes:
        if note.translator and not note.continued:
            key = block_chapter.get(note.block or "")
            if key:
                data[key]["translator_notes"] += 1
    rows = []
    for key in order:
        row = data[key]
        if row["page_first"] and row["page_last"]:
            row["pages"] = row["page_last"] - row["page_first"] + 1
        rows.append(row)
    return rows
