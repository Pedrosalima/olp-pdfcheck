"""Synthetic tests of the size, text and glossary checks and their helpers.

The "target language" of these tests is made of invented words, so that
nothing here depends on a real language.
"""

import random
import sys
import tempfile
import types
import unittest
from collections import Counter
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOL_DIR))

from olp_pdfcheck import config, glossary, prose, volumes  # noqa: E402
from olp_pdfcheck.align import MATCHED, Alignment, BlockPair  # noqa: E402
from olp_pdfcheck.checks import PairContext, SingleContext, load_builtin_checks, run_checks  # noqa: E402
from olp_pdfcheck.checks.cross_text import common_runs, residue_windows  # noqa: E402
from olp_pdfcheck.segment import Block, Paragraph, letters_only  # noqa: E402

SRC_WORDS = "the of and is that we a set function every proof if then which there".split()
TGT_WORDS = "zo ka mel tirun vash pol droka belen sumo garat lino fesk quoda".split()


def para(index, text, kind="text", page=1):
    return Paragraph(index=index, kind=kind, page=page, pages=[page], n_lines=1, n_display=0, text=text,
                     letters=letters_only(text), uncertain_hyphens=[], math="", numbers=[], links=[], emph=0,
                     footnote_marks=[], items=0, equations=[])


def blk(seq, texts, kind="section", chapter="1", page=1, kinds=None):
    b = Block(id=f"b{seq:05d}", seq=seq, kind=kind, dest=f"{kind}.{seq}", label=None, number=f"{chapter}.{seq}",
              title=None, heading_issue=None, page_first=page, page_last=page, path=f"I › {chapter}",
              chapter=chapter)
    b.paragraphs = [para(i, t, (kinds or {}).get(i, "text"), page) for i, t in enumerate(texts)]
    return b


def doc(blocks, lang=None):
    return types.SimpleNamespace(blocks=blocks, page_labels={}, footnotes=[], pages=[],
                                 lang=lang or {}, layout={})


def sentence(rng, words, n):
    return " ".join(rng.choice(words) for _ in range(n)).capitalize() + "."


def synthetic_pair(n=80, seed=7, tamper=None):
    """``n`` aligned one-paragraph blocks; ``tamper(k, src_text, tgt_text)`` may change a target."""
    rng = random.Random(seed)
    pairs, sb, tb = [], [], []
    for k in range(n):
        ns = rng.randint(3, 6)
        src = " ".join(sentence(rng, SRC_WORDS, rng.randint(8, 14)) for _ in range(ns))
        tgt = " ".join(sentence(rng, TGT_WORDS, rng.randint(8, 14)) for _ in range(ns))
        # keep the sizes proportional, as a translation does
        want = int(len(letters_only(src)) * 1.1)
        while len(letters_only(tgt)) < want:
            tgt += " " + rng.choice(TGT_WORDS)
        tgt = tgt.rstrip(".") + "."
        if tamper:
            tgt = tamper(k, src, tgt)
        s, t = blk(k + 1, [src]), blk(k + 1, [tgt])
        sb.append(s)
        tb.append(t)
        pairs.append(BlockPair(k, s, t, MATCHED, paragraphs=[([0], [0])]))
    return doc(sb), doc(tb), Alignment(pairs, 1.1)


def run(src, tgt, al, names, profile=None):
    load_builtin_checks()
    profile = profile or config.load_profile()
    ctx = PairContext(src, tgt, al, profile)
    return run_checks("pair", ctx, profile, names), ctx


class SentenceTest(unittest.TestCase):
    def test_bounds(self):
        abbr = {"e.g", "cf"}
        text = "We take e.g. Sets here. Then K. Goedel came. The value 2. Next x. Then . . . And so on."
        got = prose.sentences(text, abbr)
        self.assertEqual(got[0], "We take e.g. Sets here.")
        self.assertIn("Then K. Goedel came.", got)
        self.assertTrue(any(s.startswith("Then . . . And") for s in got))

    def test_one_letter_word(self):
        # "A" starts a sentence only where the document uses it as a word
        self.assertEqual(len(prose.sentences("Take the set x. A set is small.", set(), "")), 1)
        self.assertEqual(len(prose.sentences("Take the set x. A set is small.", set(), "a")), 2)

    def test_learned_abbreviations(self):
        texts = ["see resp. the other", "the resp. one", "a resp. b here", "i.e. this"]
        got = prose.learn_abbreviations(texts, ["Fig."])
        self.assertTrue({"resp", "i.e", "fig"} <= got)


