"""Glossary files and term matching.

Glossary format (TSV, UTF-8)
    column 1   source term, as printed in the source PDF
    column 2   approved target forms, separated by ``|``
    further columns are ignored (origin, notes, ...)

Blank lines and lines starting with ``#`` are skipped.  A term may appear
on several lines; its approved forms are merged.  Matching is case-folded
and word by word: a multi-word term matches a run of consecutive words.

Inflection
    Each language file may give ``inflection``::

        {"suffixes": ["s", "es"], "min_stem": 3}

    Two words are taken for forms of one word when they share a stem,
    the stems of a word being the word itself and the word minus any of
    the listed suffixes, provided at least ``min_stem`` characters remain.
    There is no lemmatiser: the rule only absorbs regular endings
    (plural, gender, regular verb endings) and is the same for every word.
    Forms the endings cannot reach (irregular verbs, short stems) can be
    listed under ``irregular``: a form mapped to a stem (a string), or to a
    list of equivalent words whose stems it shares::

        {"suffixes": [...], "min_stem": 4,
         "irregular": {"went": ["go"], "gone": ["go"], "children": "child"}}

Abbreviations
    A term written with periods ("e.g.", "Mr.") matches only where the text
    has it literally, periods included: its letters alone could be read
    off unrelated text ("i.e., g(x)", "mr(M)").
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, FrozenSet, Iterable, List, Optional, Sequence, Set, Tuple

from .config import ConfigError
from .prose import WORD_RE, nfc

#: separator of approved forms in column 2
FORM_SEPARATOR = "|"


class GlossaryError(ConfigError):
    pass


@dataclass
class Term:
    source: str
    forms: List[str]
    line: int
    source_words: Tuple[str, ...] = ()
    form_words: List[Tuple[str, ...]] = field(default_factory=list)


def tokens(text: str) -> List[str]:
    """Case-folded words of ``text``."""
    return [w.casefold() for w in WORD_RE.findall(nfc(text))]


def load_glossary(path: Path) -> List[Term]:
    """Read a glossary TSV (see the module docstring)."""
    try:
        raw = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise GlossaryError(f"cannot read glossary {path}: {exc}") from exc
    terms: Dict[str, Term] = {}
    for n, line in enumerate(raw.splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        cols = line.split("\t")
        if len(cols) < 2 or not cols[0].strip() or not cols[1].strip():
            raise GlossaryError(f"{path}:{n}: expected 'source<TAB>form{FORM_SEPARATOR}form...'")
        source = nfc(cols[0].strip())
        forms = [nfc(f.strip()) for f in cols[1].split(FORM_SEPARATOR) if f.strip()]
        key = source.casefold()
        if key in terms:
            for f in forms:
                if f not in terms[key].forms:
                    terms[key].forms.append(f)
        else:
            terms[key] = Term(source, forms, n)
    out = []
    for term in terms.values():
        term.source_words = tuple(tokens(term.source))
        term.form_words = [tuple(tokens(f)) for f in term.forms]
        term.form_words = [f for f in term.form_words if f]
        if term.source_words and term.form_words:
            out.append(term)
    return out


class Inflection:
    """Stem rule of one language (see the module docstring)."""

    def __init__(self, rule: Optional[Dict] = None):
        rule = rule or {}
        self.suffixes = sorted({nfc(s).casefold() for s in rule.get("suffixes", []) if s}, key=len, reverse=True)
        self.min_stem = int(rule.get("min_stem", 3))
        #: irregular form -> extra stems (a stem given as such, or the regular stems of equivalent forms)
        self.irregular: Dict[str, Set[str]] = {}
        for form, value in (rule.get("irregular") or {}).items():
            key = nfc(str(form)).casefold()
            if isinstance(value, str):
                self.irregular.setdefault(key, set()).add(nfc(value).casefold())
            else:
                for other in value:
                    self.irregular.setdefault(key, set()).update(self._regular(nfc(str(other)).casefold()))
        self._cache: Dict[str, FrozenSet[str]] = {}

    def _regular(self, word: str) -> Set[str]:
        out = {word}
        for s in self.suffixes:
            if word.endswith(s) and len(word) - len(s) >= self.min_stem:
                out.add(word[: -len(s)])
        return out

    def stems(self, word: str) -> FrozenSet[str]:
        got = self._cache.get(word)
        if got is None:
            out = self._regular(word)
            out |= self.irregular.get(word, set())
            got = self._cache[word] = frozenset(out)
        return got

    def same(self, a: str, b: str) -> bool:
        return a == b or bool(self.stems(a) & self.stems(b))


class Matcher:
    """Finds glossary phrases in a list of words."""

    def __init__(self, phrases: Iterable[Tuple[str, ...]], inflection: Inflection):
        self.inflection = inflection
        self.by_stem: Dict[str, List[Tuple[str, ...]]] = {}
        for phrase in set(phrases):
            for stem in inflection.stems(phrase[0]):
                self.by_stem.setdefault(stem, []).append(phrase)

    def find(self, words: Sequence[str]) -> List[Tuple[int, int, Tuple[str, ...]]]:
        """All (start, end, phrase) occurrences, overlapping ones included."""
        out = []
        same = self.inflection.same
        for i, w in enumerate(words):
            seen: Set[Tuple[str, ...]] = set()
            for stem in self.inflection.stems(w):
                for phrase in self.by_stem.get(stem, ()):
                    if phrase in seen:
                        continue
                    seen.add(phrase)
                    n = len(phrase)
                    if i + n <= len(words) and all(same(words[i + k], phrase[k]) for k in range(n)):
                        out.append((i, i + n, phrase))
        return out


def form_in(words: Sequence[str], form: Tuple[str, ...], inflection: Inflection,
            gap: int = 2, content: int = 4) -> bool:
    """True when an approved form occurs in ``words`` (case-folded).

    Only the content words of the form are required (words of at least
    ``content`` letters; all words when none is that long), in order, with
    at most ``gap`` other words between two of them, so that a target text
    may insert an adjective or contract a preposition with an article.
    """
    need = [w for w in form if len(w) >= content] or list(form)
    same = inflection.same
    first, rest = need[0], need[1:]
    for i, w in enumerate(words):
        if not same(w, first):
            continue
        pos, ok = i, True
        for nxt in rest:
            for j in range(pos + 1, min(len(words), pos + gap + 2)):
                if same(words[j], nxt):
                    pos = j
                    break
            else:
                ok = False
                break
        if ok:
            return True
    return False


def longest_first(found: List[Tuple[int, int, Tuple[str, ...]]],
                  words: Optional[Sequence[str]] = None) -> List[Tuple[int, int, Tuple[str, ...]]]:
    """Keep non-overlapping occurrences, longer phrases first (then leftmost).

    Between phrases matching the same words, one equal to the text (when
    ``words`` is given) wins over an inflected one, then the first in order.
    """
    taken: Set[int] = set()
    out = []

    def key(f):
        exact = words is not None and tuple(words[f[0]:f[1]]) == f[2]
        return (-(f[1] - f[0]), f[0], not exact, f[2])

    for start, end, phrase in sorted(found, key=key):
        if any(i in taken for i in range(start, end)):
            continue
        taken.update(range(start, end))
        out.append((start, end, phrase))
    return sorted(out)
