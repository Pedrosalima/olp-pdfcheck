"""Propose a language file for the target PDF from what it prints.

The source PDF and its language file are aligned with the target PDF (whose
language is not known yet).  Then

* for every anchor kind, the label words printed in the target headings are
  counted, and so are the words printed inside cross-reference links to
  that kind (which give plural and abbreviated forms);
* for every entry of the source language's ``words``, the titles printed at
  the same place in the target are counted;
* the footer label is the first word of the running footers;
* the translator-note marker is a short bracketed text that recurs in the
  target footnotes and never occurs in the source footnotes.

The result is a starting point to be reviewed by a person.
"""

from __future__ import annotations

import re
from collections import Counter, OrderedDict
from typing import Any, Dict, List

from .align import align_documents
from .extract import dest_kind
from .segment import Document

_PAREN_RE = re.compile(r"\([^()]{1,24}\)|\[[^\[\]]{1,24}\]")
_FOOTER_TOKEN_RE = re.compile(r"[^\W\d_]{2,}")
_XREF_WORD_RE = re.compile(r"^([^\W\d_]{2,}\.?)\s+\S*\d")


def _ranked(counter: Counter, min_share: float = 0.05) -> List[str]:
    total = sum(counter.values())
    return [w for w, n in sorted(counter.items(), key=lambda kv: (-kv[1], kv[0])) if total and n / total >= min_share]


def xref_words(doc: Document, min_count: int = 2) -> Dict[str, Counter]:
    """Words that open the text of cross-reference links, by target kind."""
    out: Dict[str, Counter] = {}
    skip = set(doc.profile["ignored_dest_kinds"]) - {doc.profile["equation_dest_kind"]}
    for link in doc.links:
        target = link.get("target")
        match = _XREF_WORD_RE.match(link.get("text", ""))
        # a word starting in lower case is the tail of a link broken by hyphenation
        if not target or not match or not match.group(1)[0].isupper():
            continue
        kind = dest_kind(target)
        if kind not in skip:
            out.setdefault(kind, Counter())[match.group(1)] += 1
    return {k: Counter({w: n for w, n in c.items() if n >= min_count}) for k, c in out.items()}


def learn_labels(src: Document, tgt: Document) -> Dict[str, Any]:
    """Return a proposed language file (as a dict) for the target document."""
    alignment = align_documents(src, tgt)
    heading: Dict[str, Counter] = {}
    for pair in alignment.matched():
        if pair.src.kind == "front" or not pair.tgt.label:
            continue
        if pair.src.kind in src.profile["label_free_kinds"]:
            continue
        heading.setdefault(pair.src.kind, Counter())[pair.tgt.label] += 1
    xref = xref_words(tgt)
    labels: Dict[str, List[str]] = {}
    for kind in sorted(set(heading) | set(xref)):
        ranked = _ranked(heading.get(kind, Counter()))
        for word, _ in sorted(xref.get(kind, Counter()).items(), key=lambda kv: (-kv[1], kv[0])):
            if word not in ranked:
                ranked.append(word)
        if ranked:
            labels[kind] = ranked

    words: Dict[str, Counter] = {}
    for key, src_words in src.lang.get("words", {}).items():
        wanted = {w.casefold() for w in src_words}
        for pair in alignment.matched():
            title = (pair.src.title or pair.src.label or "")
            if title.casefold() in wanted:
                value = pair.tgt.title or pair.tgt.label
                if value:
                    words.setdefault(key, Counter())[value] += 1

    footer = Counter()
    for page in tgt.pages:
        for line in page["lines"]:
            if line["role"] == "footer":
                tokens = _FOOTER_TOKEN_RE.findall(line["text"])
                if tokens:
                    footer[tokens[0]] += 1

    src_marks = Counter()
    for note in src.footnotes:
        src_marks.update(set(_PAREN_RE.findall(note.text)))
    tgt_marks = Counter()
    for note in tgt.footnotes:
        tgt_marks.update(set(_PAREN_RE.findall(note.text)))
    markers = [m for m, n in sorted(tgt_marks.items(), key=lambda kv: (-kv[1], kv[0])) if n >= 2 and m not in src_marks]

    proposal: Dict[str, Any] = OrderedDict()
    proposal["_comment"] = ("Proposed by learn-labels from the printed text. Review every entry: "
                            "add plural forms and any other words the checks should accept.")
    proposal["code"] = "und"
    proposal["name"] = ""
    proposal["labels"] = OrderedDict(sorted(labels.items()))
    proposal["_labels_in_headings"] = OrderedDict((k, dict(sorted(c.items()))) for k, c in sorted(heading.items()))
    proposal["_labels_in_links"] = OrderedDict((k, dict(sorted(c.items()))) for k, c in sorted(xref.items()) if c)
    proposal["words"] = OrderedDict((k, _ranked(c)) for k, c in sorted(words.items()))
    proposal["translator_note_markers"] = markers[:1]
    proposal["_translator_note_candidates"] = markers[:10]
    proposal["footer_labels"] = _ranked(footer, 0.2)
    proposal["residue_words"] = []
    return proposal
