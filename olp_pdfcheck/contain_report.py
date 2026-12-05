"""Output files of ``contain`` and ``contain-compare`` (analysis E).

Same conventions as :mod:`olp_pdfcheck.report`: UTF-8, ``\\n`` line ends,
stable row order, no dates or absolute paths.
"""

from __future__ import annotations

from collections import Counter, OrderedDict
from pathlib import Path
from typing import Any, Dict, List, Sequence

from . import __version__
from .checks import Finding
from .contain import (BOOK_ONLY_HEADER, CONTAINMENT_HEADER, MISMATCH_HEADER, STRUCTURE_HEADER,
                      SUBSTITUTION_HEADER, Containment, Mismatch, book_only_groups, book_only_rows,
                      complete_chapters_used, containment_rows, coverage, mismatch_rows, structure_rows,
                      substitution_rows)
from .report import _md_table, count_findings, doc_info, write_findings, write_json, write_jsonl, write_tsv


def _pct(x: float) -> str:
    return f"{x:.1%}"


def containment_summary(res: Containment, findings: List[Finding], profile: Dict[str, Any],
                        structure: List[List[Any]], subs: List[List[Any]]) -> "OrderedDict[str, Any]":
    cov = coverage(res)
    struct_status = Counter((row[0], row[7]) for row in structure)
    return OrderedDict(
        tool="olp-pdfcheck",
        tool_version=__version__,
        command="contain",
        profile=profile.get("name", ""),
        book=doc_info(res.book),
        complete=doc_info(res.complete),
        parameters=OrderedDict(sorted(res.params.items())),
        coverage=cov,
        token_map=OrderedDict(sorted((res.display.get(a, a), res.display.get(b, b)) for a, b in res.token_map.items())),
        substitutions_top=[OrderedDict(zip(SUBSTITUTION_HEADER, row)) for row in subs[:30]],
        structure=OrderedDict(
            (f"level{level}:{status}", n) for (level, status), n in sorted(struct_status.items())),
        complete_chapters_used=complete_chapters_used(res),
        findings=count_findings(findings),
    )


def write_contain(out: Path, res: Containment, findings: List[Finding],
                  profile: Dict[str, Any]) -> Dict[str, Any]:
    """Write every output file of ``contain`` into ``out``; return the summary."""
    out.mkdir(parents=True, exist_ok=True)
    write_tsv(out / "containment.tsv", CONTAINMENT_HEADER, containment_rows(res))
    groups = book_only_groups(res)
    write_tsv(out / "book-only.tsv", BOOK_ONLY_HEADER, book_only_rows(groups, res.book))
    write_jsonl(out / "book-only.jsonl", groups)
    subs = substitution_rows(res)
    write_tsv(out / "substitutions.tsv", SUBSTITUTION_HEADER, subs)
    structure = structure_rows(res)
    write_tsv(out / "structure.tsv", STRUCTURE_HEADER, structure)
    write_findings(out, findings)
    summary = containment_summary(res, findings, profile, structure, subs)
    write_json(out / "summary.json", summary)
    _write_contain_md(out / "summary.md", summary)
    return summary


def _write_contain_md(path: Path, s: Dict[str, Any]) -> None:
    b, c, cov = s["book"], s["complete"], s["coverage"]
    lines = [
        "# olp-pdfcheck: book contained in the complete text",
        "",
        f"- Book: `{b['file']}` ({b['pages']} pages, language `{b['language']}`, sha256 `{b['sha256'][:12]}`)",
        f"- Complete text: `{c['file']}` ({c['pages']} pages, language `{c['language']}`, sha256 `{c['sha256'][:12]}`)",
        f"- Profile: `{s['profile']}`; tool version {s['tool_version']}; "
        f"near-match threshold {s['parameters']['contain_near_min']}",
        "",
        "## Coverage of the book",
        "",
        f"{cov['paragraphs']} paragraphs, {cov['letters']} letters, {cov['words']} words.",
        "",
    ]
    lines += _md_table(["class", "paragraphs", "% paragraphs", "letters", "% letters", "words"],
                       ([k, v["paragraphs"], _pct(v["paragraphs_share"]), v["letters"], _pct(v["letters_share"]), v["words"]]
                        for k, v in cov["classes"].items()))
    lines += ["", "How the paragraphs were matched:", ""]
    lines += _md_table(["how", "paragraphs"], cov["how"].items())
    lines += ["", f"Matched paragraphs out of order in their chapter: {cov['out_of_order']}.", "",
              "## Blocks", ""]
    lines += _md_table(["class", "blocks"], cov["blocks"].items())
    lines += [""]
    cols = ["kind", "identical", "near", "partial", "book-only", "empty"]
    lines += _md_table(cols, ([row[k] for k in cols] for row in cov["blocks_by_kind"]))
    lines += ["", "## Learned word substitutions (complete \u2192 book)", ""]
    if s["token_map"]:
        lines += _md_table(["complete", "book"], s["token_map"].items())
    else:
        lines.append("None.")
    lines += ["", "## Most frequent word-by-word changes of near matches", ""]
    if s["substitutions_top"]:
        lines += _md_table(["change", "op", "occurrences", "paragraphs", "examples"],
                           ([r["change"], r["op"], r["occurrences"], r["paragraphs"], r["examples"]]
                            for r in s["substitutions_top"][:20]))
    else:
        lines.append("None.")
    lines += ["", "## Structure units of the book", ""]
    lines += _md_table(["level:status", "units"], s["structure"].items())
    lines += ["", "## Chapters of the complete text used", ""]
    lines += _md_table(["kind", "number", "title", "page", "paragraphs used", "of", "share"],
                       ([r["kind"], r["number"], r["title"], r["page"], r["paragraphs_used"], r["paragraphs_total"],
                         _pct(r["share_used"])] for r in s["complete_chapters_used"]))
    lines += ["", "## Findings", ""]
    if s["findings"]:
        lines += _md_table(["check", "type", "severity", "scope", "count"],
                           ([r["check"], r["type"], r["severity"], r["scope"], r["count"]] for r in s["findings"]))
    else:
        lines.append("No findings.")
    lines.append("")
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(lines))


