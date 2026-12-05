"""Structure of aligned blocks: bibliography, footnotes, lists, equations, emphasis, floats.

``bibliography-diff``
    a bibliography entry (citation destination) exists in one PDF only.
``footnote-diff``
    the notes of each chapter (translator's notes and continuations left
    out) are taken in document order.  A chapter with a different number
    of notes in the two PDFs gives one finding (scope ``chapter``); when the
    numbers are equal, the n-th notes are paired and a difference in the
    numbers, mathematical symbols or link targets printed in them gives
    one finding per pair of notes.  The block that calls a note only
    serves to locate the finding.
``list-diff``
    an aligned block has a different number of list items, or items with a
    different kind of label (number, letter, Roman numeral, symbol).
``equation-diff``
    the printed tags of numbered equations of an aligned block differ.
``emphasis-diff``
    an aligned paragraph (1-1) has a different number of emphasised runs.
    Translation moves, adds and drops emphasis legitimately, so the check
    has a low severity and a minimum difference (``emphasis_min_diff``).
``float-diff``
    an aligned figure or table has a caption on one side only, or a chapter
    has a different number of figures or tables.
"""

from __future__ import annotations

import re
from collections import Counter, OrderedDict
from dataclasses import dataclass
from typing import Dict, List, Optional

from .. import pairsig, sentences
from ..pairsig import normalise_number
from . import _pairutil as pu
from . import check

_NUM_RE = re.compile(r"\d+(?:[.,]\d+)*")
_NUMBER_RUN_RE = re.compile(r"(?<!\S)\d+(?:\s+\d+){2,}(?!\S)")
#: Characters of mathematical notation: Greek, letter-like symbols, operators, arrows, relations.
_MATH_CHAR_RE = re.compile(r"[\u0370-\u03ff\u2100-\u214f\u2190-\u22ff\u27c0-\u27ef\u2980-\u2aff=<>+]")


def _first_text(block) -> str:
    return sentences.around(block.paragraphs[0].text, 0) if block is not None and block.paragraphs else ""


def _first_page(block):
    return block.paragraphs[0].page if block is not None and block.paragraphs else (block.page_first if block else None)


# -- bibliography -----------------------------------------------------------------


def _entries(doc) -> "OrderedDict[str, dict]":
    kind = doc.profile.get("citation_dest_kind")
    out: "OrderedDict[str, dict]" = OrderedDict()
    for d in doc.dests:
        if d["kind"] == kind:
            out.setdefault(d["name"][len(kind) + 1:], d)
    return out


def _text_at(doc, page: int, y: float) -> str:
    """Text of the first lines at or below a destination (a bibliography entry)."""
    lines = [ln for ln in doc.lines if ln["page"] == page and ln["ink_bottom"] >= y - 2]
    lines.sort(key=lambda ln: ln["ink_top"])
    return sentences.around(" ".join(ln["text"] for ln in lines[:3]), 0)


@check("bibliography-diff", analysis="B", scope="pair", types=["bibliography-diff"])
def bibliography_diff(ctx):
    """A bibliography entry exists in one PDF only."""
    if not pu.extracted(ctx):
        return
    es, et = _entries(ctx.src), _entries(ctx.tgt)
    for key, d in es.items():
        if key not in et:
            yield ctx.finding("bibliography-diff", scope="source", page_source=d["page"],
                              text_source=_text_at(ctx.src, d["page"], d["y"]), detail=f"-cite:{key}")
    for key, d in et.items():
        if key not in es:
            yield ctx.finding("bibliography-diff", scope="target", page_target=d["page"],
                              text_target=_text_at(ctx.tgt, d["page"], d["y"]), detail=f"+cite:{key}")


# -- footnotes --------------------------------------------------------------------


def _page_chapters(doc) -> Dict[int, str]:
    """Chapter of every page: the chapter of the last block that starts on or before it."""
    out: Dict[int, str] = {}
    current = ""
    starts = sorted(((b.page_first, i, b.chapter) for i, b in enumerate(doc.blocks) if b.page_first), key=lambda t: t[:2])
    k = 0
    for page in range(1, len(doc.pages) + 1):
        while k < len(starts) and starts[k][0] <= page:
            current = starts[k][2] or current
            k += 1
        out[page] = current
    return out


