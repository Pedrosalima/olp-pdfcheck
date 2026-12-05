"""Checks on one PDF: repeated paragraphs, sentences and words.

``duplicate-paragraph``
    two paragraphs with the same text (case and white space ignored) and at
    least ``duplicate_paragraph_min_words`` words.  The detail tells whether
    the copies are *adjacent* (the next paragraph in reading order) or
    *distant*, and where the first copy is.
``duplicate-sentence``
    the same sentence twice in a row inside a block (at least
    ``duplicate_sentence_min_words`` words).
``repeated-word``
    the same word twice in a row ("the the"), read from text-font
    fragments only, so that math (variables, ``x x``), and anything between
    the two words other than white space (punctuation, an ellipsis, a
    formula) breaks the pair.
"""

from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

from ..layout import F_TEXT
from ..singlescan import find, index, norm_words, window, word_count
from . import check

#: End of a sentence: ., ! or ? (with closing quotes/brackets) followed by space and a capital or an opening mark.
_SENTENCE_END_RE = re.compile(r"(?<=[.!?])(?<=[^.][.!?])(?:[\"'\u201d\u2019)\]]*)\s+")

_WORD_TOKEN_RE = re.compile(r"[^\W\d_]+|\S")


@check("duplicate-paragraph", analysis="A", scope="single",
       types=["duplicate-paragraph-adjacent", "duplicate-paragraph-distant"])
def duplicate_paragraph(ctx):
    """The same paragraph printed twice: right after itself, or somewhere else in the PDF."""
    doc = ctx.doc
    min_words = int(ctx.threshold("duplicate_paragraph_min_words", 12))
    seen: Dict[str, Tuple[int, object, object]] = {}
    order = 0
    prev_key = None
    for block in doc.blocks:
        for para in block.paragraphs:
            order += 1
            if para.kind == "heading":
                prev_key = None
                continue
            key = norm_words(para.text)
            if word_count(para.text) < min_words:
                prev_key = key
                continue
            if key in seen:
                first_order, first_block, first_para = seen[key]
                adjacent = key == prev_key and first_order == order - 1
                where = "adjacent" if adjacent else "distant"
                yield find(ctx, f"duplicate-paragraph-{where}", block=block, page=para.page, text=para.text,
                           detail=f"copy-of:{first_block.ref} page:{first_para.page} words:{word_count(para.text)}")
                seen[key] = (order, block, para)
            else:
                seen[key] = (order, block, para)
            prev_key = key


def split_sentences(text: str) -> List[str]:
    """Split running text into sentences (language-independent, by punctuation and capitals).

    A sentence ends at ``.``, ``!`` or ``?`` (closing quotes or brackets
    may follow) when white space and a capital letter come next.
    """
    pieces = _SENTENCE_END_RE.split(text)
    out: List[str] = []
    for piece in pieces:
        piece = piece.strip()
        if not piece:
            continue
        head = piece.lstrip("\"'\u201c\u2018([")
        if out and not head[:1].isupper():
            out[-1] = out[-1] + " " + piece
        else:
            out.append(piece)
    return out


@check("duplicate-sentence", analysis="A", scope="single", types=["duplicate-sentence"])
def duplicate_sentence(ctx):
    """The same sentence twice in a row inside a block."""
    doc = ctx.doc
    min_words = int(ctx.threshold("duplicate_sentence_min_words", 5))
    for block in doc.blocks:
        prev: Optional[str] = None
        for para in block.paragraphs:
            if para.kind == "heading":
                prev = None
                continue
            for sentence in split_sentences(para.text):
                key = norm_words(sentence)
                if prev is not None and key == prev and word_count(sentence) >= min_words:
                    start = para.text.find(sentence)
                    yield find(ctx, "duplicate-sentence", block=block, page=para.page,
                               text=window(para.text, max(0, start - len(sentence) - 1), start + len(sentence), 40),
                               detail=f"words:{word_count(sentence)}")
                prev = key


#: Token kinds of the word stream.
_SEP = "|"


