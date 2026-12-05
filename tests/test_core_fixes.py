"""Tests of the layout and link rules shared by all checks, on small synthetic data.

Footnotes without a destination (found by their composition), running
heads printed on two lines, links printed as several annotations, and the
comparison of footnotes by their order within a chapter.
"""

import sys
import types
import unittest
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOL_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from olp_pdfcheck import config, layout  # noqa: E402
from olp_pdfcheck.align import MATCHED, Alignment, BlockPair  # noqa: E402
from olp_pdfcheck.checks import PairContext, load_builtin_checks  # noqa: E402
from olp_pdfcheck.checks import cross_struct  # noqa: E402
from olp_pdfcheck.linksig import merged_links  # noqa: E402
from olp_pdfcheck.segment import Footnote, render, set_off_line  # noqa: E402
from test_single_checks import LEFT, Doc, full, run, section  # noqa: E402


# -- footnotes without a destination (set without a link) ------------------------


def page_with_note(note_lines, call=True):
    """Three pages of text; page 2 ends early and has small lines at the foot of the text block."""
    d = Doc(pages=3)
    for page in (1, 3):
        section(d, page, str(page), "Section")
        for _ in range(12):
            d.text(page, full("text"))
    section(d, 2, "2", "Section")
    for _ in range(6):
        d.text(2, full("text"))
    if call:
        d.line(2, ("a sentence that calls a note", 0), ("1", 2))
    else:
        d.text(2, "a sentence without a call")
    d.text(2, full("more text"))
    top = 338.0
    for parts in note_lines:
        d.y[2] = top
        d.line(2, *parts, gap=10.0)
        top += 10.0
    return d


class NoteWithoutAnchorTest(unittest.TestCase):
    def test_small_lines_opened_by_a_mark_are_a_note(self):
        d = page_with_note([(("1", 2), ("A note set without a link to it.", 2)), (("and its second line.", 2),)])
        doc, profile = d.build()
        roles = [ln["role"] for ln in doc.pages[1]["lines"][-2:]]
        self.assertEqual(roles, ["footnote", "footnote"])
        self.assertEqual(len(doc.footnotes), 1)
        note = doc.footnotes[0]
        self.assertEqual((note.dest, note.mark), (None, "1"))
        self.assertIsNotNone(note.block)  # the block whose text carries the small "1"
        found = run((doc, profile), ["footnote-without-anchor"])
        self.assertEqual(len(found), 1)
        self.assertIn("mark:1 call-found", found[0].detail)
        self.assertEqual(found[0].severity, "low")

    def test_small_lines_without_a_mark_stay_text(self):
        d = page_with_note([(("a small line of a figure", 2),), (("and another one", 2),)], call=False)
        doc, profile = d.build()
        self.assertEqual(doc.footnotes, [])
        self.assertEqual(run((doc, profile), ["footnote-without-anchor"]), [])

    def test_note_destination_opens_the_line_below_it(self):
        """Footnote lines overlap: a destination just above a line opens that line, not the one before."""
        d = Doc(pages=1)
        section(d, 1, "1", "Section")
        d.text(1, full("text"))
        d.line(1, ("1", 2), ("First note, on two lines,", 2), gap=11.0)
        d.line(1, ("which ends here.", 2), gap=11.0)
        top = d.line(1, ("2", 2), ("Second note.", 2), gap=11.0)
        d.dest("Hfootnote.1", 1, top - 23.5)
        d.dest("Hfootnote.2", 1, top - 1.5)
        doc, _ = d.build()
        self.assertEqual([(n.dest, n.mark) for n in doc.footnotes], [("Hfootnote.1", "1"), ("Hfootnote.2", "2")])
        self.assertIn("which ends here", doc.footnotes[0].text)


# -- running heads on two lines ------------------------------------------------------


def line(top, text, font, role):
    return {"top": top, "bottom": top + 9, "role": role, "text": text,
            "frags": [[LEFT, top, 5.0 * len(text), 9.0, font, 0, text]]}