class MarkerTest(unittest.TestCase):
    def test_marker_words(self):
        own = Counter({"the": 500, "set": 100, "rare": 3, "shared": 200})
        other = Counter({"zo": 600, "shared": 210, "set": 1})
        got = prose.marker_words(own, other, min_count=20, max_rate=0.02)
        self.assertIn("the", got)
        self.assertNotIn("shared", got)
        self.assertNotIn("rare", got)

    def test_residue_windows(self):
        markers = {"the": 1.0, "of": 1.0, "is": 1.0, "set": 1.0}
        text = "zo ka mel the set of all things is here tirun vash the pol"
        got = residue_windows(text, markers, 3, 2, 2)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0][4], ["the", "set", "of", "is"])
        self.assertEqual(residue_windows("zo the ka mel tirun of", markers, 3, 2, 2), [])

    def test_common_runs(self):
        a = "zo ka the set of all sets mel".split()
        b = "pol the set of all sets vash".split()
        self.assertEqual(common_runs(a, b, 4), [(2, 7, 1, 6)])
        self.assertEqual(common_runs(a, "zo ka mel".split(), 4), [])


class SizeModelTest(unittest.TestCase):
    def test_fit_and_z(self):
        rng = random.Random(3)
        pts = []
        for _ in range(400):
            s = rng.randint(30, 900)
            pts.append((s, max(1, int(s * 1.1 * (1 + rng.gauss(0, 0.05))))))
        m = prose.SizeModel.fit(pts)
        self.assertAlmostEqual(m.expected(1000), 1100, delta=15)
        self.assertLess(abs(m.z(500, 550)), 1.0)
        self.assertLess(m.z(500, 300), -4.0)
        self.assertGreater(m.z(500, 800), 4.0)

    def test_spread_line(self):
        line = {"frags": [[0, 0, 10, 5, 0, 0, "abc"], [12, 0, 10, 5, 0, 0, "def"], [60, 0, 10, 5, 0, 0, "ghi"]]}
        self.assertTrue(prose.line_is_spread(line, 25))
        self.assertFalse(prose.line_is_spread(line, 40))
        # a symbol between two words does not make the gap
        line = {"frags": [[0, 0, 10, 5, 0, 0, "abc"], [40, 0, 4, 5, 0, 0, "="], [46, 0, 10, 5, 0, 0, "def"]]}
        self.assertFalse(prose.line_is_spread(line, 25))


class GlossaryTest(unittest.TestCase):
    def _file(self, text):
        h = tempfile.NamedTemporaryFile("w", suffix=".tsv", delete=False, encoding="utf-8")
        h.write(text)
        h.close()
        self.addCleanup(Path(h.name).unlink)
        return Path(h.name)

    def test_load_and_merge(self):
        path = self._file("# comment\nfree variable\tvash pol|vash\tnote\nset\tmel\n\nSet\tmeli\n")
        terms = {t.source: t for t in glossary.load_glossary(path)}
        self.assertEqual(terms["free variable"].forms, ["vash pol", "vash"])
        self.assertEqual(terms["set"].forms, ["mel", "meli"])
        self.assertEqual(terms["free variable"].source_words, ("free", "variable"))

    def test_bad_line(self):
        with self.assertRaises(config.ConfigError):
            glossary.load_glossary(self._file("only one column\n"))

    def test_inflection_and_forms(self):
        infl = glossary.Inflection({"suffixes": ["s", "es", "a", "o"], "min_stem": 3})
        self.assertTrue(infl.same("droka", "drokas"))
        self.assertTrue(infl.same("droko", "droka"))
        self.assertFalse(infl.same("zo", "zos"))   # stem shorter than min_stem
        words = "zo droka garat belen sumo".split()
        self.assertTrue(glossary.form_in(words, ("droko", "belen"), infl, gap=2, content=4))
        self.assertFalse(glossary.form_in(words, ("droko", "belen"), infl, gap=0, content=4))
        self.assertFalse(glossary.form_in(words, ("belen", "droka"), infl, gap=2, content=4))

    def test_longest_first(self):
        found = [(0, 1, ("set",)), (0, 2, ("set", "theory")), (2, 3, ("set",)), (2, 3, ("sets",))]
        got = glossary.longest_first(found, ["set", "theory", "sets"])
        self.assertEqual(got, [(0, 2, ("set", "theory")), (2, 3, ("sets",))])


