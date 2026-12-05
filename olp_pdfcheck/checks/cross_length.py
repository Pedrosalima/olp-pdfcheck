"""Size checks on the aligned pair: paragraphs and blocks that are too short
or too long, paragraphs without a counterpart, and sentence counts.

All sizes are *prose letters* (letters minus letters set as mathematics,
see :mod:`olp_pdfcheck.prose`).  The expected target/source ratio and its
spread are fitted on the pair itself (:class:`~olp_pdfcheck.prose.SizeModel`),
so nothing depends on the language.

A size difference is reported only when it does not cancel out among
neighbouring blocks: the text of tables, diagrams, derivation trees and
wrapped figures can land in different paragraphs or adjacent blocks in two
typesettings, which moves letters around without adding or removing any.
"""

from __future__ import annotations

import math
from typing import Dict, List, Optional, Sequence, Tuple

from . import EXCERPT_MAX, check
from .. import prose

# ---------------------------------------------------------------------------
# shared measurements (cached on the alignment object)
# ---------------------------------------------------------------------------


def bibliography_paragraph_kinds(profile) -> set:
    """Paragraph kinds opened by citation destinations (bibliography entries)."""
    kinds = profile.get("paragraph_dest_kinds", {})
    cite = profile.get("citation_dest_kind")
    return {kinds[cite]} if cite in kinds else set()


class _Sizes:
    """Prose sizes of every matched block pair and of its paragraph groups."""

    def __init__(self, ctx):
        floats = {k for k, style in ctx.profile.get("kind_styles", {}).items() if style == "float"}
        self.src_sizer = prose.ProseSizer(ctx.src)
        self.tgt_sizer = prose.ProseSizer(ctx.tgt)
        self.skip_kinds = bibliography_paragraph_kinds(ctx.profile)
        self.pairs = [p for p in ctx.alignment.matched() if p.src.kind != "front"]
        self.text_pairs = [p for p in self.pairs if p.kind not in floats
                           and p.src.paragraphs and p.tgt.paragraphs
                           and not prose.is_bibliography(p.src, self.skip_kinds)]
        self.block_size: Dict[int, Tuple[int, int]] = {}
        for p in self.pairs:
            self.block_size[p.index] = (sum(self.src_sizer.block(p.src)), sum(self.tgt_sizer.block(p.tgt)))
        min_size = ctx.threshold("length_model_min_letters", 20)
        units = []
        for p in self.text_pairs:
            for s_idx, t_idx in p.paragraphs:
                if s_idx and t_idx and not self.skipped(p, s_idx, t_idx):
                    units.append(self.group_size(p, s_idx, t_idx))
        self.para_model = prose.SizeModel.fit(units, min_size)
        self.block_model = prose.SizeModel.fit([self.block_size[p.index] for p in self.text_pairs], min_size)
        # neighbours in alignment order (all matched pairs, floats included)
        self.position = {p.index: k for k, p in enumerate(self.pairs)}

    def skipped(self, pair, s_idx: Sequence[int], t_idx: Sequence[int]) -> bool:
        """Paragraph groups not compared (bibliography entries: not translated)."""
        return any(pair.src.paragraphs[i].kind in self.skip_kinds for i in s_idx) or \
            any(pair.tgt.paragraphs[j].kind in self.skip_kinds for j in t_idx)

    def comparable(self, pair, s_idx: Sequence[int], t_idx: Sequence[int]) -> bool:
        """Both sides carry the same displayed and set-off material.

        When the number of display lines differs, or the number of set-off
        lines (tables, derivations, diagrams) differs by more than one, one
        typesetting has placed that material in another paragraph or block,
        and the prose sizes cannot be compared.
        """
        if _displays(pair.src, s_idx) != _displays(pair.tgt, t_idx):
            return False
        so = self.src_sizer.set_off_lines(pair.src)
        to = self.tgt_sizer.set_off_lines(pair.tgt)
        return abs(sum(so[i] for i in s_idx) - sum(to[j] for j in t_idx)) <= 1

    def group_size(self, pair, s_idx: Sequence[int], t_idx: Sequence[int]) -> Tuple[int, int]:
        ss, tt = self.src_sizer.block(pair.src), self.tgt_sizer.block(pair.tgt)
        return sum(ss[i] for i in s_idx), sum(tt[j] for j in t_idx)

    def excess(self, s: int, t: int, model: Optional[prose.SizeModel] = None) -> float:
        """Target letters beyond the expected size (negative: missing)."""
        return t - (model or self.para_model).expected(s)

    def window_excess(self, pair, radius: int) -> float:
        """Excess over the block pair and ``radius`` neighbours on each side."""
        k = self.position[pair.index]
        total = 0.0
        for q in self.pairs[max(0, k - radius): k + radius + 1]:
            s, t = self.block_size[q.index]
            total += self.excess(s, t, self.block_model)
        return total


