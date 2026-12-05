"""Checks on one PDF: unresolved references, raw markup and missing glyphs.

All three read the extracted text line by line (body, footnotes and running
heads).  The patterns come from the project profile:

``unresolved_reference_patterns``
    regular expressions for what an unresolved reference or citation
    prints (for LaTeX: ``??`` and ``[?]``);
``raw_markup_patterns``
    regular expressions for markup printed as text (a backslash followed
    by a command name, braces, ``$``, ``#1``, ...).  Each entry is a regex or
    a pair ``[name, regex]``.  They are matched only against text set in
    text fonts: math fonts, monospaced fonts (``monospace_font_patterns``),
    URI links and tokens that look like URLs are left out, because there a
    backslash, a brace or a tilde is ordinary.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Iterable, List, Tuple

from ..singlescan import GAP, URL_TOKEN_RE, find, index, window
from ..layout import F_FONT, F_TEXT
from . import check

#: A balanced pair of braces around digits, single letters, punctuation or math (set notation).
_SET_BRACES_RE = re.compile(r"\{(?:[^{}\w]|\d|(?<![^\W\d_])[^\W\d_](?![^\W\d_]))*\}")

#: Spacing accents: a glyph that should sit over a letter, extracted beside it.
SPACING_ACCENTS = "\u00a8\u00b4\u02c6\u02dc\u02c7\u02d8\u02da\u02dd\u00b8\u02db\u02d9\u00af"


def _patterns(profile, key: str) -> List[Tuple[str, "re.Pattern[str]"]]:
    out = []
    for entry in profile.get(key, []):
        if isinstance(entry, list) and len(entry) == 2:
            name, regex = entry
        else:
            name, regex = entry, entry
        out.append((str(name), re.compile(regex)))
    return out


def _all_lines(doc) -> Iterable[Tuple[int, dict]]:
    """Every line of every page with a role worth reading (body, footnote, header)."""
    for page in doc.pages:
        for ln in page["lines"]:
            if ln["role"] in ("body", "footnote", "header"):
                yield page["number"], ln


@check("unresolved-reference", analysis="A", scope="single", types=["unresolved-reference"])
def unresolved_reference(ctx):
    """Printed marks of unresolved references and citations; links and bookmarks to missing destinations."""
    doc = ctx.doc
    idx = index(doc)
    pats = _patterns(ctx.profile, "unresolved_reference_patterns")
    for page, ln in _all_lines(doc):
        text = ln["text"]
        hits = []
        for name, pat in pats:
            for m in pat.finditer(text):
                if not URL_TOKEN_RE.match(_token_at(text, m.start())):
                    hits.append(m.group(0))
        if hits:
            yield find(ctx, "unresolved-reference", block=idx.block_of_page_line(page, ln), page=page,
                       text=text, detail=f"printed:{' '.join(hits)} role:{ln['role']}")
    for link in doc.links:
        target = link.get("target")
        if target and target not in doc.dest_by_name:
            blk = idx.block_by_id.get(link.get("block")) or idx.block_at_page(link["page"])
            yield find(ctx, "unresolved-reference", block=blk, page=link["page"],
                       text=link.get("text", ""), detail=f"link-target-missing:{target}")
    for item in doc.outline:
        if item.get("dest") and item["dest"] not in doc.dest_by_name:
            yield find(ctx, "unresolved-reference", block=None, anchor="outline", page=item.get("page"),
                       text=item["title"], detail=f"bookmark-target-missing:{item['dest']}")


def _token_at(text: str, pos: int) -> str:
    a = text.rfind(" ", 0, pos) + 1
    b = text.find(" ", pos)
    return text[a: b if b >= 0 else len(text)]


@check("raw-markup", analysis="A", scope="single", types=["raw-markup"])
def raw_markup(ctx):
    """Markup printed as text in a text font (commands, braces, macro parameters, ...)."""
    doc = ctx.doc
    idx = index(doc)
    pats = _patterns(ctx.profile, "raw_markup_patterns")
    for page, ln in _all_lines(doc):
        scan = idx.text_font_string(page, ln)
        if not scan.strip(GAP + " "):
            continue
        # set notation typed in text mode ("{0, 1}") is ordinary: braces that
        # enclose no word of two letters or more are blanked
        scan = _SET_BRACES_RE.sub(lambda m: GAP * len(m.group(0)), scan)
        hits = []
        for name, pat in pats:
            for m in pat.finditer(scan):
                if GAP in m.group(0):
                    continue
                hits.append((m.start(), m.end(), name, m.group(0)))
        if not hits:
            continue
        hits.sort()
        detail = " ".join(f"{name}:{text}" for _, _, name, text in hits)
        yield find(ctx, "raw-markup", block=idx.block_of_page_line(page, ln), page=page,
                   text=ln["text"], detail=f"{detail} role:{ln['role']}")


def _glyph_problem(ch: str, text_font: bool) -> str:
    """Why a character is a missing or broken glyph ('' when it is not)."""
    if ch == "\ufffd":
        return "replacement"
    if not text_font:
        return ""
    cat = unicodedata.category(ch)
    if cat == "Co":
        return "private-use"
    if cat == "Cc" and ch not in "\t\n\r":
        return "control"
    if cat == "Cn":
        return "unassigned"
    return ""


@check("missing-glyph", analysis="A", scope="single", types=["missing-glyph"])
def missing_glyph(ctx):
    """Replacement characters anywhere; private-use, control or unassigned characters in text fonts."""
    doc = ctx.doc
    idx = index(doc)
    for page, ln in _all_lines(doc):
        problems = []
        for frag in ln["frags"]:
            font = idx.font(frag)
            text_font = bool(font and font["class"] == "text")
            for ch in frag[F_TEXT]:
                why = _glyph_problem(ch, text_font)
                if why:
                    problems.append(f"{why}:U+{ord(ch):04X}@{font['base'] if font else '?'}")
        if problems:
            yield find(ctx, "missing-glyph", block=idx.block_of_page_line(page, ln), page=page,
                       text=ln["text"], detail=" ".join(sorted(set(problems))) + f" role:{ln['role']}")


@check("loose-accent", analysis="A", scope="single", types=["loose-accent"], enabled=False)
def loose_accent(ctx):
    """A spacing or combining accent in a text font next to a letter (left after accent composition)."""
    doc = ctx.doc
    idx = index(doc)
    for page, ln in _all_lines(doc):
        found = []
        text = ln["text"]  # accents that the core could compose are already composed here
        for i, ch in enumerate(text):
            # combining diacritics, except the solidus overlay that negates math relations
            if ch in SPACING_ACCENTS or ("\u0300" <= ch <= "\u036f" and ch != "\u0338"):
                near = text[max(0, i - 2):i] + text[i + 1:i + 3]
                if any(c.isalpha() for c in near):
                    found.append(f"U+{ord(ch):04X}:{text[max(0, i - 3):i + 3].strip()}")
        if found:
            yield find(ctx, "loose-accent", block=idx.block_of_page_line(page, ln), page=page,
                       text=ln["text"], detail=" ".join(found))
