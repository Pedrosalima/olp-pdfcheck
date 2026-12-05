"""Links of aligned blocks: cross-references, citations, URIs and reference labels.

The link targets do not depend on the language, so an aligned block should
link to the same things on both sides:

``xref-diff``
    the multiset of cross-reference targets (``thm:4.12``, ``equation:4.2``,
    list items) differs.  Links to pages are compared by presence only (a
    block refers to a page or not), because one reference may be printed
    as one or two page links.
``citation-diff``
    the multiset of cited keys (``cite:key``) differs.
``url-diff``
    the multiset of URI links differs.
``xref-label-mismatch``
    the word printed with a cross-reference (inside the link or just
    before it) is a label of another kind in the language file, e.g.
    "Lemma 3.4" linking to a theorem.  Words that are no label at all
    ("in 3.4", "by (2)") are not reported.

Targets that moved to a nearby block (floats, boxes, page breaks) are not
reported, as for the other signatures.  Links to missing destinations are
the business of the single-document checks.
"""

from __future__ import annotations

from collections import Counter
from typing import Dict, List, Optional, Tuple

import re

from .. import linksig, pairsig
from . import _pairutil as pu
from . import check


def _family(token: str, page_kind: str) -> Optional[str]:
    if token.startswith("missing:"):
        return None
    if token.startswith("uri:"):
        return "url"
    if token.startswith("cite:"):
        return "cite"
    if token == page_kind or token.startswith(page_kind + ":"):
        return "page"
    return "xref"


def _split(items, page_kind: str) -> Dict[str, list]:
    out: Dict[str, list] = {"xref": [], "cite": [], "url": []}
    page_seen = False
    for it in items:
        fam = _family(it.value, page_kind)
        if fam is None:
            continue
        if fam == "page":
            if not page_seen:  # presence only
                page_seen = True
                out["xref"].append(linksig.LinkItem(page_kind, it.para, it.line, it.frag))
            continue
        out[fam].append(it)
    return out


def _pairs_items(ctx) -> Tuple[list, Dict[str, list]]:
    cached = getattr(ctx, "_link_items", None)
    if cached is not None:
        return cached
    page_kind = ctx.profile.get("page_dest_kind", "page")
    ls = linksig.doc_links(ctx.src)
    lt = linksig.doc_links(ctx.tgt)
    pairs = list(ctx.alignment.matched())
    by_family: Dict[str, list] = {"xref": [], "cite": [], "url": []}
    for p in pairs:
        a = _split(ls.get(p.src.id, []), page_kind)
        b = _split(lt.get(p.tgt.id, []), page_kind)
        for fam in by_family:
            by_family[fam].append((a[fam], b[fam]))
    ctx._link_items = (pairs, by_family)
    return ctx._link_items


def _diff(ctx, family: str, ftype: str):
    pairs, by_family = _pairs_items(ctx)
    items = by_family[family]
    res = pu.residues(items)
    moved = pu.displaced(res, int(ctx.threshold("link_displaced_window", 8)), long_len=1)
    for pair, (a, b), (only_s, only_t), (ms, mt) in zip(pairs, items, res, moved):
        only_s = only_s - ms
        only_t = only_t - mt
        if not only_s and not only_t:
            continue
        removed = pu.leftover(a, only_s, b)
        added = pu.leftover(b, only_t, a)
        ts, tt, ps, pt = pu.excerpts(ctx, pair, removed, added, a, b)
        yield ctx.finding(ftype, pair=pair, page_source=ps, page_target=pt,
                          text_source=ts, text_target=tt, detail=pu.counter_detail(removed, added))


@check("xref-diff", analysis="B", scope="pair", types=["xref-diff"])
def xref_diff(ctx):
    """The cross-reference targets of an aligned block differ."""
    if not pu.extracted(ctx):
        return
    yield from _diff(ctx, "xref", "xref-diff")


@check("citation-diff", analysis="B", scope="pair", types=["citation-diff"])
def citation_diff(ctx):
    """The citations of an aligned block differ."""
    if not pu.extracted(ctx):
        return
    yield from _diff(ctx, "cite", "citation-diff")


@check("url-diff", analysis="B", scope="pair", types=["url-diff"])
def url_diff(ctx):
    """The URI links of an aligned block differ."""
    if not pu.extracted(ctx):
        return
    yield from _diff(ctx, "url", "url-diff")


_LABELLED_RE = re.compile(r"([^\W\d_][^\W\d_.]*\.?)\s*\(?\d")


def _label_words(lang) -> Dict[str, set]:
    """Language label words (case-folded) -> kinds they may label."""
    out: Dict[str, set] = {}
    for kind, words in (lang.get("labels") or {}).items():
        for w in words:
            if w:
                out.setdefault(w.casefold(), set()).add(kind)
    return out


def label_issue(link, words: Dict[str, set]) -> Optional[str]:
    """The printed label word of a cross-reference if it labels another kind, else None."""
    if ":" not in link.value:
        return None
    kind = link.value.split(":", 1)[0]
    if not any(kind in kinds for kinds in words.values()):
        return None  # the language file has no label for this kind
    inner = link.inner.strip()
    head = _LABELLED_RE.match(inner)
    if head:
        word = head.group(1)            # "Theorem 4.12" printed inside the link
    elif inner[:1].isdigit() or inner[:1] == "(":
        word = link.before              # "Theorem" printed before "4.12"
    else:
        return None                     # a title ("4.11 Examples of ...") or free text
    kinds = words.get(word.casefold()) if word else None
    if not kinds or kind in kinds:
        return None
    return word


@check("xref-label-mismatch", analysis="B", scope="pair", types=["xref-label-mismatch"])
def xref_label_mismatch(ctx):
    """The word printed with a cross-reference is the label of another kind of block."""
    if not pu.extracted(ctx):
        return
    pairs, by_family = _pairs_items(ctx)
    words = {"src": _label_words(ctx.src.lang), "tgt": _label_words(ctx.tgt.lang)}
    for pair, (a, b) in zip(pairs, by_family["xref"]):
        if pairsig.is_contents(ctx.src, pair.src):
            continue  # entries of the table of contents carry titles, not labels
        for side, doc, block, items in (("src", ctx.src, pair.src, a), ("tgt", ctx.tgt, pair.tgt, b)):
            for link in items:
                word = label_issue(link, words[side])
                if word is None:
                    continue
                text = pu.item_excerpt(doc, block, link)
                page = doc.lines[link.line]["page"]
                kwargs = {"text_source": text, "page_source": page} if side == "src" else \
                         {"text_target": text, "page_target": page}
                yield ctx.finding("xref-label-mismatch", pair=pair, scope="source" if side == "src" else "target",
                                  detail=f"{side} word={word} link={link.inner!r} target={link.value}", **kwargs)
