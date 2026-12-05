"""Locate and run the poppler-utils command-line programs.

The tool needs ``pdftohtml`` (text fragments with font and position) and,
optionally, ``pdftoppm`` (page images for visual checks).  The programs are
looked up in this order:

1. the directory given with ``--poppler-dir``;
2. the directory in the environment variable ``OLP_PDFCHECK_POPPLER``;
3. every directory on ``PATH``.

Several distributions ship programs with the same names that come from Xpdf
rather than poppler (their output format differs).  Every candidate is run
with ``-v`` and only programs that identify themselves as poppler are used.

This module also contains a tolerant reader for the XML written by
``pdftohtml -xml``.  That XML is not always well formed (mis-nested ``<b>``
and ``<i>`` tags, control characters), so it is read with regular
expressions instead of an XML parser.
"""

from __future__ import annotations

import html
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

ENV_VAR = "OLP_PDFCHECK_POPPLER"

#: Minimum poppler version known to produce the expected XML.
MIN_VERSION = (0, 86)


class PopplerError(RuntimeError):
    """Raised when a poppler program is missing or fails."""


@dataclass
class Tool:
    """A located poppler executable."""

    name: str
    path: Path
    version: Tuple[int, ...]


def _exe_names(name: str) -> List[str]:
    if os.name == "nt":
        return [name + ".exe", name]
    return [name]


def _candidate_dirs(poppler_dir: Optional[str]) -> List[Path]:
    dirs: List[Path] = []
    if poppler_dir:
        dirs.append(Path(poppler_dir))
    env = os.environ.get(ENV_VAR)
    if env:
        dirs.append(Path(env))
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        if entry:
            dirs.append(Path(entry))
    seen = set()
    unique = []
    for d in dirs:
        key = str(d).lower() if os.name == "nt" else str(d)
        if key not in seen:
            seen.add(key)
            unique.append(d)
    return unique


_VERSION_RE = re.compile(r"version\s+(\d+(?:\.\d+)*)")