class WrappedRunningHeadTest(unittest.TestCase):
    FONTS = {0: {"base": "Sans"}, 1: {"base": "Serif"}}

    def test_second_line_in_the_head_font_is_header(self):
        lines = [line(20, "12.3. A VERY LONG SECTION TITLE THAT DOES NOT", 0, "header"),
                 line(31, "FIT", 0, "body"), line(60, "Text of the page.", 1, "body")]
        layout._wrapped_header(lines, self.FONTS, 12.0, 60.0)
        self.assertEqual([ln["role"] for ln in lines], ["header", "header", "body"])

    def test_second_line_opened_by_a_math_symbol_is_header(self):
        fonts = {0: {"base": "Sans", "class": "text"}, 1: {"base": "Serif", "class": "text"},
                 2: {"base": "MathItalic", "class": "math"}}
        second = line(31, "-DEFINABLE", 0, "body")
        second["frags"].insert(0, [LEFT - 6, 31, 5.0, 9.0, 2, 0, "λ"])
        lines = [line(20, "41.9. THE BASIC FUNCTIONS ARE", 0, "header"), second,
                 line(60, "Text of the page.", 1, "body")]
        layout._wrapped_header(lines, fonts, 12.0, 60.0)
        self.assertEqual([ln["role"] for ln in lines], ["header", "header", "body"])
        # a line only in math fonts is not a head line
        only_math = line(31, "λ", 2, "body")
        lines = [line(20, "41.9. THE BASIC FUNCTIONS ARE", 0, "header"), only_math]
        layout._wrapped_header(lines, fonts, 12.0, 60.0)
        self.assertEqual(lines[1]["role"], "body")
        # text in the body font after the symbol is not a head line either
        mixed = line(31, "-definable here", 1, "body")
        mixed["frags"].insert(0, [LEFT - 6, 31, 5.0, 9.0, 2, 0, "λ"])
        lines = [line(20, "41.9. THE BASIC FUNCTIONS ARE", 0, "header"), mixed]
        layout._wrapped_header(lines, fonts, 12.0, 60.0)
        self.assertEqual(lines[1]["role"], "body")

    def test_text_line_below_the_head_stays_body(self):
        lines = [line(20, "12.3. A SHORT TITLE", 0, "header"), line(31, "Text set high.", 1, "body")]
        layout._wrapped_header(lines, self.FONTS, 12.0, 60.0)
        self.assertEqual(lines[1]["role"], "body")
        lines = [line(20, "12.3. A SHORT TITLE", 0, "header"), line(58, "FIT", 0, "body")]
        layout._wrapped_header(lines, self.FONTS, 12.0, 60.0)
        self.assertEqual(lines[1]["role"], "body")  # too far below the head, at the top of the text

    def test_check_reports_pages_with_a_wrapped_head(self):
        d = Doc(pages=2)
        for page in (1, 2):
            section(d, page, str(page), "Section")
            d.text(page, full("text"))
        doc, profile = d.build()
        for ln in doc.pages[1]["lines"][:2]:
            ln["role"] = "header"
        doc.pages[0]["lines"][0]["role"] = "header"
        found = run((doc, profile), ["running-head-wrapped"])
        self.assertEqual([(f.page_target, f.detail) for f in found], [("2", "lines:2")])
        self.assertEqual(found[0].severity, "medium")


# -- links printed as several annotations ---------------------------------------------


def text_line(gi, top, pieces, page=1):
    """A line of fragments ``(text, left)``; 5 points per character."""
    frags = [[left, top, 5.0 * len(text), 10.0, 0, 0, text] for text, left in pieces]
    return {"gi": gi, "page": page, "top": top, "bottom": top + 10, "ink_top": top, "ink_bottom": top + 10,
            "left": pieces[0][1], "right": frags[-1][0] + frags[-1][2], "frags": frags,
            "text": "".join(t for t, _ in pieces)}


def ann(target, x0, x1, top, page=1):
    return {"page": page, "rect": [x0, top + 1, x1, top + 9], "target": target, "uri": None}


