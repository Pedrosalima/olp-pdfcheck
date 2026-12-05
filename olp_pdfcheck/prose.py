"""Language-independent helpers for comparing the prose of two documents.

Everything here works from the text of the PDFs and from the language
files; no word of any language is written in the code.

Prose size
    The size of a paragraph is counted in *prose letters*: the letters of
    the paragraph minus the letters set as mathematics.  Formulas are the
    same in both languages, so counting them would pull every size ratio
    towards 1.

Words
    A word is a run of letters, possibly with inner apostrophes or hyphens.

Sentences
    A sentence ends at ``.``, ``!`` or ``?`` (optionally followed by closing
    quotes or brackets), followed by white space and a capitalised word of
    two or more letters.  A period does not end a sentence after a known
    abbreviation (from the language file, or learned from the document:
    tokens with an inner period such as ``i.e.``, and tokens that are
    usually followed by a lowercase word), after a single letter or a
    number that is the only content so far (list labels such as ``2.``),
    or inside an ellipsis.

Marker words
    Words that are frequent in one document and rare or absent in the
    other.  Computed from the two documents' word frequencies, they are
    the evidence of text left in the source language.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .segment import set_off_line

WORD_RE = re.compile(r"[^\W\d_]+(?:['\u2019\-\u2010][^\W\d_]+)*")
#: a token of running text: anything between white space
TOKEN_RE = re.compile(r"\S+")
_SENT_END_RE = re.compile(r"([.!?])([\"'\u201d\u2019\u00bb)\]]*)(\s+)([\"'\u201c\u2018\u00ab(\[]*)(?=\S)")
_TOKEN_BEFORE_RE = re.compile(r"(\S*)$")


def nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def math_letters(paragraph) -> int:
    """Letters of a paragraph that are set as mathematics."""
    return sum(1 for ch in paragraph.math if ch.isalpha())


def prose_letters(paragraph) -> int:
    """Letters of a paragraph minus the letters set as mathematics."""
    return max(0, len(paragraph.letters) - math_letters(paragraph))


def paragraph_lines(doc, block) -> Optional[List[List[Dict]]]:
    """The lines of each paragraph of ``block`` (paragraphs are consecutive runs of lines)."""
    if sum(p.n_lines for p in block.paragraphs) != len(block.lines):
        return None
    out, k = [], 0
    for p in block.paragraphs:
        out.append([doc.lines[gi] for gi in block.lines[k:k + p.n_lines]])
        k += p.n_lines
    return out


def line_is_spread(line: Dict, gap: float) -> bool:
    """True when two neighbouring fragments of the line are more than ``gap`` apart.

    Justified prose has word gaps of a fraction of an em; table columns,
    derivation trees and diagrams leave wider gaps.  Only gaps between two
    fragments that both carry letters or digits count: a lone symbol (an
    end-of-proof mark pushed to the margin, a radical sign drawn apart from
    its argument) does not make a line spread.  (The first half of
    :func:`olp_pdfcheck.segment.set_off_line`.)
    """
    return set_off_line(line, gap, 0.0, None, None, 0.0, in_item=True)


def line_prose_letters(line: Dict, math_flag: int = 4, small_flag: int = 8) -> int:
    """Letters of the line set in text fragments of ordinary size."""
    return sum(1 for f in line["frags"] if not f[5] & (math_flag | small_flag)
               for ch in f[6] if ch.isalpha())


class ProseSizer:
    """Prose letters of the paragraphs of one document, leaving out set-off lines.

    Set-off lines (:func:`olp_pdfcheck.segment.set_off_line`: lines whose
    fragments are far apart, and lines indented on the left and short on
    the right) are tables, derivation trees, diagrams or displays, not
    prose: their text is placed by the typesetter and can land in another
    paragraph or block in another typesetting.  The sizes in ems come from
    the profile (``paragraphs.set_off_gap_em``, ``paragraphs.set_off_indent_em``)
    unless given.
    """

    def __init__(self, doc, gap_em: Optional[float] = None, indent_em: Optional[float] = None):
        self.doc = doc
        pcfg = (getattr(doc, "profile", None) or {}).get("paragraphs", {})
        if gap_em is None:
            gap_em = float(pcfg.get("set_off_gap_em", 2.5))
        if indent_em is None:
            indent_em = float(pcfg.get("set_off_indent_em", 3.0))
        layout = getattr(doc, "layout", None) or {}
        em = float(layout.get("body_size") or 10.0)
        self.gap = gap_em * em
        self.indent = indent_em * em
        self.em = em
        margins = (getattr(doc, "stats", None) or {}).get("margins") or {}
        self.margins = {0: margins.get("even"), 1: margins.get("odd")}
        self.text_width = margins.get("text_width")
        self.cache: Dict[int, Tuple[List[int], List[int]]] = {}

    def set_off(self, line: Dict, in_item: bool = False) -> bool:
        """True for a line that is not running prose (see the class docstring)."""
        return set_off_line(line, self.gap, self.indent, self.margins.get(line["page"] % 2),
                            self.text_width, self.em, in_item)

    def _measure(self, block) -> Tuple[List[int], List[int]]:
        key = id(block)
        if key not in self.cache:
            groups = paragraph_lines(self.doc, block) if getattr(self.doc, "lines", None) else None
            if groups is None:
                sizes = [prose_letters(p) for p in block.paragraphs]
                off = [p.n_display for p in block.paragraphs]
            else:
                sizes, off = [], []
                for p, lines in zip(block.paragraphs, groups):
                    flags = [self.set_off(ln, p.kind == "item") for ln in lines]
                    sizes.append(sum(line_prose_letters(ln) for ln, f in zip(lines, flags) if not f))
                    off.append(sum(flags))
            self.cache[key] = (sizes, off)
        return self.cache[key]

    def block(self, block) -> List[int]:
        """Prose letters of each paragraph of ``block``."""
        return self._measure(block)[0]

    def set_off_lines(self, block) -> List[int]:
        """Number of set-off lines in each paragraph of ``block``."""
        return self._measure(block)[1]


def is_bibliography(block, entry_kinds: Set[str]) -> bool:
    """True when the block is made of bibliography entries.

    Entries are paragraphs of ``entry_kinds``; an entry whose first line the
    layout separates from its continuation lines leaves "text" paragraphs
    between them, so a third of entries (at least two) is enough.
    """
    if not entry_kinds or not block.paragraphs:
        return False
    n = sum(1 for p in block.paragraphs if p.kind in entry_kinds)
    return n >= min(2, len(block.paragraphs)) and n * 3 >= len(block.paragraphs)


def words(text: str) -> List[str]:
    """The words of ``text`` (runs of letters), in order."""
    return WORD_RE.findall(nfc(text))


def word_count(text: str) -> int:
    """Number of white-space separated tokens that contain a letter."""
    return sum(1 for tok in text.split() if any(ch.isalpha() for ch in tok))


# ---------------------------------------------------------------------------
# sentences
# ---------------------------------------------------------------------------


def learn_abbreviations(texts: Iterable[str], configured: Sequence[str] = (), min_count: int = 3) -> Set[str]:
    """Abbreviations of a document, case-folded and without the final period.

    ``configured`` comes from the language file (``abbreviations``).  The
    document adds tokens with an inner period (``i.e.``) and tokens that,
    before a period, are followed by a lowercase word at least as often as
    by an uppercase one (at least ``min_count`` times).
    """
    out = {a.casefold().rstrip(".") for a in configured if a.strip(".")}
    lower: Counter = Counter()
    upper: Counter = Counter()
    for text in texts:
        for m in re.finditer(r"(?:^|\s)([^\W\d_]+(?:\.[^\W\d_]+)*)\.\s+(\S)", text):
            tok = m.group(1).casefold()
            if "." in tok:
                out.add(tok)
                continue
            if m.group(2).islower():
                lower[tok] += 1
            elif m.group(2).isupper():
                upper[tok] += 1
    for tok, n in lower.items():
        if n >= min_count and n >= upper.get(tok, 0) and len(tok) >= 2:
            out.add(tok)
    return out


def _starts_sentence(text: str, pos: int, one_letter: str = "") -> bool:
    """True when a capitalised word starts at ``pos``.

    A single capital letter starts a sentence only when the document uses
    that letter as a word (``one_letter``, lowercase, from the layout);
    otherwise it is taken for a variable ("... by x. N is ...").
    """
    m = re.match(r"[^\W\d_]+", text[pos:pos + 40])
    if not m or not m.group(0)[0].isupper():
        return False
    word = m.group(0)
    return len(word) >= 2 or word.casefold() in one_letter


def sentence_bounds(text: str, abbreviations: Set[str] = frozenset(), one_letter: str = "") -> List[int]:
    """Offsets in ``text`` where a new sentence starts (the first is 0)."""
    text = nfc(text)
    starts = [0]
    for m in _SENT_END_RE.finditer(text):
        nxt = m.end()
        if not _starts_sentence(text, nxt, one_letter):
            continue
        before = text[starts[-1]:m.start()]
        token = _TOKEN_BEFORE_RE.search(before).group(1)
        core = token.strip("([{\"'\u201c\u2018")
        if m.group(1) == "." and (core.endswith(".") or text[m.start() - 1:m.start()] == " "):
            continue  # ellipsis ". . ." or ".."
        if m.group(1) == "." and core.casefold() in abbreviations:
            continue
        # only a list label or a single letter so far ("2.", "(a).", "x.")
        if not any(len(w) >= 2 for w in WORD_RE.findall(before)):
            continue
        if m.group(1) == "." and len(core) == 1 and core.isalpha() and core.isupper():
            prev = WORD_RE.findall(before[:len(before) - len(token)])
            if prev and prev[-1][0].isupper():
                continue  # an initial after a name: "Kurt F. Goedel"
        starts.append(nxt)
    return starts


def sentences(text: str, abbreviations: Set[str] = frozenset(), one_letter: str = "") -> List[str]:
    """Split ``text`` into sentences (see :func:`sentence_bounds`)."""
    text = nfc(text)
    bounds = sentence_bounds(text, abbreviations, one_letter) + [len(text)]
    return [text[a:b].strip() for a, b in zip(bounds, bounds[1:]) if text[a:b].strip()]


def _letters(text: str) -> int:
    return sum(1 for ch in text if ch.isalpha())


def align_sentences(src: Sequence[str], tgt: Sequence[str], ratio: float,
                    skip: float = 2.0) -> List[Tuple[List[int], List[int]]]:
    """Pair the sentences of two aligned paragraphs by size.

    Dynamic programming with 1-1, 1-0, 0-1, 2-1, 1-2 steps; the cost of a
    step is the absolute log ratio of the sizes (letters, with the
    language ratio applied), a skip costs ``skip`` plus the log of the
    skipped size.  Returns ``(source indices, target indices)`` groups.
    """
    n, m = len(src), len(tgt)
    ls = [_letters(s) for s in src]
    lt = [_letters(t) for t in tgt]
    inf = float("inf")
    cost = [[inf] * (m + 1) for _ in range(n + 1)]
    back: List[List[Optional[Tuple[int, int]]]] = [[None] * (m + 1) for _ in range(n + 1)]
    cost[0][0] = 0.0
    for i in range(n + 1):
        for j in range(m + 1):
            base = cost[i][j]
            if base == inf:
                continue
            for di, dj in ((1, 1), (1, 0), (0, 1), (2, 1), (1, 2)):
                a, b = i + di, j + dj
                if a > n or b > m:
                    continue
                s = sum(ls[i:a])
                t = sum(lt[j:b])
                if di and dj:
                    c = abs(math.log((t + 10.0) / (s * ratio + 10.0))) + (0.3 if di + dj > 2 else 0.0)
                else:
                    c = skip + math.log1p((s * ratio + t) / 50.0)
                if base + c < cost[a][b]:
                    cost[a][b] = base + c
                    back[a][b] = (di, dj)
    out: List[Tuple[List[int], List[int]]] = []
    i, j = n, m
    while i > 0 or j > 0:
        di, dj = back[i][j]  # type: ignore[misc]
        out.append((list(range(i - di, i)), list(range(j - dj, j))))
        i, j = i - di, j - dj
    out.reverse()
    return out


def largest_difference(src_text: str, tgt_text: str, ratio: float,
                       src_rules: Tuple[Set[str], str] = (frozenset(), ""),
                       tgt_rules: Tuple[Set[str], str] = (frozenset(), "")) -> Tuple[str, str]:
    """The aligned sentence group of two paragraphs whose sizes differ most.

    Used to put the place of a size difference inside a short excerpt.
    ``*_rules`` are (abbreviations, one-letter words) of each document.
    """
    ss = sentences(src_text, *src_rules)
    ts = sentences(tgt_text, *tgt_rules)
    if not ss or not ts:
        return src_text, tgt_text
    best, best_diff = None, -1.0
    for s_idx, t_idx in align_sentences(ss, ts, ratio):
        s = sum(_letters(ss[i]) for i in s_idx)
        t = sum(_letters(ts[j]) for j in t_idx)
        diff = abs(t - s * ratio)
        if diff > best_diff:
            best, best_diff = (s_idx, t_idx), diff
    s_idx, t_idx = best  # type: ignore[misc]
    return " ".join(ss[i] for i in s_idx), " ".join(ts[j] for j in t_idx)


# ---------------------------------------------------------------------------
# frequencies and marker words
# ---------------------------------------------------------------------------


def word_frequencies(texts: Iterable[str]) -> Counter:
    """Case-folded word counts over ``texts``."""
    counts: Counter = Counter()
    for text in texts:
        counts.update(w.casefold() for w in words(text))
    return counts


def marker_words(own: Counter, other: Counter, min_count: int = 20, max_rate: float = 0.02,
                 min_length: int = 2) -> Dict[str, float]:
    """Words frequent in ``own`` and rare in ``other``.

    A word is a marker of ``own`` when it occurs at least ``min_count``
    times there, and its rate (per word) in ``other`` is at most
    ``max_rate`` times its rate in ``own``.  The value is the word's
    weight: ``log`` of its count in ``own``.
    """
    total_own = sum(own.values()) or 1
    total_other = sum(other.values()) or 1
    out: Dict[str, float] = {}
    for word, n in own.items():
        if n < min_count or len(word) < min_length:
            continue
        rate_own = n / total_own
        rate_other = other.get(word, 0) / total_other
        if rate_other <= max_rate * rate_own:
            out[word] = round(math.log(n), 4)
    return out


# ---------------------------------------------------------------------------
# size model
# ---------------------------------------------------------------------------


def median(values: Sequence[float]) -> float:
    s = sorted(values)
    if not s:
        return 0.0
    mid = len(s) // 2
    return s[mid] if len(s) % 2 else (s[mid - 1] + s[mid]) / 2


def _fit_spread(points: Sequence[Tuple[int, float]]) -> Tuple[float, float]:
    """Fit ``sigma(s)^2 = floor + scale / s`` to (size, absolute residual) points.

    The points are cut into size bins; in each bin the spread is the median
    absolute residual times 1.4826 (a robust standard deviation); a least
    squares line through (mean 1/s, spread^2) gives the two parameters.
    """
    ordered = sorted(points)
    nbins = max(2, min(8, len(ordered) // 100))
    size = max(1, len(ordered) // nbins)
    xs: List[float] = []
    ys: List[float] = []
    for k in range(nbins):
        chunk = ordered[k * size:(k + 1) * size] if k < nbins - 1 else ordered[k * size:]
        if len(chunk) < 10:
            continue
        mad = median([r for _, r in chunk]) * 1.4826
        xs.append(sum(1.0 / s for s, _ in chunk) / len(chunk))
        ys.append(mad * mad)
    if len(xs) < 2:
        return 0.01, 0.5
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    var = sum((x - mx) ** 2 for x in xs)
    scale = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / var if var else 0.0
    scale = max(scale, 1e-6)
    floor = max(my - scale * mx, 1e-4)
    return round(floor, 6), round(scale, 6)


class SizeModel:
    """Expected log size ratio target/source and its spread by size.

    ``center`` is the median of ``log(t / s)`` over the pairs.  The spread
    of the residuals is modelled as ``sigma(s)^2 = floor + scale / s``
    (sampling noise falls with the size, a translation-style floor does
    not), fitted separately below and above the centre: a translation is
    more often longer than expected than shorter, so the two tails differ.
    All parameters come from the pair itself, from medians of absolute
    deviations in size bins (robust to the outliers the model is meant to
    find).
    """

    def __init__(self, center: float, low: Tuple[float, float], high: Tuple[float, float], n: int):
        self.center = center
        self.low = low      # (floor, scale) below the centre
        self.high = high    # (floor, scale) above the centre
        self.n = n

    @classmethod
    def fit(cls, sizes: Sequence[Tuple[int, int]], min_size: int = 20) -> "SizeModel":
        pts = [(s, t) for s, t in sizes if s >= min_size and t > 0]
        if len(pts) < 40:
            return cls(0.0, (0.01, 0.5), (0.01, 0.5), len(pts))
        logs = [(s, math.log(t / s)) for s, t in pts]
        center = median([r for _, r in logs])
        below = [(s, center - r) for s, r in logs if r < center]
        above = [(s, r - center) for s, r in logs if r >= center]
        return cls(round(center, 6), _fit_spread(below), _fit_spread(above), len(pts))

    def expected(self, s: float) -> float:
        """Expected target size for a source size ``s``."""
        return s * math.exp(self.center)

    def sigma(self, s: float, side: int = 1) -> float:
        """Spread of the log ratio at size ``s``; ``side`` < 0 for the lower tail."""
        floor, scale = self.low if side < 0 else self.high
        return math.sqrt(floor + scale / max(s, 1))

    def z(self, s: float, t: float) -> float:
        """Standardised deviation of ``log(t / s)`` (sizes floored at 1)."""
        d = math.log(max(t, 1) / max(s, 1)) - self.center
        return d / self.sigma(s, -1 if d < 0 else 1)

    def describe(self) -> str:
        return (f"center={self.center:.4f} low=({self.low[0]:.5f},{self.low[1]:.4f}) "
                f"high=({self.high[0]:.5f},{self.high[1]:.4f}) n={self.n}")