@dataclass
class JoinedNote:
    """A footnote with the parts continued on the following pages joined to it."""

    mark: Optional[str]
    page: int
    block: Optional[str]
    text: str
    links: List[str]
    translator: bool


def joined_footnotes(doc) -> List[JoinedNote]:
    """The footnotes of a document, continued parts joined to the note they continue."""
    out: List[JoinedNote] = []
    for note in doc.footnotes:
        if note.continued and out:
            last = out[-1]
            last.text = (last.text + " " + note.text).strip()
            last.links.extend(note.links)
            last.translator = last.translator or note.translator
            continue
        out.append(JoinedNote(note.mark, note.page, note.block, note.text, list(note.links), note.translator))
    return out


def chapter_notes(doc) -> "OrderedDict[str, List[JoinedNote]]":
    """Notes of every chapter in document order (translator's notes left out, continuations joined).

    A note belongs to the chapter of the block that calls it or, when no
    calling block is known, to the chapter of its page.
    """
    blocks = {b.id: b for b in doc.blocks}
    by_page = _page_chapters(doc)
    out: "OrderedDict[str, List[JoinedNote]]" = OrderedDict()
    for note in joined_footnotes(doc):
        if note.translator:
            continue
        block = blocks.get(note.block)
        chapter = (block.chapter if block is not None else "") or by_page.get(note.page, "")
        out.setdefault(chapter, []).append(note)
    return out


def note_signature(text: str) -> Counter:
    """Numbers and mathematical symbols printed in a note (language-independent).

    Runs of three or more free-standing numbers (labels of a diagram read
    together with the note) are left out.
    """
    text = _NUMBER_RUN_RE.sub(" ", text)
    sig = Counter("#" + normalise_number(m) for m in _NUM_RE.findall(text))
    sig.update(_MATH_CHAR_RE.findall(text))
    return sig


def _full_signature(note) -> Counter:
    sig = note_signature(note.text)
    sig.update("@" + token for token in note.links)
    return sig


def _sig_detail(a: Counter, b: Counter) -> str:
    return " ".join([f"-{k.lstrip('#')}" for k in sorted((a - b).elements())]
                    + [f"+{k.lstrip('#')}" for k in sorted((b - a).elements())])


def _chapter_map(ctx) -> Dict[str, str]:
    """Chapter of the target PDF for each chapter of the source PDF (most aligned blocks)."""
    votes: Dict[str, Counter] = {}
    for p in ctx.alignment.matched():
        if p.src.chapter and p.tgt.chapter:
            votes.setdefault(p.src.chapter, Counter())[p.tgt.chapter] += 1
    return {cs: c.most_common(1)[0][0] for cs, c in votes.items()}


def _chapter_pair(ctx, cs: str):
    """The aligned pair of the heading block of a source chapter, if any."""
    for p in ctx.alignment.matched():
        if p.src.chapter == cs and p.src.kind in ("chapter", "appendix", "chapter*", "appendix*"):
            return p
    return None


