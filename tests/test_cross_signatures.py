"""Tests of the cross checks of language-independent signatures (analysis B).

Small synthetic data only; run with ``python -m unittest discover -s tests``.
"""

import sys
import types
import unittest
from collections import Counter
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOL_DIR))

from olp_pdfcheck import config, mathdiff as md, pairsig, sentences  # noqa: E402
from olp_pdfcheck.checks import _pairutil as pu  # noqa: E402
from olp_pdfcheck.checks import cross_links, cross_struct  # noqa: E402
from olp_pdfcheck.linksig import LinkItem  # noqa: E402
from olp_pdfcheck.pairsig import Item  # noqa: E402


def toks(text, weak=""):
    return [md.Token(ch, 0, 0, i, weak=ch in weak) for i, ch in enumerate(text)]


class MathTokensTest(unittest.TestCase):
    def test_same_symbols_in_another_order_give_nothing(self):
        self.assertEqual(md.compare_tokens(toks("φ→ψ∧χ"), toks("ψ∧χφ→")), [])

    def test_swap_is_classified(self):
        changes = md.compare_tokens(toks("A∨B"), toks("A∧B"))
        self.assertEqual([(c.kind, c.key) for c in changes], [("swap", "-∨ +∧")])

    def test_missing_and_extra(self):
        changes = md.compare_tokens(toks("A≈B"), toks("A≈"))
        self.assertEqual([c.kind for c in changes], ["missing"])
        changes = md.compare_tokens(toks("x"), toks("x+y"))
        self.assertEqual([c.kind for c in changes], ["extra"])

    def test_weak_tokens_are_dropped(self):
        self.assertEqual(md.compare_tokens(toks("xa", weak="a"), toks("x")), [])

    def test_shadow_letter_gives_style(self):
        shadow = [md.Token("T", 0, 0, 0)]
        changes = md.compare_tokens(toks("φT"), toks("φ"), tgt_shadows=shadow)
        self.assertEqual([c.kind for c in changes], ["style"])

    def test_cancelled_tokens_give_nothing(self):
        self.assertEqual(md.compare_tokens(toks("ab"), toks("a"), cancel_src=Counter("b")), [])

    def test_displaced_material_is_cancelled(self):
        residues = [(Counter("xyz"), Counter()), (Counter(), Counter("xyz")), (Counter("q"), Counter())]
        cancel = md.cancel_displaced(residues, window=1, min_size=3)
        self.assertEqual(cancel[0][0], Counter("xyz"))
        self.assertEqual(cancel[1][1], Counter("xyz"))
        self.assertEqual(cancel[2], (Counter(), Counter()))

    def test_systematic_keys(self):
        change = md.Change("swap", toks("B"), toks("ψ"), "", "", 0, 0)
        table = md.substitution_table([(f"b{i}", [change, change]) for i in range(4)])
        self.assertEqual(table["-B +ψ"]["count"], 8)
        self.assertEqual(md.systematic_keys(table, min_blocks=4, min_count=5), ["-B +ψ"])
        self.assertEqual(md.systematic_keys(table, min_blocks=5, min_count=5), [])


