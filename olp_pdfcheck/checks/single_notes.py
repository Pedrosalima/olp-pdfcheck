"""Checks on one PDF: footnotes and translator's notes.

A translator's note is a footnote whose text carries one of the language
file's ``translator_note_markers``.  A note continued on the next page is
joined to its first part before anything is compared.

``translator-note-repeated``
    two translator's notes with the same text (marker, note number and
    white space aside);
``translator-note-in-body``
    a marker printed in body text at body size, not in a footnote;
``translator-note-in-heading``
    the call of a translator's note sits in a heading (part, chapter,
    section title), where it is repeated in bookmarks and running heads;
``footnote-orphan``
    a footnote call whose note was not found on its page, or a note that
    no call points to.
``footnote-without-anchor``
    a note found at the foot of the page by its composition (a run of small
    lines opened by a small mark, below the text) that has no footnote
    destination: its call is printed without a link.  The detail says
    whether a small mark equal to the note's was found in the text above.
"""

from __future__ import annotations

import re
from collections import OrderedDict
from typing import Dict, List, Optional

from ..singlescan import find, index, norm_words, line_size
from . import check, page_ref, table


class Note:
    """A footnote with its continuation parts joined."""

    def __init__(self, first):
        self.first = first
        self.parts = [first]

    @property
    def text(self) -> str:
        return " ".join(p.text for p in self.parts).strip()

    @property
    def page(self) -> int:
        return self.first.page

    @property
    def dest(self) -> Optional[str]:
        return self.first.dest

    @property
    def mark(self) -> Optional[str]:
        return self.first.mark

    @property
    def block(self) -> Optional[str]:
        return self.first.block


def joined_notes(doc) -> List[Note]:
    """The footnotes of a document with continued parts joined to the note they continue."""
    out: List[Note] = []
    for fn in doc.footnotes:
        if fn.continued and out:
            out[-1].parts.append(fn)
        else:
            out.append(Note(fn))
    return out


def markers(doc) -> List[str]:
    return [m for m in doc.lang.get("translator_note_markers", []) if m]


def is_translator(note: Note, marks: List[str]) -> bool:
    return any(m in note.text for m in marks)


def note_key(text: str, marks: List[str]) -> str:
    """Text of a note for comparisons: without markers, leading number, case and spacing."""
    for m in marks:
        text = text.replace(m, " ")
    text = re.sub(r"^\s*\d+\s*", "", text)
    return norm_words(text)


def translator_notes(doc) -> List[Note]:
    marks = markers(doc)
    if not marks:
        return []
    return [n for n in joined_notes(doc) if is_translator(n, marks)]


@table("translator-notes.tsv")
def translator_notes_table(doc) -> List[Dict[str, object]]:
    """Every translator's note: page, mark, calling block, chapter, path and text."""
    idx = index(doc)
    rows = []
    for note in translator_notes(doc):
        block = idx.block_by_id.get(note.block) if note.block else None
        rows.append(OrderedDict([
            ("page", page_ref(doc, note.page)), ("mark", note.mark or ""), ("dest", note.dest or ""),
            ("block", block.ref if block else ""), ("chapter", block.chapter if block else ""),
            ("path", block.path if block else ""), ("pages", len(note.parts)), ("text", note.text),
        ]))
    return rows


@check("translator-note-repeated", analysis="A", scope="single", types=["translator-note-repeated"])
def translator_note_repeated(ctx):
    """Two translator's notes with the same text."""
    doc = ctx.doc
    idx = index(doc)
    marks = markers(doc)
    first: Dict[str, Note] = {}
    for note in translator_notes(doc):
        key = note_key(note.text, marks)
        if not key:
            continue
        if key in first:
            prev = first[key]
            yield find(ctx, "translator-note-repeated",
                       block=idx.block_by_id.get(note.block) or idx.block_at_page(note.page),
                       page=note.page, text=note.text,
                       detail=f"same-as-note-on-page:{prev.page} mark:{note.mark or '?'}")
        else:
            first[key] = note