@check("footnote-diff", analysis="B", scope="pair", types=["footnote-diff"])
def footnote_diff(ctx):
    """A chapter has a different number of footnotes, or its n-th notes differ in numbers, symbols or links."""
    if not pu.extracted(ctx):
        return
    ns, nt = chapter_notes(ctx.src), chapter_notes(ctx.tgt)
    cmap = _chapter_map(ctx)
    pair_of_src = {p.src.id: p for p in ctx.alignment.matched()}
    blocks_s = {b.id: b for b in ctx.src.blocks}
    for cs, a in ns.items():
        ct = cmap.get(cs)
        if ct is None:
            continue
        b = nt.get(ct, [])
        if len(a) != len(b):
            # the first place where the printed note numbers stop agreeing
            i = next((k for k, (x, y) in enumerate(zip(a, b)) if x.mark != y.mark), min(len(a), len(b)))
            x = a[i] if i < len(a) else None
            y = b[i] if i < len(b) else None
            yield ctx.finding("footnote-diff", pair=_chapter_pair(ctx, cs), scope="chapter",
                              page_source=x.page if x else None, page_target=y.page if y else None,
                              text_source=sentences.around(x.text, 0) if x else "",
                              text_target=sentences.around(y.text, 0) if y else "",
                              detail=f"chapter {cs}: notes {len(a)} -> {len(b)}; marks "
                                     f"{','.join(n.mark or '?' for n in a)} -> {','.join(n.mark or '?' for n in b)}")
            continue
        for k, (x, y) in enumerate(zip(a, b), 1):
            sx, sy = _full_signature(x), _full_signature(y)
            if sx == sy:
                continue
            block = blocks_s.get(x.block)
            yield ctx.finding("footnote-diff", pair=pair_of_src.get(x.block),
                              anchor="" if x.block in pair_of_src else (block.ref if block else f"chapter {cs}"),
                              page_source=x.page, page_target=y.page,
                              text_source=sentences.around(x.text, 0), text_target=sentences.around(y.text, 0),
                              detail=f"chapter {cs} note {k} (mark {x.mark or '?'} -> {y.mark or '?'}): "
                                     f"{_sig_detail(sx, sy)}")


# -- lists ------------------------------------------------------------------------

_ROMAN_LABEL_RE = re.compile(r"^\(?([ivxlc]+|[IVXLC]+)[.)]")
_DIGIT_LABEL_RE = re.compile(r"^\(?\d+[.)]")
_LETTER_LABEL_RE = re.compile(r"^\(?[^\W\d_][.)]")


def label_type(text: str) -> str:
    """Kind of the label that starts a list item: number, roman, letter or symbol."""
    t = text.lstrip()
    if _DIGIT_LABEL_RE.match(t):
        return "number"
    if _ROMAN_LABEL_RE.match(t) and not _LETTER_LABEL_RE.match(t[:3]):
        return "roman"
    if _LETTER_LABEL_RE.match(t):
        return "letter"
    if _ROMAN_LABEL_RE.match(t):
        return "roman"
    return "symbol"


def _list_sig(block) -> Counter:
    return Counter(label_type(p.text) for p in block.paragraphs if p.kind == "item")


@check("list-diff", analysis="B", scope="pair", types=["list-diff"])
def list_diff(ctx):
    """Aligned blocks have a different number of list items or different item labels."""
    if not pu.extracted(ctx):
        return
    for pair in ctx.alignment.matched():
        a, b = _list_sig(pair.src), _list_sig(pair.tgt)
        if a == b:
            continue
        na, nb = sum(a.values()), sum(b.values())
        what = f"items {na} -> {nb}" if na != nb else "labels"
        detail = f"{what} " + " ".join(f"{k}:{a[k]}->{b[k]}" for k in sorted(set(a) | set(b)) if a[k] != b[k])
        ia = next((p for p in pair.src.paragraphs if p.kind == "item"), None)
        ib = next((p for p in pair.tgt.paragraphs if p.kind == "item"), None)
        yield ctx.finding("list-diff", pair=pair,
                          page_source=ia.page if ia else _first_page(pair.src),
                          page_target=ib.page if ib else _first_page(pair.tgt),
                          text_source=sentences.around(ia.text, 0) if ia else _first_text(pair.src),
                          text_target=sentences.around(ib.text, 0) if ib else _first_text(pair.tgt),
                          detail=detail)


# -- equations --------------------------------------------------------------------


