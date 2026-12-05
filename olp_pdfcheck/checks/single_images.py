"""Checks on one PDF by geometry: images painted over the text.

``image-over-text``
    a raster image whose rectangle covers the text of body or footnote
    lines: the area shared by the image and the text fragments is at least
    ``image_over_text_min_share`` of the image area.  Text that runs around
    an image (a figure set into the text) does not enter its rectangle and
    gives nothing; the text of float blocks (figures, tables: labels set on
    a picture, captions) and of title pages is not counted.

The image rectangles are read from the PDF content streams at extraction
(see :mod:`olp_pdfcheck.extract`); a fragment's box is its position and
height as given by poppler.
"""

from __future__ import annotations

from typing import List, Tuple

from ..layout import F_HEIGHT, F_LEFT, F_TEXT, F_TOP, F_WIDTH
from ..singlescan import find, index
from . import check


def _overlap(a: Tuple[float, float, float, float], b: Tuple[float, float, float, float]) -> float:
    """Area shared by two rectangles ``(x0, y0, x1, y1)``."""
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return w * h if w > 0 and h > 0 else 0.0


@check("image-over-text", analysis="A", scope="single", types=["image-over-text"])
def image_over_text(ctx):
    """An image painted over body text."""
    doc = ctx.doc
    idx = index(doc)
    min_share = float(ctx.threshold("image_over_text_min_share", 0.05))
    floats = {k for k, style in doc.profile.get("kind_styles", {}).items() if style == "float"}
    for page in doc.pages:
        for img in page.get("images") or []:
            rect = tuple(img)
            area = (rect[2] - rect[0]) * (rect[3] - rect[1])
            if area <= 0:
                continue
            covered = 0.0
            hit: List[Tuple[dict, object]] = []
            for ln in page["lines"]:
                if ln["role"] not in ("body", "footnote"):
                    continue
                block = idx.block_of_page_line(page["number"], ln)
                if block is not None and (block.kind == "front" or block.kind in floats):
                    continue
                shared = sum(_overlap(rect, (f[F_LEFT], f[F_TOP], f[F_LEFT] + f[F_WIDTH], f[F_TOP] + f[F_HEIGHT]))
                             for f in ln["frags"] if f[F_TEXT].strip())
                if shared > 0:
                    covered += shared
                    hit.append((ln, block))
            share = covered / area
            if share < min_share or not hit:
                continue
            text = " / ".join(ln["text"] for ln, _ in hit)
            yield find(ctx, "image-over-text", block=hit[0][1], page=page["number"], text=text,
                       detail=f"image:{rect[0]:.0f},{rect[1]:.0f},{rect[2]:.0f},{rect[3]:.0f} "
                              f"covered:{share:.0%} lines:{len(hit)}")
