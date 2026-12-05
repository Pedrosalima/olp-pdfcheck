"""Registry of checks and the finding record they produce.

A check is a generator function decorated with :func:`check`.  It receives a
context and yields :class:`Finding` objects, normally built with
``ctx.finding(...)`` so that the severity and the analysis letter are filled
in from the profile and the registration::

    from olp_pdfcheck.checks import check

    @check("empty-block", analysis="A", scope="single", types=["empty-block"])
    def empty_block(ctx):
        for block in ctx.doc.blocks:
            if block.kind != "front" and not block.paragraphs:
                yield ctx.finding("empty-block", block=block, detail="no text lines")

Scopes:

``single``
    called once per PDF with a :class:`SingleContext` (``ctx.doc``,
    ``ctx.side`` = ``"source"`` or ``"target"``, ``ctx.lang``);
``pair``
    called once per comparison with a :class:`PairContext` (``ctx.src``,
    ``ctx.tgt``, ``ctx.alignment``);
``book``
    findings of ``contain`` (a book against the complete text of the same
    language), called with a context holding ``ctx.res`` and ``ctx.profile``;
``book-pair``
    findings of ``contain-compare``, with ``ctx.mismatches``,
    ``ctx.src_res``, ``ctx.tgt_res`` and ``ctx.profile``.

The ``book`` and ``book-pair`` checks live in :mod:`olp_pdfcheck.contain`.
Every module named ``single_*.py`` or ``cross_*.py`` in this package is
imported by :func:`load_builtin_checks`, so adding a check means adding a
module (or a function to an existing one); nothing else has to change.
Finding ids are assigned after the checks run, from the check name, the
anchor and a running index, so they are stable between runs.

Auxiliary tables (extra TSV files next to findings.tsv) all go through one
store, :class:`Tables`: a check calls ``ctx.add_table(name, header, rows)``
while it runs, and a module can register a table computed from a document
(or from the aligned pair) with :func:`table`.  ``inspect`` writes the
tables of its PDF, ``compare`` those of both PDFs and of the pair.
"""

from __future__ import annotations

import importlib
import pkgutil
import re
from collections import OrderedDict
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

from .. import config as cfg

#: Column order of findings.tsv.
FINDING_FIELDS = [
    "id", "check", "type", "severity", "scope", "anchor", "path",
    "page_source", "page_target", "text_source", "text_target", "detail", "analysis",
]

EXCERPT_MAX = 300


@dataclass
class Finding:
    """One problem found by a check (one row of findings.tsv)."""

    check: str
    type: str
    severity: str
    scope: str                 # "source", "target" or "pair"
    anchor: str                # e.g. "thm 4.12" or "section 4.3 par.2"
    path: str                  # "part > chapter > section"
    page_source: str = ""      # PDF page (1-based), with the printed number if different
    page_target: str = ""
    text_source: str = ""      # short excerpt (<= 300 characters)
    text_target: str = ""
    detail: str = ""           # machine-readable difference, e.g. "-A +E"
    analysis: str = ""         # "A", "B" or "E"
    id: str = ""

    def as_dict(self) -> Dict[str, str]:
        data = asdict(self)
        return {k: data[k] for k in FINDING_FIELDS}


@dataclass
class CheckInfo:
    """Registration data of one check."""

    name: str
    analysis: str
    scope: str
    types: List[str]
    func: Callable[[Any], Iterable[Finding]]
    enabled: bool = True
    description: str = ""


CHECKS: Dict[str, CheckInfo] = {}

#: Where a check runs: on one PDF, on a pair, on a book against its complete text, on two such books.
CHECK_SCOPES = ("single", "pair", "book", "book-pair")


def check(name: str, analysis: str, scope: str, types: Optional[List[str]] = None,
          enabled: bool = True, description: str = "") -> Callable:
    """Decorator that registers a check function under ``name``."""
    if scope not in CHECK_SCOPES:
        raise ValueError(f"check {name}: scope must be one of {', '.join(CHECK_SCOPES)}")
    if analysis not in ("A", "B", "E"):
        raise ValueError(f"check {name}: analysis must be 'A', 'B' or 'E'")

    def register(func: Callable) -> Callable:
        if name in CHECKS and CHECKS[name].func is not func:
            raise ValueError(f"check {name} registered twice")
        CHECKS[name] = CheckInfo(name, analysis, scope, list(types or [name]), func, enabled,
                                 description or (func.__doc__ or "").strip().split("\n")[0])
        return func

    return register


