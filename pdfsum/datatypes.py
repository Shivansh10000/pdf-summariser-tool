"""Plain data containers shared across the pipeline.

These deliberately carry no behaviour beyond simple derived properties, so
they can be imported anywhere without pulling in heavy dependencies.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List


@dataclass
class PageInfo:
    """Everything we know about a single PDF page after extraction."""

    index: int                    # 0-based page index
    text: str                     # extractable text layer (may be empty)
    image_area_ratio: float       # 0..1 fraction of the page covered by images
    is_scanned: bool              # image-only page, needs OCR via vision
    is_diagram_heavy: bool        # has text but also a significant diagram
    vision_text: str = ""         # filled in by the vision step (OCR / description)

    @property
    def char_count(self) -> int:
        return len(self.text)

    @property
    def needs_vision(self) -> bool:
        """True for the pages the smart-selective vision pass should look at."""
        return self.is_scanned or self.is_diagram_heavy

    @property
    def effective_text(self) -> str:
        """Text used downstream for summarisation.

        - Scanned page: vision OCR replaces the (empty) text layer.
        - Diagram page: the diagram description is appended to the real text.
        - Plain page: just the text layer.
        """
        if self.is_scanned:
            return self.vision_text.strip() or self.text
        base = self.text
        if self.vision_text.strip():
            base = f"{base}\n\n[Figure/diagram on this page: {self.vision_text.strip()}]"
        return base


@dataclass
class Unit:
    """A summarisation unit: the whole book, a chapter, or a section.

    Page bounds are 0-based and inclusive.
    """

    title: str
    start: int
    end: int
    level: int = 1  # 1 = chapter/top-level, 2 = sub-section (used in deep mode)

    @property
    def page_count(self) -> int:
        return self.end - self.start + 1

    def pages(self, all_pages: List[PageInfo]) -> List[PageInfo]:
        return all_pages[self.start : self.end + 1]


@dataclass
class UnitSummary:
    """The finished summary for one Unit, ready to render."""

    title: str
    level: int
    markdown: str
    start_page: int
    end_page: int
