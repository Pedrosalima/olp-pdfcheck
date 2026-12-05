"""Turn a PDF into the raw document layer used by the rest of the tool.

Two sources are combined:

* ``pdftohtml -xml`` (poppler) gives text fragments with font and position;
* ``pypdf`` gives the named destinations, the outline (bookmarks), the
  link annotations and the rectangles of the images painted on each page.

The raw layer is cached on disk as gzip-compressed JSON, keyed by the
SHA-256 of the PDF and by :data:`EXTRACTOR_VERSION`.  Everything built on
top of it (lines, roles, blocks, paragraphs) is recomputed on every run,
because it is cheap and depends on the configuration.

All coordinates are in PDF points with the origin at the *top left* of the
page (y grows downwards), whatever the source used.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import poppler

#: Bump when the raw layer changes shape or content.
EXTRACTOR_VERSION = 6

#: Fragment flag bits (stored in the ``flags`` slot of a fragment).
BOLD = 1
ITALIC = 2

_SUBSET_RE = re.compile(r"^[A-Z]{6}\+")
_KIND_RE = re.compile(r"^(.+?)[.:](.*)$")


class ExtractError(RuntimeError):
    """Raised when a PDF cannot be read."""


def sha256_file(path: Path) -> str:
    """Return the hex SHA-256 of a file."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def dest_kind(name: str) -> str:
    """Return the type part of a destination name (``thm.12`` -> ``thm``, ``glo:term`` -> ``glo``)."""
    match = _KIND_RE.match(name)
    return match.group(1) if match else name


def font_base(family: str) -> str:
    """Strip the subset prefix from a font name (``ABCDEF+Foo`` -> ``Foo``)."""
    return _SUBSET_RE.sub("", family)


# ---------------------------------------------------------------------------
# pypdf part
# ---------------------------------------------------------------------------


def _read_pdf_objects(pdf: Path) -> Dict[str, Any]:
    """Read page sizes, named destinations, outline and links with pypdf."""
    import pypdf  # imported here so that --help works without pypdf

    try:
        reader = pypdf.PdfReader(str(pdf))
    except Exception as exc:  # pypdf raises many exception types
        raise ExtractError(f"Cannot open {pdf}: {exc}") from exc

    page_index = {}
    sizes = []
    for i, page in enumerate(reader.pages):
        ref = page.indirect_reference
        if ref is not None:
            page_index[ref.idnum] = i
        box = page.mediabox
        sizes.append((float(box.width), float(box.height)))

    def page_of(dest) -> Optional[int]:
        try:
            num = reader.get_destination_page_number(dest)
        except Exception:
            return None
        return num if num is not None and num >= 0 else None

    dests = []
    for name, dest in reader.named_destinations.items():
        pno = page_of(dest)
        if pno is None:
            continue
        height = sizes[pno][1]
        left = dest.left if dest.left is not None else 0.0
        top = dest.top if dest.top is not None else height
        dests.append(
            {
                "name": str(name),
                "kind": dest_kind(str(name)),
                "page": pno + 1,
                "x": round(float(left), 2),
                "y": round(height - float(top), 2),
            }
        )
    dests.sort(key=lambda d: (d["page"], d["y"], d["x"], d["name"]))

    outline: List[Dict[str, Any]] = []

    def walk(items, level):
        for item in items:
            if isinstance(item, list):
                walk(item, level + 1)
                continue
            name = None
            node = getattr(item, "node", None)
            if node is not None:
                action = node.get("/A")
                if action is not None:
                    action = action.get_object()
                    target = action.get("/D")
                    if isinstance(target, str):
                        name = str(target)
                target = node.get("/Dest")
                if name is None and isinstance(target, str):
                    name = str(target)
            pno = page_of(item)
            outline.append(
                {
                    "level": level,
                    "title": str(item.title),
                    "page": pno + 1 if pno is not None else None,
                    "dest": name,
                }
            )

    try:
        walk(reader.outline, 0)
    except Exception:
        outline = []

    links = []
    for i, page in enumerate(reader.pages):
        height = sizes[i][1]
        annots = page.get("/Annots")
        if not annots:
            continue
        for annot in annots:
            annot = annot.get_object()
            if annot.get("/Subtype") != "/Link":
                continue
            rect = [float(v) for v in annot.get("/Rect", [0, 0, 0, 0])]
            x0, x1 = sorted((rect[0], rect[2]))
            y0, y1 = sorted((rect[1], rect[3]))
            target = None
            uri = None
            action = annot.get("/A")
            if action is not None:
                action = action.get_object()
                if action.get("/S") == "/GoTo":
                    target = action.get("/D")
                elif action.get("/S") == "/URI":
                    uri = str(action.get("/URI"))
            elif annot.get("/Dest") is not None:
                target = annot.get("/Dest")
            if target is not None and not isinstance(target, str):
                target = None  # explicit destinations are not named anchors
            links.append(
                {
                    "page": i + 1,
                    "rect": [round(x0, 2), round(height - y1, 2), round(x1, 2), round(height - y0, 2)],
                    "target": str(target) if target is not None else None,
                    "uri": uri,
                }
            )

    images = []
    for i, page in enumerate(reader.pages):
        images.append(_page_images(reader, page, sizes[i][1]))

    return {"sizes": sizes, "dests": dests, "outline": outline, "links": links, "images": images}


