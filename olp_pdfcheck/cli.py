"""Command-line interface: ``python -m olp_pdfcheck <command> ...``."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import List, Optional

from . import __version__, checks, config, poppler
from .align import align_documents
from .extract import ExtractError
from .pipeline import InputError, load_document, run_compare, run_inspect
from .report import write_compare, write_inspect


def _common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--profile", type=Path, default=None,
                        help="project profile (JSON); default: profiles/openlogic.json")
    parser.add_argument("--poppler-dir", default=None,
                        help=f"directory with the poppler programs (else ${poppler.ENV_VAR}, else PATH)")
    parser.add_argument("--cache-dir", type=Path, default=None,
                        help="cache directory for extracted PDFs (default: $OLP_PDFCHECK_CACHE or ~/.cache/olp-pdfcheck)")
    parser.add_argument("--no-cache", action="store_true", help="do not read or write the cache")
    parser.add_argument("--quiet", action="store_true", help="print nothing but errors")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="olp-pdfcheck",
        description="Mechanical checks of a translated Open Logic Text PDF against its source PDF.",
    )
    parser.add_argument("--version", action="version", version=f"olp-pdfcheck {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("inspect", help="check one PDF by itself")
    p.add_argument("pdf", type=Path)
    p.add_argument("--lang", type=Path, required=True, help="language file of the PDF")
    p.add_argument("-o", "--output", type=Path, required=True, help="output directory")
    p.add_argument("--checks", default=None, help="comma-separated check names to run (default: all enabled)")
    _common(p)

    p = sub.add_parser("compare", help="compare a translation with its source")
    p.add_argument("source", type=Path, help="source-language PDF")
    p.add_argument("target", type=Path, help="translated PDF")
    p.add_argument("--src-lang", type=Path, required=True, help="language file of the source PDF")
    p.add_argument("--tgt-lang", type=Path, required=True, help="language file of the translated PDF")
    p.add_argument("--glossary", type=Path, default=None, help="glossary TSV (used by glossary checks)")
    p.add_argument("-o", "--output", type=Path, required=True, help="output directory")
    p.add_argument("--checks", default=None, help="comma-separated check names to run (default: all enabled)")
    _common(p)

    p = sub.add_parser("learn-labels", help="propose a language file for the translated PDF")
    p.add_argument("source", type=Path)
    p.add_argument("target", type=Path)
    p.add_argument("--src-lang", type=Path, required=True)
    p.add_argument("--code", default="und", help="language code to write into the proposal")
    p.add_argument("-o", "--output", type=Path, default=None, help="write the proposal here (default: stdout)")
    _common(p)

    p = sub.add_parser("contain", help="match the paragraphs of a book with the complete text (same language)")
    p.add_argument("book", type=Path, help="PDF of the book")
    p.add_argument("complete", type=Path, help="PDF of the complete text, same language")
    p.add_argument("--lang", type=Path, required=True, help="language file of both PDFs")
    p.add_argument("-o", "--output", type=Path, required=True, help="output directory")
    p.add_argument("--checks", default=None, help="comma-separated check names to run (default: all enabled)")
    _common(p)

    p = sub.add_parser("contain-compare",
                       help="containment of a book and of its translation: where the classes differ")
    p.add_argument("source_book", type=Path, help="book, source language")
    p.add_argument("target_book", type=Path, help="book, translation")
    p.add_argument("source_complete", type=Path, help="complete text, source language")
    p.add_argument("target_complete", type=Path, help="complete text, translation")
    p.add_argument("--src-lang", type=Path, required=True, help="language file of the source PDFs")
    p.add_argument("--tgt-lang", type=Path, required=True, help="language file of the translated PDFs")
    p.add_argument("-o", "--output", type=Path, required=True, help="output directory")
    p.add_argument("--checks", default=None, help="comma-separated check names to run (default: all enabled)")
    _common(p)

    p = sub.add_parser("list-checks", help="list the registered checks")
    _common(p)
    return parser


def _log(args, message: str) -> None:
    if not getattr(args, "quiet", False):
        print(message, file=sys.stderr)


def _load(args, pdf: Path, profile, lang, tool):
    stats = {}
    t0 = time.perf_counter()
    doc = load_document(pdf, profile, lang, tool, args.cache_dir, not args.no_cache, stats)
    _log(args, f"{pdf.name}: {len(doc.pages)} pages, {len(doc.blocks)} blocks "
               f"({'cache' if stats.get('cache_hit') else 'extracted'}, {time.perf_counter() - t0:.1f}s)")
    return doc


def _only(args) -> Optional[List[str]]:
    if not getattr(args, "checks", None):
        return None
    names = [n.strip() for n in args.checks.split(",") if n.strip()]
    unknown = sorted(set(names) - set(checks.CHECKS))
    if unknown:
        raise config.ConfigError("unknown checks: " + ", ".join(unknown))
    return names


def cmd_inspect(args) -> int:
    profile = config.load_profile(args.profile)
    lang = config.load_language(args.lang)
    tool = poppler.find_tool("pdftohtml", args.poppler_dir)
    checks.load_builtin_checks()
    only = _only(args)
    doc = _load(args, args.pdf, profile, lang, tool)
    result = run_inspect(doc, profile, only)
    write_inspect(args.output, doc, result.findings, profile, result.tables)
    _log(args, f"{len(result.findings)} findings written to {args.output}")
    return 0


def cmd_compare(args) -> int:
    profile = config.load_profile(args.profile)
    src_lang = config.load_language(args.src_lang)
    tgt_lang = config.load_language(args.tgt_lang)
    tool = poppler.find_tool("pdftohtml", args.poppler_dir)
    checks.load_builtin_checks()
    only = _only(args)
    src = _load(args, args.source, profile, src_lang, tool)
    tgt = _load(args, args.target, profile, tgt_lang, tool)
    result = run_compare(src, tgt, profile, only, args.glossary)
    write_compare(args.output, src, tgt, result.alignment, result.findings, profile, result.tables)
    _log(args, f"{len(result.findings)} findings written to {args.output}")
    return 0


def cmd_learn_labels(args) -> int:
    from .labels import learn_labels

    profile = config.load_profile(args.profile)
    src_lang = config.load_language(args.src_lang)
    tool = poppler.find_tool("pdftohtml", args.poppler_dir)
    src = _load(args, args.source, profile, src_lang, tool)
    tgt = _load(args, args.target, profile, config.empty_language(args.code), tool)
    proposal = learn_labels(src, tgt)
    proposal["code"] = args.code
    text = json.dumps(proposal, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        with open(args.output, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        _log(args, f"proposal written to {args.output}")
    else:
        sys.stdout.buffer.write(text.encode("utf-8"))
    return 0


def cmd_contain(args) -> int:
    from .contain import contain, contain_findings
    from .contain_report import write_contain

    profile = config.load_profile(args.profile)
    lang = config.load_language(args.lang)
    tool = poppler.find_tool("pdftohtml", args.poppler_dir)
    checks.load_builtin_checks()
    only = _only(args)
    book = _load(args, args.book, profile, lang, tool)
    complete = _load(args, args.complete, profile, lang, tool)
    res = contain(book, complete, profile)
    findings = contain_findings(res, profile, only)
    summary = write_contain(args.output, res, findings, profile)
    cls = summary["coverage"]["classes"]
    _log(args, "paragraphs: " + ", ".join(f"{k} {v['paragraphs']} ({v['paragraphs_share']:.1%})"
                                          for k, v in cls.items()))
    _log(args, f"{len(findings)} findings written to {args.output}")
    return 0


def cmd_contain_compare(args) -> int:
    from .contain import contain, containment_mismatches, mismatch_findings
    from .contain_report import write_contain_compare

    profile = config.load_profile(args.profile)
    src_lang = config.load_language(args.src_lang)
    tgt_lang = config.load_language(args.tgt_lang)
    tool = poppler.find_tool("pdftohtml", args.poppler_dir)
    checks.load_builtin_checks()
    only = _only(args)
    sb = _load(args, args.source_book, profile, src_lang, tool)
    tb = _load(args, args.target_book, profile, tgt_lang, tool)
    sc = _load(args, args.source_complete, profile, src_lang, tool)
    tc = _load(args, args.target_complete, profile, tgt_lang, tool)
    src_res = contain(sb, sc, profile)
    tgt_res = contain(tb, tc, profile)
    book_alignment = align_documents(sb, tb)
    complete_alignment = align_documents(sc, tc)
    mismatches = containment_mismatches(src_res, tgt_res, book_alignment, complete_alignment, src_res.params)
    findings = mismatch_findings(mismatches, src_res, tgt_res, profile, only)
    write_contain_compare(args.output, src_res, tgt_res, mismatches, findings, profile,
                          len(book_alignment.matched()))
    _log(args, f"{len(mismatches)} mismatches ({len(findings)} findings) written to {args.output}")
    return 0


def cmd_list_checks(args) -> int:
    """One tab-separated line per check: name, analysis, scope, on/off with the profile, types, description."""
    profile = config.load_profile(args.profile)
    disabled = set(profile.get("checks_disabled", []))
    checks.load_builtin_checks()
    lines = ["check\tanalysis\tscope\tdefault\ttypes\tdescription"]
    for name in sorted(checks.CHECKS):
        info = checks.CHECKS[name]
        state = "on" if info.enabled and name not in disabled else "off"
        lines.append(f"{name}\t{info.analysis}\t{info.scope}\t{state}\t{','.join(info.types)}\t{info.description}")
    sys.stdout.buffer.write(("\n".join(lines) + "\n").encode("utf-8"))
    return 0


COMMANDS = {
    "inspect": cmd_inspect,
    "compare": cmd_compare,
    "learn-labels": cmd_learn_labels,
    "contain": cmd_contain,
    "contain-compare": cmd_contain_compare,
    "list-checks": cmd_list_checks,
}


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return COMMANDS[args.command](args)
    except (config.ConfigError, poppler.PopplerError, ExtractError, InputError) as exc:
        print(f"olp-pdfcheck: error: {exc}", file=sys.stderr)
        return 2