def load_builtin_checks() -> None:
    """Import every ``single_*`` and ``cross_*`` module of this package (and the built-in tables)."""
    importlib.import_module("olp_pdfcheck.tables")
    importlib.import_module("olp_pdfcheck.volumes")
    importlib.import_module("olp_pdfcheck.contain")
    for info in sorted(pkgutil.iter_modules(__path__), key=lambda m: m.name):
        if info.name.startswith(("single_", "cross_")):
            importlib.import_module(f"{__name__}.{info.name}")


# ---------------------------------------------------------------------------
# contexts
# ---------------------------------------------------------------------------


def excerpt(text: Optional[str], limit: int = EXCERPT_MAX) -> str:
    """Shorten text to ``limit`` characters on one line."""
    if not text:
        return ""
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[: limit - 1] + "\u2026"


def page_ref(doc, page: Optional[int]) -> str:
    """``"12"`` or ``"12 (p. 11)"`` when the printed page number differs."""
    if page is None:
        return ""
    printed = doc.page_labels.get(page) if doc is not None else None
    if printed and printed != str(page):
        return f"{page} (p. {printed})"
    return str(page)


class Tables(dict):
    """Auxiliary TSV files written next to findings.tsv: file name -> ``(header, rows)``.

    Rows are lists in header order.  Adding rows to a name that already
    holds a table appends them; when the headers differ, the header becomes
    the union of both (in first-seen order) and missing cells stay empty.
    """

    def add(self, name: str, header: Sequence[str], rows: Iterable[Any]) -> None:
        """Add ``rows`` (lists in ``header`` order, or dicts) to the table ``name``."""
        header = list(header)
        dict_rows = []
        for row in rows:
            if isinstance(row, dict):
                for key in row:
                    if key not in header:
                        header.append(key)
                dict_rows.append(dict(row))
            else:
                dict_rows.append(dict(zip(header, row)))
        if name in self:
            old_header, old_rows = self[name]
            merged = list(old_header) + [k for k in header if k not in old_header]
            if merged != list(old_header):
                old_rows = [row + [""] * (len(merged) - len(old_header)) for row in old_rows]
            header = merged
        else:
            old_rows = []
        self[name] = (header, old_rows + [[row.get(k, "") for k in header] for row in dict_rows])


#: Registered per-document tables: file name -> function(document) -> list of dict rows.
DOCUMENT_TABLES: Dict[str, Callable[[Any], List[Dict[str, Any]]]] = {}
#: Registered per-pair tables: file name -> function(src, tgt, alignment) -> (header, rows).
PAIR_TABLES: Dict[str, Callable[[Any, Any, Any], Tuple[List[str], List[List[Any]]]]] = {}


def table(filename: str, scope: str = "single") -> Callable:
    """Decorator: register a table written by ``inspect`` and ``compare``.

    ``scope="single"``: the function takes one document and returns its
    rows as dicts; the table gets a first column ``side``.  ``scope="pair"``:
    the function takes ``(src, tgt, alignment)`` and returns
    ``(header, rows)``; only ``compare`` writes it.  Checks that build a
    table while they run call ``ctx.add_table`` instead.
    """
    if scope not in ("single", "pair"):
        raise ValueError(f"table {filename}: scope must be 'single' or 'pair'")

    def register(func: Callable) -> Callable:
        (DOCUMENT_TABLES if scope == "single" else PAIR_TABLES)[filename] = func
        return func

    return register


class _BaseContext:
    analysis = ""
    check_name = ""

    def __init__(self, profile: Dict[str, Any], tables: Optional[Tables] = None):
        self.profile = profile
        #: Auxiliary tables of the run, shared by all contexts of one run.
        self.tables: Tables = tables if tables is not None else Tables()

    def threshold(self, name: str, default: Any) -> Any:
        return cfg.threshold(self.profile, name, default)

    def add_table(self, name: str, header: Sequence[str], rows: Iterable[Any]) -> None:
        """Ask for an auxiliary TSV file ``name`` to be written with the outputs."""
        self.tables.add(name, header, rows)


