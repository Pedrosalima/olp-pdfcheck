"""Unit tests of the checks on one PDF (analysis A), on synthetic documents built in memory.

A tiny raw layer (fonts, fragments, destinations, links, outline) is laid
out and segmented by the real code, so the checks run on the same model as
on a PDF; no PDF and no poppler are needed.
"""

import sys
import types
import unittest
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOL_DIR))

from olp_pdfcheck import config, layout, segment  # noqa: E402
from olp_pdfcheck.align import MATCHED, Alignment, BlockPair  # noqa: E402
from olp_pdfcheck.checks import Finding, SingleContext, load_builtin_checks, run_checks  # noqa: E402
from olp_pdfcheck.checks.single_duplicates import split_sentences  # noqa: E402
from olp_pdfcheck.checks.single_headings import classify_title_difference, running_head_matches  # noqa: E402
from olp_pdfcheck.checks.single_notes import note_key  # noqa: E402
from olp_pdfcheck.mirror import mark_mirrored  # noqa: E402
from olp_pdfcheck.tables import char_flag, characters, inventory_by_chapter  # noqa: E402

FILLER = "lorem ipsum dolor sit amet consectetur adipiscing elit sed do eiusmod tempor"  # 12 words

FONTS = [
    {"id": 0, "family": "Serif-Roman", "base": "Serif-Roman", "size": 10.0, "color": "#000000"},
    {"id": 1, "family": "Serif-Bold", "base": "Serif-Bold", "size": 12.0, "color": "#000000"},
    {"id": 2, "family": "Serif-Roman", "base": "Serif-Roman", "size": 8.0, "color": "#000000"},
    {"id": 3, "family": "MathSymbols", "base": "MathSymbols", "size": 10.0, "color": "#000000"},
    {"id": 4, "family": "Code-Mono", "base": "Code-Mono", "size": 10.0, "color": "#000000"},
]
CHAR_W = {0: 5.0, 1: 6.0, 2: 4.0, 3: 5.0, 4: 5.0}
LEFT, WIDTH = 100.0, 300.0


def frag(text, left, top, font=0):
    return [left, top, CHAR_W[font] * len(text), FONTS[font]["size"], font, 0, text]


def full(text):
    """A line of exactly the text width (padded with filler words)."""
    text = (text + " " + FILLER * 3)[: int(WIDTH / CHAR_W[0])]
    return text


class Doc:
    """Builder of a synthetic raw layer: lines on pages, destinations, links, outline."""

    def __init__(self, pages=2):
        self.pages = [{"number": i + 1, "width": 612.0, "height": 792.0, "frags": []} for i in range(pages)]
        self.dests = []
        self.links = []
        self.outline = []
        self.y = {p["number"]: 200.0 for p in self.pages}

    def line(self, page, *parts, left=LEFT, gap=12.0):
        """Add a line made of (text, font) parts placed side by side; return its top."""
        top = self.y[page]
        x = left
        for text, font in parts:
            f = frag(text, x, top, font)
            self.pages[page - 1]["frags"].append(f)
            x += f[2]
        self.y[page] = top + gap
        return top

    def text(self, page, text, **kw):
        return self.line(page, (text, 0), **kw)

    def dest(self, name, page, y):
        self.dests.append({"name": name, "kind": name.split(".")[0], "page": page, "x": LEFT, "y": y})

    def build(self, lang="en"):
        raw = {
            "meta": {"file": "t.pdf", "pages": len(self.pages), "page_width": 612.0, "page_height": 792.0,
                     "extractor_version": 0, "poppler_version": "0", "sha256": "0"},
            "fonts": [dict(f) for f in FONTS],
            "outline": self.outline, "dests": sorted(self.dests, key=lambda d: (d["page"], d["y"])),
            "links": self.links, "pages": self.pages,
        }
        profile = config.load_profile()
        language = config.load_language(TOOL_DIR / "languages" / f"{lang}.json")
        layout.build_layout(raw, profile)
        return segment.segment(raw, profile, language), profile


def section(doc, page, number, title):
    top = doc.line(page, (f"{number} {title}", 1), gap=16.0)
    doc.dest(f"section.{number}", page, top)
    return top


