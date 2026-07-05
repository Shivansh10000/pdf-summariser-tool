"""Step 4 — figure out chapter/section boundaries.

Strategy, in order of preference:
  1. Embedded table of contents (PDF bookmarks)  -> most reliable.
  2. Heuristic heading detection ("Chapter 3", "Part II", ...).
  3. Ask the user for explicit page ranges.

For MODE_WHOLE there is a single unit covering the whole book.
"""

from __future__ import annotations

import re
from typing import Callable, List, Optional, Tuple

from . import config
from .datatypes import PageInfo, Unit

# Front/back-matter titles we skip in chapter modes (not real content chapters).
_FRONT_MATTER_RE = re.compile(
    r"^\s*(cover|copyright|dedication|contributors?|foreword|preface|"
    r"acknowledge?ments?|table of contents|contents|list of (abbreviations|contributors)|"
    r"abbreviation|index|about the (author|editor)|title page|half[- ]?title|"
    r"frontispiece|colophon|editors?|notice)\b",
    re.IGNORECASE,
)


def is_front_matter(title: str) -> bool:
    """True for front/back-matter unit titles (Cover, Copyright, Index, ...)."""
    return bool(_FRONT_MATTER_RE.match(title or ""))


# Matches lines like: "Chapter 3", "CHAPTER IV", "Part 2", "Section 1", "Unit 5".
_HEADING_RE = re.compile(
    r"^\s*(chapter|chap\.?|section|unit|part|lesson|module)\s+"
    r"([0-9]{1,3}|[ivxlcdm]{1,7}|[a-z])\b",
    re.IGNORECASE,
)


def units_from_toc(doc) -> Optional[List[Unit]]:
    """Build chapter units from the embedded outline, if present and usable."""
    toc = doc.get_toc(simple=True)  # [[level, title, page_1based], ...]
    if not toc:
        return None
    n = doc.page_count

    def collect(max_level: int) -> List[Tuple[str, int]]:
        out = []
        for level, title, page in toc:
            if level <= max_level and page >= 1:
                out.append((title.strip(), page - 1))  # -> 0-based
        return out

    chosen = collect(1)
    if len(chosen) < 2:  # some books put everything at level 2
        deeper = collect(2)
        if len(deeper) >= 2:
            chosen = deeper
    if len(chosen) < 2:
        return None

    chosen.sort(key=lambda x: x[1])
    units: List[Unit] = []
    for i, (title, start) in enumerate(chosen):
        end = (chosen[i + 1][1] - 1) if i + 1 < len(chosen) else n - 1
        start = max(0, min(start, n - 1))
        end = max(start, min(end, n - 1))
        units.append(Unit(title=title or f"Chapter {i + 1}", start=start, end=end, level=1))
    return units


def units_from_heuristic(pages: List[PageInfo]) -> Optional[List[Unit]]:
    """Detect chapter starts by scanning the first few lines of each page."""
    starts: List[Tuple[str, int]] = []
    for p in pages:
        for line in p.text.splitlines()[:6]:
            if _HEADING_RE.match(line):
                starts.append((line.strip()[:90], p.index))
                break
    # De-duplicate accidental double matches on the same/adjacent page.
    deduped: List[Tuple[str, int]] = []
    for title, idx in starts:
        if deduped and idx - deduped[-1][1] <= 1:
            continue
        deduped.append((title, idx))
    if len(deduped) < 2:
        return None

    n = len(pages)
    units: List[Unit] = []
    for i, (title, start) in enumerate(deduped):
        end = (deduped[i + 1][1] - 1) if i + 1 < len(deduped) else n - 1
        units.append(Unit(title=title, start=start, end=max(start, end), level=1))
    return units


def coalesce_units(units: List[Unit], pages: List[PageInfo], max_chars: int) -> List[Unit]:
    """Merge consecutive chapter units into ~max_chars blocks (fewer, bigger calls).

    Each merged unit spans a contiguous page range; its title reflects the first
    and last chapter it covers so the contents page stays meaningful.
    """
    if not units:
        return units

    merged: List[Unit] = []
    cur: Optional[Unit] = None
    cur_chars = 0
    first_title = last_title = ""

    def finalize() -> None:
        cur.title = first_title if first_title == last_title else f"{first_title}  …  {last_title}"
        merged.append(cur)

    for u in units:
        uc = sum(p.char_count for p in u.pages(pages))
        if cur is None:
            cur = Unit(title=u.title, start=u.start, end=u.end, level=1)
            cur_chars, first_title, last_title = uc, u.title, u.title
        elif cur_chars + uc <= max_chars:
            cur.end = u.end
            cur_chars += uc
            last_title = u.title
        else:
            finalize()
            cur = Unit(title=u.title, start=u.start, end=u.end, level=1)
            cur_chars, first_title, last_title = uc, u.title, u.title
    if cur is not None:
        finalize()
    return merged


def parse_ranges(text: str, max_page: int) -> List[Tuple[int, int]]:
    """Parse user input into 1-based (start, end) page pairs.

    Accepts either explicit ranges ("1-40, 41-120") or just chapter start pages
    ("1, 41, 121"), in which case each chapter runs until the next start.
    """
    tokens = [t.strip() for t in text.replace(";", ",").split(",") if t.strip()]
    pairs: List[Tuple[int, Optional[int]]] = []
    for tok in tokens:
        if "-" in tok:
            a, b = tok.split("-", 1)
            pairs.append((int(a), int(b)))
        else:
            pairs.append((int(tok), None))

    if any(end is None for _, end in pairs):
        starts = [s for s, _ in pairs]
        starts.sort()
        pairs = [
            (s, (starts[i + 1] - 1) if i + 1 < len(starts) else max_page)
            for i, s in enumerate(starts)
        ]
    return [(int(a), int(b)) for a, b in pairs]


def units_from_ranges(
    ranges: List[Tuple[int, int]],
    pages: List[PageInfo],
    titles: Optional[List[str]] = None,
) -> List[Unit]:
    n = len(pages)
    units: List[Unit] = []
    for i, (start1, end1) in enumerate(ranges):
        s0 = max(0, min(start1 - 1, n - 1))
        e0 = max(s0, min(end1 - 1, n - 1))
        title = titles[i] if titles and i < len(titles) else f"Chapter {i + 1}"
        units.append(Unit(title=title, start=s0, end=e0, level=1))
    return units


def detect_units(
    doc,
    pages: List[PageInfo],
    mode: str,
    ask_ranges: Optional[Callable[[], str]] = None,
) -> Tuple[List[Unit], str]:
    """Return (units, method_label). ``ask_ranges`` is the interactive fallback."""
    if mode == config.MODE_WHOLE:
        return [Unit(title="Full Document", start=0, end=len(pages) - 1, level=1)], "whole document"

    units = units_from_toc(doc)
    if units:
        return units, "embedded table of contents"

    units = units_from_heuristic(pages)
    if units:
        return units, "heading detection"

    if ask_ranges is not None:
        raw = ask_ranges()
        ranges = parse_ranges(raw, len(pages))
        if ranges:
            return units_from_ranges(ranges, pages), "manual page ranges"

    # Last resort: treat the book as one unit rather than crash.
    return [Unit(title="Full Document", start=0, end=len(pages) - 1, level=1)], "whole document (fallback)"
