"""Smoke tests of the core: configuration, registry, alignment, text helpers.

Run from the tool folder with ``python -m unittest discover -s tests``.

The end-to-end test runs only when two PDFs are given through the
environment variables ``OLP_PDFCHECK_TEST_SOURCE`` and
``OLP_PDFCHECK_TEST_TARGET`` (with ``OLP_PDFCHECK_TEST_TARGET_LANG``, a
language file, optional); it needs poppler.
"""

import os
import re
import sys
import tempfile
import types
import unittest
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOL_DIR))

from olp_pdfcheck import config  # noqa: E402
from olp_pdfcheck.align import (MATCHED, NUMBER_MISMATCH, SOURCE_ONLY, Alignment, BlockPair,  # noqa: E402
                                align_anchor_sequences)
from olp_pdfcheck.checks import CHECKS, PairContext, assign_ids, check, load_builtin_checks, run_checks  # noqa: E402
from olp_pdfcheck.extract import dest_kind  # noqa: E402
from olp_pdfcheck.layout import compose_accents, font_is_bold, font_is_italic  # noqa: E402
from olp_pdfcheck.segment import Block, letters_only  # noqa: E402


def block(seq, kind, number=None, label=None):
    return Block(id=f"b{seq:05d}", seq=seq, kind=kind, dest=f"{kind}.{seq}", label=label, number=number,
                 title=None, heading_issue=None, page_first=1, page_last=1, path="")


class ConfigTest(unittest.TestCase):
    def test_profile_and_languages_load(self):
        profile = config.load_profile()
        self.assertEqual(profile["name"], "openlogic")
        for name in ("en.json", "pt-BR.json", "TEMPLATE.json"):
            lang = config.load_language(TOOL_DIR / "languages" / name)
            self.assertIn("labels", lang)

    def test_label_kinds(self):
        lang = config.load_language(TOOL_DIR / "languages" / "en.json")
        self.assertEqual(config.label_kinds(lang, "theorem"), ["thm"])
        self.assertEqual(config.label_kinds(lang, "Nonsense"), [])


class RegistryTest(unittest.TestCase):
    def test_anchor_checks_registered(self):
        load_builtin_checks()
        for name in ("anchor-source-only", "anchor-target-only", "anchor-number-mismatch",
                     "anchor-label-mismatch", "anchor-order"):
            self.assertIn(name, CHECKS)

    def test_pair_checks_on_synthetic_alignment(self):
        load_builtin_checks()
        profile = config.load_profile()
        pairs = [
            BlockPair(0, block(1, "thm", "1.1"), block(1, "thm", "1.1"), MATCHED),
            BlockPair(1, block(2, "thm", "1.2"), block(2, "thm", "1.3"), NUMBER_MISMATCH),
            BlockPair(2, block(3, "defn", "1.4"), None, SOURCE_ONLY),
        ]
        docs = [types.SimpleNamespace(blocks=[p.src for p in pairs if p.src], page_labels={}),
                types.SimpleNamespace(blocks=[p.tgt for p in pairs if p.tgt], page_labels={})]
        ctx = PairContext(docs[0], docs[1], Alignment(pairs, 1.0), profile)
        findings = assign_ids(run_checks("pair", ctx, profile))
        found_types = sorted(f.type for f in findings)
        self.assertEqual(found_types, ["anchor-number-mismatch", "anchor-source-only"])
        self.assertTrue(all(f.id and f.severity and f.analysis == "B" for f in findings))

    def test_new_check_registers_and_runs(self):
        profile = config.load_profile()

        @check("smoke-every-pair", analysis="B", scope="pair", enabled=False)
        def every_pair(ctx):
            for pair in ctx.alignment.pairs:
                yield ctx.finding("smoke-every-pair", pair=pair, detail="seen")

        try:
            pairs = [BlockPair(0, block(1, "thm", "1"), block(1, "thm", "1"), MATCHED)]
            ctx = PairContext(None, None, Alignment(pairs, 1.0), profile)
            self.assertEqual(run_checks("pair", ctx, profile, only=[]), [])  # disabled by default
            found = run_checks("pair", ctx, profile, only=["smoke-every-pair"])
            self.assertEqual([f.detail for f in found], ["seen"])
        finally:
            CHECKS.pop("smoke-every-pair", None)