def paragraph(doc, page, words):
    """An indented first line and a short last line."""
    text = words.split()
    first = " ".join(text[: len(text) // 2])
    rest = " ".join(text[len(text) // 2:])
    doc.text(page, (first + " " + FILLER * 3)[: int((WIDTH - 15) / CHAR_W[0])], left=LEFT + 15)
    doc.text(page, rest)


def run(doc_profile, names, side="target"):
    load_builtin_checks()
    doc, profile = doc_profile
    ctx = SingleContext(doc, side, profile)
    return run_checks("single", ctx, profile, names)


def base_doc():
    d = Doc()
    section(d, 1, "1", "Introduction")
    for _ in range(3):
        d.text(1, full("plain"))
    d.text(1, "short end of paragraph.")
    return d


class MarkupTest(unittest.TestCase):
    def test_unresolved_reference_printed_and_link(self):
        d = base_doc()
        d.text(1, "as shown in Theorem ?? and in [?] above")
        d.links.append({"page": 1, "rect": [100, 200, 120, 210], "target": "thm.999", "uri": None})
        found = run(d.build(), ["unresolved-reference"])
        details = sorted(f.detail.split(" ")[0] for f in found)
        self.assertEqual(len(found), 2, details)
        self.assertTrue(any(x.startswith("printed:??") for x in details))
        self.assertTrue(any(x.startswith("link-target-missing:thm.999") for x in details))

    def test_raw_markup_in_text_font_only(self):
        d = base_doc()
        d.text(1, "a !!{formula} and \\olref[x]{y} here")
        d.line(1, ("set ", 0), ("{0, 1}", 0), (" fine", 0))
        d.line(1, ("math ", 0), ("{x}", 3), (" also fine", 0))
        d.line(1, ("see ", 0), ("http://example.org/~a_b", 4))
        d.text(1, "see http://example.org/~user/a_b.pdf for more")
        found = run(d.build(), ["raw-markup"])
        self.assertEqual(len(found), 1, [f.detail for f in found])
        self.assertIn("term-macro", found[0].detail)
        self.assertIn("command:\\olref", found[0].detail)

    def test_missing_glyph(self):
        d = base_doc()
        d.text(1, "a broken � glyph and a private  one")
        found = run(d.build(), ["missing-glyph"])
        self.assertEqual(len(found), 1)
        self.assertIn("replacement:U+FFFD", found[0].detail)
        self.assertIn("private-use:U+E001", found[0].detail)


class DuplicateTest(unittest.TestCase):
    def test_adjacent_and_distant_paragraphs(self):
        d = Doc()
        section(d, 1, "1", "One")
        words = "the quick brown fox jumps over the lazy dog again and again today"
        paragraph(d, 1, words)
        paragraph(d, 1, words)
        section(d, 2, "2", "Two")
        paragraph(d, 2, "some other text that is long enough to count as a paragraph here")
        paragraph(d, 2, words)
        found = run(d.build(), ["duplicate-paragraph"])
        self.assertEqual(sorted(f.type for f in found),
                         ["duplicate-paragraph-adjacent", "duplicate-paragraph-distant"])

    def test_duplicate_sentence(self):
        d = base_doc()
        d.text(1, "The model here is finite. The model here is finite. Then we stop.", left=LEFT + 15)
        found = run(d.build(), ["duplicate-sentence"])
        self.assertEqual(len(found), 1)

    def test_split_sentences(self):
        self.assertEqual(split_sentences("One two. Three four! e.g. five. Six"),
                         ["One two.", "Three four! e.g. five.", "Six"])
        self.assertEqual(len(split_sentences("We use the rule. it is lower case. Next one.")), 2)

    def test_repeated_word(self):
        d = base_doc()
        d.text(1, "we use the the proof of de De Morgan here", left=LEFT + 15)
        d.line(1, ("the zero ", 0), ("zero", 0), ("(x)", 3))
        found = run(d.build(), ["repeated-word"])
        self.assertEqual([f.detail for f in found], ["word:the"])

    def test_repeated_word_after_hyphenation(self):
        d = base_doc()
        d.text(1, full("we give the meanings of the significa-")[:-12] + " significa-", left=LEFT + 15)
        d.text(1, "dos dos conectivos here.")
        found = run(d.build(), ["repeated-word"])
        self.assertEqual(found, [])

    def test_repeated_word_allowed_by_language(self):
        d = base_doc()
        d.text(1, "melhor se se mantiver assim e de de novo", left=LEFT + 15)
        found = run(d.build("pt-BR"), ["repeated-word"])
        self.assertEqual([f.detail for f in found], ["word:de"])


class GeometryTest(unittest.TestCase):
    def test_overfull_line_and_protrusion(self):
        d = base_doc()
        d.text(1, full("x") + " overhanging words")      # beyond the right edge
        d.text(1, full("y")[:-1] + ",")                    # trailing comma only: protrusion
        found = run(d.build(), ["overfull-line"])
        self.assertEqual(len(found), 1, [f.detail for f in found])
        self.assertTrue(found[0].detail.startswith("right:+"))

    def test_toc_problem(self):
        from olp_pdfcheck.checks.single_geometry import _toc_problem

        def line(*parts):
            frags, x = [], LEFT
            for text, gap in parts:
                x += gap
                frags.append(frag(text, x, 200.0))
                x += frags[-1][2]
            return {"frags": frags, "text": " ".join(p[0] for p in parts)}
        self.assertIsNone(_toc_problem(line(("1.2 Sets", 0), ("12", 200)), 10.0, 1.0))
        self.assertTrue(_toc_problem(line(("XVIIIHistory", 0), ("1086", 200)), 10.0, 1.0)
                        .startswith("number-into-title"))
        self.assertIsNone(_toc_problem(line(("Introduction", 0), ("3", 200)), 10.0, 1.0))
        self.assertTrue(_toc_problem(line(("1.2 Long title", 0), ("12", 0.2)), 10.0, 1.0)
                        .startswith("title-into-page-number"))

    def test_one_object_across_lines_gives_one_finding(self):
        # a tall brace built from pieces stacked line by line sticks out of three lines
        d = base_doc()
        x = LEFT + WIDTH + 20.0
        for k in range(3):
            top = d.y[1]
            d.text(1, "short")
            d.pages[0]["frags"].append([x, top, 5.0, 12.0, 3, 0, "⎪"])
        d.text(1, full("z") + " overhanging words")        # another line, another object
        found = run(d.build(), ["overfull-line"])
        self.assertEqual(sorted(f.detail for f in found)[0].split(" ")[-1], "lines:3",
                         [f.detail for f in found])
        self.assertEqual(len(found), 2, [f.detail for f in found])

    def test_separate_labels_at_other_positions_stay_separate(self):
        d = base_doc()
        for k in range(3):
            top = d.y[1]
            d.text(1, "short")
            d.pages[0]["frags"].append([LEFT + WIDTH + 10.0 + 4 * k, top, 15.0, 10.0, 0, 0, "Elim"])
        found = run(d.build(), ["overfull-line"])
        self.assertEqual(len(found), 3, [f.detail for f in found])

    def test_image_over_text(self):
        d = base_doc()
        for _ in range(6):
            d.text(1, full("words"))
        doc, profile = d.build()
        page = doc.pages[0]
        body = [ln for ln in page["lines"] if ln["role"] == "body"]
        # an image painted over three body lines
        page["images"] = [[LEFT + 50, body[5]["top"], LEFT + 150, body[7]["bottom"]]]
        found = run((doc, profile), ["image-over-text"])
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].severity, "high")
        self.assertIn("lines:3", found[0].detail)
        # text set around an image (lines that stop before it) is not covered
        page["images"] = [[LEFT + WIDTH + 5, body[5]["top"], LEFT + WIDTH + 60, body[7]["bottom"]]]
        self.assertEqual(run((doc, profile), ["image-over-text"]), [])
        # a sliver of a line under the edge of an image is below the threshold
        page["images"] = [[LEFT + 50, body[-1]["bottom"] - 1.0, LEFT + 150, body[-1]["bottom"] + 40]]
        self.assertEqual(run((doc, profile), ["image-over-text"]), [])

    def test_heading_overflow(self):
        d = base_doc()
        section(d, 2, "2", "A very long section title that does not fit in the line")
        d.text(2, full("text"))
        found = run(d.build(), ["heading-overflow"])
        self.assertEqual(len(found), 1)

    def test_stranded_heading(self):
        d = base_doc()
        section(d, 1, "2", "Last")
        d.text(2, full("next page"))
        found = run(d.build(), ["stranded-heading"])
        self.assertEqual(len(found), 1)


class HeadingTextTest(unittest.TestCase):
    def test_outline_mismatch(self):
        d = base_doc()
        d.outline.append({"level": 1, "title": "Introduction", "page": 1, "dest": "section.1"})
        section(d, 2, "2", "Second Part")
        d.text(2, full("t"))
        d.outline.append({"level": 1, "title": "Something Else", "page": 2, "dest": "section.2"})
        found = run(d.build(), ["outline-heading-mismatch"])
        self.assertEqual(len(found), 1)
        self.assertIn("different", found[0].detail)

    def test_classify_title_difference(self):
        self.assertIsNone(classify_title_difference("1.2 Naïve Sets", "Na¨ıve Sets"))
        self.assertEqual(classify_title_difference("-Conversion", "α-Conversion"), "missing-symbol")
        self.assertEqual(classify_title_difference("Arithmetical Induction",
                                                   "Dedekind Algebras and Arithmetical Induction"), "short-title")
        self.assertEqual(classify_title_difference("Sigma-1 completeness", "Σ1 completeness"), "different")
        # a missing Latin letter is another word, not a lost symbol
        self.assertEqual(classify_title_difference("Appendix", "Appendixs"), "different")
        self.assertEqual(classify_title_difference("Defining the Stages as the Vs", "Defining the Stages as the Vαs"),
                         "missing-symbol")

    def test_running_head_matches(self):
        labels = {"chapter"}
        self.assertTrue(running_head_matches("CHAPTER 16. SEMANTICS OF LOGIC", ["Semantics of Logic"], labels, None))
        self.assertTrue(running_head_matches("APPENDIX A. PROOFS 349", ["Proofs"], set(), "349"))
        self.assertTrue(running_head_matches("16.4. SATISFACTION OF A", ["Satisfaction of a Formula"], labels, None))
        self.assertFalse(running_head_matches("BIBLIOGRAPHY 439", ["About the Project"], labels, "439"))


class NotesTest(unittest.TestCase):
    def _doc_with_notes(self, texts):
        d = base_doc()
        for i, text in enumerate(texts, start=1):
            page = i
            top = 600.0
            d.dest(f"Hfootnote.{i}", page, top - 1)
            d.pages[page - 1]["frags"].append(frag(str(i), LEFT, top, 2))
            d.pages[page - 1]["frags"].append(frag(text, LEFT + 8, top, 2))
            d.links.append({"page": page, "rect": [LEFT + 50, 230, LEFT + 54, 236], "target": f"Hfootnote.{i}",
                            "uri": None})
        return d

    def test_translator_note_repeated_and_table(self):
        d = self._doc_with_notes(["A term of art. (N. do T.)", "A  term of art. (N. do T.)"])
        doc_profile = d.build("pt-BR")
        found = run(doc_profile, ["translator-note-repeated", "footnote-orphan"])
        self.assertEqual([f.type for f in found], ["translator-note-repeated"])
        from olp_pdfcheck.checks.single_notes import translator_notes_table
        self.assertEqual(len(translator_notes_table(doc_profile[0])), 2)

    def test_note_key(self):
        self.assertEqual(note_key("1 Some  Text (N. do T.)", ["(N. do T.)"]), "some text")

    def test_translator_marker_in_body(self):
        d = base_doc()
        d.text(1, "a note left in the text (N. do T.) by mistake", left=LEFT + 15)
        found = run(d.build("pt-BR"), ["translator-note-in-body"])
        self.assertEqual(len(found), 1)


class MirrorAndTablesTest(unittest.TestCase):
    def test_mark_mirrored(self):
        def block(i):
            return types.SimpleNamespace(id=f"b{i:05d}")
        pairs = [BlockPair(0, block(1), block(1), MATCHED), BlockPair(1, block(2), block(3), MATCHED)]
        findings = []
        for scope, b, t in [("source", "b00001", "overfull-line"), ("target", "b00001", "overfull-line"),
                            ("target", "b00003", "overfull-line"), ("target", "b00009", "overfull-line")]:
            f = Finding(check=t, type=t, severity="low", scope=scope, anchor="", path="", analysis="A")
            f.block_id = b
            findings.append(f)
        mark_mirrored(findings, Alignment(pairs, 1.0))
        self.assertEqual([f.detail for f in findings],
                         ["mirrored=yes", "mirrored=yes", "mirrored=no", "mirrored=unaligned"])

    def test_char_flags_and_tables(self):
        self.assertEqual(char_flag("�", "text"), "replacement")
        self.assertEqual(char_flag("ﬁ", "text"), "ligature")
        self.assertEqual(char_flag("#", "text"), "markup-char")
        self.assertEqual(char_flag("#", "math"), "")
        d = base_doc()
        d.text(1, "a # sign and é")
        doc, _ = d.build()
        chars = {r["codepoint"]: r for r in characters(doc)}
        self.assertEqual(chars["U+0023"]["count"], 1)
        self.assertIn("U+00E9", chars)
        rows = inventory_by_chapter(doc)
        self.assertTrue(any(r.get("block:section") == 1 for r in rows))


if __name__ == "__main__":
    unittest.main()
