# olp-pdfcheck

`olp-pdfcheck` compares the PDF of a translation of the Open Logic Text with
the PDF of the English text it was made from, and examines each PDF by
itself. It reads only the PDFs (text, positions, fonts, named destinations,
links, bookmarks) and reports, block by block, what differs mechanically:
missing or extra blocks, formulas, numbers, cross-references, citations,
footnotes, text left in the source language, terms that do not follow a
glossary, and visible defects such as `??`, markup printed as text or lines
running out of the page. A third analysis matches the paragraphs of a book
of the Open Logic Text with those of the complete text in the same language.

What it does not do:

- it does not judge the quality of a translation: it points to places where
  the two PDFs differ in ways that can be measured, and a person decides
  whether each one is an error;
- it does not read the LaTeX sources, and does not need them;
- it uses no network and no language model; it is deterministic: two runs
  on the same PDFs with the same settings write identical files.

Contents: [Requirements and installation](#requirements-and-installation) ·
[Running](#running) · [Output](#output) ·
[Using the findings](#using-the-findings) · [Checks](#checks) ·
[Configuring another language](#configuring-another-language) ·
[Other books and projects](#other-books-and-projects-the-profile) ·
[What it does not detect](#what-it-does-not-detect) ·
[Tests and new checks](#tests-and-new-checks)

## Requirements and installation

- **Python 3.9 or later.** The code uses only syntax and library functions
  that exist in Python 3.9 (checked by parsing every module with the 3.9
  grammar); it has been run with Python 3.11.
- **pypdf** 6.9 or later (it has been run with 6.9.1; older versions have
  not been tried). It is the only Python package needed besides the
  standard library.
- **poppler-utils**: the tool runs `pdftohtml` (only that program). Versions
  older than 0.86 are refused, and so are the Xpdf programs of the same
  name, which write a different XML. It has been run with poppler 24.04.

Installing poppler:

- Linux: the distribution package `poppler-utils` (Debian, Ubuntu, Fedora
  and others).
- macOS: the Homebrew formula `poppler`.
- Windows: a Windows build of poppler, for example the one that comes with
  MiKTeX (its `miktex\bin\x64` folder holds `pdftohtml.exe`) or the
  `poppler` package of conda-forge.

The tool looks for `pdftohtml` in the folder given with `--poppler-dir`,
then in the folder named by the environment variable `OLP_PDFCHECK_POPPLER`,
then on `PATH`, and checks its version before doing anything. If no usable
`pdftohtml` is found it stops with a message saying what it tried.

The tool has only been run on Windows. It contains no
Windows paths or commands (programs are run without a shell, files are read
and written as UTF-8 with `\n` line ends, the output names no absolute
path), but it has not been run on Linux or macOS.

To use it from its folder, install `pypdf` and run the package with
`python -m olp_pdfcheck`:

```
python -m pip install -r requirements.txt
python -m olp_pdfcheck --version
```

To install the command `olp-pdfcheck` (for example in a virtual
environment), from the tool's folder:

```
python -m pip install --no-build-isolation .
```

(`--no-build-isolation` builds with the `setuptools` already installed;
without it pip downloads `setuptools` first; with a `setuptools` older than 70.1 the package `wheel` must be installed too.) The installed command is the
same program as `python -m olp_pdfcheck`. The default profile and the
language files are installed with it; `--lang`, `--src-lang` and
`--tgt-lang` accept the bare name of a bundled language file (`en`,
`pt-BR`) as well as a path.

## Running

The examples run from the tool's folder, on the small sample of
`tests/sample` (a four-page source document and a translation with defects
put in on purpose; see `tests/sample/README.md`).

**Compare a translation with its source** (both PDFs are also checked by
themselves):

```
python -m olp_pdfcheck compare tests/sample/sample-en.pdf tests/sample/sample-pt.pdf --src-lang languages/en.json --tgt-lang languages/pt-BR.json -o out/sample-compare
```

**With a glossary** (the glossary checks report nothing without one):

```
python -m olp_pdfcheck compare tests/sample/sample-en.pdf tests/sample/sample-pt.pdf --src-lang languages/en.json --tgt-lang languages/pt-BR.json --glossary tests/sample/sample-glossary.tsv -o out/sample-glossary
```

**Check one PDF by itself** (only the checks of analysis A, plus the
residue words of its language file):

```
python -m olp_pdfcheck inspect tests/sample/sample-pt.pdf --lang languages/pt-BR.json -o out/sample-inspect
```

**Run only some checks**, or a check that is off by default (here
`emphasis-diff`):

```
python -m olp_pdfcheck compare tests/sample/sample-en.pdf tests/sample/sample-pt.pdf --src-lang languages/en.json --tgt-lang languages/pt-BR.json --checks math-diff,emphasis-diff -o out/sample-math
```

**Propose a language file** for the translation, from the words printed in
its headings, cross-references and footnotes (see
[Configuring another language](#configuring-another-language)):

```
python -m olp_pdfcheck learn-labels tests/sample/sample-en.pdf tests/sample/sample-pt.pdf --src-lang languages/en.json --code pt-BR -o out/proposal.json
```

**List the checks**, with their analysis, scope, whether they run by
default (with the default profile), the finding types they report and a
description, one per line, tab-separated:

```
python -m olp_pdfcheck list-checks
```

**Books contained in the complete text.** The Open Logic Text is built as
a complete text and as books that re-use its content with another layout,
another numbering and options that select variants (one proof system,
other formula letters, some words replaced by others). `contain` matches
every paragraph of a book with the complete text in the same language;
`contain-compare` does it for a book and for its translation and shows
where the two languages disagree. These two examples use the installed
command, in a folder holding the PDFs of the SPT book and of the complete
text in both languages:

```
olp-pdfcheck contain spt-screen-en.pdf complete-en.pdf --lang en -o spt-en
olp-pdfcheck contain-compare spt-screen-en.pdf spt-screen-pt.pdf complete-en.pdf complete-pt.pdf --src-lang en --tgt-lang pt-BR -o spt-pair
```

`contain` also takes `--checks` (`contain-order` is off by default; see
[Checks](#checks)):

```
olp-pdfcheck contain spt-screen-en.pdf complete-en.pdf --lang en --checks contain,contain-order -o spt-en-order
```

Messages such as `Multiple definitions in dictionary at byte ... for key
/ViewerPreferences` come from pypdf reading PDFs that define a key twice;
they are harmless.

**Common options.** `--profile FILE` (default `profiles/openlogic.json`),
`--poppler-dir DIR`, `--cache-dir DIR`, `--no-cache`, `--quiet`. `inspect`,
`compare`, `contain` and `contain-compare` take `--checks a,b,...`: only
the checks named run, whether or not they are on by default.

**Cache.** Extracting the text, destinations and links of a long PDF takes
a while (some 10 to 11 s for a PDF of about 1100 pages). The result is
kept as gzip-compressed JSON, named by the SHA-256 of the PDF and the
version of the extractor, in `--cache-dir`, else in the folder named by
`OLP_PDFCHECK_CACHE`, else in `~/.cache/olp-pdfcheck`. A second run on the
same PDF skips poppler; a changed PDF or a new extractor version is
extracted again. `--no-cache` neither reads nor writes it. The rules that
come after the extraction (roles of the lines, blocks, paragraphs,
footnotes) run every time; their version is written as
`segmentation_version` in `summary.json`.

## Output

All files are UTF-8 with `\n` line ends, rows in a stable order, and
without dates or absolute paths, so two runs can be compared file by file.

### `compare`

| file | contents |
|---|---|
| `summary.md`, `summary.json` | the summary (below) |
| `findings.tsv`, `findings.json` | one finding per row (columns below) |
| `anchors.tsv` | one row per aligned block: kind, status, printed label, number, page, destination and title on each side |
| `blocks.jsonl` | one aligned block per line, with the text, pages and paragraphs of both sides and the paragraph alignment; meant for reading the two texts side by side |
| `inventory.tsv` | counts of every element of each PDF: pages, blocks and destinations by kind, list items, equations, bibliography entries, footnotes, translator's notes, links by kind, bookmarks |
| `inventory-by-chapter.tsv` | the same per chapter of each PDF |
| `characters.tsv` | every non-ASCII character and every ASCII character used by markup, per font: count, Unicode name and category, a flag (`replacement`, `private-use`, `control`, `ligature`, `combining`, `spacing-accent`, `markup-char`, ...), first page and an example line |
| `translator-notes.tsv` | every translator's note: page, mark, destination, calling block, chapter, text |
| `math-substitutions.tsv` | every replacement of a math token between aligned blocks, with its count and the blocks |
| `math-changes.tsv` | every single math change behind the `math-diff` findings, one per row and without truncation: pair (the number of the aligned pair of blocks, as in `blocks.jsonl`), anchor, page on each side, kind (`missing`, `extra`, `swap`, `script`, `word`), the tokens removed and added, whether the same replacement is repeated in many blocks (`repeated`), and the context on each side |
| `volumes.tsv` | per part and chapter: blocks, paragraphs, words and characters on both sides, and their ratios |
| `glossary-summary.tsv` | with `--glossary`: per term, occurrences and blocks with and without an approved form, coverage, and the words used instead |

`inspect` writes `summary.md`, `summary.json`, `findings.tsv`,
`findings.json`, `inventory.tsv`, `blocks.jsonl`, `footnotes.jsonl` and the
tables that concern one PDF (`characters.tsv`, `inventory-by-chapter.tsv`,
`translator-notes.tsv`).

**Columns of `findings.tsv`**

| column | meaning |
|---|---|
| `id` | stable identifier: check, scope, anchor and a running number |
| `check` | the check that reported it |
| `type` | the kind of finding (lowercase, with hyphens) |
| `severity` | `high` (content missing or garbage the reader sees), `medium` (a probable difference to look at), `low` (a weak hint or a cosmetic matter); set per type in the profile |
| `scope` | `source` or `target` (one PDF), `pair` (a difference between the two), `chapter` (a count per chapter) |
| `anchor` | the block, as printed: `thm 4.12`, `section 4.3 ¶2`; blocks without a number by position (`proof #22`) or title |
| `path` | part › chapter › section of the block |
| `page_source`, `page_target` | page in the PDF file (1 = first page), followed by the printed page number when it differs |
| `text_source`, `text_target` | an excerpt of at most 300 characters containing the difference |
| `detail` | what differs, in a compact form meant for filtering (for example `swap -∩ +∪`, `-8 +9`, `-thm:2.2 +prop:1.3`) |
| `analysis` | `A` (one PDF), `B` (the pair) or `E` (book and complete text) |

**`mirrored`.** In `compare`, every finding of analysis A ends its `detail`
with `mirrored=yes` when the aligned block of the other PDF has a finding of
the same type, `mirrored=no` when it has not, and `mirrored=unaligned` when
the block has no counterpart. `mirrored=yes` usually means the defect comes
from the source (or from the layout of both), `mirrored=no` that it belongs
to one PDF only.

**Reading `summary.md`.** It gives the two files (name, pages, language,
SHA-256), then the alignment: how many blocks were paired, the size ratio of
the translation, and the share of paired blocks with the same number of
paragraphs and the same math, numbers and links (compared as multisets, as
the checks do). On PDFs that align well these shares are high; a low share
of the same number of paragraphs or the same links usually means a
configuration problem (see below) rather than a translation problem. The
table of anchors by kind shows, for each kind of block, how many were
matched and how many are on one side only, have a different number, a
printed label of another kind, or a number that could not be read. Then
come the findings, by analysis and severity and by type, and the
inventory of both PDFs side by side.

### `contain` and `contain-compare`

`contain` writes:

- `containment.tsv`: one row per book paragraph: block, anchor, page,
  class (`identical`, `near`, `book-only`), how it was matched, the
  complete-text block and page, the similarity, whether it is in the order
  of the complete text (`in_order`), and the word-by-word difference;
- `book-only.tsv`, `book-only.jsonl`: what belongs to the book only, by
  block, with page and full text;
- `substitutions.tsv`: the word-by-word changes of the near matches
  (complete → book), most frequent first, with examples;
- `structure.tsv`: the parts, chapters and sections of the book with the
  part, chapter or section of the complete text most of their content comes
  from (or `book-only`);
- `summary.md`, `summary.json`: coverage by class (paragraphs, letters,
  words), how the paragraphs were matched, blocks by kind and class, the
  word substitutions learned, the chapters of the complete text used;
- `findings.tsv`, `findings.json`.

Paragraphs are compared by their letters (numbers, accents, ligatures and
mathematical letter styles are left out, since the numbering of a book is
not that of the complete text), in passes: unique exact matches first,
then repeated or short paragraphs by their position between those, near
matches (similarity of the words at least 0.8; one-letter metavariables may
differ), paragraphs that are a part of a complete-text paragraph or two of
them joined, formula paragraphs (same symbols and words), paragraphs cut at
another place by a page break, and paragraphs that share a long run of
words. Word substitutions that a book makes consistently (`derivation →
proof`) are learned from the near matches and used for a second round.
The table of contents of the book is never matched.

`contain-compare` runs `contain` for a book and for its translation and
aligns the two books as `compare` does. Each aligned paragraph gets a state
on each side: `same` (in its complete text, with at most systematic
differences: metavariables, learned substitutions, words moved to a
neighbouring paragraph), `changed` (other word differences) or `absent`.
Paragraphs whose state differs between the two languages are written to
`containment-mismatch.tsv` (with the residual words of each side); the
summary counts them by pair of states. Figure and table captions are left
out (their surrounding text depends on the layout).

## Using the findings

A finding says where to look, not what is wrong: it is a place where the
PDFs differ or show the sign of a defect, and whether it is an error, a
correction of the source or an effect of the extraction is decided by
reading. A place counts as checked only once its page has been looked at
in the PDF or the passage has been read in the source; the tool's output
alone does not settle it. No findings does not mean no defects: the tool
reports only what it can measure (see
[What it does not detect](#what-it-does-not-detect)), and a check that is
off, a threshold or a missing glossary leave whole kinds of defect
unreported. Do not change the book to make a finding go away: change the
text only where reading shows it is wrong; a correct passage that keeps
being reported is a matter for the profile, the language file or the
thresholds, or a finding to leave as known.

## Checks

Analysis A checks one PDF (in `inspect`, and on each side in `compare`);
analysis B compares the aligned blocks of the pair (`compare`); analysis E
is `contain` and `contain-compare`. "Default" says whether the check runs
without `--checks` under the default profile.

| check | analysis | finding types (default severity) | default | what it reports |
|---|---|---|---|---|
| `duplicate-paragraph` | A | `duplicate-paragraph-adjacent` (medium), `duplicate-paragraph-distant` (low) | on | the same paragraph (12 words or more) printed twice: right after itself, or somewhere else in the PDF |
| `duplicate-sentence` | A | `duplicate-sentence` (medium) | on | the same sentence (5 words or more) twice in a row inside a block |
| `empty-block` | A | `empty-block` (medium) | on | a structural destination followed by no text |
| `footnote-orphan` | A | `footnote-orphan` (high) | on | a footnote call without a note on its page, a call whose target is missing, or a note without a call |
| `footnote-without-anchor` | A | `footnote-without-anchor` (low) | on | a footnote recognised by its composition that has no footnote destination (its call is not a link) |
| `heading-overflow` | A | `heading-overflow` (medium) | on | a part, chapter or section heading that runs out of the text block |
| `image-over-text` | A | `image-over-text` (high) | on | an image painted over body or footnote text (at least 5 % of the image area on text lines, `image_over_text_min_share`); text set around an image is not covered |
| `loose-accent` | A | `loose-accent` (low) | **off** | a spacing or combining accent left next to a letter after accent composition |
| `missing-glyph` | A | `missing-glyph` (high) | on | U+FFFD anywhere; private-use, control or unassigned characters in text fonts |
| `outline-heading-mismatch` | A | `outline-heading-mismatch` (medium) | on | a bookmark title that differs from the printed heading it points to (`missing-symbol` when the printed heading only adds symbols that are not Latin letters, `short-title`, otherwise `different`) |
| `overfull-line` | A | `overfull-line` (low) | on | a body or footnote line that runs out of the text block; consecutive lines that stick out because of one object (a tall brace, a column of rule labels at the same place and in the same font) give one finding, with `lines:N` in the detail |
| `raw-markup` | A | `raw-markup` (high) | on | markup printed as text in a text font: TeX commands, braces, `$`, `#1`, the project's own macros (`!!{`, ...) |
| `repeated-word` | A | `repeated-word` (low) | on | the same word twice in a row ("the the"); the list includes legitimate repetitions ("that that", a word quoted after itself), which only a reader can tell apart |
| `residue-words` | A | `source-language-residue` (medium), `residue-in-title` (low), `residue-in-bibliography` (low) | on (`inspect` only) | stretches dense in the `residue_words` of the language file (words of the source language) |
| `running-head-mismatch` | A | `running-head-mismatch` (medium) | on | a running head that is not the title of the chapter or section in force |
| `running-head-overflow` | A | `running-head-overflow` (medium) | on | a running head or foot out of the text block, or running into the page number |
| `running-head-wrapped` | A | `running-head-wrapped` (medium) | on | a running head printed on two lines (a title too long for the head line) |
| `stranded-heading` | A | `stranded-heading` (low) | on | a section heading printed as the last line of its page |
| `toc-overflow` | A | `toc-overflow` (medium) | on | a table-of-contents line whose title runs into its page number, whose number runs into its title, or whose page number passes the margin |
| `translator-note-in-body` | A | `translator-note-in-body` (medium) | on | a translator's-note marker printed in body text at body size |
| `translator-note-in-heading` | A | `translator-note-in-heading` (medium) | on | the call of a translator's note in a part, chapter or section heading |
| `translator-note-repeated` | A | `translator-note-repeated` (medium) | on | two translator's notes with the same text |
| `unresolved-reference` | A | `unresolved-reference` (high) | on | `??` or `[?]` printed; links and bookmarks to destinations that do not exist |
| `anchor-label-mismatch` | B | `anchor-label-mismatch` (medium) | on | the printed label of a target block is not a word of its kind in the target language file (a known word of the kind anywhere in a heading set like a label, "Second proof", counts as its label) |
| `anchor-number-mismatch` | B | `anchor-number-mismatch` (high) | on | aligned blocks print different numbers |
| `anchor-order` | B | `anchor-order` (high) | on | a block with the same kind and number on both sides, in another position |
| `anchor-source-only` | B | `anchor-source-only` (high) | on | a block of the source with no counterpart in the translation |
| `anchor-target-only` | B | `anchor-target-only` (high) | on | a block of the translation with no counterpart in the source |
| `bibliography-diff` | B | `bibliography-diff` (medium) | on | a bibliography entry in one PDF only |
| `citation-diff` | B | `citation-diff` (medium) | on | the citations (links to bibliography entries) of an aligned block differ |
| `emphasis-diff` | B | `emphasis-diff` (low) | **off** | an aligned paragraph with a different number of emphasised runs |
| `equation-diff` | B | `equation-diff` (high) | on | the tags of the numbered equations of aligned blocks differ |
| `float-diff` | B | `float-diff` (medium) | on | a figure or table with a caption on one side only, or a chapter with a different number of floats |
| `footnote-diff` | B | `footnote-diff` (low) | on | a chapter with a different number of footnotes (translator's notes left out), or n-th notes that differ in numbers, symbols or links |
| `glossary-miss` | B | `glossary-miss` (low) | on (needs `--glossary`) | a glossary term in a source block none of whose approved forms is in the target block, for terms that are translated by an approved form almost everywhere else; forms are matched with the `inflection` of the language file, across a hyphen at a line end, and terms with a period (abbreviations) literally |
| `glossary-miss-ambiguous` | B | `glossary-miss-ambiguous` (low) | **off** (needs `--glossary`) | the same for terms often translated otherwise (coverage below 0.9 in 4 blocks or more); `glossary-summary.tsv` lists these terms in full either way |
| `length-outlier` | B | `length-outlier-short` (medium), `length-outlier-long` (low) | on | aligned paragraphs (or blocks) whose size ratio is far from that of the whole pair, confirmed in the neighbouring blocks |
| `list-diff` | B | `list-diff` (medium) | on | aligned blocks with a different number of list items or other item labels |
| `math-diff` | B | `math-diff` (high), `math-style` (low) | on | the math of an aligned block differs (as a multiset, so the reading order does not count); `math-style` when the only change is a letter set in another kind of font; every change is in `math-changes.tsv` |
| `math-systematic` | B | `math-systematic` (low) | on | informative: the same math replacement in many blocks, once per replacement, pointing to `math-substitutions.tsv`; each of those blocks keeps its own `math-diff` (a repeated replacement may be a deliberate correction or the same mistake made many times) |
| `number-diff` | B | `number-diff` (low) | on | the numbers printed in the text of an aligned block differ (numbers inside links and formulas are left out) |
| `paragraph-count-diff` | B | `paragraph-missing` (medium), `paragraph-extra` (low), `paragraph-merged` (low), `paragraph-split` (low) | on | a paragraph with no counterpart, confirmed by the sizes; merges and splits only with `paragraph_report_merges` = 1 |
| `sentence-count-diff` | B | `sentence-count-diff` (low) | **off** | aligned paragraphs with a different number of sentences and a size deviation in the same direction |
| `source-language-residue` | B | `source-language-residue` (medium), `residue-in-title` (low), `residue-in-bibliography` (low) | on | stretches of the translation dense in marker words of the source language (learned from the two PDFs); in titles and in the bibliography they are reported apart, at low severity |
| `untranslated-segment` | B | `untranslated-segment` (medium) | on | a run of 5 or more words identical in the source and the target of an aligned block (names, titles, quotations and formulas left out) |
| `url-diff` | B | `url-diff` (medium) | on | the web links of an aligned block differ |
| `xref-diff` | B | `xref-diff` (high) | on | the targets of the cross-references of an aligned block differ |
| `xref-label-mismatch` | B | `xref-label-mismatch` (medium) | on | the word printed with a cross-reference is the label of another kind of block |
| `contain` | E | `book-only-block` (low), `book-only-paragraph` (medium), `near-match` (low) | on | a book block, or a paragraph of a matched block, not found in the complete text; a paragraph found with a change that is not systematic |
| `contain-order` | E | `order-differs` (low) | **off** | matched paragraphs out of the complete text's order within a chapter of the book |
| `contain-mismatch` | E | `containment-mismatch` (low) | **off** | aligned paragraphs of a book and its translation whose states differ (`contain-compare`) |

A check is off by default when, measured on real PDFs, most of what it
reported was noise. The proportion of findings that described something
real, on samples read by hand (findings judged / precision):
`emphasis-diff` 11 / about 10 % (italic table headings and proof trees
land in neighbouring paragraphs); `sentence-count-diff` 3 / 0 % (sentences
joined or split by the translator); `loose-accent` near 0 % on PDFs whose
accents are composed by overlay; `order-differs` 30 / about 17 % (the
complete text repeats near-identical paragraphs for each proof system, and
the wrong copy gets matched); `containment-mismatch` 30 / about 7 % (text
around figures and diagrams is extracted differently from PDF to PDF).
`contain-order` and `contain-mismatch` still write their tables (the
`in_order` column of `containment.tsv`, `containment-mismatch.tsv`): they
are a list to review, not an alarm.

Other low severities have the same reason, measured in the same way
(findings that described something real / findings judged): `near-match`
(about 50 %: diagrams and tables glued to a paragraph), `number-diff` (23
of 34: numbers of proof tables and diagrams that the layout moves),
`math-style` (18 of 27), `glossary-miss` (38 of 50 before the inflection
rules and the rules for abbreviations and line-end hyphens, which removed
9 of the 12 false findings of that sample and none of the real ones),
`glossary-miss-ambiguous` (22 of 50: most are polysemy, irregular
inflection or a deliberate rewording, which only a reader can tell; off by
default for that reason) and `repeated-word` (all 8 findings judged in a
source PDF were typing errors, none of the 4 judged in a translation was:
a function named by a numeral followed by that numeral, a noun followed by
the same word as a verb). `book-only-block` is low because it is
information (a book has material of its own), not a difference.

Types whose findings judged were all real (samples of up to 31 findings
per type and side): `overfull-line`, `toc-overflow`,
`duplicate-paragraph-distant`, `outline-heading-mismatch`,
`running-head-wrapped`, `running-head-mismatch`, `stranded-heading`,
`heading-overflow`, `footnote-without-anchor`, `xref-diff`, `list-diff`,
`url-diff`, `residue-in-title`, `residue-in-bibliography`. `math-diff`:
50 of 60 (the kinds of false findings are listed under "What it does not
detect"); `book-only-paragraph` 90 %, `book-only-block` 83 %.
`image-over-text` found the one case known on the PDFs measured and
nothing else. The other types had few findings or none on the PDFs measured; they
are covered by the synthetic tests and the sample.

"Real" means that the difference or the defect exists in the PDFs, not
that it is an error: a difference in a formula, a number or a
cross-reference is often the translation correcting a slip of the source.

## Configuring another language

Everything that depends on the language of a PDF is in a language file
(`languages/*.json`); the code contains no word of any language other than
English. `en.json` is the source language of the Open Logic Text,
`pt-BR.json` a complete example of a translation, and `TEMPLATE.json` an
empty file whose `_` keys explain every field (keys starting with `_` are
comments).

1. Copy `languages/TEMPLATE.json` to a new file, for example
   `languages/fr.json`, and set `code` (`fr`) and `name`.
2. Run `learn-labels` on the English PDF and on your translation (it needs
   no language file for the translation):

   ```
   python -m olp_pdfcheck learn-labels tests/sample/sample-en.pdf tests/sample/sample-pt.pdf --src-lang languages/en.json --code pt-BR -o out/proposal.json
   ```

   It aligns the two PDFs by their named destinations and proposes, for
   every kind of block, the word printed most often in its headings
   (`thm` → the word for "Theorem"), with counts in `_labels_in_headings`
   and in `_labels_in_links` (words printed with cross-references); the
   title of the bibliography; and candidate translator's-note markers.
3. Fill in the keys from the proposal and from the PDF:
   - `labels`: for each destination kind, the words printed before the
     number, in headings and in cross-references, singular first, then
     plurals and abbreviations (`"thm": ["Théorème", "Théorèmes"]`).
     Matching ignores case. Kinds you leave out are not checked for
     labels. `proof` lists the words that open a proof (and its variants,
     such as a word for "Sketch").
   - `words`: fixed titles: `contents` (the table of contents, which
     several checks leave out), `bibliography`, `problems`,
     `further_reading`.
   - `translator_note_markers`: the text that marks a translator's
     footnote (for example `(N. d. T.)`). Those notes are listed apart and
     left out of the footnote comparison.
   - `footer_labels`: the first word of a running footer that carries the
     version, if the PDFs have one.
   - `residue_words` (optional): frequent words of the source language that
     should not appear in this language; used by `inspect` only
     (`compare` learns its marker words from the two PDFs).
   - `repeated_words_allowed` (optional): words this language correctly
     writes twice in a row.
   - `numbers` (optional): `words`, the words that spell out a number (a
     number in digits on one side and spelt out on the other is then not
     reported; leave out words that are also articles or pronouns), and
     `roman_after`, words after which a Roman numeral is a number.
   - `abbreviations` (optional): abbreviations ending in a period that do
     not end a sentence.
   - `inflection` (optional, for the glossary): regular endings, e.g.
     `{"suffixes": ["s", "es"], "min_stem": 3}`; two words are forms of one
     word when they share a stem.
4. Glossary (optional): a TSV file in UTF-8. Column 1 is the source term as
   printed in the English PDF, column 2 the approved forms separated by
   `|`; further columns are ignored. Blank lines and lines starting with
   `#` are skipped; a term on several lines collects all its forms. Terms
   are matched word by word, ignoring case; a term written in capitals
   only matches text in capitals. See `tests/sample/sample-glossary.tsv`.
   The terms of the Portuguese translation of the Open Logic Text, English to Portuguese with notes, are in `glossary/terms-en-pt-BR.tsv`, a reference table rather than a file for `--glossary` (its first line is a header, and many entries name tokens of the LaTeX sources or add qualifiers).
5. Run `compare` and check the configuration in `summary.md`:
   - in "Anchors by kind", nearly every kind should be all `matched`;
     many `label-mismatch` mean that `labels` lacks a word your PDF
     prints, and `number-unread` that a heading could not be read;
   - in "Inventory", `heading_unread` should be 0 or close to it, and
     `translator_notes` should count your translator's notes;
   - in "Alignment", the shares of blocks with the same number of
     paragraphs and the same links should be close to 100 %;
   - `anchor-label-mismatch` findings show the labels the tool did not
     recognise.

## Other books and projects: the profile

What belongs to the document project rather than to a language is in the
profile, `profiles/openlogic.json`. To use the tool on another book, copy
it, adapt it and pass it with `--profile`. The tool needs PDFs compiled
with `hyperref`, whose named destinations have the form `<kind>.<n>` (or
`<kind>:<n>`): blocks open at these destinations, and the two PDFs are
aligned by the sequence of kinds, so the numbers `<n>` need not agree. A
PDF without structural destinations is refused with a message. The keys
(each has a `_` comment in the file):

- `ignored_dest_kinds`: destination kinds that do not open a block (pages,
  list items, equations, footnotes, citations, and any project-specific
  kinds); `item_dest_kind`, `equation_dest_kind`, `footnote_dest_kind`,
  `citation_dest_kind`, `page_dest_kind`: which kinds play these roles;
  `paragraph_dest_kinds`: kinds that start a paragraph.
- `kind_styles`: how the heading of each kind of block is printed (`part`,
  `chapter`, `section`, `title`, `env` = label, number and optional title,
  `proof`, `float`); `path_kinds`: kinds that set the part › chapter ›
  section path; `label_free_kinds`: environments that print a name instead
  of a label.
- `font_classes`: overrides of the automatic classification of fonts into
  text, math and other (`[regex on the font name, class]`).
- `layout`, `paragraphs`, `alignment`: tolerances of the layout analysis
  (running heads, footnotes, paragraph indents, displayed lines).
- `raw_markup_patterns`, `unresolved_reference_patterns`,
  `monospace_font_patterns`: what counts as markup printed as text (the
  `olp-command` pattern lists Open Logic macros; replace it with your
  project's), what an unresolved reference prints, which fonts hold code.
- `severity`: the default severity of every finding type;
  `thresholds`: the limits of the checks (every key is commented; a
  threshold left out takes the default written in the check);
  `checks_disabled`: checks that run only when named in `--checks`.

## What it does not detect

The tool sees what the PDFs print and where. Some limits come from that,
others from choices made to keep the findings mostly real. The detection
rates below were measured by changing the extracted text of real
translations at random places (65 to 500 cases each) and counting
how many changes the checks reported.

The detection rates for formulas, cross-references and citations, and the
proportions of real findings given under [Checks](#checks), were measured
with versions 0.1 and 0.2. The rules changed since then (repeated replacements
reported in every block, running heads on two lines, the line where a
block starts, the glossary rules, the grouping of overfull lines) were
tested on the cases that prompted them, but the rates and proportions were
not measured again with the current version.

**Omissions and additions.** There is no check of meaning. A missing
block, a missing citation, cross-reference, footnote, list item, equation
tag, number or symbol is found because these leave a trace that does not
depend on the language. A missing sentence of plain prose leaves only a
shorter paragraph: `length-outlier` finds about a third of omitted
sentences (35 %), a fifth of omitted clauses (20 %), and a quarter of added
sentences (24 to 29 %); it needs the change to be a large share of the
paragraph, and does not see a passage replaced by one of similar length.
Nothing compares the meaning of the two texts.

**Text left in the source language.** A sentence left in English is found
by `source-language-residue` in about 85 % of the cases (82 % on a second,
shorter document) and by `untranslated-segment` in about 74 %; for short
sentences (4 to 7 words) the rates fall to 30–50 % and 30–40 %. Single words, technical terms, English inside
formulas or images are not found; nor is English in titles and the
bibliography reported as residue (it is reported apart, at low severity).
The marker words are learned from the word frequencies of the two PDFs, so
they need documents of some length: on a document of a few pages most
words do not qualify (the sample of `tests/sample` shows this; lower
`residue_marker_min_count` and `residue_marker_max_rate` there). A word
the translation also uses (a loan word) is not a marker.

**Formulas.** Measured by changing formulas of a real translation at
random: a symbol replaced by another, 294 of 294 changes reported; a
symbol deleted, 295 of 300; an index or exponent replaced, 168 of 170 (the
two missed were replacements repeated in many blocks, which were then
reported only once; every block now keeps its `math-diff`); a digit
replaced, 88 of 88; a variable letter replaced, 296 of 297. Two indices or
exponents of one formula swapped with each other were reported in 34 of
103 cases, and only by accident: the math of a block is compared as a
multiset of tokens, so a change of order (of indices, exponents,
arguments) is not seen, by design. Nor are the same change made twice in
opposite directions in one block, a parenthesis deleted next to text, and
changes in material that moved to a neighbouring block because of the
pagination (figures, diagrams, tables are placed by the layout; their text
is cancelled when it reappears in a neighbouring block). Digits of
formulas set in the text font are seen by `number-diff`, not by
`math-diff`. Formulas in images are not read.

A block has one `math-diff` finding however many changes it has, and the
`detail` of the finding shows only the first few: a second change in a
block that already differs does not give a new finding. `math-changes.tsv`
lists every change.

Known false findings. `math-diff` (50 of 60 real on samples read by hand):
the text of proof trees, diagrams and tables is read in an unstable order,
and pieces of it land in the neighbouring block on one side only; a figure
or table that the layout puts on another page, or on the other side of a
proof, in one PDF only (the cancellation looks at neighbouring blocks, not
further); a block cut by a page break, whose lines are then divided in
another way; a symbol, an index or a name set as a text character on one
side and as math on the other; an ordinal written with a superscript in
one language and as a word in the other; prose set in an unusual font (a
licence notice on a title page) read as math; a block whose start is read
at another line on one side. `math-style` (low, 18 of 27): letters set in
another font for good reasons (an upright operator name, a calligraphic
letter in a label), the same letter read from different fonts by
`pdftohtml`, and an upright letter elsewhere in the block paired with the
wrong letter. For the same reason a letter that was really replaced can be
reported as `math-style` when the same letter stands elsewhere in the
block. `number-diff` (low, 23 of 34): numbers of proof tables and diagrams
that the layout moves, columns of justifications divided in another way by
a page break, a number at the start of a line (taken for an item or page
number, in bibliographies and in lists broken across lines), digits inside
the names of systems (`G3c`), numbers written as words on one side, and
page or line numbers caught in a block. Where the numbers of a block
change because a formula changed, the finding names the numbers, not the
formula.

**Numbers.** Numbers inside links (cross-references, page references) are
compared as link targets, not as numbers; numbers in diagrams and table
rows without words are left out; numerals spelt out are only matched when
the language file lists them.

**Cross-references and citations.** Measured by changing the links of a
real translation at random: a reference pointed to another target, 100 of
100 changes reported; a citation deleted, 64 of 65. Only links are
compared: a reference or a citation typed as plain text (written by hand,
without a link) is not seen as such. A reference that
the source resolves to a wrong but valid target is not found (both PDFs
agree). Page references are compared only for presence. The word printed
with a reference is checked against the label of its kind, but not for
singular or plural.

**Footnotes.** Compared per chapter, by count and by the numbers, symbols
and links of the n-th note; a note rewritten without numbers or symbols is
not distinguished. Translator's notes are recognised only by the markers
of the language file.

**Glossary.** The glossary is checked in one direction (term in the
source block → an approved form in the target block); a form used for the
wrong term is not seen. Inflection is handled by the endings and the
irregular forms of the language file; a form neither covers still gives a
finding. Known false findings of `glossary-miss`: a term in a part of the
block read differently on the two sides (a proof tree, a block whose start
is read at another line), an approved form that is in the block but in a
paragraph the tool reads apart from the one holding the term (a proof
tree, a heading), a term rendered by a construction (a reflexive
verb, a pronoun, an idiom) and a term whose approved form is right but
whose sense in that sentence is another. Terms in floats, the
bibliography, footnotes and running heads are not checked. A word of a
heading counts for the whole block.

**Visible defects of one PDF.** `??` and `[?]` and the patterns of the
profile; references resolved by LaTeX to a wrong label are not visible.
Markup in math or monospaced fonts, and markup that TeX swallowed without
a trace, are not found; braces around digits or single letters are taken
for set notation. Glyphs that vanish without leaving a character are not
found; a glyph replaced by another valid character shows only in
`characters.tsv`. Repeated words separated by punctuation or a formula,
one-letter words, and "word Word" pairs are not reported; near-duplicate
paragraphs (one word changed), paragraphs under 12 words and sentences
under 5 words are not compared. Overflows smaller than the thresholds are
not reported; drawings set outside the text block on purpose are. The
amount of an overflow is computed from the boxes `pdftohtml` reports and
can differ by a few points (up to about 11 pt was seen) from a measurement
made with another program. A running head on two lines whose second line
holds only math is read as body text. The entries of the table of contents
are checked for overflow but are not compared with the headings they
repeat. A
heading left alone with one or two lines under it at the foot of a page is
not caught. `image-over-text` sees raster images only (images and forms
drawn with `Do`, inline images); vector drawings and text painted over
text are not seen, nor is an image covering a heading, a caption or a
running head.

**Layout analysis.** The running header and footer are found by position
(a line height that recurs on many pages), not by text. In a short
document without running heads, the first line of the pages can recur
often enough to be taken for a header and dropped; the PDFs the tool was
measured on all have running heads. Two destinations on the same line give
one block the lines and leave the other empty (on both sides, so no
finding). Text set beside a figure (`wrapfigure`) can go to the figure.
A paragraph inside a list item, or after a box without indent, is not
separated. A footnote without a footnote destination is found by its
composition (small type at the foot of the page) or read as body text.
Fragments are what `pdftohtml` reports; where it merges or splits words,
so does the tool.

**Books against the complete text (`contain`).** The comparison uses
letters only: a change of symbols, of accents or of numbers is not seen
(`Vol. 1` = `Vol. 2`). Roman numerals and single letters count as letters.
Where the complete text repeats a paragraph, the copy nearest to the
expected position is taken, which is not always the one the book used.
Word substitutions are learned only when one word becomes one to three
words, at least 5 times and in at least half of that word's changes; rarer
ones remain differences. `book-only` does not tell "the book added" from
"the complete text dropped". `contain-compare` sees only paragraphs that
the alignment of the two books pairs. In the measurements, about 79 % of
the paragraphs classed as book-only were really absent from the complete
text (the rest: short formula lines, diagrams, paragraphs cut
differently), and 98.6 % of the near matches were right.

**Open points.** Known and not corrected in this version:

- the detection rates and the proportions of real findings were not
  measured again after the last changes to the rules (see the start of
  this section);
- the rule that finds the line where a block starts (it tolerates 3 pt of
  vertical offset between a destination and its line) has no synthetic
  test of its own;
- the three kinds of false `glossary-miss` listed above, and the kinds of
  false `math-diff`, `math-style` and `number-diff`, remain;
- with the default thresholds, `compare` does not report a sentence left
  in the source language in a document of a few pages (`inspect` does, from
  the residue words of the language file);
- the `summary.md` of `contain` and `contain-compare` lists the findings in
  a plainer table than that of `compare`;
- the tool has been run on Windows only, with Python 3.11, pypdf 6.9.1 and
  poppler 24.04.

## Tests and new checks

```
python -m unittest discover -s tests
```

runs the unit tests (synthetic documents in memory) and the end-to-end
test on the sample (`tests/test_sample.py`, which needs poppler and is
skipped without it). Another end-to-end test, in `tests/test_smoke.py`,
runs `compare` on any two PDFs named by the environment variables
`OLP_PDFCHECK_TEST_SOURCE` and `OLP_PDFCHECK_TEST_TARGET` (and
`OLP_PDFCHECK_TEST_TARGET_LANG`, a language file); it is skipped when they
are not set. The tests use only `unittest` from the standard library.

**Adding a check.** A check is a generator function decorated with
`@check` in a module of `olp_pdfcheck/checks/` named `single_*.py` (one
PDF) or `cross_*.py` (the pair); every such module is imported
automatically, so nothing else has to change. It yields findings built with
`ctx.finding(...)`, which fills in the severity from the profile, the
analysis, the page with its printed number, and an excerpt of at most 300
characters; ids are given afterwards, stable between runs. For example:

```python
# olp_pdfcheck/checks/cross_example.py
from . import check


@check("math-signature", analysis="B", scope="pair", types=["math-signature"])
def math_signature(ctx):
    """Aligned paragraphs whose math signatures differ."""
    for pair in ctx.alignment.matched():
        for s_idx, t_idx in pair.paragraphs:
            if len(s_idx) == 1 and len(t_idx) == 1:
                ps, pt = pair.src.paragraphs[s_idx[0]], pair.tgt.paragraphs[t_idx[0]]
                if ps.math != pt.math:
                    yield ctx.finding("math-signature", pair=pair,
                                      page_source=ps.page, page_target=pt.page,
                                      text_source=ps.text, text_target=pt.text,
                                      detail=f"-{ps.math} +{pt.math}")
```

A check of one PDF uses `scope="single"` and gets `ctx.doc`, `ctx.side`
(`source` or `target`), `ctx.lang` and, in `compare`, `ctx.partner`;
`ctx.finding(type, block=..., page=..., text=..., detail=...)`. Give each
new finding type a severity in the profile (`severity`; without it the
type is `medium`) and its limits in `thresholds`, read with
`ctx.threshold(name, default)`. A check can write an extra TSV file with
`ctx.add_table(name, header, rows)`, or a module can register a table
computed from a document with the `@table` decorator (see the docstring of
`olp_pdfcheck/checks/__init__.py`). Add a test on a synthetic document in
`tests/`. The code must stay free of words of the languages it checks
(`test_source_has_no_target_language_words` looks for them): anything
language-specific belongs in the language files.

The document model (lines with their role, blocks, paragraphs with their
text and signatures, footnotes) is in `olp_pdfcheck/segment.py`; the
alignment of blocks and paragraphs in `olp_pdfcheck/align.py`.