def sizes(ctx) -> _Sizes:
    cache = getattr(ctx.alignment, "_prose_sizes", None)
    if cache is None:
        cache = _Sizes(ctx)
        try:
            ctx.alignment._prose_sizes = cache
        except AttributeError:
            pass
    return cache


def _confirmed(sz: _Sizes, pair, excess: float, radius: int, share: float) -> bool:
    """The excess shows in the block itself and is not cancelled out by its neighbours.

    A ``share`` of 0 disables the test.
    """
    if share <= 0:
        return True
    for r in sorted({0, radius}):
        window = sz.window_excess(pair, r)
        if window * excess <= 0 or abs(window) < share * abs(excess):
            return False
    return True


def _texts(pair, s_idx: Sequence[int], t_idx: Sequence[int]) -> Tuple[str, str]:
    return (" ".join(pair.src.paragraphs[i].text for i in s_idx),
            " ".join(pair.tgt.paragraphs[j].text for j in t_idx))


def _para_anchor(pair, s_idx: Sequence[int], t_idx: Sequence[int]) -> str:
    def nums(idx):
        return "+".join(str(i + 1) for i in idx) or "-"
    return f"{pair.src.ref} \u00b6{nums(s_idx)}/{nums(t_idx)}"


def _page(block, idx: Sequence[int]) -> Optional[int]:
    return block.paragraphs[idx[0]].page if idx else block.page_first


# ---------------------------------------------------------------------------
# length-outlier
# ---------------------------------------------------------------------------


def length_outliers(ctx) -> List[Tuple[str, object, Sequence[int], Sequence[int], int, int, float, float, str]]:
    """Outliers as tuples (direction, pair, s_idx, t_idx, s, t, z, excess, level)."""
    sz = sizes(ctx)
    k_short = float(ctx.threshold("length_z_short", 4.0))
    k_long = float(ctx.threshold("length_z_long", 4.5))
    min_size = int(ctx.threshold("length_min_letters", 30))
    min_excess = float(ctx.threshold("length_min_excess_letters", 40))
    radius = int(ctx.threshold("length_confirm_radius", 1))
    share = float(ctx.threshold("length_confirm_share", 0.5))
    cache = getattr(sz, "outliers", None)
    if cache is not None:
        return cache
    out = []
    for pair in sz.text_pairs:
        flagged = False
        for s_idx, t_idx in pair.paragraphs:
            if not (s_idx and t_idx) or sz.skipped(pair, s_idx, t_idx):
                continue
            if not sz.comparable(pair, s_idx, t_idx):
                continue
            s, t = sz.group_size(pair, s_idx, t_idx)
            if max(s, t) < min_size:
                continue
            z = sz.para_model.z(s, t)
            exc = sz.excess(s, t)
            if -k_short < z < k_long or abs(exc) < min_excess:
                continue
            if not _confirmed(sz, pair, exc, radius, share):
                continue
            out.append(("long" if z > 0 else "short", pair, s_idx, t_idx, s, t, z, exc, "paragraph"))
            flagged = True
        if flagged:
            continue
        s_all = list(range(len(pair.src.paragraphs)))
        t_all = list(range(len(pair.tgt.paragraphs)))
        s, t = sz.block_size[pair.index]
        if max(s, t) < min_size or not sz.comparable(pair, s_all, t_all):
            continue
        z = sz.block_model.z(s, t)
        exc = sz.excess(s, t, sz.block_model)
        if -k_short < z < k_long or abs(exc) < min_excess or not _confirmed(sz, pair, exc, radius, share):
            continue
        out.append(("long" if z > 0 else "short", pair, s_all, t_all, s, t, z, exc, "block"))
    sz.outliers = out
    return out


def _displays(block, idx: Sequence[int]) -> int:
    """Displayed lines (formulas, tables, derivations) in the given paragraphs.

    When the two sides differ, displayed material has been placed in
    another paragraph or block by one typesetting, and the size of the
    prose cannot be compared.
    """
    return sum(block.paragraphs[i].n_display for i in idx)


@check("length-outlier", analysis="B", scope="pair",
       types=["length-outlier-short", "length-outlier-long"])
