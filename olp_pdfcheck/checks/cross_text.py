"""Source-language text left in the translation.

Marker words
    Words that are written in lowercase at least ``residue_marker_min_count``
    times in one PDF and whose rate in the other PDF is at most
    ``residue_marker_max_rate`` times their rate in the first (see
    :func:`olp_pdfcheck.prose.marker_words`).  Requiring lowercase
    occurrences leaves out names, titles and symbols; requiring rarity in
    the other PDF leaves out the words both languages share (borrowed
    terms, names of systems, abbreviations).  No word list is involved.

untranslated-segment
    In every aligned block pair (bibliography left out), a run of at least
    ``untranslated_min_words`` consecutive words that is identical, case
    folded, in the source and the target block, with at least
    ``untranslated_min_letters`` letters, at least
    ``untranslated_min_lowercase`` lowercase words of two letters or more,
    and at least ``untranslated_min_markers`` source marker words.  Runs
    that are mostly capitalised words (names, titles of works) or that sit
    inside quotation marks in the target are not reported.

source-language-residue
    Windows of the target PDF dense in source marker words: at least
    ``residue_min_markers`` marker tokens (``residue_min_distinct``
    different words), at most ``residue_max_gap`` other words between two
    consecutive markers.  Every text of the target PDF is scanned: the
    paragraphs of every block (front matter, table of contents, captions
    and headings included), the footnotes, and the running headers and
    footers (identical header texts are reported once).  Windows in
    bibliography blocks give ``residue-in-bibliography``; windows that are
    mostly capitalised words or sit inside quotation marks (titles of
    cited works) give ``residue-in-title``.
"""

from __future__ import annotations

import re
from collections import Counter, OrderedDict
from typing import Dict, Iterable, Iterator, List, Optional, Tuple

from . import EXCERPT_MAX, check
from .. import prose
from .cross_length import bibliography_paragraph_kinds

OPEN_QUOTES = "\u201c\u2018\u00ab"
CLOSE_QUOTES = "\u201d\u2019\u00bb"


# ---------------------------------------------------------------------------
# marker words
# ---------------------------------------------------------------------------


def document_texts(doc) -> Iterator[str]:
    """Every running text of a PDF: paragraphs and footnotes."""
    for block in doc.blocks:
        for p in block.paragraphs:
            yield p.text
    for note in getattr(doc, "footnotes", []):
        yield note.text


def lowercase_frequencies(texts: Iterable[str]) -> Counter:
    """Counts of the words written entirely in lowercase."""
    counts: Counter = Counter()
    for text in texts:
        counts.update(w for w in prose.words(prose.nfc(text)) if w.islower())
    return counts


def markers_of(own_doc, other_doc, min_count: int = 20, max_rate: float = 0.02) -> Dict[str, float]:
    """Marker words of ``own_doc`` against ``other_doc``."""
    own = lowercase_frequencies(document_texts(own_doc))
    other = prose.word_frequencies(prose.nfc(t) for t in document_texts(other_doc))
    return prose.marker_words(own, other, min_count=min_count, max_rate=max_rate)


def pair_markers(ctx) -> Dict[str, float]:
    """Source marker words of a comparison (cached on the alignment)."""
    cache = getattr(ctx.alignment, "_source_markers", None)
    if cache is None:
        cache = markers_of(ctx.src, ctx.tgt,
                           int(ctx.threshold("residue_marker_min_count", 20)),
                           float(ctx.threshold("residue_marker_max_rate", 0.02)))
        ctx.alignment._source_markers = cache
    return cache


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _spans(text: str) -> List[Tuple[str, int, int]]:
    return [(m.group(0), m.start(), m.end()) for m in prose.WORD_RE.finditer(text)]


def _in_quotes(text: str, start: int) -> bool:
    """An opening quotation mark before ``start`` is not closed before it."""
    last_open = max(text.rfind(q, 0, start) for q in OPEN_QUOTES)
    last_close = max(text.rfind(q, 0, start) for q in CLOSE_QUOTES)
    return last_open >= 0 and last_open > last_close and start - last_open < 200


def _capital_share(words: List[str]) -> float:
    real = [w for w in words if len(w) >= 2]
    if not real:
        return 0.0
    return sum(1 for w in real if w[0].isupper()) / len(real)