class SingleContext(_BaseContext):
    """Context of a check on one PDF.

    ``partner`` is the other PDF of a comparison (``None`` in ``inspect``).
    Tables added through this context get a first column ``side``.
    """

    def __init__(self, doc, side: str, profile: Dict[str, Any], partner=None,
                 tables: Optional[Tables] = None):
        super().__init__(profile, tables)
        self.doc = doc
        self.side = side
        self.lang = doc.lang
        self.partner = partner

    def add_table(self, name: str, header: Sequence[str], rows: Iterable[Any]) -> None:
        """Like :meth:`_BaseContext.add_table`, with this PDF's side as first column."""
        out = []
        for row in rows:
            if isinstance(row, dict):
                out.append(OrderedDict([("side", self.side)] + list(row.items())))
            else:
                out.append([self.side] + list(row))
        self.tables.add(name, ["side"] + list(header), out)

    def finding(self, type: str, block=None, anchor: str = "", path: str = "", page: Optional[int] = None,
                text: str = "", detail: str = "", severity: Optional[str] = None) -> Finding:
        """Build a finding on this PDF; block fills anchor, path and page when given."""
        if block is not None:
            anchor = anchor or block.ref
            path = path or block.path
            page = page if page is not None else block.page_first
        pages = {"page_source": "", "page_target": ""}
        texts = {"text_source": "", "text_target": ""}
        pages["page_" + self.side] = page_ref(self.doc, page)
        texts["text_" + self.side] = excerpt(text)
        return Finding(check=self.check_name, type=type,
                       severity=severity or cfg.severity(self.profile, type),
                       scope=self.side, anchor=anchor, path=path, detail=detail,
                       analysis=self.analysis, **pages, **texts)


class PairContext(_BaseContext):
    """Context of a check on an aligned pair of PDFs."""

    def __init__(self, src, tgt, alignment, profile: Dict[str, Any], tables: Optional[Tables] = None):
        super().__init__(profile, tables)
        self.src = src
        self.tgt = tgt
        self.alignment = alignment

    def finding(self, type: str, pair=None, anchor: str = "", path: str = "",
                page_source: Optional[int] = None, page_target: Optional[int] = None,
                text_source: str = "", text_target: str = "", detail: str = "",
                severity: Optional[str] = None, scope: str = "pair") -> Finding:
        """Build a finding on the pair; ``pair`` (a BlockPair) fills anchor, path and pages."""
        if pair is not None:
            ref = pair.src or pair.tgt
            anchor = anchor or ref.ref
            path = path or (pair.tgt.path if pair.tgt is not None else pair.src.path)
            if page_source is None and pair.src is not None:
                page_source = pair.src.page_first
            if page_target is None and pair.tgt is not None:
                page_target = pair.tgt.page_first
        return Finding(check=self.check_name, type=type,
                       severity=severity or cfg.severity(self.profile, type),
                       scope=scope, anchor=anchor, path=path,
                       page_source=page_ref(self.src, page_source),
                       page_target=page_ref(self.tgt, page_target),
                       text_source=excerpt(text_source), text_target=excerpt(text_target),
                       detail=detail, analysis=self.analysis)


# ---------------------------------------------------------------------------
# running
# ---------------------------------------------------------------------------


def selected_checks(scope: str, profile: Dict[str, Any], only: Optional[List[str]] = None) -> List[CheckInfo]:
    """Checks of a scope that are enabled (or explicitly requested), by name."""
    disabled = set(profile.get("checks_disabled", []))
    out = []
    for name in sorted(CHECKS):
        info = CHECKS[name]
        if info.scope != scope:
            continue
        if only is not None:
            if name in only:
                out.append(info)
        elif info.enabled and name not in disabled:
            out.append(info)
    return out


def run_checks(scope: str, ctx: _BaseContext, profile: Dict[str, Any], only: Optional[List[str]] = None) -> List[Finding]:
    """Run the selected checks of ``scope`` on ``ctx`` and return their findings."""
    findings: List[Finding] = []
    for info in selected_checks(scope, profile, only):
        ctx.check_name = info.name
        ctx.analysis = info.analysis
        findings.extend(info.func(ctx))
    return findings


def _slug(text: str) -> str:
    return re.sub(r"[^\w.]+", "_", text, flags=re.UNICODE).strip("_")[:60]


def assign_ids(findings: List[Finding]) -> List[Finding]:
    """Give every finding a stable id: ``check:scope:anchor:n``."""
    seen: Dict[str, int] = {}
    for f in findings:
        base = f"{f.check}:{f.scope}:{_slug(f.anchor)}"
        seen[base] = seen.get(base, 0) + 1
        f.id = f"{base}:{seen[base]}"
    return findings
