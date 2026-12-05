"""Language-independent signatures of a block read from its fragments, with positions.

The paragraph signatures of :mod:`olp_pdfcheck.segment` are plain lists;
the cross checks also need to know where each item sits (to show the
sentence) and a few more distinctions, so the items are read again here.

Numbers
    Runs of digits in text-font fragments, outside links (references and
    page numbers differ between two typesettings and are compared through
    the link targets) and outside math.  ``.`` and ``,`` between digits are
    both read as a group separator, so ``1,000``/``1.000`` and
    ``0.5``/``0,5`` compare equal whatever the decimal convention.  Page
    numbers after dot leaders (a table of contents) are skipped.  A
    language file may name words after which a Roman numeral is a number
    (``numbers.roman_after``) and the words for small numbers
    (``numbers.words``), which a check may use to accept a numeral spelt out
    on one side and written in digits on the other.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .extract import dest_kind
from .layout import F_FLAGS, F_FONT, F_HEIGHT, F_LEFT, F_TEXT, F_TOP, F_WIDTH, ITALIC, MATH, SMALL
from .mathdiff import paragraph_line_indices

_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)*")
#: A run of dot leaders ending in a page number, at the end of a line.
_LEADERS_RE = re.compile(r"(?:\.\s?){4,}\s*\S*\d+\s*$")
_WORD_RE = re.compile(r"[^\W\d_]{3,}")
_ROMAN_RE = re.compile(r"^(?=[MDCLXVI])M{0,3}(CM|CD|D?C{0,3})(XC|XL|L?X{0,3})(IX|IV|V?I{0,3})$")


@dataclass
class Item:
    """A signature item of a block (a number, a link target, ...) and where it is."""

    value: str
    para: int
    line: int
    frag: int


def link_rects(doc) -> Tuple[Dict[int, List[List[float]]], Dict[int, List[List[float]]]]:
    """Rectangles of footnote-call links and of all other links, by page."""
    kind = doc.profile["footnote_dest_kind"]
    marks: Dict[int, List[List[float]]] = {}
    others: Dict[int, List[List[float]]] = {}
    for link in doc.links:
        target = link.get("target")
        table = marks if target and dest_kind(target) == kind else others
        table.setdefault(link["page"], []).append(link["rect"])
    return marks, others


def inside(frag: list, rects: Sequence[Sequence[float]]) -> bool:
    """True when the centre of a fragment lies in one of the rectangles."""
    cx = frag[F_LEFT] + frag[F_WIDTH] / 2
    cy = frag[F_TOP] + frag[F_HEIGHT] / 2
    return any(r[0] - 1 <= cx <= r[2] + 1 and r[1] - 2 <= cy <= r[3] + 2 for r in rects)


def span_inside(frag: list, start: int, end: int, rects: Sequence[Sequence[float]]) -> bool:
    """True when the characters ``start:end`` of a fragment lie in one of the rectangles.

    A fragment can hold a link and the text around it (links that are
    boxed rather than coloured do not split the fragment); the position of
    the characters is estimated from the fragment width, in proportion to
    their index.
    """
    text = frag[F_TEXT]
    if not text:
        return False
    cx = frag[F_LEFT] + frag[F_WIDTH] * (start + end) / (2 * len(text))
    cy = frag[F_TOP] + frag[F_HEIGHT] / 2
    return any(r[0] - 1 <= cx <= r[2] + 1 and r[1] - 2 <= cy <= r[3] + 2 for r in rects)


def normalise_number(text: str) -> str:
    """``1,000`` -> ``1.000``: separators between digit groups are all read as ``.``."""
    return text.replace(",", ".")


def roman_value(text: str) -> Optional[int]:
    """Value of an upper-case Roman numeral, or None."""
    if not text or not _ROMAN_RE.match(text):
        return None
    values = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}
    total = 0
    for i, ch in enumerate(text):
        v = values[ch]
        total += -v if i + 1 < len(text) and values[text[i + 1]] > v else v
    return total


def _small_print(lines: List[Dict[str, Any]]) -> bool:
    total = sum(len(f[F_TEXT].strip()) for ln in lines for f in ln["frags"]) or 1
    small = sum(len(f[F_TEXT].strip()) for ln in lines for f in ln["frags"] if f[F_FLAGS] & SMALL)
    return small / total >= 0.5


def folio_offset(doc) -> Optional[int]:
    """Most common offset between physical and printed (arabic) page numbers.

    Pages whose footer is not recognised as such (the first page of a
    chapter or a part in some layouts) leave their page number in the body
    text; a number equal to ``page - offset`` on its page is taken for that
    folio.
    """
    cached = getattr(doc, "_folio_offset", "unset")
    if cached != "unset":
        return cached
    offsets = [page - int(label) for page, label in doc.page_labels.items() if str(label).isdigit()]
    result = max(set(offsets), key=lambda k: (offsets.count(k), -k)) if offsets else None
    doc._folio_offset = result
    return result


def block_numbers(doc, block, rects: Optional[Dict[int, List[List[float]]]] = None) -> List[Item]:
    """Numbers printed in the text of a block (see the module docstring)."""
    if rects is None:
        rects = link_rects(doc)[1]
    numbers_cfg = doc.lang.get("numbers", {}) or {}
    roman_after = [w.casefold() for w in numbers_cfg.get("roman_after", [])]
    markers = [m for m in doc.lang.get("translator_note_markers", []) if m]
    fonts = doc.fonts
    out: List[Item] = []
    if is_contents(doc, block):
        return out
    folio = folio_offset(doc)
    for p_idx, gis in enumerate(paragraph_line_indices(block)):
        small_print = _small_print([doc.lines[gi] for gi in gis])
        text = block.paragraphs[p_idx].text
        if small_print and any(m in text for m in markers):
            continue  # a translator's note read as body text
        if roman_after and gis:
            words = text.split()
            for prev, word in zip(words, words[1:]):
                value = roman_value(word.strip(".,;:()"))
                if value is not None and prev.strip(".,;:(").casefold() in roman_after:
                    out.append(Item(str(value), p_idx, gis[0], 0))
        for gi in gis:
            line = doc.lines[gi]
            page_rects = rects.get(line["page"], [])
            leaders = bool(_LEADERS_RE.search(line["text"]))
            found: List[Item] = []
            for f_idx, frag in enumerate(line["frags"]):
                font = fonts.get(frag[F_FONT])
                if not font or font["class"] != "text" or frag[F_FLAGS] & MATH:
                    continue
                if frag[F_FLAGS] & SMALL and not small_print:
                    continue
                if page_rects and inside(frag, page_rects):
                    continue
                for match in _NUMBER_RE.finditer(frag[F_TEXT]):
                    if page_rects and span_inside(frag, match.start(), match.end(), page_rects):
                        continue  # a link printed inside a longer fragment
                    found.append(Item(normalise_number(match.group(0)), p_idx, gi, f_idx))
            if leaders and found:
                found.pop()
            if folio is not None:
                found = [it for it in found if it.value != str(line["page"] - folio)]
            if _dense(line["text"], len(found)):
                continue  # labels of a diagram, a table row, a line of a tableau
            out.extend(found)
    return out


def _dense(text: str, numbers: int, min_numbers: int = 3) -> bool:
    """True for a line with ``numbers`` numbers and no word (diagram labels, table rows).

    Lines of prose are never dense, whatever the line breaks, so the rule
    gives the same answer on both sides.
    """
    return numbers >= min_numbers and not _WORD_RE.search(text) and "=" not in text


def block_emphasis(doc, block, rects: Optional[Dict[int, List[List[float]]]] = None) -> List[int]:
    """Emphasised runs of every paragraph of a block.

    A run is a stretch of italic text-font fragments (not math, not inside
    a link) that contains a word of three letters or more, so variables set
    in the italic text font are not counted as emphasis.
    """
    if rects is None:
        rects = link_rects(doc)[1]
    fonts = doc.fonts
    out: List[int] = []
    for gis in paragraph_line_indices(block):
        if _italic_body(doc, gis):
            out.append(-1)  # italic body (statement of a theorem): emphasis is not italic here
            continue
        runs = 0
        in_run = False
        run_has_word = False
        for gi in gis:
            line = doc.lines[gi]
            page_rects = rects.get(line["page"], [])
            for frag in line["frags"]:
                font = fonts.get(frag[F_FONT])
                text = frag[F_TEXT]
                if not text.strip():
                    continue
                italic = (bool(font) and font["class"] == "text" and frag[F_FLAGS] & ITALIC
                          and not frag[F_FLAGS] & MATH and not (page_rects and inside(frag, page_rects)))
                if italic:
                    if not in_run:
                        in_run, run_has_word = True, False
                    if _WORD_RE.search(text):
                        run_has_word = True
                    continue
                if in_run and run_has_word:
                    runs += 1
                in_run = False
        if in_run and run_has_word:
            runs += 1
        out.append(runs)
    return out


def _italic_body(doc, gis: List[int], share: float = 0.5) -> bool:
    """True when most letters of the text font in these lines are italic."""
    italic = total = 0
    for gi in gis:
        for frag in doc.lines[gi]["frags"]:
            font = doc.fonts.get(frag[F_FONT])
            if not font or font["class"] != "text" or frag[F_FLAGS] & MATH:
                continue
            n = sum(1 for ch in frag[F_TEXT] if ch.isalpha())
            total += n
            if frag[F_FLAGS] & ITALIC:
                italic += n
    return total > 0 and italic >= share * total


def is_contents(doc, block) -> bool:
    """True for the table of contents (its title is a 'contents' word of the language file)."""
    words = [w.casefold() for w in doc.lang.get("words", {}).get("contents", []) if w]
    return bool(block.title) and block.title.strip().casefold() in words


def math_digit_runs(tokens) -> Dict[str, int]:
    """Runs of digits in a math token stream (one run per fragment), as numbers."""
    out: Dict[str, int] = {}
    run = ""
    last = None
    for tok in list(tokens) + [None]:
        key = (tok.line, tok.frag) if tok is not None else None
        if tok is not None and tok.ch.isdigit() and (not run or key == last):
            run += tok.ch
            last = key
            continue
        if run:
            out[run] = out.get(run, 0) + 1
            run = ""
        if tok is not None and tok.ch.isdigit():
            run, last = tok.ch, key
    return out


def number_word_counts(text: str, lang: Dict[str, Any]) -> Dict[str, int]:
    """How many times each number is spelt out in ``text`` (``numbers.words`` of the language file)."""
    words = (lang.get("numbers", {}) or {}).get("words", {})
    folded = text.casefold()
    out: Dict[str, int] = {}
    for value, spellings in words.items():
        n = 0
        for w in spellings:
            n += len(re.findall(r"(?<!\w)" + re.escape(w.casefold()) + r"(?!\w)", folded))
        if n:
            out[value] = n
    return out
