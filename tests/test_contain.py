"""Unit tests of the containment analysis (book against complete text), on synthetic documents.

Run from the tool folder with ``python -m unittest discover -s tests``.
"""

import sys
import types
import unittest
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOL_DIR))

from olp_pdfcheck import config  # noqa: E402
from olp_pdfcheck.align import MATCHED, Alignment, BlockPair  # noqa: E402
from olp_pdfcheck.contain import (BOOK_ONLY, IDENTICAL, NEAR, contain, contain_findings,  # noqa: E402
                                  containment_mismatches, is_symbolic, key_of, masked, mismatch_findings,
                                  normalize_text,
                                  residual_changes, stem_rules, structure_rows, substitution_rows, token_diff,
                                  tokens_of)
from olp_pdfcheck.segment import Block, Paragraph, letters_only  # noqa: E402

PROFILE = config.load_profile()
LANG = {"code": "xx", "labels": {}, "words": {"contents": ["Contents"]}}


def para(index, text, page=1):
    return Paragraph(index=index, kind="text", page=page, pages=[page], n_lines=1, n_display=0, text=text,
                     letters=letters_only(text), uncertain_hyphens=[], math="", numbers=[], links=[], emph=0,
                     footnote_marks=[], items=0, equations=[])


def blk(seq, kind, number, path, texts, title=None, page=1):
    b = Block(id=f"b{seq:05d}", seq=seq, kind=kind, dest=f"{kind}.{seq}", label=None, number=number,
              title=title, heading_issue=None, page_first=page, page_last=page, path=path)
    b.paragraphs = [para(i, t, page) for i, t in enumerate(texts)]
    return b


def doc(blocks):
    return types.SimpleNamespace(blocks=blocks, lang=LANG, page_labels={}, profile=PROFILE,
                                 meta={"file": "x.pdf"})


LONG = [
    "The completeness theorem is one of the most fundamental results about logic.",
    "It comes in two formulations, the equivalence of which we will prove.",
    "In its first formulation it says something fundamental about the relationship between semantic consequence.",
    "A derivation of a sentence from a set of sentences shows that the sentence follows.",
    "Every derivation is finite, so a derivation uses only finitely many sentences of the set.",
    "We say a set is consistent if no derivation of the falsum exists from it at all.",
    "If a derivation of the falsum exists the set is inconsistent and everything follows.",
    "By the soundness theorem every derivation preserves truth in every structure.",
    "Hence a derivation from true premises always ends in a true conclusion.",
]


def complete_doc():
    blocks = [
        blk(0, "front", None, "", []),
        blk(1, "chapter", "7", "II \u203a 7", ["Chapter 7 Completeness"], title="Completeness"),
        blk(2, "section", "7.1", "II \u203a 7 \u203a 7.1", ["7.1 Introduction"] + LONG[:3], title="Introduction"),
        blk(3, "defn", "7.2", "II \u203a 7 \u203a 7.1", ["Definition 7.2. Let \u03c6 be a sentence and \u0393 a set of sentences of the language."] + LONG[3:]),
        blk(4, "proof", None, "II \u203a 7 \u203a 7.1", ["Proof. Exercise."]),
        blk(5, "thm", "7.3", "II \u203a 7 \u203a 7.1", ["Theorem 7.3. Every consistent set of sentences is satisfiable in some structure."]),
        blk(6, "proof", None, "II \u203a 7 \u203a 7.1", ["Proof. Exercise."]),
    ]
    return doc(blocks)


def book_doc():
    swap = [t.replace("derivation", "proof") for t in LONG[3:]]
    blocks = [
        blk(0, "front", None, "", ["An Open Introduction to Something", "Copyright notice for this book"]),
        blk(1, "chapter*", None, "Contents", ["1.1 Introduction . . . 3", "Contents"], title="Contents"),
        blk(2, "chapter", "1", "I \u203a 1", ["Chapter 1 Completeness"], title="Completeness"),
        blk(3, "section", "1.1", "I \u203a 1 \u203a 1.1", ["1.1 Introduction"] + LONG[:3] +
            ["This paragraph was written for the book only and appears nowhere else."], title="Introduction"),
        blk(4, "defn", "1.2", "I \u203a 1 \u203a 1.1",
            ["Definition 1.2. Let \U0001d434 be a sentence and \U0001d6e4 a set of sentences of the language."] + swap),
        blk(5, "proof", None, "I \u203a 1 \u203a 1.1", ["Proof. Exercise."]),
        blk(6, "thm", "1.3", "I \u203a 1 \u203a 1.1", ["Theorem 1.3. Every consistent set of sentences is satisfiable in some structure."]),
        blk(7, "proof", None, "I \u203a 1 \u203a 1.1", ["Proof. Exercise."]),
    ]
    return doc(blocks)