@check("translator-note-in-body", analysis="A", scope="single", types=["translator-note-in-body"])
def translator_note_in_body(ctx):
    """A translator's-note marker printed in body text at body size."""
    doc = ctx.doc
    idx = index(doc)
    marks = markers(doc)
    if not marks:
        return
    body = float(doc.layout.get("body_size") or 10.0)
    for gi, ln in enumerate(doc.lines):
        hit = next((m for m in marks if m in ln["text"]), None)
        if hit is None:
            continue
        # a footnote that the layout read as body keeps its small type
        if line_size(doc, ln) < body * 0.95:
            continue
        block, para = idx.para_of_line.get(gi, (idx.block_of_line[gi], None))
        yield find(ctx, "translator-note-in-body", block=block, page=ln["page"],
                   text=para.text if para is not None else ln["text"], detail=f"marker:{hit}")


def _link_line(idx, link) -> Optional[int]:
    """Body line (index) that carries a link, by the vertical centre of its rectangle."""
    x0, y0, x1, y1 = link["rect"]
    cy = (y0 + y1) / 2
    for gi in idx.body_by_page.get(link["page"], []):
        ln = idx.doc.lines[gi]
        if ln["ink_top"] - 1 <= cy <= ln["ink_bottom"] + 1:
            return gi
    return None


def footnote_calls(doc) -> List[dict]:
    kind = doc.profile["footnote_dest_kind"]
    return [l for l in doc.links if l.get("target") and l["target"].split(".")[0] == kind
            and l["target"].startswith(kind + ".")]


@check("translator-note-in-heading", analysis="A", scope="single", types=["translator-note-in-heading"])
def translator_note_in_heading(ctx):
    """The call of a translator's note sits in a part, chapter or section heading."""
    doc = ctx.doc
    idx = index(doc)
    notes = {n.dest: n for n in translator_notes(doc) if n.dest}
    if not notes:
        return
    for link in footnote_calls(doc):
        note = notes.get(link["target"])
        if note is None:
            continue
        gi = _link_line(idx, link)
        if gi is None:
            continue
        block = idx.block_of_line[gi]
        if block is not None and gi in idx.heading_lines(block):
            yield find(ctx, "translator-note-in-heading", block=block, page=link["page"],
                       text=doc.lines[gi]["text"] + " | " + note.text,
                       detail=f"heading:{block.kind} note-page:{note.page}")


@check("footnote-orphan", analysis="A", scope="single", types=["footnote-orphan"])
def footnote_orphan(ctx):
    """A footnote call without a note on its page, or a note without a call."""
    doc = ctx.doc
    idx = index(doc)
    notes = joined_notes(doc)
    by_dest = {n.dest: n for n in notes if n.dest}
    called = set()
    for link in footnote_calls(doc):
        called.add(link["target"])
        if link["target"] not in by_dest:
            gi = _link_line(idx, link)
            block = idx.block_of_line[gi] if gi is not None else idx.block_at_page(link["page"])
            text = doc.lines[gi]["text"] if gi is not None else link.get("text", "")
            reason = "call-without-note" if link["target"] in doc.dest_by_name else "call-target-missing"
            yield find(ctx, "footnote-orphan", block=block, page=link["page"], text=text,
                       detail=f"{reason}:{link['target']}")
    for note in notes:
        if note.dest and note.dest not in called:
            yield find(ctx, "footnote-orphan", block=idx.block_at_page(note.page), page=note.page,
                       text=note.text, detail=f"note-without-call:{note.dest}")


@check("footnote-without-anchor", analysis="A", scope="single", types=["footnote-without-anchor"])
def footnote_without_anchor(ctx):
    """A footnote recognised by its composition that has no footnote destination (its call is not a link)."""
    doc = ctx.doc
    idx = index(doc)
    marks = markers(doc)
    blocks = {b.id: b for b in doc.blocks}
    for note in joined_notes(doc):
        if note.dest:
            continue
        block = blocks.get(note.block) or idx.block_at_page(note.page)
        kind = "translator" if is_translator(note, marks) else "author"
        call = "call-found" if note.block else "call-not-found"
        yield find(ctx, "footnote-without-anchor", block=block, page=note.page, text=note.text,
                   detail=f"mark:{note.mark or '?'} {call} note:{kind}")
