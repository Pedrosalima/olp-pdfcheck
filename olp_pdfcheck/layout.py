"""Page layout: font classes, lines and line roles.

Input is the raw layer from :mod:`olp_pdfcheck.extract`; output adds to it

* a class for every font (``text``, ``math`` or ``other``);
* a ``math`` flag for every fragment (italic text fonts are ambiguous and
  are decided fragment by fragment);
* the lines of every page (fragments grouped by baseline), each with a role:
  ``header``, ``footer``, ``footnote`` or ``body``;
* for every link, the text covered by its rectangle.

The running header and footer are found by geometry (recurrent vertical
positions separated from the text block by a gap), never by their text.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter, defaultdict
from typing import Any, Dict, List, Optional, Tuple

from .extract import BOLD, ITALIC

#: Extra fragment flag bits set here.
MATH = 4
SMALL = 8  # noticeably smaller than the body size (scripts, footnote marks)

# Fragment slots.
F_LEFT, F_TOP, F_WIDTH, F_HEIGHT, F_FONT, F_FLAGS, F_TEXT = range(7)

_WORD_RE = re.compile(r"[^\W\d_]{3,}")
_LETTER_RUN_RE = re.compile(r"[^\W\d_]+")
#: A single letter with white space (or the start of the text) before it and white space after it.
_LONE_LETTER_RE = re.compile(r"(?:(?<=\s)|^)([^\W\d_])(?=\s)")
_ITALIC_NAME_RE = re.compile(r"ital|oblique", re.I)
_BOLD_NAME_RE = re.compile(r"bold|heavy|black|demi", re.I)
#: Abbreviated style words in the part after the last hyphen ("Foo-Ita", "Foo-BolIta").
_ITALIC_ABBR_RE = re.compile(r"(?:^|[a-z])(?:Ita|It|Obl)(?![a-z])")
_BOLD_ABBR_RE = re.compile(r"^(?:Bol|Bd|SB|Sb)(?![a-z])")


def font_is_italic(base: str) -> bool:
    """Tell from a font name whether the font is italic or oblique."""
    style = base.rsplit("-", 1)[-1] if "-" in base else ""
    return bool(_ITALIC_NAME_RE.search(base) or _ITALIC_ABBR_RE.search(style))


def font_is_bold(base: str) -> bool:
    """Tell from a font name whether the font is bold (or heavier)."""
    style = base.rsplit("-", 1)[-1] if "-" in base else ""
    return bool(_BOLD_NAME_RE.search(base) or _BOLD_ABBR_RE.search(style))
#: Opening quotation marks: an italic letter right after one is a quoted word, not math.
_OPEN_QUOTES = set("\u201c\u2018\u00ab\u201e\u201a\"'")


# ---------------------------------------------------------------------------
# fonts
# ---------------------------------------------------------------------------


def classify_fonts(raw: Dict[str, Any], profile: Dict[str, Any]) -> Dict[int, Dict[str, Any]]:
    """Classify every font id as ``text``, ``math`` or ``other``.

    A font family is ``text`` when at least ``wordy_fraction`` of the
    characters of its fragments with letters occur in fragments that
    contain a run of three or more letters; otherwise it is ``math`` when
    it has letters or symbols, and
    ``other`` when it is (almost) unused.  Profile entries
    ``font_classes`` (list of ``[regex, class]``) override the result.
    """
    layout_cfg = profile.get("layout", {})
    wordy_min = float(layout_cfg.get("wordy_fraction", 0.5))
    italic_min_letters = float(layout_cfg.get("wordy_italic_min_letters", 200))
    italic_min_share = float(layout_cfg.get("wordy_italic_min_share", 0.1))
    overrides = [(re.compile(p), c) for p, c in profile.get("font_classes", [])]
    by_id = {f["id"]: f for f in raw["fonts"]}
    chars = Counter()
    lettered = Counter()
    wordy = Counter()
    word_letters = Counter()
    for page in raw["pages"]:
        for frag in page["frags"]:
            font = by_id.get(frag[F_FONT])
            if font is None:
                continue
            n = len(frag[F_TEXT].strip())
            chars[font["base"]] += n
            # fragments without letters (page numbers) do not tell text from math
            if any(ch.isalpha() for ch in frag[F_TEXT]):
                lettered[font["base"]] += n
            if _WORD_RE.search(frag[F_TEXT]):
                wordy[font["base"]] += n
                word_letters[font["base"]] += sum(len(w) for w in _WORD_RE.findall(frag[F_TEXT]))
    family_class = {}
    for base, n in chars.items():
        if n == 0:
            family_class[base] = "other"
        elif lettered[base] and wordy[base] / lettered[base] >= wordy_min:
            family_class[base] = "text"
        elif (font_is_italic(base) and word_letters[base] >= italic_min_letters
              and word_letters[base] >= italic_min_share * n):
            # the italic of the text font, also used for math letters: the
            # single letters outweigh the words, but the words are many
            # (statements, emphasis); italic text is decided fragment by
            # fragment (see mark_math)
            family_class[base] = "text"
        else:
            family_class[base] = "math"
    out = {}
    for fid, font in by_id.items():
        cls = family_class.get(font["base"], "other")
        for pattern, forced in overrides:
            if pattern.search(font["base"]):
                cls = forced
                break
        out[fid] = {
            "id": fid,
            "base": font["base"],
            "size": font["size"],
            "color": font["color"],
            "class": cls,
            "italic": font_is_italic(font["base"]),
            "bold": font_is_bold(font["base"]),
            "family_chars": chars.get(font["base"], 0),
        }
    return out


def body_font_size(raw: Dict[str, Any], fonts: Dict[int, Dict[str, Any]]) -> float:
    """Return the most common text-font size, weighted by characters."""
    sizes = Counter()
    for page in raw["pages"]:
        for frag in page["frags"]:
            font = fonts.get(frag[F_FONT])
            if font and font["class"] == "text":
                sizes[font["size"]] += len(frag[F_TEXT])
    if not sizes:
        return 10.0
    return max(sizes.items(), key=lambda kv: (kv[1], kv[0]))[0]


def _is_italic(frag: list, fonts: Dict[int, Dict[str, Any]]) -> bool:
    font = fonts.get(frag[F_FONT])
    return bool(frag[F_FLAGS] & ITALIC) or bool(font and font["italic"])


def mark_math(line_frags: List[list], fonts: Dict[int, Dict[str, Any]], body_size: float,
              word_letters: frozenset = frozenset()) -> None:
    """Set the MATH and SMALL flags on the fragments of one line (in place).

    Fragments in a math font are math.  A fragment in an italic text font
    is math when it has at most one letter in a row (``f``, ``n``), or when
    it has at most three letters and touches a math fragment.  Longer
    italic fragments are emphasis.
    """
    small_limit = body_size * 0.85
    for frag in line_frags:
        font = fonts.get(frag[F_FONT])
        flags = frag[F_FLAGS] & (BOLD | ITALIC)
        if font and font["size"] < small_limit:
            flags |= SMALL
        if font and font["class"] == "math":
            flags |= MATH
        frag[F_FLAGS] = flags
    for i, frag in enumerate(line_frags):
        font = fonts.get(frag[F_FONT])
        if not font or font["class"] != "text" or not _is_italic(frag, fonts):
            continue
        runs = _LETTER_RUN_RE.findall(frag[F_TEXT])
        longest = max((len(r) for r in runs), default=0)
        letters = sum(len(r) for r in runs)
        if letters == 0:
            continue  # italic digits and punctuation belong to the text (math digits are upright)
        if longest <= 1 and letters <= 2:
            prev = line_frags[i - 1] if i else None
            if prev is not None and prev[F_TEXT].rstrip()[-1:] in _OPEN_QUOTES:
                continue  # a quoted letter
            if (letters == 1 and runs[0].casefold() in word_letters and _spaced(line_frags, i, fonts)
                    and _italic_context(line_frags, i, fonts)):
                continue  # a one-letter word inside an italic passage
            frag[F_FLAGS] |= MATH
            continue
        if letters <= 3:
            for j in (i - 1, i + 1):
                if 0 <= j < len(line_frags) and line_frags[j][F_FLAGS] & MATH and _glued(line_frags, i, j):
                    frag[F_FLAGS] |= MATH
                    break


def split_italic_words(frags: List[list], fonts: Dict[int, Dict[str, Any]]) -> List[list]:
    """Split italic text-font fragments into one fragment per word.

    In italic passages (theorem statements, emphasis) the math letters use
    the same font as the words around them, so the PDF text comes as one
    fragment ("Let A be a set").  Splitting it lets every word be classified
    on its own.  Widths are shared out in proportion to the characters.
    """
    out: List[list] = []
    for frag in frags:
        font = fonts.get(frag[F_FONT])
        text = frag[F_TEXT]
        if not font or font["class"] != "text" or not _is_italic(frag, fonts) or " " not in text.strip():
            out.append(frag)
            continue
        pieces = re.findall(r"\s*\S+\s*", text)
        total = len(text) or 1
        left = frag[F_LEFT]
        for piece in pieces:
            width = frag[F_WIDTH] * len(piece) / total
            out.append([round(left, 2), frag[F_TOP], round(width, 2), frag[F_HEIGHT], frag[F_FONT], frag[F_FLAGS], piece])
            left += width
    return out


def _italic_context(frags: List[list], i: int, fonts: Dict[int, Dict[str, Any]]) -> bool:
    """True when the nearest real word on either side of fragment i is italic.

    In upright text an italic letter is a variable; inside an italic passage
    (a theorem statement) it may be a one-letter word.
    """
    for rng in (range(i - 1, -1, -1), range(i + 1, len(frags))):
        for j in rng:
            if any(len(r) >= 2 for r in _LETTER_RUN_RE.findall(frags[j][F_TEXT])):
                font = fonts.get(frags[j][F_FONT])
                if font and font["class"] == "text" and _is_italic(frags[j], fonts):
                    return True
                break
    return False


def _gap(a: list, b: list) -> float:
    return b[F_LEFT] - (a[F_LEFT] + a[F_WIDTH])


def _glued(frags: List[list], i: int, j: int) -> bool:
    """True when fragment i touches fragment j (no space between them)."""
    frag = frags[i]
    if j < i:
        return not frag[F_TEXT][:1].isspace() and not frags[j][F_TEXT][-1:].isspace() and _gap(frags[j], frag) < 1.0
    return not frag[F_TEXT][-1:].isspace() and not frags[j][F_TEXT][:1].isspace() and _gap(frag, frags[j]) < 1.0


def _spaced(frags: List[list], i: int, fonts: Dict[int, Dict[str, Any]]) -> bool:
    """True when fragment i is set off by word spaces (or the line ends) on both sides."""
    frag = frags[i]
    font = fonts.get(frag[F_FONT])
    space = 0.15 * (font["size"] if font else 10.0)
    left = i == 0 or frag[F_TEXT][:1].isspace() or frags[i - 1][F_TEXT][-1:].isspace() or _gap(frags[i - 1], frag) > space
    right = (i == len(frags) - 1 or frag[F_TEXT][-1:].isspace() or frags[i + 1][F_TEXT][:1].isspace()
             or _gap(frag, frags[i + 1]) > space)
    return left and right


def one_letter_words(raw: Dict[str, Any], fonts: Dict[int, Dict[str, Any]], min_share: float = 0.001) -> frozenset:
    """Letters that the document uses as one-letter words in upright text.

    Measured on the document itself (no word list): a letter counts when it
    stands alone in upright text-font fragments at least ``min_share`` of
    the time (and at least 20 times).  An italic letter that is one of these
    and stands between word spaces is read as text, not as math.
    """
    single = Counter()
    total = 0
    for page in raw["pages"]:
        for frag in page["frags"]:
            font = fonts.get(frag[F_FONT])
            if not font or font["class"] != "text" or _is_italic(frag, fonts):
                continue
            text = frag[F_TEXT]
            total += len(_LETTER_RUN_RE.findall(text))
            # only letters standing between spaces ("i.e.", "Goedel's" do not count)
            for word in _LONE_LETTER_RE.findall(text):
                single[word.casefold()] += 1
    return frozenset(w for w, n in single.items() if n >= 20 and n >= min_share * total)


# ---------------------------------------------------------------------------
# lines
# ---------------------------------------------------------------------------


def group_lines(frags: List[list], body_size: float) -> List[List[list]]:
    """Group the fragments of a page into lines.

    Fragments are taken from top to bottom; a fragment joins the line whose
    vertical band contains its vertical centre.  Only fragments of ordinary
    height widen a band, so a tall delimiter does not swallow neighbouring
    lines.
    """
    tall = body_size * 1.6
    order = sorted(frags, key=lambda f: (f[F_TOP], f[F_LEFT]))
    bands: List[List[float]] = []  # [top, bottom]
    members: List[List[list]] = []
    for frag in order:
        top, height = frag[F_TOP], frag[F_HEIGHT]
        centre = top + height / 2.0
        best = -1
        best_dist = None
        for k in range(len(bands) - 1, max(-1, len(bands) - 8), -1):
            btop, bbot = bands[k]
            # tall words (display titles) share the top of their line
            if btop - 0.01 <= centre <= bbot + 0.01 or (height > tall and abs(top - btop) < 0.5):
                dist = abs(centre - (btop + bbot) / 2.0)
                if best_dist is None or dist < best_dist:
                    best, best_dist = k, dist
        if best < 0:
            # some glyphs (large operators) report a tiny height: give every
            # new line at least most of an ordinary line height
            bands.append([top, top + max(min(height, tall), body_size * 0.8)])
            members.append([frag])
            continue
        members[best].append(frag)
        if height <= tall:
            bands[best][0] = min(bands[best][0], top)
            bands[best][1] = max(bands[best][1], top + height)
    lines = []
    for group in members:
        group.sort(key=lambda f: (f[F_LEFT], f[F_TOP]))
        lines.append(group)
    lines.sort(key=lambda g: (min(f[F_TOP] for f in g), g[0][F_LEFT]))
    return lines


def line_text(frags: List[list], fonts: Dict[int, Dict[str, Any]], space_factor: float = 0.15) -> str:
    """Join the fragments of a line, inserting spaces at visible gaps."""
    parts: List[str] = []
    prev = None
    for frag in frags:
        text = frag[F_TEXT]
        if prev is not None:
            gap = frag[F_LEFT] - (prev[F_LEFT] + prev[F_WIDTH])
            font = fonts.get(frag[F_FONT]) or fonts.get(prev[F_FONT])
            size = font["size"] if font else 10.0
            if gap > space_factor * size and not parts[-1].endswith(" ") and not text.startswith(" "):
                parts.append(" ")
        parts.append(text)
        prev = frag
    return compose_accents(re.sub(r"\s+", " ", "".join(parts)).strip())


#: Spacing accents that some fonts emit as a separate glyph before the letter,
#: with the combining mark each stands for.
_SPACING_ACCENTS = {
    "\u00a8": "\u0308",  # diaeresis
    "\u00b4": "\u0301",  # acute
    "\u02c6": "\u0302",  # circumflex
    "\u02dc": "\u0303",  # tilde
    "\u02c7": "\u030c",  # caron
    "\u02d8": "\u0306",  # breve
    "\u02da": "\u030a",  # ring
}
_ACCENT_RE = re.compile("(?:(?<=[^\\W\\d_]) )?([" + "".join(_SPACING_ACCENTS) + "]) ?([^\\W\\d_])")


def compose_accents(text: str) -> str:
    """Join a spacing accent with the letter after it ("Schr\u00a8oder" -> "Schr\u00f6der").

    Only when the pair has a precomposed form; otherwise the text is kept.
    """
    def repl(match: "re.Match[str]") -> str:
        composed = unicodedata.normalize("NFC", match.group(2) + _SPACING_ACCENTS[match.group(1)])
        return composed if len(composed) == 1 else match.group(0)
    return _ACCENT_RE.sub(repl, text)


def _line_record(frags: List[list], fonts: Dict[int, Dict[str, Any]]) -> Dict[str, Any]:
    tops = [f[F_TOP] for f in frags]
    bottoms = [f[F_TOP] + f[F_HEIGHT] for f in frags]
    # The baseline band is given by the fragments of ordinary size.
    main = [f for f in frags if not f[F_FLAGS] & SMALL] or frags
    return {
        "top": round(min(f[F_TOP] for f in main), 2),
        "bottom": round(max(f[F_TOP] + f[F_HEIGHT] for f in main), 2),
        "ink_top": round(min(tops), 2),
        "ink_bottom": round(max(bottoms), 2),
        "left": round(min(f[F_LEFT] for f in frags), 2),
        "right": round(max(f[F_LEFT] + f[F_WIDTH] for f in frags), 2),
        "frags": frags,
        "text": line_text(frags, fonts),
        "role": "body",
    }


def dominant_size(line: Dict[str, Any], fonts: Dict[int, Dict[str, Any]]) -> float:
    """Return the font size carrying most characters of a line."""
    sizes = Counter()
    for frag in line["frags"]:
        font = fonts.get(frag[F_FONT])
        if font:
            sizes[font["size"]] += len(frag[F_TEXT].strip())
    if not sizes:
        return 0.0
    return max(sizes.items(), key=lambda kv: (kv[1], kv[0]))[0]


# ---------------------------------------------------------------------------
# roles
# ---------------------------------------------------------------------------


def _recurrent_positions(pages: List[Dict[str, Any]], zone: Tuple[float, float], min_share: float) -> List[float]:
    """Return line tops (rounded to 1pt) that recur in the given zone.

    ``zone`` is a fraction range of the page height.  A position recurs when
    it holds a line on at least ``min_share`` of the pages that have lines.
    """
    counts = Counter()
    used = 0
    for page in pages:
        if not page["lines"]:
            continue
        used += 1
        lo, hi = zone[0] * page["height"], zone[1] * page["height"]
        seen = set()
        for line in page["lines"]:
            if lo <= line["top"] <= hi:
                seen.add(round(line["top"]))
        counts.update(seen)
    if not used:
        return []
    # merge neighbouring integer positions (rounding jitter)
    merged = Counter()
    for pos, n in counts.items():
        merged[pos] += n
    result = []
    for pos in sorted(merged):
        n = merged[pos] + merged.get(pos - 1, 0) + merged.get(pos + 1, 0)
        if n >= min_share * used:
            result.append(float(pos))
    return result


def _clusters(positions: List[float], gap: float) -> List[List[float]]:
    out: List[List[float]] = []
    for pos in positions:
        if out and pos - out[-1][-1] <= gap:
            out[-1].append(pos)
        else:
            out.append([pos])
    return out


def find_running_zones(pages: List[Dict[str, Any]], pitch: float, profile: Dict[str, Any]) -> Dict[str, Optional[float]]:
    """Find the bottom of the running-header zone and the top of the footer zone.

    The header zone is the topmost cluster of recurrent line positions in the
    top part of the page when a gap of more than ``1.5 * pitch`` separates it
    from the next recurrent position; likewise for the footer from the
    bottom.  Returns ``{"header_max": y or None, "footer_min": y or None}``.
    """
    cfg = profile.get("layout", {})
    share = float(cfg.get("running_min_share", 0.2))
    top_zone = float(cfg.get("header_zone", 0.2))
    bottom_zone = float(cfg.get("footer_zone", 0.2))
    tol = 2.0
    result: Dict[str, Optional[float]] = {"header_max": None, "footer_min": None}
    pos_top = _recurrent_positions(pages, (0.0, top_zone), share)
    clusters = _clusters(pos_top, tol + 1)
    if len(clusters) >= 2 and clusters[1][0] - clusters[0][-1] > 1.5 * pitch:
        result["header_max"] = clusters[0][-1] + tol
    elif len(clusters) == 1:
        result["header_max"] = clusters[0][-1] + tol
    pos_bot = _recurrent_positions(pages, (1.0 - bottom_zone, 1.0), share)
    clusters = _clusters(pos_bot, pitch * 0.5)
    if len(clusters) >= 2 and clusters[-1][0] - clusters[-2][-1] > 1.5 * pitch:
        result["footer_min"] = clusters[-1][0] - tol
    elif len(clusters) == 1:
        result["footer_min"] = clusters[0][0] - tol
    return result


def line_pitch(pages: List[Dict[str, Any]]) -> float:
    """Return the most common distance between consecutive line tops."""
    diffs = Counter()
    for page in pages:
        lines = page["lines"]
        for a, b in zip(lines, lines[1:]):
            d = round(b["top"] - a["top"], 1)
            if d > 1:
                diffs[d] += 1
    if not diffs:
        return 12.0
    return max(diffs.items(), key=lambda kv: (kv[1], -kv[0]))[0]


def assign_roles(
    pages: List[Dict[str, Any]],
    dests: List[Dict[str, Any]],
    fonts: Dict[int, Dict[str, Any]],
    body_size: float,
    pitch: float,
    profile: Dict[str, Any],
) -> Dict[str, Any]:
    """Set ``role`` on every line; return the zones found.

    Running header and footer lines are found by position (see
    :func:`find_running_zones`); a running header that wraps keeps its
    second line just below the zone (see :func:`_wrapped_header`).
    Footnotes are the lines below the first footnote destination of the
    page; footnotes without a destination of their own (a note continued
    from the previous page, or a note set without a link) are found by
    their composition: a run of small-type lines at the bottom of the text
    block, set off by a gap (see :func:`_bottom_notes`).
    """
    zones = find_running_zones(pages, pitch, profile)
    footnote_kind = profile.get("footnote_dest_kind", "Hfootnote")
    first_note = {}
    for dest in dests:
        if dest["kind"] == footnote_kind:
            first_note.setdefault(dest["page"], dest["y"])
    small = body_size * float(profile.get("layout", {}).get("footnote_max_size", 0.9))
    for page in pages:
        for line in page["lines"]:
            if zones["header_max"] is not None and line["top"] <= zones["header_max"]:
                line["role"] = "header"
            elif zones["footer_min"] is not None and line["top"] >= zones["footer_min"]:
                line["role"] = "footer"
    _folios(pages, pitch)
    text_top = _text_top(pages)
    text_bottom = _text_bottom(pages, first_note)
    prev_had_notes = False
    for page in pages:
        lines = page["lines"]
        _wrapped_header(lines, fonts, pitch, text_top)
        body = [ln for ln in lines if ln["role"] == "body"]
        y_note = first_note.get(page["number"])
        if y_note is not None:
            # the anchor sits at (or slightly above) the first footnote line
            for line in body:
                if line["bottom"] > y_note + 1.0:
                    line["role"] = "footnote"
        _bottom_notes(lines, fonts, small, pitch, text_bottom,
                      continued=y_note is not None or prev_had_notes)
        prev_had_notes = any(ln["role"] == "footnote" for ln in lines)
    return zones


_FOLIO_RE = re.compile(r"\d{1,4}|[ivxlcdm]{1,8}|[IVXLCDM]{1,8}")
_ROMAN_VALUES = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100, "d": 500, "m": 1000}


def _roman(text: str) -> Optional[int]:
    total = 0
    values = [_ROMAN_VALUES.get(ch) for ch in text.casefold()]
    if not values or None in values:
        return None
    for a, b in zip(values, values[1:] + [0]):
        total += -a if a < b else a
    return total


def _folios(pages: List[Dict[str, Any]], pitch: float) -> None:
    """Give the footer role to page numbers printed below the text where no running footer was found.

    Some layouts print the page number in the running header, except on
    the first page of a chapter or a part, where it stands alone below the
    text.  Such a line is the last line of its page, holds a lone number
    (Arabic or Roman), is set off from the text above by half a line
    pitch, is centred on the text block, stands at the position where most
    such lines stand, and its number follows the page sequence: the offset
    between the physical page and the number is one that many pages show
    (read from these candidates and from the numbers that end or open the
    running headers).
    """
    centres: Dict[int, List[float]] = {0: [], 1: []}
    for page in pages:
        for ln in page["lines"]:
            if ln["role"] == "body":
                centres[page["number"] % 2].append((ln["left"] + ln["right"]) / 2)
    centre = {parity: _mode_value(values) for parity, values in centres.items()}
    candidates = []
    offsets: Counter = Counter()
    for page in pages:
        lines = page["lines"]
        heads = [ln for ln in lines if ln["role"] == "header"]
        for ln in heads:
            words = ln["text"].split()
            for tok in words[:1] + words[-1:]:
                if tok.isdigit():
                    offsets[page["number"] - int(tok)] += 1
        body = [ln for ln in lines if ln["role"] == "body"]
        if len(body) < 2 or lines[-1] is not body[-1]:
            continue
        last, prev = body[-1], body[-2]
        text = last["text"].strip()
        if not _FOLIO_RE.fullmatch(text) or last["top"] - prev["bottom"] < 0.5 * pitch:
            continue
        mid = centre.get(page["number"] % 2)
        if mid is None or abs((last["left"] + last["right"]) / 2 - mid) > 3 * pitch:
            continue
        candidates.append((page, last, text))
        if text.isdigit():
            offsets[page["number"] - int(text)] += 1
    if not offsets and not candidates:
        return
    usual = {off for off, n in offsets.items() if n >= max(2, 0.05 * sum(offsets.values()))}
    position = _mode_value([line["top"] for _, line, _ in candidates])
    for page, line, text in candidates:
        if abs(line["top"] - position) > 1.5:
            continue
        value = int(text) if text.isdigit() else _roman(text)
        if value is None:
            continue
        if text.isdigit() and page["number"] - value not in usual:
            continue
        if not text.isdigit() and value > page["number"]:
            continue
        line["role"] = "footer"


def _mode_value(values: List[float]) -> Optional[float]:
    if not values:
        return None
    counts = Counter(round(v) for v in values)
    return float(max(counts.items(), key=lambda kv: (kv[1], -kv[0]))[0])


def _text_top(pages: List[Dict[str, Any]]) -> Optional[float]:
    """Most common top of the first body line on pages that have a running header."""
    tops = []
    for page in pages:
        if any(ln["role"] == "header" for ln in page["lines"]):
            body = [ln for ln in page["lines"] if ln["role"] == "body"]
            if body:
                tops.append(body[0]["top"])
    return _mode_value(tops)


def _text_bottom(pages: List[Dict[str, Any]], first_note: Dict[int, float]) -> Optional[float]:
    """Most common bottom of the last body line on full pages without footnote destinations."""
    bottoms = []
    for page in pages:
        if page["number"] in first_note:
            continue
        body = [ln for ln in page["lines"] if ln["role"] == "body"]
        if len(body) >= 10:
            bottoms.append(body[-1]["bottom"])
    return _mode_value(bottoms)


def _font_bases(line: Dict[str, Any], fonts: Dict[int, Dict[str, Any]]) -> set:
    return {fonts[f[F_FONT]]["base"] for f in line["frags"] if f[F_TEXT].strip() and f[F_FONT] in fonts}


def _wrapped_header(lines: List[Dict[str, Any]], fonts: Dict[int, Dict[str, Any]], pitch: float,
                    text_top: Optional[float]) -> None:
    """Give the header role to the second line of a running header that wraps.

    The line right below a header line (within 1.5 line pitches), above
    the top of the text block (by half a pitch at least), is its
    continuation when its text fonts are fonts of that header line (at
    least one text fragment) and its other fragments are in math fonts:
    a wrapped header may start with a symbol (a Greek letter before the first word).
    """
    if text_top is None:
        return
    for i, line in enumerate(lines[:-1]):
        nxt = lines[i + 1]
        if line["role"] != "header" or nxt["role"] != "body":
            continue
        if nxt["top"] - line["top"] > 1.5 * pitch or nxt["top"] >= text_top - 0.5 * pitch:
            continue
        bases = _font_bases(line, fonts)
        text_bases = {fonts[f[F_FONT]]["base"] for f in nxt["frags"]
                      if f[F_TEXT].strip() and f[F_FONT] in fonts and fonts[f[F_FONT]].get("class") != "math"}
        if text_bases and text_bases <= bases:
            nxt["role"] = "header"


#: A footnote mark that opens a note: digits or a reference symbol.
_NOTE_MARK_RE = re.compile("^(?:\\d{1,3}|[*\u2020\u2021\u00a7\u00b6])$")


def _opens_note(line: Dict[str, Any], fonts: Dict[int, Dict[str, Any]], small: float) -> bool:
    """True when a line starts with a footnote mark (a small number or symbol) followed by text."""
    frags = [f for f in line["frags"] if f[F_TEXT].strip()]
    if len(frags) < 2:
        return False
    lead = frags[0]
    font = fonts.get(lead[F_FONT])
    return bool(font and font["size"] < small and _NOTE_MARK_RE.match(lead[F_TEXT].strip())
                and any(ch.isalpha() for f in frags[1:] for ch in f[F_TEXT]))


def _bottom_notes(lines: List[Dict[str, Any]], fonts: Dict[int, Dict[str, Any]], small: float, pitch: float,
                  text_bottom: Optional[float], continued: bool) -> None:
    """Footnotes without a destination, found by their composition.

    The candidate is the run of small-type body lines that ends the text
    of the page, set off from the text above by a gap of 0.6 pitch.  It is
    a footnote when the page already has footnotes or the previous page
    had some (a note continued on this page), or when it opens with a
    footnote mark and ends near the bottom of the text block.
    """
    body = [ln for ln in lines if ln["role"] == "body"]
    k = len(body)
    while k > 0 and dominant_size(body[k - 1], fonts) <= small and body[k - 1]["text"]:
        k -= 1
    if not 0 < k < len(body):
        return
    if body[k]["top"] - body[k - 1]["bottom"] < pitch * 0.6:
        return
    if not continued:
        if not _opens_note(body[k], fonts, small):
            return
        if text_bottom is None or abs(body[-1]["bottom"] - text_bottom) > 2 * pitch:
            return
    for line in body[k:]:
        line["role"] = "footnote"


# ---------------------------------------------------------------------------
# links
# ---------------------------------------------------------------------------


def link_text(link: Dict[str, Any], page: Dict[str, Any], fonts: Dict[int, Dict[str, Any]]) -> str:
    """Return the text of the fragments whose centre lies in the link rectangle."""
    x0, y0, x1, y1 = link["rect"]
    picked = []
    for line in page["lines"]:
        if line["ink_bottom"] < y0 - 2 or line["ink_top"] > y1 + 2:
            continue
        for frag in line["frags"]:
            cx = frag[F_LEFT] + frag[F_WIDTH] / 2.0
            cy = frag[F_TOP] + frag[F_HEIGHT] / 2.0
            if x0 - 0.5 <= cx <= x1 + 0.5 and y0 - 1.5 <= cy <= y1 + 1.5:
                picked.append(frag)
    picked.sort(key=lambda f: (round(f[F_TOP] / 4), f[F_LEFT]))
    return line_text(picked, fonts) if picked else ""


# ---------------------------------------------------------------------------
# entry point
# ---------------------------------------------------------------------------


def build_layout(raw: Dict[str, Any], profile: Dict[str, Any]) -> Dict[str, Any]:
    """Add fonts, lines, roles and link texts to a raw layer (in place)."""
    fonts = classify_fonts(raw, profile)
    size = body_font_size(raw, fonts)
    word_letters = one_letter_words(raw, fonts)
    for page in raw["pages"]:
        for frag in page["frags"]:
            font = fonts.get(frag[F_FONT])
            if font:
                frag[F_FLAGS] |= (BOLD if font["bold"] else 0) | (ITALIC if font["italic"] else 0)
        page["frags"] = split_italic_words(page["frags"], fonts)
        groups = group_lines(page["frags"], size)
        lines = []
        for group in groups:
            mark_math(group, fonts, size, word_letters)
            lines.append(_line_record(group, fonts))
        page["lines"] = lines
    pitch = line_pitch(raw["pages"])
    zones = assign_roles(raw["pages"], raw["dests"], fonts, size, pitch, profile)
    pages_by_no = {p["number"]: p for p in raw["pages"]}
    for link in raw["links"]:
        page = pages_by_no.get(link["page"])
        link["text"] = link_text(link, page, fonts) if page else ""
    raw["font_classes"] = fonts
    raw["layout"] = {"body_size": size, "pitch": pitch, "one_letter_words": "".join(sorted(word_letters)), **zones}
    return raw
