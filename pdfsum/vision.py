"""Step 3 — smart-selective vision.

Only pages flagged during extraction (scanned OR diagram-heavy) are rendered
and sent to the multimodal model. Scanned pages get OCR'd; diagram pages get a
plain-language description of the diagram's logic. Results are written back
onto the PageInfo and cached so a resumed run never re-pays for them.
"""

from __future__ import annotations

from typing import Callable, List, Optional

from . import config, prompts
from .datatypes import PageInfo
from .extract import render_page_png

ProgressFn = Optional[Callable[[int, int], None]]


def select_vision_pages(pages: List[PageInfo]) -> List[PageInfo]:
    """Pages worth a vision call, capped so a huge book can't blow the quota.

    When the candidate count exceeds MAX_VISION_PAGES we keep the most
    image-dense pages (most information per call) and keep them in reading
    order.
    """
    candidates = [p for p in pages if p.needs_vision]
    cap = config.MAX_VISION_PAGES
    if cap and len(candidates) > cap:
        densest = sorted(candidates, key=lambda p: p.image_area_ratio, reverse=True)[:cap]
        candidates = sorted(densest, key=lambda p: p.index)
    return candidates


def run_vision(
    pages: List[PageInfo],
    doc,
    client,
    checkpoint=None,
    progress: ProgressFn = None,
) -> dict:
    """Populate ``vision_text`` on every selected page.

    ``client`` is duck-typed: it only needs ``generate_vision(prompt, png, model)``.
    Raises whatever the client raises (e.g. QuotaExhausted) so the orchestrator
    can checkpoint and stop.
    """
    targets = select_vision_pages(pages)
    total = len(targets)
    requested = sum(1 for p in pages if p.needs_vision)

    for i, page in enumerate(targets, start=1):
        key = f"vision::{page.index}"
        cached = checkpoint.get(key) if checkpoint else None
        if cached is not None:
            page.vision_text = cached
        else:
            png = render_page_png(doc, page.index)
            prompt = prompts.VISION_SCANNED if page.is_scanned else prompts.VISION_DIAGRAM
            out = client.generate_vision(prompt, png, model=config.MODEL_VISION)
            page.vision_text = (out or "").strip()
            if checkpoint:
                checkpoint.set(key, page.vision_text)
        if progress:
            progress(i, total)

    return {
        "processed": total,
        "skipped_over_cap": max(0, requested - total),
        "requested": requested,
    }
