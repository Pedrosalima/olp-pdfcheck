# Sample for the end-to-end test

Two small documents written for the test (elementary set theory and
induction, four pages each): `sample-en.tex` is the source and
`sample-pt.tex` its Brazilian Portuguese translation, with defects put in
on purpose. Both use the `book` class with `hyperref` and `amsthm`, so the
PDFs have named destinations of the kinds the Open Logic profile knows:
chapter, section, definition, theorem, proposition, example, proof, list
item, equation, footnote, figure and citation. `sample-glossary.tsv` is a
six-term glossary for the glossary check.

`tests/test_sample.py` runs `compare` (with the glossary) and `inspect` on
the two PDFs and checks the findings against a closed list: every seeded
defect must be found with its type and block, and nothing else may be
reported.

## Seeded defects (in `sample-pt.tex`)

| defect | where | found as |
|---|---|---|
| a block left out (the last example of chapter 1) | Example 1.6 | `anchor-source-only` |
| a symbol replaced in a formula (an intersection became a union) | Theorem 1.5 | `math-diff` (`swap -∩ +∪`) |
| a different number (9 subsets instead of 8) | Example 1.2 | `number-diff` |
| a cross-reference to another target (Proposition 1.3 instead of Theorem 2.2) | proof of Proposition 2.5 | `xref-diff` |
| a citation left out | Section 1.1 | `citation-diff` |
| a sentence left in English | Section 2.3, paragraph 2 | `inspect`: `source-language-residue`; `compare`: **expected miss** with the default thresholds (see below) |
| a repeated word ("de de") | Section 2.3 | `repeated-word` |
| an unresolved reference (`??`) | Section 2.3 | `unresolved-reference`, and `xref-diff` (its link is missing) |
| markup printed as text (`!!{...}`) | Section 2.3 | `raw-markup` |
| a word outside the glossary ("aplicação" for *function*) | Proposition 2.5 | `glossary-miss` |
| a translator's note, marked "(N. do T.)" | Definition 2.4 | listed in `translator-notes.tsv` (not a finding) |
| an image painted over the text (a grey inline image, `\pdfliteral`) | end of Definition 2.1, start of Theorem 2.2 | `image-over-text` (anchored on Definition 2.1, the first line it covers) |

Paragraphs without defects, with formulas (Definition 1.4 with two
numbered equations, Example 2.3 with a numbered equation and fractions,
the proofs), give no finding; `inspect` of the source PDF gives none.

**Expected miss.** In `compare`, the English sentence is found by
`untranslated-segment` and `source-language-residue` only when the marker
words of the source language can be learned from the two PDFs. With the
default thresholds (a word written in lowercase at least 20 times in the
source and at most 2 % as often in the translation) a four-page document
yields one marker word, partly because the English sentence itself raises
the rate of English words in the translation. The test documents the miss
and runs `compare` a second time with `residue_marker_min_count` 10 and
`residue_marker_max_rate` 0.1, where both checks report the sentence.
`inspect` finds it with the `residue_words` of the language file.

## Regenerating the PDFs

Compile each file three times with `pdflatex` (TeX Live or MiKTeX; the
packages used are `fontenc`, `lmodern`, `geometry`, `amsmath`, `amssymb`,
`amsthm`, `etoolbox`, `aliascnt` and `hyperref`), in a scratch folder:

```
pdflatex -interaction=nonstopmode -halt-on-error sample-en.tex
pdflatex -interaction=nonstopmode -halt-on-error sample-en.tex
pdflatex -interaction=nonstopmode -halt-on-error sample-en.tex
pdflatex -interaction=nonstopmode -halt-on-error sample-pt.tex
pdflatex -interaction=nonstopmode -halt-on-error sample-pt.tex
pdflatex -interaction=nonstopmode -halt-on-error sample-pt.tex
```

and copy the two PDFs here. `sample-pt.tex` reports one undefined
reference: it is one of the seeded defects. Another TeX distribution may
set the text slightly differently; the test then may need its expected
anchors checked again.