@check("equation-diff", analysis="B", scope="pair", types=["equation-diff"])
def equation_diff(ctx):
    """The printed tags of the numbered equations of aligned blocks differ."""
    if not pu.extracted(ctx):
        return
    pairs = list(ctx.alignment.matched())
    items = []
    for p in pairs:
        sides = []
        for block in (p.src, p.tgt):
            sides.append([pu.Item(tag, i, 0, 0) for i, para in enumerate(block.paragraphs) for tag in para.equations])
        items.append(tuple(sides))
    res = pu.residues(items)
    moved = pu.displaced(res, int(ctx.threshold("equation_displaced_window", 4)), long_len=1)
    for pair, (a, b), (only_s, only_t), (ms, mt) in zip(pairs, items, res, moved):
        only_s, only_t = only_s - ms, only_t - mt
        if not only_s and not only_t:
            continue
        removed, added = pu.leftover(a, only_s, b), pu.leftover(b, only_t, a)
        pa = pair.src.paragraphs[removed[0].para] if removed else pair.src.paragraphs[0]
        pb = pair.tgt.paragraphs[added[0].para] if added else pair.tgt.paragraphs[0]
        yield ctx.finding("equation-diff", pair=pair, page_source=pa.page, page_target=pb.page,
                          text_source=sentences.around(pa.text, len(pa.text) - 1),
                          text_target=sentences.around(pb.text, len(pb.text) - 1),
                          detail=pu.counter_detail(removed, added))


# -- emphasis ---------------------------------------------------------------------


@check("emphasis-diff", analysis="B", scope="pair", types=["emphasis-diff"])
def emphasis_diff(ctx):
    """An aligned paragraph has a different number of emphasised runs."""
    if not pu.extracted(ctx):
        return
    min_diff = int(ctx.threshold("emphasis_min_diff", 2))
    rs, rt = pairsig.link_rects(ctx.src)[1], pairsig.link_rects(ctx.tgt)[1]
    for pair in ctx.alignment.matched():
        es = es_t = None
        for s_idx, t_idx in pair.paragraphs:
            if len(s_idx) != 1 or len(t_idx) != 1:
                continue
            ps, pt = pair.src.paragraphs[s_idx[0]], pair.tgt.paragraphs[t_idx[0]]
            if ps.kind == "heading" or pt.kind == "heading":
                continue
            if es is None:
                es = pairsig.block_emphasis(ctx.src, pair.src, rs)
                es_t = pairsig.block_emphasis(ctx.tgt, pair.tgt, rt)
            a, b = es[s_idx[0]], es_t[t_idx[0]]
            if a < 0 or b < 0:
                continue
            if abs(a - b) >= min_diff:
                yield ctx.finding("emphasis-diff", pair=pair, page_source=ps.page, page_target=pt.page,
                                  text_source=sentences.around(ps.text, 0), text_target=sentences.around(pt.text, 0),
                                  detail=f"paragraph {s_idx[0]}/{t_idx[0]}: emphasised runs {a} -> {b}")


# -- floats -----------------------------------------------------------------------


def _caption(block) -> str:
    return (block.title or "").strip() if block is not None else ""


@check("float-diff", analysis="B", scope="pair", types=["float-diff"])
def float_diff(ctx):
    """A figure or table has a caption on one side only, or a chapter has a different number of floats."""
    if not pu.extracted(ctx):
        return
    kinds = {"figure", "table"}  # LaTeX float destinations
    for pair in ctx.alignment.matched():
        if pair.src.kind not in kinds:
            continue
        cs, ct = _caption(pair.src), _caption(pair.tgt)
        if bool(cs) != bool(ct):
            yield ctx.finding("float-diff", pair=pair, page_source=pair.src.page_first, page_target=pair.tgt.page_first,
                              text_source=cs or _first_text(pair.src), text_target=ct or _first_text(pair.tgt),
                              detail="caption " + ("missing in target" if cs else "missing in source"))
    count_s: Counter = Counter((b.chapter, b.kind) for b in ctx.src.blocks if b.kind in kinds)
    count_t: Counter = Counter((b.chapter, b.kind) for b in ctx.tgt.blocks if b.kind in kinds)
    for key in sorted(set(count_s) | set(count_t)):
        if count_s[key] != count_t[key]:
            chapter, kind = key
            yield ctx.finding("float-diff", scope="chapter", text_source=f"chapter {chapter}",
                              text_target=f"chapter {chapter}",
                              detail=f"chapter {chapter}: {kind} {count_s[key]} -> {count_t[key]}")
