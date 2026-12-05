"""Containment of a book in the complete text (analysis E).

A book of the Open Logic Text re-uses paragraphs of the complete text with
another page layout, other fonts, other numbering, and variants chosen by
options (one proof system instead of several, other formula letters, words
replaced by tokens).  :func:`contain` finds, for every paragraph of the
book, the paragraph of the complete text (same language) it comes from.

Comparison form
    Paragraph text is normalised with NFKC (mathematical alphanumeric
    letters such as U+1D6E4 become their plain letters, ligatures are
    split), printed numbers are removed (digits, and letter-prefixed
    numbers such as ``D.4`` of appendices; the printed number of the block
    in its heading paragraph), and the rest is reduced to

    * the *key*: letters only, case-folded (as the ``letters`` field of a
      paragraph, after the steps above), used for exact matching;
    * the *tokens*: the runs of letters, case-folded, used for the
      similarity and for the word-by-word difference.

Matching, in passes over the book paragraphs in reading order
    1. *Anchors*: paragraphs whose key occurs exactly once in the complete
       text and is long enough.
    2. *Repeated keys*: a key that occurs several times in the complete text
       is resolved by position: the candidate nearest to the place
       predicted by the nearest anchor before or after it, in the same book
       chapter.
    3. *Near matches*: word trigrams (rare ones only) select candidate
       paragraphs anywhere in the complete text; the best token similarity
       (``difflib``) above the threshold wins, ties broken by position.
    4. *Window*: short paragraphs still unmatched are compared with the
       complete paragraphs around their predicted position.
    5. *Split and joined paragraphs*: a book paragraph whose key is the
       concatenation of two consecutive complete paragraphs, or a part of
       one, is ``identical`` (the paragraph boundary is a layout matter).

Classes
    Paragraph: ``identical`` (same key), ``near`` (token similarity at least
    ``contain_near_min``), ``book-only`` (no match).  Block: ``identical``,
    ``near`` (all paragraphs matched, some near), ``partial`` (some
    paragraphs book-only), ``book-only`` (all), ``empty`` (no text).

The order of matched paragraphs is checked per book chapter with a longest
increasing subsequence of complete positions; runs outside it are
reported as ``order-differs``.
"""

from __future__ import annotations

import bisect
import difflib
import re
import unicodedata
import functools
from collections import Counter, OrderedDict, defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from . import config as cfg
from .checks import Finding, assign_ids, check, excerpt, page_ref, run_checks
from .segment import Block, Document, Paragraph

IDENTICAL = "identical"
NEAR = "near"
BOOK_ONLY = "book-only"
PARTIAL = "partial"
EMPTY = "empty"

#: Letter-prefixed printed numbers (appendix numbering): ``D.4``, ``B.7.2``.
_LETTER_NUMBER_RE = re.compile(r"(?<!\w)[A-Z](?:\.\d+)+[a-z]?(?!\w)")
_DIGITS_RE = re.compile(r"\d+")
_TOKEN_RE = re.compile(r"[^\W\d_]+")

#: Thresholds (profile ``thresholds``) and their defaults.
DEFAULTS = {
    "contain_near_min": 0.8,          # token similarity of a near match
    "contain_anchor_min_letters": 30,  # key length of an anchor
    "contain_shingle_size": 3,        # words per shingle
    "contain_shingle_max_df": 40,     # shingles in more complete paragraphs are ignored
    "contain_candidates": 8,          # candidates compared per paragraph
    "contain_window": 12,             # complete paragraphs on each side of the predicted place
    "contain_part_min_letters": 20,   # minimum key length of a split-paragraph match
    "contain_order_slack": 3,          # complete paragraphs an inversion must exceed to count
    "contain_float_kinds": ["figure", "table"],   # block kinds placed by the layout (left out of order)
    "contain_finding_min_words": 4,   # distinct words (3+ letters) for a book-only-paragraph finding
    "contain_gap_min": 0.5,          # likeness of the paragraphs paired in a gap between matches
    "contain_seam_min_letters": 12,   # ... of a paragraph cut elsewhere (page or column break)
    "contain_masked_min_words": 3,    # words of 2+ letters needed to compare masked forms
    "contain_map_min_count": 5,       # a learned substitution occurs at least this often ...
    "contain_map_min_share": 0.5,     # ... and is this share of the changes of its word
    "contain_order_min_letters": 30,  # shorter paragraphs are not used for the order check
    "contain_mismatch_min_letters": 1,  # shorter paragraphs give no containment-mismatch
    "contain_counterpart_min": 0.5,   # a book-only paragraph this similar to the counterpart is compared
    "contain_diagram_min_symbols": 4,  # symbols needed to match a skeleton as a multiset
    "contain_run_min": 20,            # tokens of a shared run that identifies a paragraph ...
    "contain_run_min_words": 12,      # ... words (2+ letters) in that run ...
    "contain_run_share": 0.3,         # ... and their share of the words of the book paragraph
}


# ---------------------------------------------------------------------------
# comparison form
# ---------------------------------------------------------------------------


_FOLD_TABLE: Dict[int, Any] = {}


def _fold_table() -> Dict[int, Any]:
    """Translation table: diacritics (Mn, Sk, spacing modifiers) dropped, dotless i/j dotted."""
    if not _FOLD_TABLE:
        for cp in range(0x30000):
            if 0x02B0 <= cp <= 0x02FF or unicodedata.category(chr(cp)) in ("Mn", "Sk"):
                _FOLD_TABLE[cp] = None
        _FOLD_TABLE[0x0131] = "i"   # dotless i
        _FOLD_TABLE[0x0237] = "j"   # dotless j
    return _FOLD_TABLE


@functools.lru_cache(maxsize=200000)
def fold_marks(text: str) -> str:
    """Drop accents and other diacritics (combining marks, spacing modifiers).

    Accents are extracted differently from different fonts (composed, or
    as a separate spacing character next to the letter, sometimes over a
    dotless i), so the comparison form does without them.
    """
    return unicodedata.normalize("NFC", unicodedata.normalize("NFD", text).translate(_fold_table()))


def normalize_text(text: str, number: Optional[str] = None) -> str:
    """NFKC text without printed numbers (and without ``number`` once, if given) and without accents."""
    text = unicodedata.normalize("NFKC", text or "")
    if number:
        text = re.sub(r"(?<!\w)" + re.escape(number) + r"(?!\w)", " ", text, count=1)
    text = _LETTER_NUMBER_RE.sub(" ", text)
    return fold_marks(_DIGITS_RE.sub(" ", text))


def key_of(text: str) -> str:
    """Letters only, case-folded."""
    return "".join(ch for ch in text.casefold() if ch.isalpha())


def tokens_of(text: str) -> List[str]:
    """Runs of letters, case-folded."""
    return _TOKEN_RE.findall(text.casefold())


#: Stand-in for one-letter tokens in the masked form.
MASK = "\u00b7"


def masked(tokens: Sequence[str]) -> List[str]:
    """Tokens with every one-letter token replaced by :data:`MASK`.

    One-letter tokens are mostly metavariables (formula, term and structure
    letters) whose choice is a book option; the masked form compares the
    words around them.
    """
    return [t if len(t) > 1 else MASK for t in tokens]


@dataclass
class Unit:
    """One paragraph prepared for matching."""

    pos: int                   # position in the document's paragraph sequence
    block: Block
    para: Paragraph
    key: str
    tokens: List[str]
    chapter: str               # book chapter (path up to the chapter) used for ordering
    contents: bool = False     # paragraph of the table of contents
    skeleton: str = ""         # symbols and punctuation only (no letters, digits, spaces)
    masked: List[str] = field(default_factory=list)
    long_tokens: int = 0       # tokens of two letters or more

    def __post_init__(self) -> None:
        self.masked = masked(self.tokens)
        self.long_tokens = sum(1 for t in self.tokens if len(t) > 1)

    @property
    def words(self) -> int:
        return len(self.para.text.split())


def is_contents_block(block: Block, lang: Dict[str, Any]) -> bool:
    """The block of the table of contents (its title is a ``contents`` word of the language)."""
    words = {w.casefold() for w in lang.get("words", {}).get("contents", [])}
    return bool(block.title) and block.title.strip().casefold() in words


def units_of(doc: Document) -> List[Unit]:
    """All paragraphs of a document, in reading order, with their comparison form."""
    out: List[Unit] = []
    for block in doc.blocks:
        chapter = _chapter_path(block)
        contents = is_contents_block(block, doc.lang)
        for para in block.paragraphs:
            number = block.number if para.index == 0 else None
            norm = normalize_text(para.text, number)
            skeleton = "".join(ch for ch in norm if not ch.isalnum() and not ch.isspace())
            out.append(Unit(len(out), block, para, key_of(norm), tokens_of(norm), chapter, contents, skeleton))
    return out