def probe_version(path: Path) -> Tuple[Optional[Tuple[int, ...]], bool]:
    """Run ``path -v`` and return ``(version, is_poppler)``."""
    try:
        proc = subprocess.run(
            [str(path), "-v"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None, False
    text = (proc.stdout + proc.stderr).decode("utf-8", "replace")
    match = _VERSION_RE.search(text)
    version = tuple(int(x) for x in match.group(1).split(".")) if match else None
    return version, "poppler" in text.lower()


def find_tool(name: str, poppler_dir: Optional[str] = None) -> Tool:
    """Return the first poppler build of ``name``; raise PopplerError if none."""
    rejected = []
    for directory in _candidate_dirs(poppler_dir):
        for exe in _exe_names(name):
            path = directory / exe
            if not path.is_file():
                continue
            version, is_poppler = probe_version(path)
            if not is_poppler:
                rejected.append(f"{path} (not poppler)")
                continue
            if version is None or version < MIN_VERSION:
                rejected.append(f"{path} (version {version} too old)")
                continue
            return Tool(name=name, path=path, version=version)
    found = shutil.which(name)
    hint = (
        f"Could not find the poppler program '{name}'. Install poppler-utils "
        f"and put it on PATH, or pass --poppler-dir DIR, or set {ENV_VAR}=DIR."
    )
    if rejected:
        hint += " Rejected candidates: " + "; ".join(rejected) + "."
    elif found:
        hint += f" '{found}' was found but could not be run."
    raise PopplerError(hint)


def run_tool(tool: Tool, args: List[str], timeout: int = 1800) -> bytes:
    """Run a located tool without a shell and return its standard output."""
    cmd = [str(tool.path)] + [str(a) for a in args]
    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise PopplerError(f"Failed to run {tool.name}: {exc}") from exc
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", "replace").strip()
        raise PopplerError(f"{tool.name} exited with code {proc.returncode}: {err}")
    return proc.stdout


# ---------------------------------------------------------------------------
# pdftohtml -xml reader
# ---------------------------------------------------------------------------

#: Zoom factor used when calling pdftohtml; coordinates are divided by it.
XML_ZOOM = 3.0


@dataclass
class FontSpec:
    """One ``<fontspec>`` element."""

    id: int
    size: float
    family: str
    color: str


@dataclass
class Run:
    """A piece of a text fragment with uniform bold/italic flags."""

    text: str
    bold: bool
    italic: bool


@dataclass
class XmlText:
    """One ``<text>`` element: a fragment of a line in one font."""

    top: float
    left: float
    width: float
    height: float
    font: int
    runs: List[Run] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "".join(r.text for r in self.runs)


@dataclass
class XmlPage:
    """One ``<page>`` element."""

    number: int
    width: float
    height: float
    texts: List[XmlText] = field(default_factory=list)


_PAGE_RE = re.compile(r"<page\b([^>]*)>(.*?)</page>", re.S)
_FONTSPEC_RE = re.compile(r"<fontspec\b([^>]*?)/?>")
_TEXT_RE = re.compile(r"<text\b([^>]*)>(.*?)</text>", re.S)
_ATTR_RE = re.compile(r'(\w+)="([^"]*)"')
_TAG_RE = re.compile(r"<(/?)([a-zA-Z]+)\b[^>]*>")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _attrs(raw: str) -> Dict[str, str]:
    return {k: v for k, v in _ATTR_RE.findall(raw)}


def _num(value: Optional[str], default: float = 0.0) -> float:
    try:
        return float(value) if value is not None else default
    except ValueError:
        return default


def _runs(inner: str) -> List[Run]:
    """Split the inner markup of a ``<text>`` element into styled runs.

    Tags are counted rather than matched, so mis-nested ``<b>``/``<i>``
    pairs do not break the reading.  ``<a>`` tags are dropped: link targets
    are read from the PDF annotations instead.
    """
    runs: List[Run] = []
    bold = 0
    italic = 0
    pos = 0
    for match in _TAG_RE.finditer(inner):
        chunk = inner[pos:match.start()]
        if chunk:
            _append_run(runs, chunk, bold > 0, italic > 0)
        closing, tag = match.group(1) == "/", match.group(2).lower()
        delta = -1 if closing else 1
        if tag == "b":
            bold = max(0, bold + delta)
        elif tag == "i":
            italic = max(0, italic + delta)
        pos = match.end()
    chunk = inner[pos:]
    if chunk:
        _append_run(runs, chunk, bold > 0, italic > 0)
    return runs


def _append_run(runs: List[Run], raw: str, bold: bool, italic: bool) -> None:
    text = html.unescape(raw)
    text = _CONTROL_RE.sub("", text)
    if not text:
        return
    if runs and runs[-1].bold == bold and runs[-1].italic == italic:
        runs[-1].text += text
    else:
        runs.append(Run(text, bold, italic))


def parse_pdf2xml(data: bytes, zoom: float = XML_ZOOM) -> Tuple[Dict[int, FontSpec], List[XmlPage]]:
    """Parse ``pdftohtml -xml`` output; coordinates are returned in points.

    Returns the font table (font ids are global in the file) and the pages.
    """
    text = data.decode("utf-8", "replace")
    fonts: Dict[int, FontSpec] = {}
    pages: List[XmlPage] = []
    for pmatch in _PAGE_RE.finditer(text):
        pattrs = _attrs(pmatch.group(1))
        body = pmatch.group(2)
        page = XmlPage(
            number=int(_num(pattrs.get("number"), len(pages) + 1)),
            width=_num(pattrs.get("width")) / zoom,
            height=_num(pattrs.get("height")) / zoom,
        )
        for fmatch in _FONTSPEC_RE.finditer(body):
            fa = _attrs(fmatch.group(1))
            fid = int(_num(fa.get("id"), -1))
            fonts[fid] = FontSpec(
                id=fid,
                size=_num(fa.get("size")) / zoom,
                family=fa.get("family", ""),
                color=fa.get("color", ""),
            )
        for tmatch in _TEXT_RE.finditer(body):
            ta = _attrs(tmatch.group(1))
            runs = _runs(tmatch.group(2))
            if not runs:
                continue
            page.texts.append(
                XmlText(
                    top=_num(ta.get("top")) / zoom,
                    left=_num(ta.get("left")) / zoom,
                    width=_num(ta.get("width")) / zoom,
                    height=_num(ta.get("height")) / zoom,
                    font=int(_num(ta.get("font"), -1)),
                    runs=runs,
                )
            )
        pages.append(page)
    return fonts, pages


def pdftohtml_xml(tool: Tool, pdf: Path, zoom: float = XML_ZOOM) -> bytes:
    """Run ``pdftohtml -xml`` on ``pdf`` and return the XML bytes."""
    args = ["-xml", "-i", "-q", "-nodrm", "-stdout", "-zoom", str(zoom), str(pdf)]
    return run_tool(tool, args)