class NormalizationTest(unittest.TestCase):
    def test_math_letters_numbers_and_accents(self):
        self.assertEqual(key_of(normalize_text("Let \U0001d6e4 be")), key_of(normalize_text("Let \u0393 be")))
        self.assertEqual(tokens_of(normalize_text("Definition D.4. Text")), ["definition", "text"])
        self.assertEqual(tokens_of(normalize_text("Lemma 16.21 holds")), ["lemma", "holds"])
        self.assertEqual(normalize_text("Appendix E Title", "E").split(), ["Appendix", "Title"])
        self.assertEqual(key_of(normalize_text("na\u00efve")), key_of(normalize_text("na\u00a8\u0131ve")))
        self.assertEqual(key_of(normalize_text("deriva\u00e7\u00e3o")), "derivacao")

    def test_masked(self):
        self.assertEqual(masked(["if", "a", "is", "\u03c6"]), ["if", "\u00b7", "is", "\u00b7"])


class DiffTest(unittest.TestCase):
    def test_split_words_and_reordered_letters_are_dropped(self):
        self.assertEqual(token_diff(["a", "subformula", "x"], ["a", "sub", "formula", "x"]), [])
        self.assertEqual(token_diff(["valms"], ["valsm"]), [])

    def test_word_for_word_replacement(self):
        changes = token_diff(["let", "\u03c6", "\u03c8", "be"], ["let", "a", "b", "be"])
        self.assertEqual(changes, [("replace", ("\u03c6",), ("a",)), ("replace", ("\u03c8",), ("b",))])

    def test_symbolic_and_residual(self):
        self.assertTrue(is_symbolic("ip"))
        self.assertTrue(is_symbolic("t\u03c6"))
        self.assertFalse(is_symbolic("proof"))
        tmap = {"derivar": "provar", "derivation": "proof"}
        self.assertIn(("deri", "pro"), stem_rules(tmap))
        changes = [("replace", ("derivamos",), ("provamos",)), ("replace", ("\u03c6",), ("a",)),
                   ("replace", ("derivation",), ("proof",)), ("delete", ("cut",), ()), ("insert", (), ("cut",))]
        self.assertEqual(residual_changes(changes, tmap), [])
        self.assertEqual(residual_changes([("delete", ("herbrand",), ())], tmap), [("delete", ("herbrand",), ())])