class AlignmentTest(unittest.TestCase):
    def test_extra_and_missing_blocks(self):
        src = [block(1, "section", "1.1"), block(2, "thm", "1.1"), block(3, "proof"), block(4, "defn", "1.2")]
        tgt = [block(1, "section", "1.1"), block(2, "thm", "1.1"), block(3, "ex", "1.2"), block(4, "defn", "1.2")]
        pairs = align_anchor_sequences(src, tgt)
        self.assertIn((0, 0), pairs)
        self.assertIn((1, 1), pairs)
        self.assertIn((3, 3), pairs)
        self.assertIn((2, None), pairs)
        self.assertIn((None, 2), pairs)


class TextHelpersTest(unittest.TestCase):
    def test_dest_kind(self):
        self.assertEqual(dest_kind("thm.12"), "thm")
        self.assertEqual(dest_kind("section*.3"), "section*")
        self.assertEqual(dest_kind("glo:term"), "glo")

    def test_font_names(self):
        self.assertTrue(font_is_italic("Baskervaldx-Ita"))
        self.assertTrue(font_is_bold("Baskervaldx-Bol"))
        self.assertTrue(font_is_italic("URWPalladioL-Ital"))
        self.assertFalse(font_is_bold("Baskervaldx-Reg"))

    def test_accents_and_letters(self):
        self.assertEqual(compose_accents("Schr\u00a8oder"), "Schr\u00f6der")
        self.assertEqual(compose_accents("L \u00a8owenheim"), "L\u00f6wenheim")
        self.assertEqual(letters_only("A-b, c1!"), "abc")


class SourceTest(unittest.TestCase):
    def test_source_is_ascii(self):
        """Language-dependent text lives in language files, never in the code."""
        for path in sorted((TOOL_DIR / "olp_pdfcheck").rglob("*.py")):
            text = path.read_text(encoding="utf-8")
            bad = [m.group(0) for m in re.finditer(r"[^\x00-\x7f]", text)]
            self.assertEqual(bad, [], f"non-ASCII characters in {path.name}")

    def test_source_has_no_target_language_words(self):
        lang = config.load_language(TOOL_DIR / "languages" / "pt-BR.json")
        en = config.load_language(TOOL_DIR / "languages" / "en.json")
        english = {w.casefold() for ws in en["labels"].values() for w in ws}
        words = {w for ws in lang["labels"].values() for w in ws}
        words |= {w for ws in lang.get("words", {}).values() for w in (ws if isinstance(ws, list) else [ws])}
        words = {w for w in words if len(w) >= 4 and w.casefold() not in english}
        for path in sorted((TOOL_DIR / "olp_pdfcheck").rglob("*.py")):
            text = path.read_text(encoding="utf-8")
            found = [w for w in sorted(words) if re.search(r"\b" + re.escape(w) + r"\b", text)]
            self.assertEqual(found, [], f"target-language words in {path.name}")


@unittest.skipUnless(os.environ.get("OLP_PDFCHECK_TEST_SOURCE") and os.environ.get("OLP_PDFCHECK_TEST_TARGET"),
                     "set OLP_PDFCHECK_TEST_SOURCE and OLP_PDFCHECK_TEST_TARGET to run")
class EndToEndTest(unittest.TestCase):
    def test_compare_writes_all_files(self):
        from olp_pdfcheck import cli
        target_lang = os.environ.get("OLP_PDFCHECK_TEST_TARGET_LANG", str(TOOL_DIR / "languages" / "pt-BR.json"))
        with tempfile.TemporaryDirectory() as out:
            code = cli.main(["compare", os.environ["OLP_PDFCHECK_TEST_SOURCE"], os.environ["OLP_PDFCHECK_TEST_TARGET"],
                             "--src-lang", str(TOOL_DIR / "languages" / "en.json"), "--tgt-lang", target_lang,
                             "-o", out, "--quiet", "--no-cache"])
            self.assertEqual(code, 0)
            for name in ("summary.md", "summary.json", "inventory.tsv", "anchors.tsv", "blocks.jsonl",
                         "findings.tsv", "findings.json"):
                self.assertTrue((Path(out) / name).is_file(), name)


if __name__ == "__main__":
    unittest.main()
