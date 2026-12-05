"""Checks on one PDF by text: bookmarks, running heads and empty blocks.

``outline-heading-mismatch``
    a bookmark whose title is not the printed title of the block it points
    to.  Letters only are compared (case, digits, spaces and punctuation
    ignored), against the title, the number and title, and the label,
    number and title.  The detail classifies the difference:
    ``short-title`` (the bookmark keeps some of the printed words, in
    order: a short title given on purpose), ``missing-symbol`` (the bookmark
    is the printed title without some symbols, e.g. a Greek letter lost
    from a bookmark; a missing Latin letter does not count), ``different``
    (anything else).
``running-head-mismatch``
    a running head that is not the title (or the bookmark title) of a
    chapter or section in force on its page, nor the start of one.  Label
    words of the language file ("Chapter") and the printed page number are
    left out before comparing.
``running-head-wrapped``
    a running head printed on two or more lines: the title in the head is
    too long for one line (one finding per page).
``empty-block``
    a structural destination with no text after it, when no other
    destination lands on the same line (two destinations on one line are a
    known, harmless case).
"""

from __future__ import annotations

import difflib
import unicodedata
import re
from typing import Dict, List, Optional, Set

from ..segment import letters_only
from ..singlescan import find, index
from . import check

_WORDS_RE = re.compile(r"[^\W\d_]+")
#: A printed chapter or section number in a running head ("16.", "16.4.", "A.", "IV").
_HEAD_NUMBER_RE = re.compile(r"^(?:\d+|[A-Z]|[IVXLC]+)(?:\.(?:\d+|[A-Z]))*\.?$")
_SPACING_ACCENTS = "\u00a8\u00b4\u02c6\u02dc\u02c7\u02d8\u02da\u02dd\u00b8\u02db\u02d9\u00af`"


def fold(text: str) -> str:
    """Letters only, case-folded, without accents (an accent extracted apart from its letter is not a difference)."""
    text = unicodedata.normalize("NFKD", text or "").replace("\u0131", "i").replace("\u0237", "j")
    text = "".join(ch for ch in text if not unicodedata.combining(ch) and ch not in _SPACING_ACCENTS)
    return letters_only(text)


def _words(text: str) -> List[str]:
    return [fold(w) for w in _WORDS_RE.findall(fold_spaced(text))]


def fold_spaced(text: str) -> str:
    """Like :func:`fold` but keeping the spaces between words."""
    text = unicodedata.normalize("NFKD", text or "").replace("\u0131", "i").replace("\u0237", "j")
    return "".join(ch for ch in text if not unicodedata.combining(ch) and ch not in _SPACING_ACCENTS)


def _is_subsequence(short: List[str], long: List[str]) -> bool:
    it = iter(long)
    return all(any(w == x for x in it) for w in short)


def _is_latin_letter(ch: str) -> bool:
    """True for a letter of the Latin script (not a Greek or Hebrew letter, nor a math letter symbol)."""
    return unicodedata.name(ch, "").startswith("LATIN ")


def classify_title_difference(outline: str, printed: str) -> Optional[str]:
    """None when the titles agree; otherwise ``short-title``, ``missing-symbol`` or ``different``."""
    a, b = fold(outline), fold(printed)
    if a == b:
        return None
    # the bookmark lost a few isolated characters of the printed title
    # (symbols with no text form in bookmarks)
    # (symbols with no text form in bookmarks); a missing Latin letter is a
    # different word ("Appendix" / "Appendices"), not a lost symbol
    ops = difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes()
    changes = [op for op in ops if op[0] != "equal"]
    if changes and all(op[0] == "insert" and op[4] - op[3] <= 2
                       and not any(_is_latin_letter(ch) for ch in b[op[3]:op[4]]) for op in changes):
        return "missing-symbol"
    wa, wb = _words(outline), _words(printed)
    if wa and len(wa) < len(wb) and _is_subsequence(wa, wb):
        return "short-title"
    return "different"


def _printed_variants(block) -> List[str]:
    title = block.title or ""
    out = [title]
    if block.number:
        out.append(f"{block.number} {title}")
        if block.label:
            out.append(f"{block.label} {block.number} {title}")
    return out


def _title_continues(doc, idx, block, outline: str, variants: List[str]) -> bool:
    """The printed title was cut short by segmentation: the next lines of the block complete it.

    Display titles set in large type over several lines (part pages) may
    keep only their first lines in the heading.  The bookmark agrees when
    a printed variant followed by the next body lines of the same page
    spells it exactly.
    """
    target = fold(outline)
    heading = set(idx.heading_lines(block))
    rest = [gi for gi in block.lines if gi not in heading]
    for v in variants:
        text = fold(v)
        if not text or not target.startswith(text):
            continue
        page = doc.lines[rest[0]]["page"] if rest else None
        for gi in rest[:8]:
            if doc.lines[gi]["page"] != page:
                break
            text += fold(doc.lines[gi]["text"])
            if text == target:
                return True
            if not target.startswith(text):
                break
    return False