_IDENTITY = [1.0, 0.0, 0.0, 1.0, 0.0, 0.0]


def _matmul(a: List[float], b: List[float]) -> List[float]:
    """Product of two PDF matrices ``[a b c d e f]`` (``a`` applied first)."""
    return [a[0] * b[0] + a[1] * b[2], a[0] * b[1] + a[1] * b[3],
            a[2] * b[0] + a[3] * b[2], a[2] * b[1] + a[3] * b[3],
            a[4] * b[0] + a[5] * b[2] + b[4], a[4] * b[1] + a[5] * b[3] + b[5]]


def _unit_square(m: List[float], height: float) -> List[float]:
    """Bounding box (top-left origin) of the unit square under matrix ``m``: where an image is painted."""
    xs = [m[4], m[0] + m[4], m[2] + m[4], m[0] + m[2] + m[4]]
    ys = [m[5], m[1] + m[5], m[3] + m[5], m[1] + m[3] + m[5]]
    return [round(min(xs), 2), round(height - max(ys), 2), round(max(xs), 2), round(height - min(ys), 2)]


def _has_xobjects(resources) -> bool:
    try:
        xobjs = resources.get("/XObject") if resources is not None else None
        return bool(xobjs is not None and len(xobjs.get_object()))
    except Exception:
        return False


def _page_images(reader, page, height: float) -> List[List[float]]:
    """Rectangles ``[x0, y0, x1, y1]`` of the raster images painted on a page.

    The content stream is walked (the graphics state stack and ``cm``
    tracked, form XObjects entered) only on pages that have XObjects or
    whose content has the inline image operator; an image covers the unit
    square of the current matrix.
    """
    from pypdf.generic import ContentStream  # imported here so that --help works without pypdf

    resources = page.get("/Resources")
    resources = resources.get_object() if resources is not None else None
    contents = page.get_contents()
    if contents is None:
        return []
    if not _has_xobjects(resources):
        try:
            if not re.search(rb"(?:^|\s)BI\s", contents.get_data()):
                return []
        except Exception:
            return []
    out: List[List[float]] = []

    def walk(content, res, ctm, depth):
        if depth > 8:
            return
        try:
            ops = ContentStream(content, reader).operations
        except Exception:
            return
        try:
            xobjs = res.get("/XObject").get_object() if res is not None and res.get("/XObject") is not None else {}
        except Exception:
            xobjs = {}
        stack = []
        for operands, op in ops:
            if op == b"q":
                stack.append(ctm)
            elif op == b"Q":
                if stack:
                    ctm = stack.pop()
            elif op == b"cm" and len(operands) == 6:
                ctm = _matmul([float(v) for v in operands], ctm)
            elif op == b"Do" and operands:
                xo = xobjs.get(operands[0])
                if xo is None:
                    continue
                xo = xo.get_object()
                subtype = xo.get("/Subtype")
                if subtype == "/Image":
                    out.append(_unit_square(ctm, height))
                elif subtype == "/Form":
                    matrix = [float(v) for v in xo.get("/Matrix", _IDENTITY)]
                    inner = xo.get("/Resources")
                    walk(xo, inner.get_object() if inner is not None else res, _matmul(matrix, ctm), depth + 1)
            elif op == b"INLINE IMAGE":
                out.append(_unit_square(ctm, height))

    walk(contents, resources, list(_IDENTITY), 0)
    return out