def _chapter_path(block: Block) -> str:
    parts = block.path.split(" \u203a ") if block.path else []
    return " \u203a ".join(parts[:2]) if block.kind != "front" else "front"


# ---------------------------------------------------------------------------
# differences
# ---------------------------------------------------------------------------


def similarity(a: Sequence[str], b: Sequence[str]) -> float:
    """Token similarity in [0, 1] (``difflib`` ratio; 1.0 for two empty lists)."""
    if not a and not b:
        return 1.0
    return difflib.SequenceMatcher(a=list(a), b=list(b), autojunk=False).ratio()


def similarity_bound(a: Sequence[str], b: Sequence[str]) -> float:
    """Upper bound of :func:`similarity` from the shared tokens (order ignored)."""
    if not a and not b:
        return 1.0
    shared = sum((Counter(a) & Counter(b)).values())
    return 2.0 * shared / (len(a) + len(b))


def token_diff(a: Sequence[str], b: Sequence[str]) -> List[Tuple[str, Tuple[str, ...], Tuple[str, ...]]]:
    """Word-by-word changes from ``a`` to ``b``: ``(op, a_words, b_words)``.

    Changes that only split or join words (``sub formula`` / ``subformula``:
    the same letters) come from hyphenation or extraction, and changes that
    only reorder the same letters (``valms`` / ``valsm``) come from the
    reading order of sub- and superscripts; both are dropped.
    """
    out = []
    matcher = difflib.SequenceMatcher(a=list(a), b=list(b), autojunk=False)
    for op, i1, i2, j1, j2 in matcher.get_opcodes():
        if op == "equal":
            continue
        wa, wb = tuple(a[i1:i2]), tuple(b[j1:j2])
        if wa and wb and sorted("".join(wa)) == sorted("".join(wb)):
            continue
        if op == "replace" and len(wa) == len(wb) > 1:
            # word-for-word replacement: one change per word
            for x, y in zip(wa, wb):
                if sorted(x) != sorted(y):
                    out.append((op, (x,), (y,)))
            continue
        out.append((op, wa, wb))
    return out


def change_text(wa: Sequence[str], wb: Sequence[str], limit: int = 8,
                display: Optional[Dict[str, str]] = None) -> str:
    """``"derivation \u2192 proof"``; ``\u2205`` stands for nothing; long runs are cut.

    ``display`` maps comparison tokens (without accents) back to the form
    printed most often.
    """
    display = display or {}

    def side(words):
        if not words:
            return "\u2205"
        shown = [display.get(w, w) for w in words[:limit]]
        return " ".join(shown) + (" \u2026" if len(words) > limit else "")

    return f"{side(wa)} \u2192 {side(wb)}"


def apply_map(tokens: Sequence[str], token_map: Dict[str, str]) -> List[str]:
    """Tokens with a word map applied (a value may hold several words, space-separated)."""
    out: List[str] = []
    for t in tokens:
        v = token_map.get(t)
        if v is None:
            out.append(t)
        else:
            out.extend(v.split())
    return out


def compact_diff(changes, display: Optional[Dict[str, str]] = None) -> str:
    return "; ".join(change_text(wa, wb, display=display) for _, wa, wb in changes)