class MergedLinksTest(unittest.TestCase):
    def count(self, links, lines):
        return [l["target"] for l, _ in merged_links(links, lines, "Hfootnote")]

    def test_author_year_on_one_line_is_one_citation(self):
        # "see Smith (2001) and"
        ln = text_line(0, 100, [("see ", 100), ("Smith", 120), (" (", 145), ("2001", 155), (") and", 175)])
        links = [ann("cite.Smith2001", 120, 145, 100), ann("cite.Smith2001", 155, 175, 100)]
        self.assertEqual(self.count(links, [ln]), ["cite.Smith2001"])

    def test_author_comma_year_across_lines_is_one_citation(self):
        # "... (Smith," / "2001, p. 3)"
        a = text_line(0, 100, [("as noted (", 100), ("Smith", 150), (",", 175)])
        b = text_line(1, 112, [("2001", 100), (", p. 3).", 120)])
        links = [ann("cite.Smith2001", 150, 175, 100), ann("cite.Smith2001", 100, 120, 112)]
        self.assertEqual(self.count(links, [a, b]), ["cite.Smith2001"])

    def test_two_references_with_words_between_stay_two(self):
        # "From Eq. (1) and Eq. (1)": the same target twice, with a word between
        ln = text_line(0, 100, [("From ", 100), ("Eq. (1)", 125), (" and ", 160), ("Eq. (1)", 185)])
        links = [ann("eq.1", 125, 160, 100), ann("eq.1", 185, 220, 100)]
        self.assertEqual(self.count(links, [ln]), ["eq.1", "eq.1"])

    def test_hyphenated_link_over_three_lines_is_one(self):
        # a name broken at a hyphen, and a reference over three lines; the
        # first fragment is wider than its link (estimated character places)
        a = text_line(0, 100, [("see ", 100), ("Grattan-", 120)])
        a["frags"][-1][2] = 48.0
        b = text_line(1, 112, [("Guinness", 100), (" (", 140), ("1971", 150), (").", 170)])
        links = [ann("cite.GG1971", 120, 158, 100), ann("cite.GG1971", 100, 140, 112),
                 ann("cite.GG1971", 150, 170, 112)]
        self.assertEqual(self.count(links, [a, b]), ["cite.GG1971"])
        c1 = text_line(0, 100, [("in Theo-", 100)])
        c2 = text_line(1, 112, [("rem of the Long", 100)])
        c3 = text_line(2, 124, [("Name, we", 100)])
        links = [ann("thm.1", 115, 140, 100), ann("thm.1", 100, 175, 112), ann("thm.1", 100, 120, 124)]
        self.assertEqual(self.count(links, [c1, c2, c3]), ["thm.1"])

    def test_empty_rectangles_and_footnote_calls_are_left_out(self):
        ln = text_line(0, 100, [("text", 100), ("1", 120)])
        links = [{"page": 1, "rect": [-1, 101, 1, 103], "target": "cite.X", "uri": None},
                 ann("Hfootnote.3", 120, 125, 100)]
        self.assertEqual(self.count(links, [ln]), [])


# -- footnotes compared by order within a chapter -----------------------------------------


def note(i, chapter_block, text, links=(), translator=False, mark=None, continued=False, page=None):
    return Footnote(index=i, dest=f"Hfootnote.{i}", mark=mark or str(i), page=page or 10 + i, text=text,
                    translator=translator, block=chapter_block, continued=continued, links=list(links))


def blk(bid, chapter, kind="section"):
    return types.SimpleNamespace(id=bid, chapter=chapter, kind=kind, ref=f"{kind} {bid}", path=chapter,
                                 page_first=10, paragraphs=[])


def doc(blocks, notes):
    return types.SimpleNamespace(blocks=blocks, footnotes=notes, lines=[], pages=[{}] * 40, page_labels={})