def length_outlier(ctx):
    """Aligned paragraphs (or blocks) whose prose size ratio is far from the pair's."""
    sz = sizes(ctx)
    ratio = math.exp(sz.para_model.center)
    rules_s, rules_t = sentence_rules(ctx.src), sentence_rules(ctx.tgt)
    for direction, pair, s_idx, t_idx, s, t, z, exc, level in length_outliers(ctx):
        ts, tt = _texts(pair, s_idx, t_idx)
        if len(ts) > EXCERPT_MAX or len(tt) > EXCERPT_MAX:
            ts, tt = prose.largest_difference(ts, tt, ratio, rules_s, rules_t)
        model = sz.para_model if level == "paragraph" else sz.block_model
        anchor = _para_anchor(pair, s_idx, t_idx) if level == "paragraph" else pair.src.ref
        yield ctx.finding(
            f"length-outlier-{direction}", pair=pair, anchor=anchor,
            page_source=_page(pair.src, s_idx), page_target=_page(pair.tgt, t_idx),
            text_source=ts, text_target=tt,
            detail=f"level={level} letters={s}/{t} expected={model.expected(s):.0f} "
                   f"excess={exc:+.0f} z={z:+.1f}")


# ---------------------------------------------------------------------------
# paragraph-count-diff
# ---------------------------------------------------------------------------


@check("paragraph-count-diff", analysis="B", scope="pair",
       types=["paragraph-missing", "paragraph-extra", "paragraph-merged", "paragraph-split"])
def paragraph_count_diff(ctx):
    """Blocks with a different number of paragraphs: unpaired or merged paragraphs.

    A paragraph left without a counterpart (1-0 or 0-1) is reported when
    the size of the block (and its neighbours) confirms that its text is
    missing or extra; otherwise the difference is a segmentation effect
    and is not reported.  Merges (2-1, 1-2) whose sizes agree are reported
    with the merge direction (low: often a paragraph break that one side
    does not show, or that the reader cannot see in the extracted text).
    """
    sz = sizes(ctx)
    radius = int(ctx.threshold("length_confirm_radius", 1))
    share = float(ctx.threshold("paragraph_confirm_share", 0.5))
    min_size = int(ctx.threshold("paragraph_min_letters", 20))
    report_merges = bool(ctx.threshold("paragraph_report_merges", 0))
    merge_z = float(ctx.threshold("paragraph_merge_max_z", 3.0))
    ratio = math.exp(sz.para_model.center)
    for pair in sz.text_pairs:
        if len(pair.src.paragraphs) == len(pair.tgt.paragraphs):
            continue
        for g, (s_idx, t_idx) in enumerate(pair.paragraphs):
            if sz.skipped(pair, s_idx, t_idx):
                continue
            ts, tt = _texts(pair, s_idx, t_idx)
            if s_idx and t_idx:
                if len(s_idx) == len(t_idx):
                    continue
                if not report_merges:
                    continue
                s, t = sz.group_size(pair, s_idx, t_idx)
                if max(s, t) < min_size or not sz.comparable(pair, s_idx, t_idx) \
                        or abs(sz.para_model.z(s, t)) > merge_z:
                    continue
                kind = "paragraph-merged" if len(s_idx) > len(t_idx) else "paragraph-split"
                yield ctx.finding(kind, pair=pair, anchor=_para_anchor(pair, s_idx, t_idx),
                                  page_source=_page(pair.src, s_idx), page_target=_page(pair.tgt, t_idx),
                                  text_source=ts, text_target=tt,
                                  detail=f"paragraphs={len(s_idx)}/{len(t_idx)} letters={s}/{t}")
                continue
            s, t = sz.group_size(pair, s_idx, t_idx)
            size = s * ratio if s_idx else t  # in target letters
            if size < min_size:
                continue
            exc = -size if s_idx else size
            if _set_off_share(sz, pair, s_idx, t_idx) >= 0.5 or _absorbed(sz, pair, g, merge_z):
                continue
            if not _confirmed(sz, pair, exc, radius, share):
                continue
            kind = "paragraph-missing" if s_idx else "paragraph-extra"
            yield ctx.finding(kind, pair=pair, anchor=_para_anchor(pair, s_idx, t_idx),
                              page_source=_page(pair.src, s_idx), page_target=_page(pair.tgt, t_idx),
                              text_source=ts, text_target=tt,
                              detail=f"paragraphs={len(pair.src.paragraphs)}/{len(pair.tgt.paragraphs)} "
                                     f"letters={s}/{t} block_excess={sz.window_excess(pair, 0):+.0f}")


def _set_off_share(sz: _Sizes, pair, s_idx: Sequence[int], t_idx: Sequence[int]) -> float:
    """Share of display or set-off lines in the given paragraphs (one side is empty)."""
    block, idx, sizer = (pair.src, s_idx, sz.src_sizer) if s_idx else (pair.tgt, t_idx, sz.tgt_sizer)
    lines = sum(block.paragraphs[i].n_lines for i in idx) or 1
    off = sizer.set_off_lines(block)
    return max(sum(block.paragraphs[i].n_display for i in idx), sum(off[i] for i in idx)) / lines