def _excerpt(text: str, start: int, end: int, limit: int = EXCERPT_MAX) -> str:
    """``text[start:end]`` with context, at most ``limit`` characters."""
    if len(text) <= limit:
        return text
    if end - start >= limit - 2:
        return text[start:start + limit - 1] + "\u2026"
    room = limit - 2 - (end - start)
    a = max(0, start - room // 2)
    b = min(len(text), a + limit - 2)
    a = max(0, b - (limit - 2))
    return ("\u2026" if a > 0 else "") + text[a:b] + ("\u2026" if b < len(text) else "")


def _title_like(text: str, spans: List[Tuple[str, int, int]], i: int, j: int, markers: Dict[str, float]) -> bool:
    """Words i..j (inclusive) look like part of a title: capitalised or quoted."""
    a, b = i, j
    while a > 0 and (spans[a - 1][0][0].isupper() or spans[a - 1][0].casefold() in markers) and i - a < 6:
        a -= 1
    while b + 1 < len(spans) and (spans[b + 1][0][0].isupper() or spans[b + 1][0].casefold() in markers) and b - j < 6:
        b += 1
    words = [s[0] for s in spans[a:b + 1]]
    return _capital_share(words) >= 0.4 or _in_quotes(text, spans[i][1])


# ---------------------------------------------------------------------------
# residue windows
# ---------------------------------------------------------------------------


def residue_windows(text: str, markers: Dict[str, float], min_markers: int, min_distinct: int,
                    max_gap: int) -> List[Tuple[int, int, int, int, List[str]]]:
    """Windows of ``text`` dense in ``markers``.

    Returns (first word, last word, char start, char end, marker tokens).
    """
    text = prose.nfc(text)
    spans = _spans(text)
    pos = [k for k, (w, _, _) in enumerate(spans) if w.casefold() in markers]
    out = []
    run: List[int] = []
    for k in pos + [None]:
        if k is not None and run and k - run[-1] - 1 <= max_gap:
            run.append(k)
            continue
        if run:
            toks = [spans[r][0].casefold() for r in run]
            if len(run) >= min_markers and len(set(toks)) >= min_distinct:
                out.append((run[0], run[-1], spans[run[0]][1], spans[run[-1]][2], toks))
        run = [k] if k is not None else []
    return out


class _Unit:
    """A text of the target PDF scanned for residue."""

    __slots__ = ("text", "block", "page", "where", "count", "index")

    def __init__(self, text, block, page, where, count=1, index=None):
        self.text, self.block, self.page, self.where, self.count = text, block, page, where, count
        self.index = index         # paragraph index in the block, if a paragraph


def scan_units(doc) -> List[_Unit]:
    """Paragraphs, footnotes and (de-duplicated) running headers and footers."""
    units = [_Unit(p.text, b, p.page, f"\u00b6{p.index + 1}", index=p.index)
             for b in doc.blocks for p in b.paragraphs]
    units += [_Unit(n.text, None, n.page, f"footnote {n.mark or ''}".strip()) for n in getattr(doc, "footnotes", [])]
    heads: "OrderedDict[str, _Unit]" = OrderedDict()
    for page in getattr(doc, "pages", None) or []:
        for line in page.get("lines", []):
            role = line.get("role")
            if role not in ("header", "footer"):
                continue
            text = line.get("text") or "".join(f[6] for f in line["frags"])
            key = " ".join(prose.words(text)).casefold()
            if not key:
                continue
            if key in heads:
                heads[key].count += 1
            else:
                heads[key] = _Unit(text, None, page["number"], role)
    return units + list(heads.values())


def residue_findings(units: List[_Unit], markers: Dict[str, float], skip_kinds, params) -> Iterator[Tuple[str, _Unit, int, int, List[str]]]:
    """(type, unit, char start, char end, markers) of every residue window."""
    min_markers, min_distinct, max_gap, short_markers = params
    for unit in units:
        text = prose.nfc(unit.text)
        short = unit.where in ("header", "footer")
        need = short_markers if short else min_markers
        for i, j, a, b, toks in residue_windows(text, markers, need, min(min_distinct, need), max_gap):
            if unit.block is not None and prose.is_bibliography(unit.block, skip_kinds):
                kind = "residue-in-bibliography"
            elif _title_like(text, _spans(text), i, j, markers):
                kind = "residue-in-title"
            else:
                kind = "source-language-residue"
            yield kind, unit, a, b, toks


def _source_page(pair, index: Optional[int]) -> Optional[int]:
    """Page of the source paragraph aligned with target paragraph ``index`` (else of the block)."""
    if pair is None:
        return None
    for s_idx, t_idx in pair.paragraphs:
        if index in t_idx and s_idx:
            return pair.src.paragraphs[s_idx[0]].page
    return pair.src.page_first


def _residue_params(ctx) -> Tuple[int, int, int, int]:
    return (int(ctx.threshold("residue_min_markers", 3)), int(ctx.threshold("residue_min_distinct", 2)),
            int(ctx.threshold("residue_max_gap", 2)), int(ctx.threshold("residue_min_markers_header", 2)))


@check("source-language-residue", analysis="B", scope="pair",
       types=["source-language-residue", "residue-in-title", "residue-in-bibliography"])
def source_language_residue(ctx):
    """Windows of the translation dense in marker words of the source language."""
    markers = pair_markers(ctx)
    if not markers:
        return
    pair_of = {id(p.tgt): p for p in ctx.alignment.matched()}
    skip = bibliography_paragraph_kinds(ctx.profile)
    for kind, unit, a, b, toks in residue_findings(scan_units(ctx.tgt), markers, skip, _residue_params(ctx)):
        pair = pair_of.get(id(unit.block)) if unit.block is not None else None
        if unit.block is not None:
            ref = pair.src.ref if pair is not None else unit.block.ref
            anchor = f"{ref} {unit.where}"
            path = unit.block.path
        else:
            anchor = f"{unit.where} p.{unit.page}"
            path = ""
        detail = f"markers={len(toks)} words={','.join(sorted(set(toks)))}"
        if unit.count > 1:
            detail += f" pages={unit.count}"
        yield ctx.finding(kind, pair=None, anchor=anchor, path=path, page_target=unit.page,
                          page_source=_source_page(pair, unit.index),
                          text_target=_excerpt(prose.nfc(unit.text), a, b), detail=detail, scope="target")


# ---------------------------------------------------------------------------
# untranslated segments
# ---------------------------------------------------------------------------


def _block_words(block) -> List[Tuple[str, int, int, int]]:
    """(word, paragraph index, char start, char end) over a block."""
    out = []
    for p in block.paragraphs:
        for w, a, b in _spans(prose.nfc(p.text)):
            out.append((w, p.index, a, b))
    return out


def common_runs(src: List[str], tgt: List[str], n: int) -> List[Tuple[int, int, int, int]]:
    """Maximal runs of ``n`` or more equal words: (src start, src end, tgt start, tgt end)."""
    index: Dict[Tuple[str, ...], List[int]] = {}
    for i in range(len(src) - n + 1):
        index.setdefault(tuple(src[i:i + n]), []).append(i)
    out = []
    j = 0
    while j <= len(tgt) - n:
        starts = index.get(tuple(tgt[j:j + n]))
        if not starts:
            j += 1
            continue
        best = (0, 0)
        for i in starts:
            k = n
            while i + k < len(src) and j + k < len(tgt) and src[i + k] == tgt[j + k]:
                k += 1
            if k > best[0]:
                best = (k, i)
        k, i = best
        out.append((i, i + k, j, j + k))
        j += k
    return out


@check("untranslated-segment", analysis="B", scope="pair", types=["untranslated-segment"])
def untranslated_segment(ctx):
    """Runs of words identical in the source and the target of an aligned block."""
    n = int(ctx.threshold("untranslated_min_words", 5))
    min_letters = int(ctx.threshold("untranslated_min_letters", 25))
    min_lower = int(ctx.threshold("untranslated_min_lowercase", 3))
    min_markers = int(ctx.threshold("untranslated_min_markers", 2))
    markers = pair_markers(ctx)
    skip = bibliography_paragraph_kinds(ctx.profile)
    for pair in ctx.alignment.matched():
        if not pair.src.paragraphs or not pair.tgt.paragraphs or prose.is_bibliography(pair.src, skip):
            continue
        sw, tw = _block_words(pair.src), _block_words(pair.tgt)
        def prose_like(words: List[str]) -> bool:
            return (len(words) >= n and sum(len(w) for w in words) >= min_letters
                    and sum(1 for w in words if len(w) >= 2 and w.islower()) >= min_lower
                    and sum(1 for w in words if w.casefold() in markers) >= min_markers
                    and _capital_share(words) < 0.5)

        for si, sj, ti, tj in common_runs([w[0].casefold() for w in sw], [w[0].casefold() for w in tw], n):
            words = [w[0] for w in tw[ti:tj]]
            if not prose_like(words):
                continue
            tp = tw[ti][1]
            ttext = prose.nfc(pair.tgt.paragraphs[tp].text)
            t_end = tw[tj - 1][3] if tw[tj - 1][1] == tp else len(ttext)
            if _in_quotes(ttext, tw[ti][2]):
                continue
            # formulas and code are the same in both languages: the criteria must
            # hold within one stretch free of mathematical symbols
            math_chars = {ch for ch in pair.tgt.paragraphs[tp].math
                          if ord(ch) > 127 and not ch.isalpha() and not ch.isspace()}
            if math_chars:
                pieces = re.split("[" + re.escape("".join(sorted(math_chars))) + "]", ttext[tw[ti][2]:t_end])
                if not any(prose_like(prose.words(piece)) for piece in pieces):
                    continue
            sp = sw[si][1]
            stext = prose.nfc(pair.src.paragraphs[sp].text)
            s_end = sw[sj - 1][3] if sw[sj - 1][1] == sp else len(stext)
            yield ctx.finding(
                "untranslated-segment", pair=pair, anchor=f"{pair.src.ref} \u00b6{sp + 1}",
                page_source=pair.src.paragraphs[sp].page, page_target=pair.tgt.paragraphs[tp].page,
                text_source=_excerpt(stext, sw[si][2], s_end), text_target=_excerpt(ttext, tw[ti][2], t_end),
                detail=f"words={tj - ti} \"{' '.join(words)[:120]}\"")