class MathFindingsTest(unittest.TestCase):
    """math-diff keeps repeated replacements; math-changes.tsv lists every change."""

    def run_math(self):
        from unittest import mock
        from olp_pdfcheck.align import MATCHED, Alignment, BlockPair
        from olp_pdfcheck.checks import PairContext, load_builtin_checks, run_checks
        from olp_pdfcheck.checks import cross_math
        load_builtin_checks()
        profile = config.load_profile()
        side = types.SimpleNamespace(lines=[], page_labels={}, layout={})
        pairs, changes = [], []
        for i in range(6):
            blk = types.SimpleNamespace(ref=f"thm {i}", path="I", page_first=1, kind="thm")
            pair = BlockPair(i, blk, blk, MATCHED)
            pairs.append(pair)
            # the same replacement in every block (a correction repeated in several places)
            ch = [md.Change("swap", toks("B"), toks("ψ"), "[B]i", "[ψ]i", 0, 0)]
            if i == 0:  # one block with many changes: the detail shows the first ones only
                ch += [md.Change("missing", toks(c), [], f"[{c}]", "[]", 0, 0) for c in "abcdef"]
            changes.append((pair, ch))
        ctx = PairContext(side, side, Alignment(pairs, 1.0), profile)
        ctx._math_changes = changes
        with mock.patch.object(cross_math, "_locate", lambda c, p, ch: ("s", "t", 1, 1)), \
                mock.patch.object(cross_math, "_token_page", lambda c, d, b, t, pos: 1):
            found = run_checks("pair", ctx, profile, ["math-diff", "math-systematic"])
        return found, ctx

    def test_repeated_replacement_stays_in_math_diff(self):
        found, _ = self.run_math()
        diffs = [f for f in found if f.type == "math-diff"]
        self.assertEqual(len(diffs), 6)
        self.assertTrue(all("-B +ψ" in f.detail for f in diffs))
        self.assertTrue(all(f.severity == "high" for f in diffs))
        systematic = [f for f in found if f.type == "math-systematic"]
        self.assertEqual(len(systematic), 1)
        self.assertEqual(systematic[0].severity, "low")
        self.assertIn("see:math-substitutions.tsv", systematic[0].detail)

    def test_math_changes_table_is_not_truncated(self):
        found, ctx = self.run_math()
        first = next(f for f in found if f.type == "math-diff" and f.anchor == "thm 0")
        self.assertIn("+3 more", first.detail)
        header, rows = ctx.tables["math-changes.tsv"]
        self.assertEqual(header[:7], ["pair", "anchor", "page_source", "page_target", "kind", "removed", "added"])
        rows = [dict(zip(header, r)) for r in rows]
        self.assertEqual(len(rows), 12)
        self.assertEqual(sorted(r["removed"] for r in rows if r["anchor"] == "thm 0"),
                         ["B", "a", "b", "c", "d", "e", "f"])
        self.assertEqual({r["repeated"] for r in rows if r["removed"] == "B"}, {"yes"})


class AnchorLabelTest(unittest.TestCase):
    lang = {"labels": {"proof": ["Proof"], "prop": ["Proposition"], "figure": ["Figure", "Fig."]}}

    def issue(self, kind, src_label, tgt_label, tgt_title=None):
        from olp_pdfcheck.align import label_issue
        src = types.SimpleNamespace(kind=kind, label=src_label, title=None)
        tgt = types.SimpleNamespace(kind=kind, label=tgt_label, title=tgt_title)
        return label_issue(src, tgt, self.lang, self.lang, config.load_profile())

    def test_label_word_anywhere_in_a_proof_heading(self):
        self.assertIsNone(self.issue("proof", "Re-proof", "Second", "proof of the lemma"))
        self.assertIsNone(self.issue("proof", "Proof", "Skeleton", "of the proof"))
        self.assertEqual(self.issue("proof", "Proof", "Skeleton", "of the argument"), "unknown-label:Skeleton")
        self.assertEqual(self.issue("proof", "Proof", "Proposition"), "label-of:prop")

    def test_punctuation_after_the_label_word(self):
        # both sides read the block start on a proof heading: nothing to say about the translation
        self.assertIsNone(self.issue("prop", "Proof.", "Proof."))
        self.assertIsNone(self.issue("figure", "Fig.", "Fig."))
        self.assertEqual(self.issue("figure", "Fig.", "wordFig."), "unknown-label:wordFig.")


class SentencesTest(unittest.TestCase):
    def test_around_picks_the_sentence(self):
        text = "First one here. The x1, . . . , xn are free, i.e. the rest. Last one."
        self.assertEqual(sentences.around(text, text.index("free"), before=0, after=0),
                         "The x1, . . . , xn are free, i.e. the rest.")

    def test_around_is_limited(self):
        text = "word " * 200
        self.assertLessEqual(len(sentences.around(text, 500, limit=300)), 300)


