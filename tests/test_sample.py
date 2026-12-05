"""End-to-end test on the small sample in ``tests/sample`` (needs poppler, not the book PDFs).

``sample-en.pdf`` is a four-page source document and ``sample-pt.pdf`` its
translation with seeded defects (listed in ``tests/sample/README.md``).
The test runs ``compare`` (with the sample glossary) and ``inspect`` and
checks that every seeded defect is found, with its type and block, and that
nothing else is reported: the lists below are closed, so one finding more or
one finding less makes the test fail.

The poppler programs are found as the command line finds them
(``OLP_PDFCHECK_POPPLER``, then ``PATH``); without them the test is skipped.
"""

import copy
import sys
import unittest
from collections import Counter
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOL_DIR))

from olp_pdfcheck import config, poppler  # noqa: E402
from olp_pdfcheck.pipeline import load_document, run_compare, run_inspect  # noqa: E402

SAMPLE = TOOL_DIR / "tests" / "sample"
EN = TOOL_DIR / "languages" / "en.json"
PT = TOOL_DIR / "languages" / "pt-BR.json"

#: compare with the default profile: (type, scope, anchor) -> a piece of the detail.
#: One line per seeded defect, plus the second finding that one of them causes.
EXPECTED_COMPARE = {
    # a block missing in the translation (the last example of chapter 1)
    ("anchor-source-only", "source", "ex 1.6"): "missing-in-target:ex 1.6",
    # a symbol replaced in a formula
    ("math-diff", "pair", "thm 1.5"): "swap -∩ +∪",
    # a different number
    ("number-diff", "pair", "ex 1.2"): "-8 +9",
    # a cross-reference to another target
    ("xref-diff", "pair", "proof #22"): "-thm:2.2 +prop:1.3",
    # a citation missing in the translation
    ("citation-diff", "pair", "section 1.1"): "-cite:Doe1990",
    # a repeated word
    ("repeated-word", "target", "section 2.3"): "word:de",
    # an unresolved reference ...
    ("unresolved-reference", "target", "section 2.3"): "printed:??",
    # ... whose link is missing too
    ("xref-diff", "pair", "section 2.3"): "-thm:2.2",
    # markup printed as text
    ("raw-markup", "target", "section 2.3"): "term-macro:!!{",
    # a term translated with a word that is not in the glossary
    ("glossary-miss", "pair", "prop 2.5 ¶1"): "term='function'",
    # an image painted over text (it covers the end of Definition 2.1 and the start of Theorem 2.2)
    ("image-over-text", "target", "defn 2.1"): "image:72,343,222,373",
}

#: inspect of the translation alone (the residue words of the language file find the English sentence).
EXPECTED_INSPECT_PT = {
    ("repeated-word", "source", "section 2.3"): "word:de",
    ("unresolved-reference", "source", "section 2.3"): "printed:??",
    ("raw-markup", "source", "section 2.3"): "term-macro:!!{",
    ("source-language-residue", "source", "section 2.3 ¶2"): "words=",
    ("image-over-text", "source", "defn 2.1"): "image:72,343,222,373",
}

#: Expected miss.  The sentence left in English (section 2.3, paragraph 2)
#: is not reported by ``compare`` with the default thresholds: its marker
#: words are learned from the word frequencies of the two PDFs (a word
#: written in lowercase at least 20 times in the source and at most 2 % as
#: often in the translation), and a four-page document is too small for
#: that: only one word qualifies, partly because the English sentence itself
#: raises the rate of the English words in the translation.  With thresholds
#: suited to a short document (below) both cross checks report it, and
#: ``inspect`` reports it with the residue words of the language file.
SMALL_DOCUMENT_THRESHOLDS = {"residue_marker_min_count": 10, "residue_marker_max_rate": 0.1}
EXPECTED_WITH_SMALL_THRESHOLDS = {
    ("untranslated-segment", "pair", "section 2.3 ¶2"): "The proof of each of the results above",
    ("source-language-residue", "target", "section 2.3 ¶2"): "words=",
}


def _tool():
    try:
        return poppler.find_tool("pdftohtml", None)
    except poppler.PopplerError as exc:  # pragma: no cover - depends on the machine
        raise unittest.SkipTest(f"poppler not available: {exc}")


def _load(name, lang, profile, tool):
    return load_document(SAMPLE / name, profile, config.load_language(lang), tool, None, False)


def _keyed(findings):
    keys = Counter((f.type, f.scope, f.anchor) for f in findings)
    return keys, {(f.type, f.scope, f.anchor): f for f in findings}


class SampleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tool = _tool()
        cls.profile = config.load_profile()

    def compare(self, profile):
        src = _load("sample-en.pdf", EN, profile, self.tool)
        tgt = _load("sample-pt.pdf", PT, profile, self.tool)
        return run_compare(src, tgt, profile, None, SAMPLE / "sample-glossary.tsv")

    def assert_closed(self, findings, expected):
        keys, by_key = _keyed(findings)
        self.assertEqual(sorted(keys.elements()), sorted(expected), "findings differ from the closed list")
        for key, piece in expected.items():
            self.assertIn(piece, by_key[key].detail, key)

    def test_compare_finds_every_seeded_defect_and_nothing_else(self):
        result = self.compare(self.profile)
        self.assert_closed(result.findings, EXPECTED_COMPARE)
        severities = {f.type: f.severity for f in result.findings}
        self.assertEqual(severities["anchor-source-only"], "high")
        self.assertEqual(severities["glossary-miss"], "low")
        self.assertEqual(severities["image-over-text"], "high")
        self.assertEqual(severities["repeated-word"], "low")

    def test_translator_note_is_listed(self):
        result = self.compare(self.profile)
        header, rows = result.tables["translator-notes.tsv"]
        notes = [dict(zip(header, row)) for row in rows]
        self.assertEqual(len(notes), 1)
        self.assertEqual((notes[0]["side"], notes[0]["block"]), ("target", "defn 2.4"))
        self.assertIn("(N. do T.)", notes[0]["text"])
        # a translator's note is not a footnote difference
        self.assertFalse([f for f in result.findings if f.type == "footnote-diff"])

    def test_untranslated_sentence_is_an_expected_miss_with_default_thresholds(self):
        result = self.compare(self.profile)
        types = {f.type for f in result.findings}
        self.assertNotIn("untranslated-segment", types)
        self.assertNotIn("source-language-residue", types)

    def test_untranslated_sentence_found_with_small_document_thresholds(self):
        profile = copy.deepcopy(self.profile)
        profile["thresholds"].update(SMALL_DOCUMENT_THRESHOLDS)
        result = self.compare(profile)
        self.assert_closed(result.findings, {**EXPECTED_COMPARE, **EXPECTED_WITH_SMALL_THRESHOLDS})

    def test_inspect_translation(self):
        doc = _load("sample-pt.pdf", PT, self.profile, self.tool)
        self.assert_closed(run_inspect(doc, self.profile).findings, EXPECTED_INSPECT_PT)

    def test_inspect_source_has_no_findings(self):
        doc = _load("sample-en.pdf", EN, self.profile, self.tool)
        self.assertEqual([(f.type, f.anchor) for f in run_inspect(doc, self.profile).findings], [])

    def test_compare_is_deterministic(self):
        first = [f.as_dict() for f in self.compare(self.profile).findings]
        second = [f.as_dict() for f in self.compare(self.profile).findings]
        self.assertEqual(first, second)


if __name__ == "__main__":
    unittest.main()
