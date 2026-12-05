"""Output files: TSV, JSON, JSON Lines and the Markdown summary.

All files are UTF-8 with ``\\n`` line ends, rows in a stable order, and no
dates or absolute paths, so that two runs on the same input give identical
bytes.
"""

from __future__ import annotations

import json
from collections import Counter, OrderedDict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

from . import __version__
from .align import Alignment
from .checks import FINDING_FIELDS, Finding
from .inventory import chapters, inventory, side_by_side
from .segment import Document, block_to_dict


def _cell(value: Any) -> str:
    if value is None:
        return ""
    text = str(value)
    return text.replace("\t", " ").replace("\r", " ").replace("\n", " ")


def write_tsv(path: Path, header: Sequence[str], rows: Iterable[Sequence[Any]]) -> None:
    """Write a TSV file with a header row."""
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\t".join(header) + "\n")
        for row in rows:
            handle.write("\t".join(_cell(v) for v in row) + "\n")


def write_json(path: Path, data: Any) -> None:
    """Write pretty-printed JSON (non-ASCII kept)."""
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=1)
        handle.write("\n")


def write_jsonl(path: Path, rows: Iterable[Any]) -> None:
    """Write one JSON object per line."""
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")


# ---------------------------------------------------------------------------
# pieces shared by inspect and compare
# ---------------------------------------------------------------------------


def doc_info(doc: Document) -> Dict[str, Any]:
    return OrderedDict(
        file=doc.meta["file"],
        sha256=doc.meta["sha256"],
        pages=doc.meta["pages"],
        language=doc.lang.get("code", ""),
        language_file=doc.lang.get("_path", ""),
        extractor_version=doc.meta["extractor_version"],
        segmentation_version=doc.meta.get("segmentation_version", ""),
        layout=OrderedDict(
            body_size=doc.layout["body_size"],
            line_pitch=doc.layout["pitch"],
            header_max=doc.layout["header_max"],
            footer_min=doc.layout["footer_min"],
            **doc.stats.get("margins", {}),
        ),
    )


def findings_rows(findings: List[Finding]) -> List[List[str]]:
    return [[f.as_dict()[k] for k in FINDING_FIELDS] for f in findings]


def write_findings(out: Path, findings: List[Finding]) -> None:
    write_tsv(out / "findings.tsv", FINDING_FIELDS, findings_rows(findings))
    write_json(out / "findings.json", [f.as_dict() for f in findings])


#: Order of severities in the summaries.
SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}


def count_findings(findings: List[Finding]) -> List[Dict[str, Any]]:
    """Findings counted by analysis, type, severity and scope (with the check that reports them)."""
    counts = Counter((f.analysis, f.type, f.severity, f.scope, f.check) for f in findings)
    keys = sorted(counts, key=lambda k: (k[0], k[1], SEVERITY_ORDER.get(k[2], 9), k[2], k[3], k[4]))
    return [OrderedDict(analysis=a, type=t, severity=s, scope=sc, check=c, count=counts[(a, t, s, sc, c)])
            for a, t, s, sc, c in keys]


def count_by_severity(findings: List[Finding]) -> List[Dict[str, Any]]:
    """Findings counted by analysis and severity."""
    counts = Counter((f.analysis, f.severity) for f in findings)
    keys = sorted(counts, key=lambda k: (k[0], SEVERITY_ORDER.get(k[1], 9), k[1]))
    return [OrderedDict(analysis=a, severity=s, count=counts[(a, s)]) for a, s in keys]


def findings_md(summary: Dict[str, Any]) -> List[str]:
    """Markdown of the finding counts of a summary."""
    if not summary["findings"]:
        return ["No findings."]
    lines = _md_table(["analysis", "severity", "count"],
                      ([r["analysis"], r["severity"], r["count"]] for r in summary["findings_by_severity"]))
    lines.append("")
    lines += _md_table(["analysis", "type", "severity", "scope", "check", "count"],
                       ([r["analysis"], r["type"], r["severity"], r["scope"], r["check"], r["count"]]
                        for r in summary["findings"]))
    return lines