class NumbersTest(unittest.TestCase):
    def test_separators_compare_equal(self):
        self.assertEqual(pairsig.normalise_number("1,000"), pairsig.normalise_number("1.000"))
        self.assertEqual(pairsig.normalise_number("0,5"), pairsig.normalise_number("0.5"))

    def test_roman_values(self):
        self.assertEqual(pairsig.roman_value("XVII"), 17)
        self.assertEqual(pairsig.roman_value("XIX"), 19)
        self.assertIsNone(pairsig.roman_value("IIII"))
        self.assertIsNone(pairsig.roman_value("Lx"))

    def test_spelt_numbers_come_from_the_language_file(self):
        lang = {"numbers": {"words": {"2": ["two", "binary"], "3": ["three"]}}}
        self.assertEqual(pairsig.number_word_counts("Two binary relations, not three-ish", lang),
                         {"2": 2, "3": 1})
        self.assertEqual(pairsig.number_word_counts("anything", {}), {})

    def test_dense_lines_are_labels(self):
        self.assertTrue(pairsig._dense("6 5 4 3 2 1 0", 7))
        self.assertFalse(pairsig._dense("so min(3, 5) and 4", 3))
        self.assertFalse(pairsig._dense("1 + 2 = 3", 3))

    def test_language_files_accept_numbers(self):
        for name in ("en.json", "pt-BR.json", "TEMPLATE.json"):
            lang = config.load_language(TOOL_DIR / "languages" / name)
            self.assertIn("words", lang["numbers"])


class PairUtilTest(unittest.TestCase):
    def items(self, values):
        return [Item(v, 0, 0, i) for i, v in enumerate(values)]

    def test_residues_and_leftover_point_at_the_change(self):
        a, b = self.items(["1", "2", "3", "2"]), self.items(["1", "2", "3", "5"])
        (only_s, only_t), = pu.residues([(a, b)])
        self.assertEqual((only_s, only_t), (Counter({"2": 1}), Counter({"5": 1})))
        self.assertEqual([i.frag for i in pu.leftover(a, only_s, b)], [3])

    def test_moved_long_items_are_cancelled(self):
        res = [(Counter({"1986": 1}), Counter()), (Counter(), Counter({"1986": 1})), (Counter({"7": 1}), Counter())]
        moved = pu.displaced(res, window=2, long_len=3)
        self.assertEqual(moved[0][0], Counter({"1986": 1}))
        self.assertEqual(moved[2], (Counter(), Counter()))

    def test_counter_detail(self):
        self.assertEqual(pu.counter_detail(self.items(["a"]), self.items(["b", "c"])), "-a +b +c")


class LinksTest(unittest.TestCase):
    words = cross_links._label_words({"labels": {"thm": ["Theorem", "Theorems"], "lem": ["Lemma"]}})

    def test_label_of_another_kind(self):
        self.assertEqual(cross_links.label_issue(LinkItem("thm:3.2", 0, 0, 0, "3.2", "Lemma"), self.words), "Lemma")
        self.assertEqual(cross_links.label_issue(LinkItem("thm:3.2", 0, 0, 0, "Lemma 3.2", ""), self.words), "Lemma")

    def test_right_or_unknown_words_are_accepted(self):
        for link in (LinkItem("thm:3.2", 0, 0, 0, "3.2", "Theorems"), LinkItem("thm:3.2", 0, 0, 0, "3.2", "by"),
                     LinkItem("section:3", 0, 0, 0, "3", "Lemma"), LinkItem("thm:3.2", 0, 0, 0, "3.2 Title", "x")):
            self.assertIsNone(cross_links.label_issue(link, self.words))

    def test_pages_are_compared_by_presence(self):
        items = [LinkItem(v, 0, 0, 0) for v in ("page", "page", "thm:1", "cite:k", "uri:u", "missing:x")]
        split = cross_links._split(items, "page")
        self.assertEqual([i.value for i in split["xref"]], ["page", "thm:1"])
        self.assertEqual([i.value for i in split["cite"]], ["cite:k"])
        self.assertEqual([i.value for i in split["url"]], ["uri:u"])


class StructTest(unittest.TestCase):
    def test_note_signature(self):
        sig = cross_struct.note_signature("See Smith (1999, p. 12), where φ → ψ. 6 5 4 3")
        self.assertEqual(sig, Counter({"#1999": 1, "#12": 1, "φ": 1, "→": 1, "ψ": 1}))

    def test_list_label_types(self):
        self.assertEqual([cross_struct.label_type(t) for t in ("1. x", "(a) x", "(iv) x", "• x", "ii. y")],
                         ["number", "letter", "roman", "symbol", "roman"])


if __name__ == "__main__":
    unittest.main()