def display_forms(*unit_lists: Sequence["Unit"]) -> Dict[str, str]:
    """Comparison token -> the printed form (with accents) seen most often."""
    seen: Dict[str, Counter] = defaultdict(Counter)
    for units in unit_lists:
        for u in units:
            text = _DIGITS_RE.sub(" ", unicodedata.normalize("NFKC", u.para.text))
            for tok in _TOKEN_RE.findall(text.casefold()):
                seen[fold_marks(tok)][tok] += 1
    out = {}
    for folded, forms in seen.items():
        best = sorted(forms.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
        if best != folded:
            out[folded] = best
    return out


# ---------------------------------------------------------------------------
# result model
# ---------------------------------------------------------------------------


@dataclass
class Match:
    """The complete-text paragraph(s) matched to one book paragraph."""

    unit: Unit
    cls: str = BOOK_ONLY
    how: str = ""                       # anchor, repeated, near, window, joined, part
    target: Optional[Unit] = None       # main complete paragraph
    extra: Optional[Unit] = None        # second complete paragraph of a joined match
    sim: float = 0.0                    # token similarity
    sim_masked: float = 0.0             # similarity with one-letter tokens masked (if used)
    changes: list = field(default_factory=list)
    in_order: bool = True


@dataclass
class Containment:
    """Result of :func:`contain`."""

    book: Document
    complete: Document
    matches: List[Match]
    complete_units: List[Unit]
    params: Dict[str, Any]
    token_map: Dict[str, str] = field(default_factory=dict)   # learned complete -> book words
    display: Dict[str, str] = field(default_factory=dict)     # comparison token -> printed form

    def block_classes(self) -> "OrderedDict[str, str]":
        """Class of every book block (by id), derived from its paragraphs."""
        by_block: "OrderedDict[str, List[str]]" = OrderedDict((b.id, []) for b in self.book.blocks)
        for m in self.matches:
            by_block[m.unit.block.id].append(m.cls)
        return OrderedDict((bid, block_class(classes)) for bid, classes in by_block.items())


def block_class(classes: Sequence[str]) -> str:
    """Class of a block from the classes of its paragraphs."""
    if not classes:
        return EMPTY
    if all(c == BOOK_ONLY for c in classes):
        return BOOK_ONLY
    if any(c == BOOK_ONLY for c in classes):
        return PARTIAL
    if any(c == NEAR for c in classes):
        return NEAR
    return IDENTICAL


# ---------------------------------------------------------------------------
# matching
# ---------------------------------------------------------------------------


def _params(profile: Dict[str, Any]) -> Dict[str, Any]:
    return {name: cfg.threshold(profile, name, default) for name, default in DEFAULTS.items()}


class _Matcher:
    def __init__(self, book_units: List[Unit], complete_units: List[Unit], params: Dict[str, Any]):
        self.b = book_units
        self.c = complete_units
        self.p = params
        self.by_key: Dict[str, List[int]] = defaultdict(list)
        for u in complete_units:
            if u.key and not u.contents:
                self.by_key[u.key].append(u.pos)
        n = int(params["contain_shingle_size"])
        self.n = n
        self.shingles: Dict[Tuple[str, ...], List[int]] = defaultdict(list)
        for u in complete_units:
            if not u.contents:
                for sh in set(self._shingles(u.masked)):
                    self.shingles[sh].append(u.pos)
        self.matches = [Match(u) for u in book_units]
        for m in self.matches:
            if m.unit.contents:
                m.how = "contents"
        self.token_map: Dict[str, str] = {}

    def _todo(self) -> List[Match]:
        """Matches still open (the table of contents is never matched)."""
        return [m for m in self.matches if m.target is None and not m.unit.contents]

    def _shingles(self, tokens: Sequence[str]) -> List[Tuple[str, ...]]:
        n = self.n
        return [tuple(tokens[i:i + n]) for i in range(len(tokens) - n + 1)]

    # -- position prediction -------------------------------------------------

    def _anchor_positions(self) -> Tuple[List[int], List[int]]:
        """Book positions and complete positions of the resolved paragraphs (sorted by book)."""
        bp, cp = [], []
        for m in self.matches:
            if m.target is not None and len(m.unit.key) >= self.p["contain_anchor_min_letters"]:
                bp.append(m.unit.pos)
                cp.append(m.target.pos)
        return bp, cp

    def _predict(self, unit: Unit, bp: List[int], cp: List[int]) -> List[int]:
        """Predicted complete positions from the nearest anchors of the same chapter."""
        out = []
        k = bisect.bisect_left(bp, unit.pos)
        if k > 0:
            prev = self.b[bp[k - 1]]
            if prev.chapter == unit.chapter:
                out.append(cp[k - 1] + (unit.pos - prev.pos))
        if k < len(bp):
            nxt = self.b[bp[k]]
            if nxt.chapter == unit.chapter and bp[k] != unit.pos:
                out.append(cp[k] - (nxt.pos - unit.pos))
        return out

    @staticmethod
    def _distance(pos: int, predicted: List[int]) -> int:
        return min((abs(pos - q) for q in predicted), default=10 ** 9)

    def _set(self, m: Match, target: int, how: str, cls: str = IDENTICAL, sim: float = 1.0,
             changes=None, extra: Optional[int] = None) -> None:
        m.target = self.c[target]
        m.extra = self.c[extra] if extra is not None else None
        m.how, m.cls, m.sim = how, cls, sim
        m.changes = changes or []

    # -- passes ----------------------------------------------------------------

    def pass_anchors(self) -> None:
        for m in self._todo():
            key = m.unit.key
            cands = self.by_key.get(key) if key else None
            if cands and len(cands) == 1 and len(key) >= self.p["contain_anchor_min_letters"]:
                self._set(m, cands[0], "anchor")

    def pass_repeated(self) -> None:
        bp, cp = self._anchor_positions()
        for m in self._todo():
            if not m.unit.key:
                continue
            cands = self.by_key.get(m.unit.key)
            if not cands:
                continue
            predicted = self._predict(m.unit, bp, cp)
            best = min(cands, key=lambda c: (self._distance(c, predicted), c))
            self._set(m, best, "repeated" if len(cands) > 1 else "unique")

    def _mapped(self, tokens: Sequence[str]) -> List[str]:
        """Complete-text tokens with the learned book substitutions applied."""
        return apply_map(tokens, self.token_map)

    def _score(self, unit: Unit, cand: Unit, masked_ok: bool, need: float) -> Tuple[float, float, float]:
        """(score, raw similarity, masked similarity); the masked one counts if allowed.

        Once a token map has been learned, the candidate's tokens are mapped
        before the comparison.  Candidates that cannot reach ``need`` score 0.
        The masked similarity counts only if the words of two letters or more
        are similar as well (otherwise two formulas, all masked, look alike).
        """
        ctoks = self._mapped(cand.tokens) if self.token_map else cand.tokens
        cmask = masked(ctoks) if self.token_map else cand.masked
        if similarity_bound(unit.tokens, ctoks) < need and (
                not masked_ok or similarity_bound(unit.masked, cmask) < need):
            return 0.0, 0.0, 0.0        # cannot reach the threshold
        raw = similarity(unit.tokens, ctoks)
        msk = similarity(unit.masked, cmask) if masked_ok else 0.0
        if msk >= need and msk > raw:
            words_b = [t for t in unit.masked if t != MASK]
            words_c = [t for t in cmask if t != MASK]
            if similarity(words_b, words_c) < need:
                msk = 0.0
        return max(raw, msk), raw, msk

    def _masked_ok(self, unit: Unit, cand: Unit) -> bool:
        need = self.p["contain_masked_min_words"]
        return unit.long_tokens >= need and cand.long_tokens >= need

    def _best_near(self, unit: Unit, cands: Iterable[int], predicted: List[int], how: str, m: Match,
                   any_masked: bool = False, need: Optional[float] = None) -> bool:
        """Take the most similar candidate if it reaches ``need`` (default: the near-match threshold).

        ``any_masked`` lets the masked form count for every candidate with
        enough words, not only for pairs that both have
        ``contain_masked_min_words`` words.
        """
        need = self.p["contain_near_min"] if need is None else need
        best = None
        wordy = unit.long_tokens >= self.p["contain_masked_min_words"]
        for c in cands:
            cand = self.c[c]
            if cand.contents:
                continue
            score, raw, msk = self._score(unit, cand, (any_masked and wordy) or self._masked_ok(unit, cand), need)
            rank = (round(score, 3), round(raw, 3), -self._distance(c, predicted), -c)
            if best is None or rank > best[0]:
                best = (rank, c, score, raw, msk)
        if best is None or best[2] < need:
            return False
        c, score, raw, msk = best[1], best[2], best[3], best[4]
        # changes are written from the complete text to the book ("derivation -> proof")
        changes = token_diff(self.c[c].tokens, unit.tokens)
        self._set(m, c, how, NEAR if changes else IDENTICAL, raw, changes)
        m.sim_masked = msk
        return True

    def _votes(self, unit: Unit) -> Counter:
        votes: Counter = Counter()
        max_df = self.p["contain_shingle_max_df"]
        for sh in set(self._shingles(unit.masked)):
            posting = self.shingles.get(sh)
            if posting and len(posting) <= max_df:
                votes.update(posting)
        return votes

    def pass_near(self, how: str = "near") -> None:
        bp, cp = self._anchor_positions()
        limit = int(self.p["contain_candidates"])
        for m in self._todo():
            if len(m.unit.tokens) < self.n:
                continue
            votes = self._votes(m.unit)
            if not votes:
                continue
            predicted = self._predict(m.unit, bp, cp)
            ranked = sorted(votes, key=lambda c: (-votes[c], self._distance(c, predicted), c))[:limit]
            self._best_near(m.unit, ranked, predicted, how, m)

    def _window(self, unit: Unit, predicted: List[int]) -> List[int]:
        w = int(self.p["contain_window"])
        out = set()
        for q in predicted:
            out.update(range(max(0, q - w), min(len(self.c), q + w + 1)))
        return sorted(out)

    def pass_window(self, how: str = "window") -> None:
        bp, cp = self._anchor_positions()
        for m in self._todo():
            if not m.unit.tokens:
                continue
            predicted = self._predict(m.unit, bp, cp)
            if predicted:
                self._best_near(m.unit, self._window(m.unit, predicted), predicted, how, m,
                                any_masked=True)

    def pass_formula(self) -> None:
        """Paragraphs that are mostly formula: same symbols, same words, near the predicted place.

        For a paragraph with fewer than ``contain_masked_min_words`` words,
        the letters are mostly metavariables and say little; it is matched
        with the complete paragraph nearest to its predicted place that has
        the same symbol skeleton (``(->~)->~``) and the same words (learned
        map applied, symbolic tokens left out).  Failing that, a skeleton of
        at least ``contain_diagram_min_symbols`` symbols may match as a
        multiset, with the words as a multiset too: displayed rules and
        derivations are read in an order that depends on the layout.
        """
        bp, cp = self._anchor_positions()
        need = self.p["contain_masked_min_words"]
        min_diagram = self.p["contain_diagram_min_symbols"]
        for m in self._todo():
            u = m.unit
            words = [t for t in u.tokens if not is_symbolic(t)]
            if len(words) >= need or len(u.skeleton) < 2:
                continue
            predicted = self._predict(u, bp, cp)
            window = sorted(self._window(u, predicted), key=lambda c: (self._distance(c, predicted), c))
            found = None
            sk_count, w_count = Counter(u.skeleton), Counter(words)
            for stage in ("exact", "multiset", "part"):
                if stage != "exact" and len(u.skeleton) < min_diagram:
                    break
                for c in window:
                    cu = self.c[c]
                    if cu.contents:
                        continue
                    cwords = [t for t in self._mapped(cu.tokens) if not is_symbolic(t)]
                    if stage == "exact":
                        ok = cu.skeleton == u.skeleton and cwords == words
                    elif stage == "multiset":
                        ok = sorted(cu.skeleton) == sorted(u.skeleton) and sorted(cwords) == sorted(words)
                    else:
                        ok = not (sk_count - Counter(cu.skeleton)) and not (w_count - Counter(cwords))
                    if ok:
                        found = (c, stage)
                        break
                if found is not None:
                    break
            if found is not None:
                cu = self.c[found[0]]
                how = "formula" if found[1] != "part" else "formula-part"
                changes = token_diff(cu.tokens, u.tokens) if found[1] != "part" else []
                cls = NEAR if changes or found[1] == "part" else IDENTICAL
                self._set(m, found[0], how, cls, similarity(cu.tokens, u.tokens), changes)

    def pass_run(self) -> None:
        """Paragraphs sharing a long run of words with a complete paragraph.

        A run of at least ``contain_run_min`` consecutive tokens (masked,
        learned map applied) with at least ``contain_run_min_words`` words of
        two letters or more, which make up at least ``contain_run_share`` of
        the words of the book paragraph, does not happen by chance: the paragraph is the
        same, with differences (often in displayed derivations) that keep
        the overall similarity under the threshold.
        """
        bp, cp = self._anchor_positions()
        run_min = int(self.p["contain_run_min"])
        share = self.p["contain_run_share"]
        limit = int(self.p["contain_candidates"])
        for m in self._todo():
            u = m.unit
            if len(u.masked) < run_min:
                continue
            predicted = self._predict(u, bp, cp)
            votes = self._votes(u)
            cands = set(self._window(u, predicted))
            cands.update(sorted(votes, key=lambda c: (-votes[c], self._distance(c, predicted), c))[:limit])
            best = None
            for c in sorted(cands):
                cu = self.c[c]
                if cu.contents:
                    continue
                cm = masked(self._mapped(cu.tokens))
                sm = difflib.SequenceMatcher(a=u.masked, b=cm, autojunk=False)
                blk = sm.find_longest_match(0, len(u.masked), 0, len(cm))
                words = sum(1 for t in u.masked[blk.a:blk.a + blk.size] if t != MASK)
                rank = (words, blk.size, -self._distance(c, predicted), -c)
                if best is None or rank > best[0]:
                    best = (rank, c, blk.size, words)
            if best is None or best[2] < run_min or best[3] < self.p["contain_run_min_words"]:
                continue
            if best[3] < share * u.long_tokens:
                continue
            cu = self.c[best[1]]
            changes = token_diff(cu.tokens, u.tokens)
            self._set(m, best[1], "run", NEAR if changes else IDENTICAL, similarity(cu.tokens, u.tokens), changes)

    def learn_token_map(self) -> Dict[str, str]:
        """Word-for-word substitutions that the book makes consistently.

        Taken from the near matches found so far: a complete-text word ``x``
        (two letters or more) maps to ``y`` (one to three words, joined by
        spaces) when ``x -> y`` occurs at least ``contain_map_min_count``
        times and makes up at least ``contain_map_min_share`` of the changes
        of ``x``.
        """
        pairs: Counter = Counter()
        for m in self.matches:
            if m.cls != NEAR:
                continue
            for op, wa, wb in m.changes:
                if op == "replace" and len(wa) == 1 and 1 <= len(wb) <= 3 and len(wa[0]) > 1:
                    pairs[(wa[0], " ".join(wb))] += 1
        by_src: Dict[str, Counter] = defaultdict(Counter)
        for (x, y), n in pairs.items():
            by_src[x][y] = n
        out = {}
        for x, ys in sorted(by_src.items()):
            y, n = sorted(ys.items(), key=lambda kv: (-kv[1], kv[0]))[0]
            if n >= self.p["contain_map_min_count"] and n >= self.p["contain_map_min_share"] * sum(ys.values()):
                out[x] = y
        return out

    @staticmethod
    def _sublist(small: Sequence[str], big: Sequence[str]) -> int:
        """Start of ``small`` as a contiguous run of ``big``, or -1."""
        n = len(small)
        if n == 0 or n > len(big):
            return -1
        first = small[0]
        for i in range(len(big) - n + 1):
            if big[i] == first and list(big[i:i + n]) == list(small):
                return i
        return -1

    def pass_split(self) -> None:
        """Book paragraphs that are two complete paragraphs joined, or a part of one."""
        bp, cp = self._anchor_positions()
        min_len = self.p["contain_part_min_letters"]
        min_words = self.p["contain_masked_min_words"]
        for m in self._todo():
            u = m.unit
            if len(u.key) < min_len:
                continue
            predicted = self._predict(u, bp, cp)
            cands = set(self._window(u, predicted))
            votes = self._votes(u)
            limit = int(self.p["contain_candidates"])
            cands.update(sorted(votes, key=lambda c: (-votes[c], self._distance(c, predicted), c))[:limit])
            for c in sorted(cands, key=lambda c: (self._distance(c, predicted), c)):
                cu = self.c[c]
                if cu.contents:
                    continue
                nxt = self.c[c + 1] if c + 1 < len(self.c) else None
                if cu.key and nxt is not None and nxt.key and u.key == cu.key + nxt.key:
                    self._set(m, c, "joined", extra=c + 1)
                    break
                if cu.key and len(cu.key) > len(u.key) and u.key in cu.key:
                    self._set(m, c, "part")
                    break
                ctoks = self._mapped(cu.tokens) if self.token_map else cu.tokens
                cmask = masked(ctoks)
                if u.long_tokens >= min_words and len(cmask) > len(u.masked):
                    at = self._sublist(u.masked, cmask)
                    if at >= 0:
                        span = ctoks[at:at + len(u.tokens)]
                        changes = token_diff(span, u.tokens)
                        self._set(m, c, "part", NEAR if changes else IDENTICAL,
                                  similarity(u.tokens, span), changes)
                        m.sim_masked = 1.0
                        break

    def pass_heading(self) -> None:
        """Headings of parts, chapters, appendices and sections by their title.

        The heading line carries a label word that depends on the layout
        (a chapter of the complete text becomes an appendix of the book):
        the first paragraph of a book block with a title matches the first
        paragraph of a complete block with the same title (letters only),
        the one nearest to the predicted place.
        """
        bp, cp = self._anchor_positions()
        by_title: Dict[str, List[int]] = defaultdict(list)
        for cu in self.c:
            if cu.para.index == 0 and cu.block.title and not cu.contents:
                k = key_of(normalize_text(cu.block.title))
                if k:
                    by_title[k].append(cu.pos)
        used = {m.target.pos for m in self.matches if m.target is not None}
        for m in self._todo():
            u = m.unit
            if u.para.index != 0 or not u.block.title:
                continue
            cands = [c for c in by_title.get(key_of(normalize_text(u.block.title)), []) if c not in used]
            if not cands:
                continue
            predicted = self._predict(u, bp, cp)
            c = min(cands, key=lambda c: (self._distance(c, predicted), c))
            cu = self.c[c]
            title_words = len(tokens_of(normalize_text(u.block.title)))
            if len(u.tokens) > title_words + 2 or len(cu.tokens) > title_words + 2:
                continue                       # the paragraph holds more than the heading line
            # same title: the label word and the number are layout, not content
            self._set(m, c, "heading", IDENTICAL, similarity(cu.tokens, u.tokens))
            used.add(c)

    def pass_gap(self) -> None:
        """Fill gaps: open book paragraphs between two matched ones, facing as many free complete ones.

        When the book paragraphs between two matched paragraphs of the same
        chapter are all open, and the complete paragraphs between their
        targets are as many and all unused, they are paired in order if
        each pair is alike: masked tokens (learned map applied) at least
        ``contain_gap_min`` similar, or symbols at least that similar.  This
        catches short formula lines whose letters all differ.
        """
        need = float(self.p["contain_gap_min"])
        used = {m.target.pos for m in self.matches if m.target is not None}
        ms = self.matches
        i = 0
        while i < len(ms):
            if ms[i].target is None:
                i += 1
                continue
            j = i + 1
            while j < len(ms) and ms[j].target is None and not ms[j].unit.contents:
                j += 1
            if j < len(ms) and j > i + 1 and ms[j].target is not None:
                a, b = ms[i], ms[j]
                p, q = a.target.pos, b.target.pos
                if (a.unit.chapter == b.unit.chapter and q - p - 1 == j - i - 1
                        and not any(k in used or self.c[k].contents for k in range(p + 1, q))):
                    pairs = list(zip(range(i + 1, j), range(p + 1, q)))
                    if all(self._alike(ms[x].unit, self.c[y], need) for x, y in pairs):
                        for x, y in pairs:
                            cu = self.c[y]
                            changes = token_diff(cu.tokens, ms[x].unit.tokens)
                            self._set(ms[x], y, "gap", NEAR if changes else IDENTICAL,
                                      similarity(cu.tokens, ms[x].unit.tokens), changes)
                            used.add(y)
            i = j

    def _alike(self, u: Unit, cu: Unit, need: float) -> bool:
        cm = masked(self._mapped(cu.tokens))
        if (u.masked or cm) and similarity(u.masked, cm) >= need:
            return True
        if u.skeleton or cu.skeleton:
            return difflib.SequenceMatcher(a=u.skeleton, b=cu.skeleton, autojunk=False).ratio() >= need
        return False

    def pass_seam(self) -> None:
        """Paragraphs cut at other places than in the complete text (page and column breaks).

        A book paragraph whose letters are a contiguous part of two or three
        consecutive complete paragraphs has the same content, cut elsewhere:
        it is identical (``seam``). Open paragraphs are looked for near the
        predicted place, near matches around their target.
        """
        bp, cp = self._anchor_positions()
        min_len = self.p["contain_seam_min_letters"]
        for m in self.matches:
            u = m.unit
            if u.contents or len(u.key) < min_len or m.cls == IDENTICAL:
                continue
            if m.target is not None:
                if m.cls != NEAR:
                    continue
                cands = [m.target.pos]
            else:
                cands = self._window(u, self._predict(u, bp, cp))
            for c in cands:
                lo, hi = max(0, c - 1), min(len(self.c), c + 2)
                span = self.c[lo:hi]
                if any(x.contents for x in span):
                    continue
                if u.key in "".join(x.key for x in span):
                    self._set(m, c, "seam")
                    m.sim_masked = 1.0
                    break

    def pass_order(self) -> None:
        """Mark matched paragraphs outside the longest increasing run of their chapter."""
        min_len = self.p["contain_order_min_letters"]
        floats = set(self.p["contain_float_kinds"])
        slack = int(self.p["contain_order_slack"])
        by_chapter: Dict[str, List[Match]] = defaultdict(list)
        for m in self.matches:
            if (m.target is not None and len(m.unit.key) >= min_len and m.unit.block.kind not in floats
                    and m.how not in ("seam", "part", "joined", "repeated")
                    and len(self.by_key.get(m.target.key, ())) <= 1):
                by_chapter[m.unit.chapter].append(m)
        for ms in by_chapter.values():
            keep = sorted(_lis_indices([m.target.pos for m in ms]))
            kept = set(keep)
            for i, m in enumerate(ms):
                if i in kept:
                    continue
                # out of order only if it lies well outside the span of its in-order neighbours
                k = bisect.bisect_left(keep, i)
                lo = ms[keep[k - 1]].target.pos if k > 0 else None
                hi = ms[keep[k]].target.pos if k < len(keep) else None
                pos = m.target.pos
                outside = ((lo is not None and pos < lo - slack) or (hi is not None and pos > hi + slack))
                m.in_order = not outside

    def run(self) -> List[Match]:
        self.pass_anchors()
        self.pass_repeated()
        self.pass_near()
        self.pass_window()
        self.pass_split()
        self.token_map = self.learn_token_map()
        if self.token_map:
            self.pass_near("mapped")
            self.pass_window("mapped")
            self.pass_split()
        self.pass_formula()
        self.pass_run()
        self.pass_seam()
        self.pass_heading()
        self.pass_gap()
        self.pass_order()
        return self.matches


def _lis_indices(values: Sequence[int]) -> List[int]:
    """Indices of one longest non-decreasing subsequence (deterministic)."""
    tails: List[int] = []      # value at the end of the best run of each length
    tail_idx: List[int] = []
    prev = [-1] * len(values)
    for i, v in enumerate(values):
        k = bisect.bisect_right(tails, v)
        if k == len(tails):
            tails.append(v)
            tail_idx.append(i)
        else:
            tails[k] = v
            tail_idx[k] = i
        prev[i] = tail_idx[k - 1] if k > 0 else -1
    out = []
    i = tail_idx[-1] if tail_idx else -1
    while i >= 0:
        out.append(i)
        i = prev[i]
    return out[::-1]


def contain(book: Document, complete: Document, profile: Dict[str, Any]) -> Containment:
    """Match every paragraph of ``book`` with the paragraphs of ``complete``."""
    params = _params(profile)
    book_units = units_of(book)
    complete_units = units_of(complete)
    matcher = _Matcher(book_units, complete_units, params)
    matches = matcher.run()
    return Containment(book, complete, matches, complete_units, params, matcher.token_map,
                       display_forms(book_units, complete_units))


# ---------------------------------------------------------------------------
# structure
# ---------------------------------------------------------------------------

_LEVEL_OF = {"part": 0, "chapter": 1, "section": 2}


def structure_units(doc: Document) -> List[Tuple[Block, int, List[Block]]]:
    """Heading blocks (part, chapter, section levels) with the blocks they contain."""
    path_kinds = doc.profile["path_kinds"]
    heads: List[Tuple[Block, int, List[Block]]] = []
    open_units: List[Tuple[Block, int, List[Block]]] = []
    for block in doc.blocks:
        level = _LEVEL_OF.get(path_kinds.get(block.kind, ""), None)
        if level is not None:
            open_units = [u for u in open_units if u[1] < level]
            unit = (block, level, [])
            heads.append(unit)
            open_units.append(unit)
        for u in open_units:
            u[2].append(block)
    return heads


def _unit_title(block: Block) -> str:
    if block.number and block.title:
        return f"{block.number} {block.title}"
    return block.title or block.number or ""


def _containers(doc: Document) -> Dict[str, Dict[int, Block]]:
    """For every block id: the heading block of each level that contains it."""
    out: Dict[str, Dict[int, Block]] = {}
    for head, level, blocks in structure_units(doc):
        for b in blocks:
            out.setdefault(b.id, {})[level] = head
    return out


def structure_rows(res: Containment) -> List[List[Any]]:
    """One row per heading of the book with its counterpart in the complete text."""
    book, complete = res.book, res.complete
    cont = _containers(complete)
    by_block: Dict[str, List[Match]] = defaultdict(list)
    for m in res.matches:
        by_block[m.unit.block.id].append(m)
    rows = []
    for head, level, blocks in structure_units(book):
        letters_all = 0
        weights: Counter = Counter()
        for b in blocks:
            for m in by_block.get(b.id, []):
                letters_all += len(m.unit.key)
                if m.target is not None:
                    h = cont.get(m.target.block.id, {}).get(level)
                    weights[h.id if h is not None else ""] += len(m.unit.key) or 1
        matched = sum(weights.values())
        heads = {h.id: h for b in complete.blocks for h in [b] if h.id in weights}
        ranked = sorted(weights.items(), key=lambda kv: (-kv[1], kv[0]))
        main = heads.get(ranked[0][0]) if ranked else None
        status = "book-only" if not ranked else ("matched" if main is not None else "outside-headings")
        others = "; ".join(f"{heads[h].kind} {_unit_title(heads[h])[:40]} ({w / matched:.0%})"
                           for h, w in ranked[1:4] if h in heads)
        rows.append([
            level, head.kind, head.number or "", head.title or "", page_ref(book, head.page_first),
            sum(len(b.paragraphs) for b in blocks),
            f"{(min(matched, letters_all) / letters_all):.3f}" if letters_all else "",
            status,
            main.kind if main else "", main.number or "" if main else "", (main.title or "") if main else "",
            page_ref(complete, main.page_first) if main else "",
            f"{ranked[0][1] / matched:.3f}" if ranked else "",
            others,
        ])
    return rows


STRUCTURE_HEADER = [
    "level", "kind", "number", "title", "book_page", "paragraphs", "matched_share", "status",
    "complete_kind", "complete_number", "complete_title", "complete_page", "main_share", "other_complete_units",
]


def complete_chapters_used(res: Containment) -> List[OrderedDict]:
    """Chapters of the complete text that the book uses, in complete order."""
    cont = _containers(res.complete)
    used: Dict[str, Counter] = defaultdict(Counter)
    for m in res.matches:
        for t in (m.target, m.extra):
            if t is None:
                continue
            ch = cont.get(t.block.id, {}).get(1)
            cid = ch.id if ch else ""
            used[cid][t.pos] += 1
    total: Counter = Counter()
    for u in res.complete_units:
        ch = cont.get(u.block.id, {}).get(1)
        total[ch.id if ch else ""] += 1
    heads = {b.id: b for b in res.complete.blocks}
    out = []
    for cid in sorted(used, key=lambda c: heads[c].seq if c in heads else -1):
        h = heads.get(cid)
        out.append(OrderedDict(
            kind=h.kind if h else "", number=h.number or "" if h else "", title=(h.title or "") if h else "",
            page=h.page_first if h else None, paragraphs_used=len(used[cid]),
            paragraphs_total=total[cid],
            share_used=round(len(used[cid]) / total[cid], 3) if total[cid] else 0.0,
        ))
    return out


# ---------------------------------------------------------------------------
# findings
# ---------------------------------------------------------------------------


def _finding(profile, type_: str, anchor: str, path: str, page_source: str, page_target: str,
             text_source: str, text_target: str, detail: str, scope: str = "pair",
             check: str = "contain") -> Finding:
    return Finding(check=check, type=type_, severity=cfg.severity(profile, type_), scope=scope,
                   anchor=anchor, path=path, page_source=page_source, page_target=page_target,
                   text_source=excerpt(text_source), text_target=excerpt(text_target),
                   detail=detail, analysis="E")


def _locate(text: str, words: Sequence[str]) -> int:
    """Index in ``text`` of the first of ``words`` (comparison form), or -1."""
    if not words:
        return -1
    folded, where = [], []
    for i, ch in enumerate(text):
        for f in fold_marks(unicodedata.normalize("NFKC", ch)).lower():
            folded.append(f)
            where.append(i)
    at = "".join(folded).find(words[0])
    return where[at] if at >= 0 else -1


def _excerpt_at(text: str, at: int) -> str:
    """A ~300-character window of ``text`` around index ``at`` (the start if negative)."""
    if len(text) <= 300:
        return text
    start = max(0, min(at - 120, len(text) - 290)) if at >= 0 else 0
    return ("\u2026" if start else "") + text[start:start + 290]


def _change_excerpts(book_text: str, complete_text: str, change) -> Tuple[str, str]:
    """Excerpts of the two texts around a change; a side without the words follows the other side."""
    _, wa, wb = change
    at_b, at_c = _locate(book_text, wb), _locate(complete_text, wa)
    if at_b < 0 <= at_c:
        at_b = at_c * len(book_text) // max(1, len(complete_text))
    if at_c < 0 <= at_b:
        at_c = at_b * len(complete_text) // max(1, len(book_text))
    return _excerpt_at(book_text, at_b), _excerpt_at(complete_text, at_c)


class _ContainContext:
    """What the ``book`` and ``book-pair`` checks receive."""

    def __init__(self, profile: Dict[str, Any], **values: Any):
        self.profile = profile
        self.__dict__.update(values)


def contain_findings(res: Containment, profile: Dict[str, Any],
                     only: Optional[List[str]] = None) -> List[Finding]:
    """Findings of a containment from the enabled (or the requested) ``book`` checks."""
    ctx = _ContainContext(profile, res=res)
    return assign_ids(run_checks("book", ctx, profile, only))


@check("contain", analysis="E", scope="book", types=["book-only-block", "book-only-paragraph", "near-match"])
def _contain_check(ctx) -> List[Finding]:
    """Book blocks and paragraphs not found in the complete text; near matches with an unsystematic change."""
    return _block_findings(ctx.res, ctx.profile)


@check("contain-order", analysis="E", scope="book", types=["order-differs"])
def _contain_order_check(ctx) -> List[Finding]:
    """Matched paragraphs out of the complete text's order in a chapter of the book."""
    return _order_findings(ctx.res, ctx.profile)


def _block_findings(res: Containment, profile: Dict[str, Any]) -> List[Finding]:
    """Findings of a containment: book-only blocks/paragraphs, near matches."""
    book, complete = res.book, res.complete
    out: List[Finding] = []
    classes = res.block_classes()
    by_block: "OrderedDict[str, List[Match]]" = OrderedDict()
    for m in res.matches:
        by_block.setdefault(m.unit.block.id, []).append(m)
    for bid, ms in by_block.items():
        block = ms[0].unit.block
        if classes[bid] == BOOK_ONLY:
            text = " \u00b6 ".join(m.unit.para.text for m in ms)
            words = sum(m.unit.words for m in ms)
            out.append(_finding(profile, "book-only-block", block.ref, block.path,
                                page_ref(book, block.page_first), "", text, "",
                                f"kind={block.kind} paragraphs={len(ms)} words={words}"))
            continue
        for m in ms:
            ref = f"{block.ref} \u00b6{m.unit.para.index + 1}"
            if m.cls == BOOK_ONLY:
                # page numbers, diagram labels and rule displays are layout: they need real words
                words = {t for t in m.unit.tokens if len(t) >= 3 and not is_symbolic(t)}
                if len(words) < res.params["contain_finding_min_words"]:
                    continue
                out.append(_finding(profile, "book-only-paragraph", ref, block.path,
                                    page_ref(book, m.unit.para.page), "", m.unit.para.text, "",
                                    f"words={m.unit.words}"))
            elif m.cls == NEAR and m.changes:
                # metavariables, learned substitutions and layout moves are systematic: no finding
                residual = residual_changes(m.changes, res.token_map, None, _book_around(res, [m.unit.pos]),
                                            _complete_around(res, [m.target.pos]))
                if not residual:
                    continue
                first = residual[0]
                out.append(_finding(profile, "near-match", ref, block.path,
                                    page_ref(book, m.unit.para.page), page_ref(complete, m.target.para.page),
                                    *_change_excerpts(m.unit.para.text, m.target.para.text, first),
                                    f"sim={m.sim:.3f} complete={m.target.block.ref} " + compact_diff(residual, res.display)))
    return out


def _order_findings(res: Containment, profile) -> List[Finding]:
    """One finding per run of consecutive out-of-order paragraphs."""
    out = []
    run: List[Match] = []

    def flush():
        if not run:
            return
        first, last = run[0], run[-1]
        blk = first.unit.block
        refs = sorted({m.target.block.ref for m in run}, key=lambda r: r)
        out.append(_finding(profile, "order-differs", f"{blk.ref} \u00b6{first.unit.para.index + 1}", blk.path,
                            page_ref(res.book, first.unit.para.page), page_ref(res.complete, first.target.para.page),
                            first.unit.para.text, first.target.para.text,
                            f"paragraphs={len(run)} complete={first.target.block.ref}..{last.target.block.ref}",
                            check="contain-order"))
        run.clear()

    prev_ch = None
    for m in res.matches:
        if m.target is None or len(m.unit.key) < res.params["contain_order_min_letters"]:
            continue
        if not m.in_order and (not run or m.unit.chapter == prev_ch):
            run.append(m)
        else:
            flush()
            if not m.in_order:
                run.append(m)
        prev_ch = m.unit.chapter
    flush()
    return out


# ---------------------------------------------------------------------------
# aggregated tables
# ---------------------------------------------------------------------------


def substitution_rows(res: Containment) -> List[List[Any]]:
    """Word-by-word changes of the near matches, aggregated, most frequent first."""
    count: Counter = Counter()
    paras: Dict[Tuple[str, str], set] = defaultdict(set)
    examples: Dict[Tuple[str, str], List[str]] = defaultdict(list)
    for m in res.matches:
        if m.cls != NEAR:
            continue
        for op, wa, wb in m.changes:
            key = (op, change_text(wa, wb, display=res.display))
            count[key] += 1
            paras[key].add(m.unit.pos)
            ex = f"{m.unit.block.ref} (p. {res.book.page_labels.get(m.unit.para.page, m.unit.para.page)})"
            if len(examples[key]) < 3 and ex not in examples[key]:
                examples[key].append(ex)
    rows = []
    for (op, change), n in sorted(count.items(), key=lambda kv: (-kv[1], kv[0][1], kv[0][0])):
        complete_side, book_side = change.split(" \u2192 ", 1)
        rows.append([change, complete_side, book_side, op, n, len(paras[(op, change)]),
                     " | ".join(examples[(op, change)])])
    return rows


SUBSTITUTION_HEADER = ["change", "complete", "book", "op", "occurrences", "paragraphs", "examples"]

CONTAINMENT_HEADER = [
    "book_block", "anchor", "paragraph", "book_page", "book_path", "class", "how", "letters", "words",
    "complete_block", "complete_anchor", "complete_page", "complete_path", "similarity", "in_order", "diff",
]


def containment_rows(res: Containment) -> List[List[Any]]:
    rows = []
    for m in res.matches:
        u, t = m.unit, m.target
        rows.append([
            u.block.id, u.block.ref, u.para.index + 1, page_ref(res.book, u.para.page), u.block.path,
            m.cls, m.how, len(u.key), u.words,
            t.block.id + (f"+{m.extra.block.id}" if m.extra is not None and m.extra.block.id != t.block.id else "") if t else "",
            t.block.ref if t else "",
            page_ref(res.complete, t.para.page) if t else "",
            t.block.path if t else "",
            f"{m.sim:.3f}" if t else "",
            ("yes" if m.in_order else "no") if t else "",
            compact_diff(m.changes, res.display) if m.cls == NEAR else "",
        ])
    return rows


def book_only_groups(res: Containment) -> List[OrderedDict]:
    """Book-only paragraphs grouped by block, in book order."""
    classes = res.block_classes()
    groups: "OrderedDict[str, OrderedDict]" = OrderedDict()
    for m in res.matches:
        if m.cls != BOOK_ONLY:
            continue
        b = m.unit.block
        g = groups.get(b.id)
        if g is None:
            g = groups[b.id] = OrderedDict(
                block=b.id, anchor=b.ref, kind=b.kind, title=b.title or "", path=b.path,
                block_class=classes[b.id],
                page_first=res.book.page_labels.get(b.page_first, b.page_first) if b.page_first else None,
                pdf_page_first=b.page_first, pdf_page_last=b.page_last,
                words=0, paragraphs=[])
        g["words"] += m.unit.words
        g["paragraphs"].append(OrderedDict(index=m.unit.para.index + 1, pdf_page=m.unit.para.page,
                                           page=res.book.page_labels.get(m.unit.para.page, str(m.unit.para.page)),
                                           kind=m.unit.para.kind, words=m.unit.words, text=m.unit.para.text))
    return list(groups.values())


BOOK_ONLY_HEADER = ["block", "anchor", "kind", "block_class", "path", "paragraph", "book_page", "words", "text"]


def book_only_rows(groups: List[OrderedDict], book: Document) -> List[List[Any]]:
    rows = []
    for g in groups:
        for p in g["paragraphs"]:
            rows.append([g["block"], g["anchor"], g["kind"], g["block_class"], g["path"], p["index"],
                         page_ref(book, p["pdf_page"]), p["words"], p["text"]])
    return rows


def coverage(res: Containment) -> OrderedDict:
    """Paragraphs, letters and words of the book by class; blocks by kind and class."""
    by_cls: Dict[str, Counter] = defaultdict(Counter)
    for m in res.matches:
        c = by_cls[m.cls]
        c["paragraphs"] += 1
        c["letters"] += len(m.unit.key)
        c["words"] += m.unit.words
    tot = Counter()
    for c in by_cls.values():
        tot.update(c)
    classes = OrderedDict()
    for cls in (IDENTICAL, NEAR, BOOK_ONLY):
        c = by_cls.get(cls, Counter())
        classes[cls] = OrderedDict(
            paragraphs=c["paragraphs"], paragraphs_share=round(c["paragraphs"] / tot["paragraphs"], 4) if tot["paragraphs"] else 0.0,
            letters=c["letters"], letters_share=round(c["letters"] / tot["letters"], 4) if tot["letters"] else 0.0,
            words=c["words"])
    how = Counter(m.how or BOOK_ONLY for m in res.matches)
    block_cls = res.block_classes()
    kinds: Dict[str, Counter] = defaultdict(Counter)
    for b in res.book.blocks:
        kinds[b.kind][block_cls[b.id]] += 1
    order = [IDENTICAL, NEAR, PARTIAL, BOOK_ONLY, EMPTY]
    blocks_by_kind = [OrderedDict([("kind", k)] + [(c, kinds[k].get(c, 0)) for c in order]) for k in sorted(kinds)]
    return OrderedDict(
        paragraphs=tot["paragraphs"], letters=tot["letters"], words=tot["words"],
        classes=classes, how=OrderedDict(sorted(how.items())),
        out_of_order=sum(1 for m in res.matches if m.target is not None and not m.in_order),
        blocks=OrderedDict((c, sum(1 for v in block_cls.values() if v == c)) for c in order),
        blocks_by_kind=blocks_by_kind,
    )


# ---------------------------------------------------------------------------
# pair step: book in the source language against the translated book
# ---------------------------------------------------------------------------

SAME = "same"          # matched; differences only systematic (metavariables, learned words)
CHANGED = "changed"    # matched; other word differences remain
ABSENT = "absent"      # no counterpart in the complete text


def _script(ch: str) -> str:
    name = unicodedata.name(ch, "")
    return name.split(" ", 1)[0] if name else ""


def is_symbolic(token: str) -> bool:
    """A token that is notation rather than a word.

    One- and two-letter tokens (metavariables, rule names such as ``ip``),
    and tokens mixing letters of two scripts (``t\u03c6``, ``\u03bbx\u03c6``: letters of a
    formula run together by the extraction).
    """
    if len(token) <= 2:
        return True
    return len({_script(ch) for ch in token}) > 1


def stem_rules(token_map: Dict[str, str], min_stem: int = 3) -> List[Tuple[str, str]]:
    """Stem substitutions implied by the learned one-word pairs.

    ``derives -> proves`` share the ending ``ves``; the rule ``deri -> pro``
    then also covers the other inflections (``derived -> proved``).
    The stem of the complete-text side must have ``min_stem`` letters or more.
    """
    rules = set()
    for x, y in token_map.items():
        if " " in y:
            continue
        k = 0
        while k < min(len(x), len(y)) and x[-1 - k] == y[-1 - k]:
            k += 1
        if k and len(x) - k >= min_stem:
            rules.add((x[:len(x) - k], y[:len(y) - k]))
    return sorted(rules)


def _stem_ok(a: str, b: str, rules: Sequence[Tuple[str, str]]) -> bool:
    return any(a.startswith(px) and b.startswith(py) and a[len(px):] == b[len(py):] for px, py in rules)


def _one_letter_more(long: str, short: str) -> bool:
    """``long`` is ``short`` with one letter added somewhere (a stray letter of the layout)."""
    if len(long) != len(short) + 1:
        return False
    i = 0
    while i < len(short) and long[i] == short[i]:
        i += 1
    return long[i + 1:] == short[i:]


def residual_changes(changes, token_map: Dict[str, str], rules: Optional[Sequence[Tuple[str, str]]] = None,
                     gone_ok: Optional[Counter] = None, come_ok: Optional[Counter] = None):
    """Changes left after removing the systematic ones.

    A change is systematic when, after mapping the complete-text words with
    the learned ``token_map`` and leaving out symbolic tokens on both sides,
    the two sides are equal, have the same letters (a word split or
    joined, letters of a subscript read in another order), differ by one
    stray letter (a marginal mark or a subscript read into a word), or
    differ word for word only by a stem rule (:func:`stem_rules`).  Words
    deleted in one place of the paragraph and inserted in another (reading
    order) cancel out.  Words deleted that are in ``gone_ok`` (the
    neighbouring book paragraphs) and words inserted that are in
    ``come_ok`` (the neighbouring complete paragraphs) moved across a
    paragraph boundary (a figure or a page break placed elsewhere) and are
    left out too.
    """
    rules = stem_rules(token_map) if rules is None else rules
    out = []
    for op, wa, wb in changes:
        a = [t for t in apply_map(wa, token_map) if not is_symbolic(t)]
        b = [t for t in wb if not is_symbolic(t)]
        ja, jb = "".join(a), "".join(b)
        if a == b or ja == jb or (ja and sorted(ja) == sorted(jb)):
            continue
        if ja and jb and (_one_letter_more(ja, jb) or _one_letter_more(jb, ja)):
            continue
        if len(a) == len(b) and all(x == y or _stem_ok(x, y, rules) for x, y in zip(a, b)):
            continue
        out.append([op, a, b])
    moved = Counter(w for _, a, _ in out for w in a) & Counter(w for _, _, b in out for w in b)
    if moved:
        left_a, left_b = Counter(moved), Counter(moved)
        for change in out:
            change[1] = [w for w in change[1] if not _take(left_a, w)]
            change[2] = [w for w in change[2] if not _take(left_b, w)]
    if gone_ok or come_ok:
        left_a, left_b = Counter(gone_ok or {}), Counter(come_ok or {})
        for change in out:
            change[1] = [w for w in change[1] if not _take(left_a, w)]
            change[2] = [w for w in change[2] if not _take(left_b, w)]
    return [(op, tuple(a), tuple(b)) for op, a, b in out if a or b]


def _take(budget: Counter, word: str) -> bool:
    if budget[word] > 0:
        budget[word] -= 1
        return True
    return False


def mapped_score(unit: Unit, cand: Unit, token_map: Dict[str, str]) -> float:
    """Similarity of a book paragraph with a complete paragraph, learned map applied, masked or not."""
    ctoks = apply_map(cand.tokens, token_map)
    return max(similarity(unit.tokens, ctoks), similarity(unit.masked, masked(ctoks)))


@dataclass
class SideState:
    """Containment of one side of an aligned paragraph group."""

    matches: List[Match]
    state: str                             # SAME, CHANGED or ABSENT
    refs: List[Unit]                       # complete paragraphs compared with
    via_counterpart: bool                  # refs come from the other language's match
    residual: list                         # residual changes (complete -> book)
    score: float


@dataclass
class Mismatch:
    """An aligned paragraph group of the two books whose containment states differ."""

    pair_index: int
    src: SideState
    tgt: SideState


def _unit_index(units: Sequence[Unit]) -> Dict[Tuple[str, int], Unit]:
    return {(u.block.id, u.para.index): u for u in units}


def _counterparts(complete_alignment, forward: bool) -> Dict[Tuple[str, int], List[Tuple[str, int]]]:
    """Paragraph of one complete text -> paragraphs of the other, from the block alignment."""
    out: Dict[Tuple[str, int], List[Tuple[str, int]]] = {}
    for p in complete_alignment.matched():
        for s_idx, t_idx in p.paragraphs:
            a = [(p.src.id, i) for i in s_idx]
            b = [(p.tgt.id, j) for j in t_idx]
            if not forward:
                a, b = b, a
            for x in a:
                out.setdefault(x, []).extend(b)
    return out


def _book_around(res: Containment, positions: Sequence[int]) -> Counter:
    """Words of the book paragraphs just before and after ``positions`` (not themselves)."""
    own = set(positions)
    near = {q for p in positions for q in (p - 1, p + 1)} - own
    return Counter(t for q in sorted(near) if 0 <= q < len(res.matches) for t in res.matches[q].unit.tokens)


def _complete_around(res: Containment, positions: Sequence[int]) -> Counter:
    """Words (learned map applied) of the complete paragraphs just before and after ``positions``."""
    own = set(positions)
    near = {q for p in positions for q in (p - 1, p + 1)} - own
    units = res.complete_units
    return Counter(t for q in sorted(near) if 0 <= q < len(units)
                   for t in apply_map(units[q].tokens, res.token_map))


def _side_state(ms: Sequence[Match], res: Containment, other: Sequence[Match],
                to_here: Dict[Tuple[str, int], List[Tuple[str, int]]],
                here_units: Dict[Tuple[str, int], Unit], min_score: float) -> SideState:
    """State of one side of an aligned paragraph group.

    Matched paragraphs keep their match.  The book-only paragraphs of the
    side are compared together (text joined) with the counterparts, joined
    in complete-text order, of the paragraphs matched on the other side
    that this side has not used: paragraph boundaries may differ between
    the two books.
    """
    state, refs, residual, via, scores = SAME, [], [], False, []
    for m in ms:
        if m.target is not None:
            refs.append(m.target)
            scores.append(m.sim)
            res_changes = residual_changes(m.changes, res.token_map, None, _book_around(res, [m.unit.pos]),
                                           _complete_around(res, [m.target.pos]))
            residual.extend(res_changes)
            if res_changes:
                state = CHANGED
    loose = [m for m in ms if m.target is None]
    if loose:
        used = {u.pos for u in refs}
        cands: Dict[int, Unit] = {}
        for o in other:
            if o.target is None:
                continue
            for k in to_here.get((o.target.block.id, o.target.para.index), []):
                if k in here_units and here_units[k].pos not in used:
                    cands[here_units[k].pos] = here_units[k]
        ctoks = [t for pos in sorted(cands) for t in cands[pos].tokens]
        btoks = [t for m in loose for t in m.unit.tokens]
        mapped = apply_map(ctoks, res.token_map)
        sc = max(similarity(btoks, mapped), similarity(masked(btoks), masked(mapped))) if ctoks else 0.0
        if sc < min_score:
            state = ABSENT
        else:
            via = True
            refs.extend(cands[pos] for pos in sorted(cands))
            scores.append(sc)
            res_changes = residual_changes(token_diff(ctoks, btoks), res.token_map, None,
                                           _book_around(res, [m.unit.pos for m in loose]),
                                           _complete_around(res, sorted(cands)))
            residual.extend(res_changes)
            if res_changes and state == SAME:
                state = CHANGED
    return SideState(list(ms), state, refs, via, residual, min(scores) if scores else 0.0)


def containment_mismatches(src_res: Containment, tgt_res: Containment, book_alignment,
                           complete_alignment, params: Optional[Dict[str, Any]] = None) -> List[Mismatch]:
    """Aligned paragraph groups of the two books whose containment states differ.

    Each side gets a state: ``same`` (its paragraphs are in its complete
    text, with at most systematic differences), ``changed`` (other word
    differences remain) or ``absent``.  A paragraph that is book-only on one
    side is compared with the counterpart (through the alignment of the two
    complete texts) of the paragraph matched on the other side, so that a
    similarity just under the near-match threshold on one side only does
    not count as a difference.
    """
    p = dict(DEFAULTS)
    p.update(params or {})
    min_letters = p["contain_mismatch_min_letters"]
    min_score = p["contain_counterpart_min"]
    floats = set(p["contain_float_kinds"])          # captions are placed by the layout
    src_by = {(m.unit.block.id, m.unit.para.index): m for m in src_res.matches}
    tgt_by = {(m.unit.block.id, m.unit.para.index): m for m in tgt_res.matches}
    src_units = _unit_index(src_res.complete_units)
    tgt_units = _unit_index(tgt_res.complete_units)
    fwd = _counterparts(complete_alignment, True)
    back = _counterparts(complete_alignment, False)
    out: List[Mismatch] = []
    for pair in book_alignment.pairs:
        if pair.src is None or pair.tgt is None:
            continue
        for s_idx, t_idx in pair.paragraphs:
            sm = [src_by[(pair.src.id, i)] for i in s_idx if (pair.src.id, i) in src_by]
            tm = [tgt_by[(pair.tgt.id, j)] for j in t_idx if (pair.tgt.id, j) in tgt_by]
            if not sm or not tm or any(m.unit.contents or m.unit.block.kind in floats for m in sm + tm):
                continue
            if max(len(m.unit.key) for m in sm + tm) < min_letters:
                continue
            ss = _side_state(sm, src_res, tm, back, src_units, min_score)
            ts = _side_state(tm, tgt_res, sm, fwd, tgt_units, min_score)
            if ss.state != ts.state:
                out.append(Mismatch(pair.index, ss, ts))
    return out


MISMATCH_HEADER = [
    "pair", "src_anchor", "src_paragraphs", "src_page", "src_class", "src_state", "src_complete", "src_score",
    "tgt_anchor", "tgt_paragraphs", "tgt_page", "tgt_class", "tgt_state", "tgt_complete", "tgt_score",
    "src_residual", "tgt_residual", "src_text", "tgt_text",
]


def _side_desc(side: SideState, res: Containment) -> List[Any]:
    ms = side.matches
    m0 = ms[0]
    classes = ",".join(m.cls for m in ms)
    comp = "; ".join(f"{u.block.ref} (p. {page_ref(res.complete, u.para.page)})" for u in side.refs)
    if side.via_counterpart:
        comp = "counterpart: " + comp
    return [m0.unit.block.ref, ",".join(str(m.unit.para.index + 1) for m in ms),
            page_ref(res.book, m0.unit.para.page), classes, side.state, comp,
            f"{side.score:.3f}" if side.refs else ""]


def mismatch_rows(mismatches: Sequence[Mismatch], src_res: Containment, tgt_res: Containment) -> List[List[Any]]:
    rows = []
    for mm in mismatches:
        rows.append([mm.pair_index] + _side_desc(mm.src, src_res) + _side_desc(mm.tgt, tgt_res) + [
            compact_diff(mm.src.residual, src_res.display),
            compact_diff(mm.tgt.residual, tgt_res.display),
            excerpt(" ".join(m.unit.para.text for m in mm.src.matches), 600),
            excerpt(" ".join(m.unit.para.text for m in mm.tgt.matches), 600),
        ])
    return rows


def _residual_words(residual) -> List[str]:
    """Book-side words of the first residual change (complete-side words if it is a deletion)."""
    if not residual:
        return []
    _, wa, wb = residual[0]
    return list(wb or wa)


def mismatch_findings(mismatches: Sequence[Mismatch], src_res: Containment, tgt_res: Containment,
                      profile: Dict[str, Any], only: Optional[List[str]] = None) -> List[Finding]:
    """Findings of ``contain-compare`` from the enabled (or the requested) ``book-pair`` checks."""
    ctx = _ContainContext(profile, mismatches=mismatches, src_res=src_res, tgt_res=tgt_res)
    return assign_ids(run_checks("book-pair", ctx, profile, only))


@check("contain-mismatch", analysis="E", scope="book-pair", types=["containment-mismatch"])
def _contain_mismatch_check(ctx) -> List[Finding]:
    """Aligned paragraphs of a book and its translation whose containment states differ."""
    return _mismatch_findings(ctx.mismatches, ctx.src_res, ctx.tgt_res, ctx.profile)


def _mismatch_findings(mismatches: Sequence[Mismatch], src_res: Containment, tgt_res: Containment,
                       profile: Dict[str, Any]) -> List[Finding]:
    out = []
    for mm in mismatches:
        s0, t0 = mm.src.matches[0], mm.tgt.matches[0]
        sd, td = _side_desc(mm.src, src_res), _side_desc(mm.tgt, tgt_res)
        detail = f"source={mm.src.state} target={mm.tgt.state}"
        if mm.tgt.residual:
            detail += " target_residual=" + compact_diff(mm.tgt.residual, tgt_res.display)
        if mm.src.residual:
            detail += " source_residual=" + compact_diff(mm.src.residual, src_res.display)
        if td[5]:
            detail += f" target_complete={td[5]}"
        if sd[5]:
            detail += f" source_complete={sd[5]}"
        s_text = " ".join(m.unit.para.text for m in mm.src.matches)
        t_text = " ".join(m.unit.para.text for m in mm.tgt.matches)
        at_s = _locate(s_text, _residual_words(mm.src.residual))
        at_t = _locate(t_text, _residual_words(mm.tgt.residual))
        if at_s < 0 <= at_t:
            at_s = at_t * len(s_text) // max(1, len(t_text))
        if at_t < 0 <= at_s:
            at_t = at_s * len(t_text) // max(1, len(s_text))
        out.append(_finding(profile, "containment-mismatch",
                            f"{t0.unit.block.ref} \u00b6{t0.unit.para.index + 1}", t0.unit.block.path,
                            page_ref(src_res.book, s0.unit.para.page), page_ref(tgt_res.book, t0.unit.para.page),
                            _excerpt_at(s_text, at_s), _excerpt_at(t_text, at_t),
                            excerpt(detail, 600), check="contain-mismatch"))
    return out