def _md_table(header: Sequence[str], rows: Iterable[Sequence[Any]]) -> List[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    for row in rows:
        lines.append("| " + " | ".join(_cell(v).replace("|", "\\|") for v in row) + " |")
    return lines


# ---------------------------------------------------------------------------
# compare
# ---------------------------------------------------------------------------


def anchor_rows(alignment: Alignment) -> List[List[Any]]:
    rows = []
    for pair in alignment.pairs:
        s, t = pair.src, pair.tgt
        if (s or t).kind == "front":
            continue
        rows.append([
            pair.index, (s or t).kind, pair.status,
            s.label if s else "", s.number if s else "", t.label if t else "", t.number if t else "",
            s.page_first if s else "", t.page_first if t else "",
            s.dest if s else "", t.dest if t else "",
            s.title if s else "", t.title if t else "",
            pair.label_issue or "", (t or s).path,
        ])
    return rows


ANCHOR_HEADER = [
    "pair", "kind", "status", "label_source", "number_source", "label_target", "number_target",
    "page_source", "page_target", "dest_source", "dest_target", "title_source", "title_target",
    "label_issue", "path",
]


def block_rows(alignment: Alignment) -> Iterable[Dict[str, Any]]:
    for pair in alignment.pairs:
        yield OrderedDict(
            pair=pair.index,
            kind=pair.kind,
            status=pair.status,
            source=block_to_dict(pair.src) if pair.src else None,
            target=block_to_dict(pair.tgt) if pair.tgt else None,
            paragraph_alignment=[[a, b] for a, b in pair.paragraphs],
        )


def alignment_stats(alignment: Alignment) -> Dict[str, Any]:
    """Agreement measures over the aligned block pairs (front block excluded)."""
    both = [p for p in alignment.matched() if p.src.kind != "front"]
    n = len(both)

    def share(pred) -> float:
        return round(sum(1 for p in both if pred(p)) / n, 4) if n else 0.0

    def joined(block, attr) -> Counter:
        """Multiset of a paragraph signature over a block (the cross checks compare multisets)."""
        return Counter(v for x in block.paragraphs for v in getattr(x, attr))

    status = Counter(p.status for p in alignment.pairs if (p.src or p.tgt).kind != "front")
    return OrderedDict(
        pairs_both_sides=n,
        status=OrderedDict(sorted(status.items())),
        language_ratio=alignment.ratio,
        same_paragraph_count=share(lambda p: len(p.src.paragraphs) == len(p.tgt.paragraphs)),
        same_math=share(lambda p: joined(p.src, "math") == joined(p.tgt, "math")),
        same_numbers=share(lambda p: joined(p.src, "numbers") == joined(p.tgt, "numbers")),
        same_links=share(lambda p: joined(p.src, "links") == joined(p.tgt, "links")),
        same_footnote_marks=share(lambda p: sum(joined(p.src, "footnote_marks").values())
                                  == sum(joined(p.tgt, "footnote_marks").values())),
    )


def anchors_by_kind(alignment: Alignment) -> List[List[Any]]:
    table: Dict[str, Counter] = {}
    for pair in alignment.pairs:
        kind = pair.kind
        if kind == "front":
            continue
        c = table.setdefault(kind, Counter())
        c["source"] += pair.src is not None
        c["target"] += pair.tgt is not None
        c[pair.status] += 1
    cols = ["source", "target", "matched", "number-mismatch", "label-mismatch", "number-unread", "source-only", "target-only", "moved"]
    return [[k] + [table[k].get(c, 0) for c in cols] for k in sorted(table)]


def write_tables(out: Path, tables: Optional[Dict[str, Any]]) -> None:
    """Write the auxiliary tables (file name -> ``(header, rows)``), in name order."""
    for name in sorted(tables or {}):
        header, rows = tables[name]
        write_tsv(out / name, header, rows)


def write_compare(out: Path, src: Document, tgt: Document, alignment: Alignment,
                  findings: List[Finding], profile: Dict[str, Any],
                  tables: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Write every output file of ``compare`` into ``out``; return the summary.

    ``tables`` holds the auxiliary TSV files of the run (see
    :class:`olp_pdfcheck.checks.Tables`).
    """
    out.mkdir(parents=True, exist_ok=True)
    write_tables(out, tables)
    inv_s, inv_t = inventory(src), inventory(tgt)
    ch_s, ch_t = chapters(src), chapters(tgt)

    inv_rows = [["element", k, a, b] for k, a, b in side_by_side(inv_s, inv_t)]
    for key in list(ch_s) + [k for k in ch_t if k not in ch_s]:
        a = ch_s.get(key, {})
        b = ch_t.get(key, {})
        for metric in ("blocks", "paragraphs", "footnote_calls", "letters"):
            inv_rows.append([f"chapter:{metric}", key, a.get(metric, 0), b.get(metric, 0)])
    write_tsv(out / "inventory.tsv", ["category", "key", "source", "target"], inv_rows)
    write_tsv(out / "anchors.tsv", ANCHOR_HEADER, anchor_rows(alignment))
    write_jsonl(out / "blocks.jsonl", block_rows(alignment))
    write_findings(out, findings)

    summary = OrderedDict(
        tool="olp-pdfcheck",
        tool_version=__version__,
        command="compare",
        profile=profile.get("name", ""),
        source=doc_info(src),
        target=doc_info(tgt),
        alignment=alignment_stats(alignment),
        anchors_by_kind=[
            OrderedDict(zip(["kind", "source", "target", "matched", "number-mismatch", "label-mismatch",
                             "number-unread", "source-only", "target-only", "moved"], row))
            for row in anchors_by_kind(alignment)
        ],
        findings_by_severity=count_by_severity(findings),
        findings=count_findings(findings),
        inventory=[OrderedDict(key=k, source=a, target=b) for k, a, b in side_by_side(inv_s, inv_t)],
    )
    write_json(out / "summary.json", summary)
    write_summary_md(out / "summary.md", summary)
    return summary


def write_summary_md(path: Path, summary: Dict[str, Any]) -> None:
    s, t = summary["source"], summary["target"]
    al = summary["alignment"]
    lines = [
        "# olp-pdfcheck: comparison summary",
        "",
        f"- Source: `{s['file']}` ({s['pages']} pages, language `{s['language']}`, sha256 `{s['sha256'][:12]}`)",
        f"- Target: `{t['file']}` ({t['pages']} pages, language `{t['language']}`, sha256 `{t['sha256'][:12]}`)",
        f"- Profile: `{summary['profile']}`; tool version {summary['tool_version']}",
        "",
        "## Alignment",
        "",
        f"- Block pairs with both sides: {al['pairs_both_sides']}",
        f"- Target/source size ratio (letters): {al['language_ratio']}",
        f"- Block pairs with the same number of paragraphs: {al['same_paragraph_count']:.1%}",
        f"- Block pairs with the same math / numbers / links (as multisets): "
        f"{al['same_math']:.1%} / {al['same_numbers']:.1%} / {al['same_links']:.1%}",
        "",
    ]
    lines += _md_table(["status", "blocks"], al["status"].items())
    lines += ["", "## Anchors by kind", ""]
    cols = ["kind", "source", "target", "matched", "number-mismatch", "label-mismatch", "number-unread", "source-only", "target-only", "moved"]
    lines += _md_table(cols, ([row[c] for c in cols] for row in summary["anchors_by_kind"]))
    lines += ["", "## Findings", ""]
    lines += findings_md(summary)
    lines += ["", "## Inventory", ""]
    lines += _md_table(["element", "source", "target"],
                       ([r["key"], r["source"], r["target"]] for r in summary["inventory"]))
    lines.append("")
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(lines))


# ---------------------------------------------------------------------------
# inspect
# ---------------------------------------------------------------------------


def write_inspect(out: Path, doc: Document, findings: List[Finding], profile: Dict[str, Any],
                  tables: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Write the output files of ``inspect`` into ``out``; return the summary."""
    out.mkdir(parents=True, exist_ok=True)
    write_tables(out, tables)
    inv = inventory(doc)
    rows = [["element", k, v] for k, v in inv.items()]
    for key, entry in chapters(doc).items():
        for metric in ("blocks", "paragraphs", "footnote_calls", "letters"):
            rows.append([f"chapter:{metric}", key, entry[metric]])
    write_tsv(out / "inventory.tsv", ["category", "key", "count"], rows)
    write_jsonl(out / "blocks.jsonl", (block_to_dict(b) for b in doc.blocks))
    write_jsonl(out / "footnotes.jsonl", (
        OrderedDict(index=f.index, dest=f.dest, mark=f.mark, page=f.page, translator=f.translator,
                    block=f.block, continued=f.continued, text=f.text) for f in doc.footnotes))
    write_findings(out, findings)
    summary = OrderedDict(
        tool="olp-pdfcheck", tool_version=__version__, command="inspect", profile=profile.get("name", ""),
        document=doc_info(doc), findings_by_severity=count_by_severity(findings), findings=count_findings(findings),
        inventory=[OrderedDict(key=k, count=v) for k, v in inv.items()],
    )
    write_json(out / "summary.json", summary)
    d = summary["document"]
    lines = [
        "# olp-pdfcheck: inspection summary", "",
        f"- File: `{d['file']}` ({d['pages']} pages, language `{d['language']}`, sha256 `{d['sha256'][:12]}`)",
        "", "## Findings", "",
    ]
    lines += findings_md(summary)
    lines += ["", "## Inventory", ""]
    lines += _md_table(["element", "count"], inv.items())
    lines.append("")
    with open(out / "summary.md", "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(lines))
    return summary