class ContainTest(unittest.TestCase):
    def setUp(self):
        self.book, self.complete = book_doc(), complete_doc()
        self.res = contain(self.book, self.complete, PROFILE)
        self.by_text = {m.unit.para.text: m for m in self.res.matches}

    def test_classes(self):
        m = self.by_text
        self.assertEqual(m[LONG[0]].cls, IDENTICAL)
        self.assertEqual(m["1.1 Introduction"].cls, IDENTICAL)
        self.assertEqual(m["This paragraph was written for the book only and appears nowhere else."].cls, BOOK_ONLY)
        swapped = m[LONG[4].replace("derivation", "proof")]
        self.assertEqual(swapped.cls, NEAR)
        self.assertIn(("replace", ("derivation",), ("proof",)), swapped.changes)
        letters = m["Definition 1.2. Let \U0001d434 be a sentence and \U0001d6e4 a set of sentences of the language."]
        self.assertEqual(letters.cls, NEAR)                     # phi -> A, the Gamma is the same letter
        self.assertEqual(letters.changes, [("replace", ("\u03c6",), ("a",))])

    def test_contents_and_front_are_book_only(self):
        for m in self.res.matches:
            if m.unit.block.kind in ("front", "chapter*"):
                self.assertEqual(m.cls, BOOK_ONLY)
        self.assertTrue(all(m.how == "contents" for m in self.res.matches if m.unit.block.kind == "chapter*"))

    def test_repeated_paragraph_resolved_by_position(self):
        proofs = [m for m in self.res.matches if m.unit.para.text == "Proof. Exercise."]
        self.assertEqual([m.target.block.id for m in proofs], ["b00004", "b00006"])

    def test_learned_map_and_substitutions(self):
        self.assertEqual(self.res.token_map.get("derivation"), "proof")
        rows = substitution_rows(self.res)
        self.assertEqual(rows[0][0], "derivation \u2192 proof")
        self.assertEqual(rows[0][4], 7)

    def test_findings_and_structure(self):
        types_ = sorted({f.type for f in contain_findings(self.res, PROFILE)})
        # derivation -> proof is learned and phi -> A is a metavariable: systematic, no near-match
        self.assertEqual(types_, ["book-only-block", "book-only-paragraph"])
        rows = structure_rows(self.res)
        chapter = [r for r in rows if r[1] == "chapter"][0]
        self.assertEqual((chapter[7], chapter[9]), ("matched", "7"))

    def test_near_match_needs_an_unsystematic_change(self):
        book = book_doc()
        book.blocks[3].paragraphs[1].text = LONG[0].replace("fundamental", "important")
        res = contain(book, complete_doc(), PROFILE)
        near = [f for f in contain_findings(res, PROFILE) if f.type == "near-match"]
        self.assertEqual(len(near), 1)
        self.assertIn("fundamental", near[0].detail)

    def test_order_differs(self):
        book = book_doc()
        sec = book.blocks[3]
        sec.paragraphs = [sec.paragraphs[0], sec.paragraphs[3], sec.paragraphs[1], sec.paragraphs[2]]
        for i, p in enumerate(sec.paragraphs):
            p.index = i
        res = contain(book, complete_doc(), PROFILE)
        # contain-order is disabled by default: no order-differs unless asked for
        self.assertEqual([f for f in contain_findings(res, PROFILE) if f.type == "order-differs"], [])
        order = [f for f in contain_findings(res, PROFILE, ["contain-order"]) if f.type == "order-differs"]
        self.assertEqual(order, [])                 # a move of two paragraphs is within the slack
        strict = dict(PROFILE, thresholds=dict(PROFILE.get("thresholds") or {}, contain_order_slack=0))
        res = contain(book, complete_doc(), strict)
        self.assertEqual([f for f in contain_findings(res, strict) if f.type == "order-differs"], [])
        order = [f for f in contain_findings(res, strict, ["contain-order"]) if f.type == "order-differs"]
        self.assertEqual(len(order), 1)
        self.assertEqual(order[0].check, "contain-order")

    def test_paragraph_cut_elsewhere_is_identical(self):
        book = book_doc()
        sec = book.blocks[3]
        texts = ["1.1 Introduction", LONG[0], "It comes in two formulations, the equivalence of which",
                 "we will prove. In its first formulation it says something fundamental about the relationship "
                 "between semantic consequence."]
        sec.paragraphs = [para(i, t) for i, t in enumerate(texts)]
        res = contain(book, complete_doc(), PROFILE)
        by_text = {m.unit.para.text: m for m in res.matches}
        self.assertEqual(by_text[texts[2]].cls, IDENTICAL)
        self.assertEqual((by_text[texts[3]].cls, by_text[texts[3]].how), (IDENTICAL, "seam"))

    def test_gap_between_matches_is_filled(self):
        complete, book = complete_doc(), book_doc()
        csec, bsec = complete.blocks[2], book.blocks[3]
        ctexts = ["7.1 Introduction", LONG[0], "1. \u2662\u03c6 \u2192 \u03c8", LONG[1], LONG[2]]
        btexts = ["1.1 Introduction", LONG[0], "1. \u25c7A \u2192 B", LONG[1], LONG[2]]
        csec.paragraphs = [para(i, t) for i, t in enumerate(ctexts)]
        bsec.paragraphs = [para(i, t) for i, t in enumerate(btexts)]
        res = contain(book, complete, PROFILE)
        m = {x.unit.para.text: x for x in res.matches}[btexts[2]]
        self.assertEqual((m.how, m.target.para.text), ("gap", ctexts[2]))

    def test_deterministic(self):
        again = contain(book_doc(), complete_doc(), PROFILE)
        self.assertEqual([(m.cls, m.how, m.target.pos if m.target else None) for m in self.res.matches],
                         [(m.cls, m.how, m.target.pos if m.target else None) for m in again.matches])


class MismatchTest(unittest.TestCase):
    def _identity_alignment(self, a, b):
        pairs = []
        for i, (x, y) in enumerate(zip(a.blocks, b.blocks)):
            pairs.append(BlockPair(i, x, y, MATCHED, paragraphs=[([k], [k]) for k in range(len(x.paragraphs))]))
        return Alignment(pairs, 1.0)

    def test_only_unsystematic_differences_count(self):
        src_book, src_complete = book_doc(), complete_doc()
        tgt_book, tgt_complete = book_doc(), complete_doc()
        # the translated book adds words to one paragraph that its complete text does not have
        p = tgt_book.blocks[6].paragraphs[0]
        p.text = "Theorem 1.3. Every consistent set of sentences is satisfiable in some countable structure."
        src = contain(src_book, src_complete, PROFILE)
        tgt = contain(tgt_book, tgt_complete, PROFILE)
        mm = containment_mismatches(src, tgt, self._identity_alignment(src_book, tgt_book),
                                    self._identity_alignment(src_complete, tgt_complete), src.params)
        self.assertEqual(len(mm), 1)
        self.assertEqual((mm[0].src.state, mm[0].tgt.state), ("same", "changed"))
        self.assertEqual(mm[0].tgt.residual, [("insert", (), ("countable",))])
        # contain-mismatch is disabled by default: the table has the row, the findings only on request
        self.assertEqual(mismatch_findings(mm, src, tgt, PROFILE), [])
        found = mismatch_findings(mm, src, tgt, PROFILE, ["contain-mismatch"])
        self.assertEqual([(f.check, f.type) for f in found], [("contain-mismatch", "containment-mismatch")])


if __name__ == "__main__":
    unittest.main()