def write_contain_compare(out: Path, src_res: Containment, tgt_res: Containment,
                          mismatches: Sequence[Mismatch], findings: List[Finding],
                          profile: Dict[str, Any], book_pairs: int) -> Dict[str, Any]:
    """Write the output files of ``contain-compare`` into ``out``; return the summary."""
    out.mkdir(parents=True, exist_ok=True)
    write_tsv(out / "containment-mismatch.tsv", MISMATCH_HEADER, mismatch_rows(mismatches, src_res, tgt_res))
    write_findings(out, findings)
    kinds = Counter((mm.src.state, mm.tgt.state) for mm in mismatches)
    disp_s = lambda w: src_res.display.get(w, w)  # noqa: E731
    disp_t = lambda w: tgt_res.display.get(w, w)  # noqa: E731
    summary = OrderedDict(
        tool="olp-pdfcheck",
        tool_version=__version__,
        command="contain-compare",
        profile=profile.get("name", ""),
        source_book=doc_info(src_res.book),
        target_book=doc_info(tgt_res.book),
        source_complete=doc_info(src_res.complete),
        target_complete=doc_info(tgt_res.complete),
        aligned_block_pairs=book_pairs,
        source_coverage=coverage(src_res)["classes"],
        target_coverage=coverage(tgt_res)["classes"],
        source_token_map=OrderedDict(sorted((disp_s(a), disp_s(b)) for a, b in src_res.token_map.items())),
        target_token_map=OrderedDict(sorted((disp_t(a), disp_t(b)) for a, b in tgt_res.token_map.items())),
        mismatches=[OrderedDict(source_state=a, target_state=b, count=n)
                    for (a, b), n in sorted(kinds.items())],
        findings=count_findings(findings),
    )
    write_json(out / "summary.json", summary)
    s = summary
    lines = [
        "# olp-pdfcheck: containment of a book and of its translation",
        "",
        f"- Source book: `{s['source_book']['file']}`; complete text `{s['source_complete']['file']}`",
        f"- Target book: `{s['target_book']['file']}`; complete text `{s['target_complete']['file']}`",
        f"- Aligned block pairs of the two books: {book_pairs}",
        "",
        "## Coverage (paragraphs / letters)",
        "",
    ]
    lines += _md_table(["class", "source", "target"],
                       ([k, f"{s['source_coverage'][k]['paragraphs']} / {_pct(s['source_coverage'][k]['letters_share'])}",
                         f"{s['target_coverage'][k]['paragraphs']} / {_pct(s['target_coverage'][k]['letters_share'])}"]
                        for k in s["source_coverage"]))
    lines += ["", "## Learned word substitutions", "",
              "Source: " + (", ".join(f"{a} \u2192 {b}" for a, b in s["source_token_map"].items()) or "none"),
              "",
              "Target: " + (", ".join(f"{a} \u2192 {b}" for a, b in s["target_token_map"].items()) or "none"),
              "", "## Mismatches", ""]
    if s["mismatches"]:
        lines += ["States: `same` = in the complete text with at most systematic differences "
                  "(metavariables, learned word substitutions); `changed` = other word differences; "
                  "`absent` = no counterpart.", ""]
        lines += _md_table(["source state", "target state", "count"],
                           ([r["source_state"], r["target_state"], r["count"]] for r in s["mismatches"]))
    else:
        lines.append("None: the translated book uses the translated complete text wherever the source book uses the source complete text.")
    lines.append("")
    with open(out / "summary.md", "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(lines))
    return summary