@check("outline-heading-mismatch", analysis="A", scope="single", types=["outline-heading-mismatch"])
def outline_heading_mismatch(ctx):
    """A bookmark title differs from the printed heading it points to."""
    doc = ctx.doc
    idx = index(doc)
    for item in doc.outline:
        block = doc.block_by_dest.get(item.get("dest") or "")
        if block is None or block.heading_issue in ("no-lines", "no-heading-line") or not block.title:
            continue
        variants = _printed_variants(block)
        if any(fold(item["title"]) == fold(v) for v in variants):
            continue
        if _title_continues(doc, idx, block, item["title"], variants):
            continue
        kind = classify_title_difference(item["title"], block.title)
        if kind is None:
            continue
        yield find(ctx, "outline-heading-mismatch", block=block, page=block.page_first,
                   text=f"bookmark: {item['title']} | printed: {variants[-1]}",
                   detail=f"{kind} level:{item['level']}")


def _label_words(lang) -> Set[str]:
    out: Set[str] = set()
    for kind in ("part", "chapter", "section", "appendix"):
        for w in lang.get("labels", {}).get(kind, []):
            out.add(fold(w))
    return {w for w in out if w}


def _current_titles(doc, idx) -> Dict[int, List[str]]:
    """Per page: titles (printed and bookmark) of the chapters and sections in force or starting on it.

    Unnumbered sections (kinds ending in ``*``) do not change the running
    head, so they do not replace the section in force; unnumbered chapters
    (preface, bibliography) do.
    """
    path_kinds = doc.profile.get("path_kinds", {})
    outline_title = {item.get("dest"): item["title"] for item in doc.outline if item.get("dest")}
    starts: Dict[int, List] = {}
    for block in doc.blocks:
        level = path_kinds.get(block.kind)
        if level == "section" and block.kind.endswith("*"):
            continue
        if level in ("chapter", "section") and block.page_first:
            starts.setdefault(block.page_first, []).append(block)
    out: Dict[int, List[str]] = {}
    chapter = section = None
    for page in range(1, len(doc.pages) + 1):
        titles: List[str] = []
        for b in (chapter, section):
            if b is not None:
                titles += [b.title or "", outline_title.get(b.dest, "")]
        for b in starts.get(page, []):
            titles += [b.title or "", outline_title.get(b.dest, "")]
            if path_kinds[b.kind] == "chapter":
                chapter, section = b, None
            else:
                section = b
        out[page] = [t for t in titles if t]
    return out


def running_head_matches(head: str, titles: List[str], labels: Set[str], page_label: Optional[str]) -> bool:
    """True when a running head is one of ``titles`` or the start of one (letters only)."""
    words = head.split()
    if page_label:
        words = [w for w in words if w != page_label]
    # "CHAPTER 16. TITLE", "16.4. TITLE", "APPENDIX A. TITLE": drop the label and number
    for i, w in enumerate(words[:2]):
        if _HEAD_NUMBER_RE.match(w):
            words = words[i + 1:]
            break
    # a leading label word may also be part of the title ("APPENDIX: TITLE"): try with and without
    candidates = [fold(" ".join(words))]
    while words and fold(words[0]) in labels:
        words = words[1:]
    candidates.append(fold(" ".join(words)))
    for h in candidates:
        if not h:
            return True
        for title in titles:
            t = fold(title)
            if t and (h == t or (len(h) >= 4 and t.startswith(h))):
                return True
    return False


@check("running-head-mismatch", analysis="A", scope="single", types=["running-head-mismatch"])
def running_head_mismatch(ctx):
    """A running head that is not the title of the chapter or section in force."""
    doc = ctx.doc
    idx = index(doc)
    labels = _label_words(doc.lang)
    current = _current_titles(doc, idx)
    for page in doc.pages:
        heads = [ln for ln in page["lines"] if ln["role"] == "header"]
        if not heads:
            continue
        text = " ".join(ln["text"] for ln in heads)
        titles = current.get(page["number"], [])
        if not titles:
            continue
        if not running_head_matches(text, titles, labels, doc.page_labels.get(page["number"])):
            yield find(ctx, "running-head-mismatch", block=idx.block_at_page(page["number"]),
                       page=page["number"], text=f"head: {text} | in force: {' / '.join(titles[:4])}",
                       detail="not-a-current-title")


@check("running-head-wrapped", analysis="A", scope="single", types=["running-head-wrapped"])
def running_head_wrapped(ctx):
    """A running head printed on two or more lines (a title too long for the head line)."""
    doc = ctx.doc
    idx = index(doc)
    for page in doc.pages:
        heads = [ln for ln in page["lines"] if ln["role"] == "header"]
        if len(heads) < 2:
            continue
        yield find(ctx, "running-head-wrapped", block=idx.block_at_page(page["number"]),
                   page=page["number"], text=" / ".join(ln["text"] for ln in heads),
                   detail=f"lines:{len(heads)}")


@check("empty-block", analysis="A", scope="single", types=["empty-block"])
def empty_block(ctx):
    """A structural destination followed by no text (other than a shared line with another destination)."""
    doc = ctx.doc
    lines_used: Dict[int, int] = {}
    for anchor in doc.anchors:
        lines_used[anchor.line] = lines_used.get(anchor.line, 0) + 1
    anchor_of = {a.block: a for a in doc.anchors}
    for block in doc.blocks:
        if block.kind == "front" or block.lines:
            continue
        anchor = anchor_of.get(block.id)
        if anchor is not None and lines_used.get(anchor.line, 0) > 1:
            continue
        yield find(ctx, "empty-block", block=block, page=block.page_first, text="",
                   detail=f"kind:{block.kind} dest:{block.dest}")