class PairChecksTest(unittest.TestCase):
    def test_length_outlier_short(self):
        def cut(k, src, tgt):
            return tgt[: len(tgt) // 2] if k == 40 else tgt
        src, tgt, al = synthetic_pair(tamper=cut)
        found, _ = run(src, tgt, al, ["length-outlier"])
        self.assertEqual([(f.type, f.anchor) for f in found], [("length-outlier-short", "section 1.41 ¶1/1")])
        self.assertLessEqual(len(found[0].text_target), 300)

    def test_no_findings_on_clean_pair(self):
        src, tgt, al = synthetic_pair()
        found, _ = run(src, tgt, al, ["length-outlier", "paragraph-count-diff", "untranslated-segment",
                                      "source-language-residue"])
        self.assertEqual(found, [])

    def test_untranslated_and_residue(self):
        def keep(k, src, tgt):
            if k == 10:
                return tgt + " " + ". ".join(src.split(". ")[:2]) + "."
            return tgt
        src, tgt, al = synthetic_pair(tamper=keep)
        found, _ = run(src, tgt, al, ["untranslated-segment", "source-language-residue"])
        types_ = sorted({f.type for f in found})
        self.assertEqual(types_, ["source-language-residue", "untranslated-segment"])
        self.assertTrue(all(f.anchor.startswith("section 1.11") for f in found))

    def test_paragraph_missing(self):
        src, tgt, al = synthetic_pair()
        pair = al.pairs[30]
        extra = " ".join(sentence(random.Random(1), SRC_WORDS, 12) for _ in range(5))
        pair.src.paragraphs.append(para(1, extra))
        pair.paragraphs = [([0], [0]), ([1], [])]
        found, _ = run(src, tgt, al, ["paragraph-count-diff"])
        self.assertEqual([f.type for f in found], ["paragraph-missing"])

    def test_glossary_miss_and_summary(self):
        def rename(k, src, tgt):
            return tgt.replace("droka", "pol") if k % 2 else tgt
        src, tgt, al = synthetic_pair(tamper=rename)
        for p in al.pairs:
            p.src.paragraphs[0].text += " The proof ends."
            p.tgt.paragraphs[0].text += " Droka zo."
        h = tempfile.NamedTemporaryFile("w", suffix=".tsv", delete=False, encoding="utf-8")
        h.write("proof\tdroka\n")
        h.close()
        self.addCleanup(Path(h.name).unlink)
        src.glossary_path = Path(h.name)
        src.lang, tgt.lang = {}, {}
        found, ctx = run(src, tgt, al, ["glossary-miss"])
        self.assertEqual(found, [])   # every target block has the approved form
        for p in al.pairs[::2]:
            p.tgt.paragraphs[0].text = p.tgt.paragraphs[0].text.replace("Droka", "Pol").replace("droka", "pol")
        al._glossary_index = None
        found, ctx = run(src, tgt, al, ["glossary-miss"])
        self.assertEqual(found, [])   # coverage 0.5: ambiguous, reported by its own check only
        header, rows = ctx.tables["glossary-summary.tsv"]   # the summary lists the term all the same
        self.assertEqual(rows[0][0], "proof")
        self.assertEqual(rows[0][5], 80)
        self.assertEqual(rows[0][9], "glossary-miss-ambiguous")
        al._glossary_index = None
        found, ctx = run(src, tgt, al, ["glossary-miss", "glossary-miss-ambiguous"])
        self.assertEqual(len(found), 40)
        self.assertTrue(all(f.type == "glossary-miss-ambiguous" for f in found))
        self.assertEqual(len(ctx.tables["glossary-summary.tsv"][1]), 1)   # written once

    def test_ambiguous_glossary_check_is_off_by_default(self):
        profile = config.load_profile()
        self.assertIn("glossary-miss-ambiguous", profile["checks_disabled"])
        self.assertNotIn("glossary-miss", profile["checks_disabled"])

    def _glossary_run(self, term, approved, src_text, tgt_text, tgt_lang=None, uncertain=()):
        src, tgt, al = synthetic_pair(n=2)
        for p in al.pairs:
            p.src.paragraphs[0].text = src_text
            p.tgt.paragraphs[0].text = tgt_text
            p.tgt.paragraphs[0].uncertain_hyphens = list(uncertain)
        h = tempfile.NamedTemporaryFile("w", suffix=".tsv", delete=False, encoding="utf-8")
        h.write(f"{term}\t{approved}\n")
        h.close()
        self.addCleanup(Path(h.name).unlink)
        src.glossary_path = Path(h.name)
        src.lang, tgt.lang = {}, tgt_lang or {}
        found, _ = run(src, tgt, al, ["glossary-miss", "glossary-miss-ambiguous"])
        return found

    def test_abbreviation_with_periods_matches_only_literally(self):
        # the letters of "e.g." read off "i.e., g(x)" are not the abbreviation
        self.assertEqual(self._glossary_run("e.g.", "zo.ka.", "So i.e., g(x) is a set.", "Mel vash."), [])
        self.assertEqual(self._glossary_run("Mr.", "Zo.", "Then mr(M) is small.", "Mel vash."), [])
        self.assertEqual(len(self._glossary_run("e.g.", "zo.ka.", "A set, e.g. the empty set.", "Mel vash.")), 2)

    def test_term_broken_by_a_line_end_hyphen_matches(self):
        # "pol-" / "droka" joined as one word by the segmenter
        found = self._glossary_run("proof", "droka", "The proof ends.", "Belen poldroka zo.",
                                   uncertain=["pol-droka"])
        self.assertEqual(found, [])
        self.assertEqual(len(self._glossary_run("proof", "droka", "The proof ends.", "Belen poldroka zo.")), 2)

    def test_irregular_forms_from_the_language_file(self):
        lang = {"inflection": {"suffixes": ["s"], "min_stem": 3,
                               "irregular": {"drokim": "drok", "droka": "drok", "vushen": ["garat"]}}}
        self.assertEqual(self._glossary_run("proof", "droka", "The proof ends.", "Belen drokim zo.", lang), [])
        self.assertEqual(self._glossary_run("set", "garat", "A set.", "Belen vushen zo.", lang), [])
        self.assertEqual(len(self._glossary_run("proof", "droka", "The proof ends.", "Belen drakim zo.", lang)), 2)
        infl = glossary.Inflection(lang["inflection"])
        self.assertTrue(infl.same("garats", "vushen"))


class SingleResidueTest(unittest.TestCase):
    def test_inspect_only(self):
        load_builtin_checks()
        profile = config.load_profile()
        d = doc([blk(1, ["zo ka the set of all things is here"])], {"residue_words": ["the", "of", "is", "set"]})
        found = run_checks("single", SingleContext(d, "source", profile), profile, ["residue-words"])
        self.assertEqual([f.type for f in found], ["source-language-residue"])
        found = run_checks("single", SingleContext(d, "target", profile, partner=d), profile, ["residue-words"])
        self.assertEqual(found, [])


class VolumesTest(unittest.TestCase):
    def test_rows(self):
        s = [blk(1, ["one two three"], chapter="1"), blk(2, ["four five"], chapter="2")]
        t = [blk(1, ["zo ka mel tirun"], chapter="1"), blk(2, ["vash"], chapter="2")]
        al = Alignment([BlockPair(0, s[0], t[0], MATCHED), BlockPair(1, s[1], t[1], MATCHED)], 1.0)
        rows = volumes.volume_rows(doc(s), doc(t), al)
        by = {(r[0], r[2]): r for r in rows}
        self.assertEqual(by[("chapter", "1")][7:9], [3, 4])
        self.assertEqual(by[("part", "")][7:9], [5, 5])
        self.assertEqual(rows[0][0], "part")


if __name__ == "__main__":
    unittest.main()
