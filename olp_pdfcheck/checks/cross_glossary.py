"""Glossary: source terms whose approved translation is missing.

Runs only when ``compare`` is given ``--glossary`` (see :mod:`olp_pdfcheck.glossary`
for the file format and the inflection rule).

For every aligned block pair (bibliography blocks left out) the source
paragraphs are searched for glossary terms, longer terms first, so that a
word that is part of a longer term is not counted again for a shorter one.
When a term occurs in the source block and none of its approved forms
occurs anywhere in the target block, the pair gets one finding for that
term.

Per-term precision cannot be read from the PDFs, but a term that is
"missed" in many of its blocks is more likely to have several senses or a
legitimate alternative translation than to be mistranslated everywhere:
terms whose coverage (blocks with an approved form / blocks with the term)
is below ``glossary_ambiguous_coverage`` give ``glossary-miss-ambiguous``
instead of ``glossary-miss``.  That type has a check of its own, of the
same name, which the profile disables by default (most of its findings
are other senses of the term or other forms of the approved word); the
summary table lists those terms all the same.

The table ``glossary-summary.tsv`` gives, per term, its occurrences, the
blocks with and without an approved form and, when there are enough
misses to estimate it, up to three target words that are typical of the
blocks without an approved form (the likely forms used instead).
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from typing import Dict, List, Optional, Tuple

from . import EXCERPT_MAX, check
from .. import glossary as gl
from .. import prose
from .cross_length import sizes

SUMMARY_HEADER = ["term", "approved", "occurrences", "occurrences_with", "occurrences_without",
                  "blocks", "blocks_with", "blocks_without", "coverage", "type", "instead"]


def _words_with_spans(text: str) -> List[Tuple[str, int, int]]:
    text = prose.nfc(text)
    return [(m.group(0).casefold(), m.start(), m.end()) for m in prose.WORD_RE.finditer(text)]


def _with_parts(words: List[str]) -> List[str]:
    """Words, each hyphenated compound followed by its parts."""
    out = []
    for w in words:
        out.append(w)
        parts = re.split("[-\u2010]", w)
        if len(parts) > 1:
            out.extend(p for p in parts if p)
    return out


def _target_words(paragraph) -> List[str]:
    """Case-folded words of a target paragraph.

    A word joined across a line-end hyphen that the segmenter could not
    decide ("Turing-" / "complete" read as one word) is followed by its
    hyphenated form, so that its parts are matched too.
    """
    split = {}
    for w in getattr(paragraph, "uncertain_hyphens", None) or []:
        w = prose.nfc(w).casefold()
        split.setdefault(re.sub("[-\u2010]", "", w), w)
    out = []
    for w, _, _ in _words_with_spans(paragraph.text):
        out.append(w)
        if w in split:
            out.append(split[w])
    return out


def _window(text: str, start: int, end: int, limit: int = EXCERPT_MAX) -> str:
    """A slice of ``text`` of at most ``limit`` characters around [start, end)."""
    text = prose.nfc(text)
    if len(text) <= limit:
        return text
    half = max(0, (limit - (end - start)) // 2)
    a = max(0, start - half)
    b = min(len(text), a + limit - 2)
    a = max(0, b - (limit - 2))
    return ("\u2026" if a > 0 else "") + text[a:b] + ("\u2026" if b < len(text) else "")


class _Index:
    """Glossary matching state of one comparison (cached on the alignment)."""

    def __init__(self, ctx, terms: List[gl.Term]):
        self.terms = terms
        self.gap = int(ctx.threshold("glossary_form_gap", 2))
        self.content = int(ctx.threshold("glossary_content_letters", 4))
        self._approved: Dict[Tuple[str, int], bool] = {}
        self.src_infl = gl.Inflection(ctx.src.lang.get("inflection"))
        self.tgt_infl = gl.Inflection(ctx.tgt.lang.get("inflection"))
        self.by_phrase: Dict[Tuple[str, ...], gl.Term] = {t.source_words: t for t in terms}
        self.src_matcher = gl.Matcher(self.by_phrase, self.src_infl)
        # text blocks only: floats (whose text the layout may interleave with
        # the surrounding text) and bibliography blocks are left out
        self.pairs = list(sizes(ctx).text_pairs)
        # per pair: term -> list of (paragraph index, char start, char end)
        self.hits: List[Dict[str, List[Tuple[int, int, int]]]] = []
        # per pair: case-folded target words
        self.tgt_words: List[List[str]] = []
        for pair in self.pairs:
            found: Dict[str, List[Tuple[int, int, int]]] = defaultdict(list)
            for p in pair.src.paragraphs:
                text = prose.nfc(p.text)
                ws = _words_with_spans(text)
                cands = [f for f in self.src_matcher.find([w for w, _, _ in ws])
                         if self._case_fits(self.by_phrase[f[2]].source, text, ws, f[0], f[1])]
                for start, end, phrase in gl.longest_first(cands, [w for w, _, _ in ws]):
                    found[self.by_phrase[phrase].source].append((p.index, ws[start][1], ws[end - 1][2]))
            self.hits.append(found)
            self.tgt_words.append(_with_parts([w for p in pair.tgt.paragraphs for w in _target_words(p)]))
        self.term_by_source = {t.source: t for t in terms}

    @staticmethod
    def _case_fits(source: str, text: str, ws, start: int, end: int) -> bool:
        """Case rule of a source occurrence.

        A term written in capitals (an abbreviation) matches only text in
        capitals; a term written in lowercase does not match words
        capitalised inside a sentence (names, titles of works).  A term
        written with periods (an abbreviation such as "e.g.") matches only
        where the text spells it literally, periods included (its letters
        alone could come from "i.e., g(x)").
        """
        if "." in source:
            literal = text[ws[start][1]:ws[start][1] + len(source)]
            if source[:1].islower():
                return literal.casefold() == source.casefold()
            return literal == source
        found = text[ws[start][1]:ws[end - 1][2]]
        if source.isupper():
            return found.isupper()
        if source[:1].islower():
            for k in range(start, end):
                w0 = text[ws[k][1]:ws[k][1] + 1]
                if w0.isupper():
                    before = text[:ws[k][1]].rstrip()
                    if before and before[-1] not in ".!?:\u2014(\u201c\"":
                        return False
        return True

    def approved_in(self, term: gl.Term, k: int) -> bool:
        key = (term.source, k)
        got = self._approved.get(key)
        if got is None:
            words = self.tgt_words[k]
            got = self._approved[key] = any(
                gl.form_in(words, form, self.tgt_infl, self.gap, self.content) for form in term.form_words)
        return got

    def base(self, word: str) -> str:
        return min(self.tgt_infl.stems(word), key=lambda s: (len(s), s))


def _index(ctx) -> Optional[_Index]:
    path = getattr(ctx.src, "glossary_path", None)
    if not path:
        return None
    cache = getattr(ctx.alignment, "_glossary_index", None)
    if cache is None or cache[0] != str(path):
        cache = (str(path), _Index(ctx, gl.load_glossary(path)))
        ctx.alignment._glossary_index = cache
    return cache[1]


def _instead(idx: _Index, miss_blocks: List[int], min_blocks: int, share: float, lift: float) -> str:
    """Target words typical of the blocks where the approved forms are missing."""
    if len(miss_blocks) < min_blocks:
        return ""
    df_all = getattr(idx, "_df_all", None)
    if df_all is None:
        df_all = Counter()
        for words in idx.tgt_words:
            df_all.update({idx.base(w) for w in words if len(w) >= 4})
        idx._df_all = df_all
    n_all = len(idx.tgt_words) or 1
    df_miss: Counter = Counter()
    shown: Dict[str, Counter] = defaultdict(Counter)
    for k in miss_blocks:
        bases = {}
        for w in idx.tgt_words[k]:
            if len(w) >= 4 and w.islower():
                bases.setdefault(idx.base(w), w)
                shown[idx.base(w)][w] += 1
        df_miss.update(bases.keys())
    n_miss = len(miss_blocks)
    scored = []
    for base, d in df_miss.items():
        if d < max(2, share * n_miss):
            continue
        ratio = (d / n_miss) / (df_all[base] / n_all)
        if ratio < lift:
            continue
        scored.append((d * math.log(ratio), d, base))
    scored.sort(key=lambda s: (-s[0], s[2]))
    return "; ".join(f"{shown[b].most_common(1)[0][0]} ({d}/{n_miss})" for _, d, b in scored[:3])


@check("glossary-miss", analysis="B", scope="pair", types=["glossary-miss"])
def glossary_miss(ctx):
    """Glossary terms of a source block whose approved forms are all absent from the target block."""
    yield from _findings(ctx, "glossary-miss")


@check("glossary-miss-ambiguous", analysis="B", scope="pair", types=["glossary-miss-ambiguous"])
def glossary_miss_ambiguous(ctx):
    """Like glossary-miss, for terms missed in many of their blocks (several senses or usual alternatives)."""
    yield from _findings(ctx, "glossary-miss-ambiguous")


def _classify(ctx, idx: _Index) -> Dict[str, str]:
    """Type of every term found (``glossary-miss`` or ``-ambiguous``); writes glossary-summary.tsv once."""
    got = getattr(idx, "_types", None)
    if got is not None:
        return got
    amb_cov = float(ctx.threshold("glossary_ambiguous_coverage", 0.9))
    amb_min = int(ctx.threshold("glossary_ambiguous_min_blocks", 4))
    alt_min = int(ctx.threshold("glossary_instead_min_blocks", 3))
    alt_share = float(ctx.threshold("glossary_instead_share", 0.3))
    alt_lift = float(ctx.threshold("glossary_instead_lift", 3.0))

    per_term: Dict[str, Dict[str, list]] = defaultdict(lambda: {"with": [], "without": []})
    for k, found in enumerate(idx.hits):
        for source, occ in found.items():
            term = idx.term_by_source[source]
            per_term[source]["with" if idx.approved_in(term, k) else "without"].append((k, occ))

    rows = []
    types: Dict[str, str] = {}
    for term in idx.terms:
        data = per_term.get(term.source)
        if not data:
            continue
        w, wo = data["with"], data["without"]
        blocks = len(w) + len(wo)
        coverage = len(w) / blocks
        kind = "glossary-miss-ambiguous" if blocks >= amb_min and coverage < amb_cov else "glossary-miss"
        types[term.source] = kind
        rows.append([term.source, gl.FORM_SEPARATOR.join(term.forms),
                     sum(len(o) for _, o in w + wo), sum(len(o) for _, o in w), sum(len(o) for _, o in wo),
                     blocks, len(w), len(wo), f"{coverage:.2f}", kind if wo else "",
                     _instead(idx, [k for k, _ in wo], alt_min, alt_share, alt_lift)])
    ctx.add_table("glossary-summary.tsv", SUMMARY_HEADER, rows)
    idx._types = types
    return types


def _findings(ctx, want: str):
    idx = _index(ctx)
    if idx is None:
        return
    types = _classify(ctx, idx)
    for k, found in enumerate(idx.hits):
        pair = idx.pairs[k]
        for source in sorted(found, key=lambda s: found[s][0]):
            term = idx.term_by_source[source]
            if types[source] != want or idx.approved_in(term, k):
                continue
            occ = found[source]
            p_idx, a, b = occ[0]
            src_text = pair.src.paragraphs[p_idx].text
            tgt_idx = next((t for s, t in pair.paragraphs if p_idx in s and t), None)
            if tgt_idx is None:
                tgt_text = " ".join(p.text for p in pair.tgt.paragraphs)
            else:
                tgt_text = " ".join(pair.tgt.paragraphs[j].text for j in tgt_idx)
            rel = a / max(1, len(src_text))
            pos = int(rel * len(tgt_text))
            yield ctx.finding(
                types[source], pair=pair, anchor=f"{pair.src.ref} \u00b6{p_idx + 1}",
                page_source=pair.src.paragraphs[p_idx].page,
                page_target=pair.tgt.paragraphs[tgt_idx[0]].page if tgt_idx else None,
                text_source=_window(src_text, a, b), text_target=_window(tgt_text, pos, pos),
                detail=f"term={term.source!r} approved={gl.FORM_SEPARATOR.join(term.forms)!r} "
                       f"occurrences={len(occ)}")