def _absorbed(sz: _Sizes, pair, g: int, max_z: float) -> bool:
    """An unpaired paragraph that a neighbouring group is missing.

    When the neighbouring group's sizes disagree and adding the unpaired
    paragraph to it makes them agree, one side has merely split or joined
    paragraphs differently (a segmentation effect).
    """
    s_idx, t_idx = pair.paragraphs[g]
    for h in (g - 1, g + 1):
        if not 0 <= h < len(pair.paragraphs):
            continue
        ns, nt = pair.paragraphs[h]
        if not (ns and nt):
            continue
        s, t = sz.group_size(pair, ns, nt)
        cs, ct = sz.group_size(pair, list(ns) + list(s_idx), list(nt) + list(t_idx))
        if abs(sz.para_model.z(cs, ct)) <= max_z < abs(sz.para_model.z(s, t)):
            return True
    return False


# ---------------------------------------------------------------------------
# sentence-count-diff
# ---------------------------------------------------------------------------


def sentence_rules(doc) -> Tuple[set, str]:
    """(abbreviations, one-letter words) used to split the sentences of ``doc``.

    Abbreviations come from the language file (``abbreviations``) and from
    the document itself; one-letter words from the layout analysis.
    """
    cache = getattr(doc, "_sentence_rules", None)
    if cache is None:
        texts = (p.text for b in doc.blocks for p in b.paragraphs)
        abbr = prose.learn_abbreviations(texts, (getattr(doc, "lang", None) or {}).get("abbreviations", []))
        one_letter = (getattr(doc, "layout", None) or {}).get("one_letter_words", "")
        cache = (abbr, one_letter)
        try:
            doc._sentence_rules = cache
        except AttributeError:
            pass
    return cache


@check("sentence-count-diff", analysis="B", scope="pair", types=["sentence-count-diff"])
def sentence_count_diff(ctx):
    """Aligned paragraphs with a different number of sentences and a size deviation in the same direction.

    Translators join and split sentences, so a different count alone says
    little; it is reported only together with a size deviation of at
    least ``sentence_z`` model deviations in the same direction (the
    paragraphs already reported by length-outlier are left out).
    """
    sz = sizes(ctx)
    k = float(ctx.threshold("sentence_z", 2.5))
    radius = int(ctx.threshold("length_confirm_radius", 1))
    share = float(ctx.threshold("length_confirm_share", 0.5))
    min_size = int(ctx.threshold("length_min_letters", 30))
    min_excess = float(ctx.threshold("sentence_min_excess_letters", 25))
    rules_s, rules_t = sentence_rules(ctx.src), sentence_rules(ctx.tgt)
    done = {(id(o[1]), tuple(o[2]), tuple(o[3])) for o in length_outliers(ctx)}
    done_blocks = {id(o[1]) for o in length_outliers(ctx) if o[8] == "block"}
    for pair in sz.text_pairs:
        if id(pair) in done_blocks:
            continue
        for s_idx, t_idx in pair.paragraphs:
            if len(s_idx) != 1 or len(t_idx) != 1 or sz.skipped(pair, s_idx, t_idx) \
                    or (id(pair), tuple(s_idx), tuple(t_idx)) in done:
                continue
            s, t = sz.group_size(pair, s_idx, t_idx)
            if max(s, t) < min_size or not sz.comparable(pair, s_idx, t_idx):
                continue
            ts, tt = _texts(pair, s_idx, t_idx)
            ns = len(prose.sentence_bounds(ts, *rules_s))
            nt = len(prose.sentence_bounds(tt, *rules_t))
            if ns == nt:
                continue
            z = sz.para_model.z(s, t)
            exc = sz.excess(s, t)
            if (nt - ns) * z <= 0 or abs(z) < k or abs(exc) < min_excess:
                continue
            if not _confirmed(sz, pair, exc, radius, share):
                continue
            if len(ts) > EXCERPT_MAX or len(tt) > EXCERPT_MAX:
                ts, tt = prose.largest_difference(ts, tt, math.exp(sz.para_model.center), rules_s, rules_t)
            yield ctx.finding("sentence-count-diff", pair=pair, anchor=_para_anchor(pair, s_idx, t_idx),
                              page_source=_page(pair.src, s_idx), page_target=_page(pair.tgt, t_idx),
                              text_source=ts, text_target=tt,
                              detail=f"sentences={ns}/{nt} letters={s}/{t} z={z:+.1f}")