class FootnoteOrderTest(unittest.TestCase):
    def setUp(self):
        load_builtin_checks()
        self.profile = config.load_profile()

    def run_check(self, src_notes, tgt_notes, tgt_blocks=None):
        sb = [blk("s1", "3", "chapter"), blk("s2", "3"), blk("s3", "3")]
        tb = tgt_blocks or [blk("t1", "3", "chapter"), blk("t2", "3"), blk("t3", "3")]
        pairs = [BlockPair(i, a, b, MATCHED) for i, (a, b) in enumerate(zip(sb, tb))]
        ctx = PairContext(doc(sb, src_notes), doc(tb, tgt_notes), Alignment(pairs, 1.1), self.profile)
        return list(cross_struct.footnote_diff(ctx))

    def test_same_notes_called_from_other_blocks_give_nothing(self):
        src = [note(1, "s2", "See Smith (1999, p. 4).", ["cite:Smith1999"]), note(2, "s2", "A remark on x = y.")]
        tgt = [note(1, "t2", "Translated: Smith (1999, p. 4).", ["cite:Smith1999"]), note(2, "t3", "Translated remark on x = y.")]
        self.assertEqual(self.run_check(src, tgt), [])

    def test_translator_notes_and_continuations_are_left_out(self):
        src = [note(1, "s2", "First note, cut at the page"), note(2, None, "end, see (2001).", continued=True,
                                                                          mark="?")]
        tgt = [note(1, "t2", "Translated first note (2001)."), note(2, "t2", "A translator's note.", translator=True)]
        self.assertEqual(self.run_check(src, tgt), [])

    def test_a_missing_note_is_one_chapter_finding(self):
        src = [note(1, "s2", "One."), note(2, "s2", "Two."), note(3, "s3", "Three.")]
        tgt = [note(1, "t2", "Translated one."), note(2, "t3", "Translated three.", mark="2")]
        found = self.run_check(src, tgt)
        self.assertEqual([(f.scope, f.detail) for f in found], [("chapter", "chapter 3: notes 3 -> 2; marks 1,2,3 -> 1,2")])
        self.assertEqual(found[0].text_source, "Three.")

    def test_paired_notes_with_other_numbers_or_links(self):
        src = [note(1, "s2", "See Smith (1999, p. 4).", ["cite:Smith1999"]), note(2, "s3", "As in Lemma 3.2.", ["lem:3.2"])]
        tgt = [note(1, "t2", "Translated: Smith (1999, p. 5).", ["cite:Smith1999"]), note(2, "t3", "Translated: Lemma 3.2.", ["lem:3.3"])]
        found = self.run_check(src, tgt)
        self.assertEqual([f.detail for f in found],
                         ["chapter 3 note 1 (mark 1 -> 1): -4 +5", "chapter 3 note 2 (mark 2 -> 2): -@lem:3.2 +@lem:3.3"])
        self.assertEqual([f.anchor for f in found], ["section s2", "section s3"])


# -- displayed and set-off lines of a paragraph ----------------------------------------------


class SegmentsTest(unittest.TestCase):
    def test_set_off_line(self):
        spread = text_line(0, 100, [("A", 100), ("B", 160)])
        self.assertTrue(set_off_line(spread, 25.0, 30.0, 100.0, 300.0, 10.0))
        prose = text_line(0, 100, [("words in a row", 100), ("and more", 175)])
        self.assertFalse(set_off_line(prose, 25.0, 30.0, 100.0, 300.0, 10.0))
        centred = text_line(0, 100, [("a centred line", 180)])
        self.assertTrue(set_off_line(centred, 25.0, 30.0, 100.0, 300.0, 10.0))
        self.assertFalse(set_off_line(centred, 25.0, 30.0, 100.0, 300.0, 10.0, in_item=True))

    def test_render_puts_displays_on_their_own_lines(self):
        d = Doc(pages=1)
        section(d, 1, "1", "Section")
        for _ in range(6):
            d.text(1, full("plain text"))
        d.text(1, "end of a plain paragraph.")
        d.text(1, full("text before the formula"), left=LEFT + 15)
        d.text(1, "x = y + z", left=LEFT + 120)
        d.text(1, "and the paragraph goes on.")
        doc, _ = d.build()
        plain, para = doc.blocks[-1].paragraphs[-2:]
        self.assertEqual([m for m, _ in para.segments], ["prose", "display", "prose"])
        self.assertEqual(render(para).split("\n")[1], "x = y + z")
        self.assertEqual(plain.segments, [])
        self.assertEqual(render(plain), plain.text)


if __name__ == "__main__":
    unittest.main()
