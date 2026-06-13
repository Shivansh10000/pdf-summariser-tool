"""Step 2 — extract text page-by-page and flag pages for smart vision.

Streaming by design: we touch one page at a time so a 600MB book never has to
sit in memory all at once. Each page becomes a PageInfo carrying its text plus
the flags the vision step uses to decide what (if anything) to look at.
"""

from __future__ import annotations

from typing import Callable, List, Optional

import fitz  # PyMuPDF

from . import config
from .datatypes import PageInfo

ProgressFn = Optional[Callable[[int, int], None]]


def _image_area_ratio(page: "fitz.Page") -> float:
    """Fraction of the page (0..1) covered by raster images.

    Used to decide whether a page is scanned (image-only) or diagram-heavy.
    Robust to PyMuPDF version differences: tries get_image_info() first, then
    falls back to summing image rectangles by xref.
    """
    page_area = abs(page.rect.width * page.rect.height)
    if page_area <= 0:
        return 0.0

    covered = 0.0
    infos = []
    try:
        infos = page.get_image_info()  # [{'bbox': (x0,y0,x1,y1), ...}, ...]
    except Exception:  # noqa: BLE001
        infos = []

    if infos:
        for info in infos:
            bbox = info.get("bbox")
            if not bbox:
                continue
            x0, y0, x1, y1 = bbox
            covered += abs((x1 - x0) * (y1 - y0))
    else:
        try:
            seen = set()
            for img in page.get_images(full=True):
                xref = img[0]
                if xref in seen:
                    continue
                seen.add(xref)
                for rect in page.get_image_rects(xref):
                    covered += abs(rect.width * rect.height)
        except Exception:  # noqa: BLE001
            covered = 0.0

    return max(0.0, min(covered / page_area, 1.0))


def _classify(text_len: int, ratio: float) -> tuple[bool, bool]:
    """Return (is_scanned, is_diagram_heavy) for a page."""
    is_scanned = (
        text_len < config.SCANNED_TEXT_THRESHOLD
        and ratio >= config.SCANNED_IMAGE_AREA_THRESHOLD
    )
    is_diagram = (not is_scanned) and ratio >= config.DIAGRAM_AREA_THRESHOLD
    return is_scanned, is_diagram


def extract_pages(doc: "fitz.Document", progress: ProgressFn = None) -> List[PageInfo]:
    """Extract every page's text + image flags."""
    pages: List[PageInfo] = []
    total = doc.page_count
    for i in range(total):
        page = doc[i]
        text = page.get_text("text").strip()
        ratio = _image_area_ratio(page)
        is_scanned, is_diagram = _classify(len(text), ratio)
        pages.append(
            PageInfo(
                index=i,
                text=text,
                image_area_ratio=ratio,
                is_scanned=is_scanned,
                is_diagram_heavy=is_diagram,
            )
        )
        if progress:
            progress(i + 1, total)
    return pages


def render_page_png(doc: "fitz.Document", index: int, dpi: int = config.VISION_DPI) -> bytes:
    """Render a single page to PNG bytes for the vision model."""
    page = doc[index]
    pix = page.get_pixmap(dpi=dpi)
    return pix.tobytes("png")


def save_text(pages: List[PageInfo], path: str, use_vision: bool = False) -> None:
    """Write the extracted text to book_name.txt.

    Called once right after extraction (use_vision=False) so the user always
    has the raw text even if a later step fails, then re-written after the
    vision pass (use_vision=True) so figure/diagram descriptions are folded in.
    """
    with open(path, "w", encoding="utf-8") as fh:
        for p in pages:
            body = (p.effective_text if use_vision else p.text).strip()
            fh.write(f"\n\n===== Page {p.index + 1} =====\n\n")
            fh.write(body)
            fh.write("\n")


def stats(pages: List[PageInfo]) -> dict:
    """Quick counts for user-facing messaging."""
    scanned = sum(1 for p in pages if p.is_scanned)
    diagram = sum(1 for p in pages if p.is_diagram_heavy)
    total_chars = sum(p.char_count for p in pages)
    return {
        "pages": len(pages),
        "scanned": scanned,
        "diagram": diagram,
        "vision_candidates": scanned + diagram,
        "total_chars": total_chars,
        "est_tokens": total_chars // config.CHARS_PER_TOKEN,
    }