def _word_stream(idx, gis: List[int]) -> List[Tuple[str, int, int, float]]:
    """Words and separators of some lines, as ``(token, line index, fragment number, gap before)``.

    Tokens are words (letters) and single punctuation characters; anything
    not set in a text font (math, monospace) becomes ``"|"``.  White space
    is dropped.  ``gap before`` is the horizontal distance (points) from
    the previous fragment when the token opens a fragment on the same line,
    else 0.
    """
    doc = idx.doc
    out: List[Tuple[str, int, int, float]] = []
    fno = 0
    for gi in gis:
        ln = doc.lines[gi]
        prev = None
        for frag in ln["frags"]:
            text = frag[F_TEXT]
            if not text.strip():
                continue
            fno += 1
            gap = frag[0] - (prev[0] + prev[2]) if prev is not None else 0.0
            prev = frag
            if not idx.is_text_frag(frag):
                if not out or out[-1][0] != _SEP:
                    out.append((_SEP, gi, fno, gap))
                continue
            first = True
            for tok in _WORD_TOKEN_RE.findall(text):
                out.append((tok, gi, fno, gap if first else 0.0))
                first = False
    return out


def _is_repeat(toks, i: int, size: float) -> bool:
    """True when token ``i`` repeats the word before it, by general rules.

    Not a repeat: different words; one-letter words (labels, variables);
    a capitalised second word after a lower-case first one (a name: "de De
    Morgan"); a second word that opens a compound ("one one-place") or a
    function application ("zero zero(x)"); a first word that is the end of
    a word hyphenated at a line break ("significa-" / "dos dos"); two words in different
    fragments that overlap or stand further apart than a word space (table
    cells, labels of a diagram, columns read side by side).
    """
    a, gi_a, f_a, _ = toks[i - 1]
    b, gi_b, f_b, gap = toks[i]
    if not a[:1].isalpha() or a.casefold() != b.casefold() or len(a) < 2:
        return False
    if a[:1].islower() and b[:1].isupper():
        return False
    before = toks[i - 2] if i >= 2 else None
    if before is not None and before[0] in ("-", "\u2010") and before[1] != gi_a:
        return False  # the first word ends a word hyphenated at the line break ("significa-dos dos")
    nxt = toks[i + 1] if i + 1 < len(toks) else None
    if nxt is not None and nxt[0] in ("-", "\u2010") and nxt[2] == f_b:
        return False
    if nxt is not None and nxt[0] in ("(", _SEP) and nxt[1] == gi_b and nxt[2] != f_b and nxt[3] <= 0.15 * size:
        return False  # "zero zero(x)": the second word is a function name applied to arguments
    if f_a != f_b and gi_a == gi_b and not (0.05 * size <= gap <= 0.6 * size):
        return False
    return True


@check("repeated-word", analysis="A", scope="single", types=["repeated-word"])
def repeated_word(ctx):
    """The same word twice in a row in text-font text ("the the")."""
    doc = ctx.doc
    idx = index(doc)
    size = float(doc.layout.get("body_size") or 10.0)
    allowed = {w.casefold() for w in doc.lang.get("repeated_words_allowed", [])}
    for block in doc.blocks:
        for para in block.paragraphs:
            gis = idx.para_lines.get((block.id, para.index), [])
            toks = _word_stream(idx, gis)
            for i in range(1, len(toks)):
                if not _is_repeat(toks, i, size):
                    continue
                a = toks[i - 1][0]
                if a.casefold() in allowed:
                    continue
                pos = _find_pair(para.text, a)
                yield find(ctx, "repeated-word", block=block, page=doc.lines[toks[i][1]]["page"],
                           text=window(para.text, pos, pos + 2 * len(a) + 1, 60) if pos >= 0 else para.text,
                           detail=f"word:{a.casefold()}")


def _find_pair(text: str, word: str) -> int:
    m = re.search(r"(?<!\w)" + re.escape(word) + r"\s+" + re.escape(word) + r"(?!\w)", text, re.I)
    return m.start() if m else -1