# ---------------------------------------------------------------------------
# raw layer
# ---------------------------------------------------------------------------


def _fragments(xml_page: poppler.XmlPage) -> List[list]:
    """Convert the ``<text>`` elements of a page into compact fragments.

    A fragment is ``[left, top, width, height, font, flags, text]``.  A
    ``<text>`` element whose runs differ in bold/italic is split into one
    fragment per run, with widths proportional to the number of characters.
    """
    out = []
    for t in xml_page.texts:
        total = sum(len(r.text) for r in t.runs) or 1
        left = t.left
        for run in t.runs:
            width = t.width * len(run.text) / total
            flags = (BOLD if run.bold else 0) | (ITALIC if run.italic else 0)
            out.append(
                [round(left, 2), round(t.top, 2), round(width, 2), round(t.height, 2), t.font, flags, run.text]
            )
            left += width
    return out


def extract_raw(pdf: Path, tool: poppler.Tool) -> Dict[str, Any]:
    """Extract the raw layer of ``pdf`` (no cache)."""
    xml = poppler.pdftohtml_xml(tool, pdf)
    fonts, xml_pages = poppler.parse_pdf2xml(xml)
    objs = _read_pdf_objects(pdf)
    if len(xml_pages) != len(objs["sizes"]):
        raise ExtractError(
            f"pdftohtml returned {len(xml_pages)} pages but the PDF has {len(objs['sizes'])}"
        )
    pages = []
    for i, xp in enumerate(xml_pages):
        width, height = objs["sizes"][i]
        pages.append({"number": i + 1, "width": round(width, 2), "height": round(height, 2), "frags": _fragments(xp),
                      "images": objs["images"][i]})
    font_list = [
        {"id": f.id, "family": f.family, "base": font_base(f.family), "size": round(f.size, 2), "color": f.color}
        for f in sorted(fonts.values(), key=lambda f: f.id)
    ]
    return {
        "meta": {
            "file": pdf.name,
            "pages": len(pages),
            "page_width": pages[0]["width"] if pages else 0,
            "page_height": pages[0]["height"] if pages else 0,
            "extractor_version": EXTRACTOR_VERSION,
            "poppler_version": ".".join(str(x) for x in tool.version),
        },
        "fonts": font_list,
        "outline": objs["outline"],
        "dests": objs["dests"],
        "links": objs["links"],
        "pages": pages,
    }


def default_cache_dir() -> Path:
    """Return the default cache directory (``$OLP_PDFCHECK_CACHE`` or ~/.cache)."""
    env = os.environ.get("OLP_PDFCHECK_CACHE")
    if env:
        return Path(env)
    return Path.home() / ".cache" / "olp-pdfcheck"


def load_raw(
    pdf: Path,
    tool: poppler.Tool,
    cache_dir: Optional[Path] = None,
    use_cache: bool = True,
    stats: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Return the raw layer of ``pdf``, from the cache when possible.

    ``stats``, when given, receives timing and cache information.
    """
    pdf = Path(pdf)
    if not pdf.is_file():
        raise ExtractError(f"PDF not found: {pdf}")
    t0 = time.perf_counter()
    digest = sha256_file(pdf)
    cache_dir = Path(cache_dir) if cache_dir else default_cache_dir()
    cache_file = cache_dir / f"{digest}-v{EXTRACTOR_VERSION}.json.gz"
    raw = None
    hit = False
    if use_cache and cache_file.is_file():
        try:
            with gzip.open(cache_file, "rt", encoding="utf-8") as handle:
                raw = json.load(handle)
            hit = True
        except (OSError, ValueError):
            raw = None
    if raw is None:
        raw = extract_raw(pdf, tool)
        if use_cache:
            cache_dir.mkdir(parents=True, exist_ok=True)
            tmp = cache_file.with_suffix(".tmp")
            with gzip.open(tmp, "wt", encoding="utf-8", newline="\n", compresslevel=6) as handle:
                json.dump(raw, handle, ensure_ascii=False, separators=(",", ":"))
            os.replace(tmp, cache_file)
    raw["meta"]["file"] = pdf.name
    raw["meta"]["sha256"] = digest
    if stats is not None:
        stats["seconds"] = round(time.perf_counter() - t0, 2)
        stats["cache_hit"] = hit
        stats["cache_file"] = cache_file.name
        stats["cache_bytes"] = cache_file.stat().st_size if cache_file.is_file() else 0
    return raw
