"""Step 5 — pack pages into model-sized chunks.

Greedy page-aligned packing keeps related pages together and never splits a
page across two chunks (unless a single page is itself larger than the budget,
which we then split on paragraph boundaries). Each page is prefixed with a
"[Page N]" marker so the model can cite page numbers in its summary.
"""

from __future__ import annotations

from typing import Dict, List

from . import config
from .datatypes import PageInfo


def _split_giant_text(text: str, max_chars: int) -> List[str]:
    """Split one oversized page on paragraph boundaries, hard-cutting if needed."""
    pieces: List[str] = []
    buf: List[str] = []
    size = 0
    for para in text.split("\n\n"):
        while len(para) > max_chars:  # a single mega-paragraph
            pieces.append(para[:max_chars])
            para = para[max_chars:]
        if size + len(para) + 2 > max_chars and buf:
            pieces.append("\n\n".join(buf))
            buf, size = [], 0
        buf.append(para)
        size += len(para) + 2
    if buf:
        pieces.append("\n\n".join(buf))
    return pieces


def chunk_pages(pages: List[PageInfo], max_chars: int = config.MAP_CHUNK_CHARS) -> List[Dict]:
    """Return a list of {'text', 'start', 'end'} chunks (page indices, 0-based)."""
    chunks: List[Dict] = []
    cur: List[str] = []
    cur_size = 0
    cur_start: int | None = None
    cur_end: int | None = None

    def flush() -> None:
        nonlocal cur, cur_size, cur_start, cur_end
        if cur:
            chunks.append({"text": "\n\n".join(cur), "start": cur_start, "end": cur_end})
        cur, cur_size, cur_start, cur_end = [], 0, None, None

    for p in pages:
        marker = f"[Page {p.index + 1}]\n"
        piece = marker + p.effective_text.strip()

        if len(piece) > max_chars:
            flush()
            for sub in _split_giant_text(p.effective_text.strip(), max_chars - len(marker)):
                chunks.append({"text": marker + sub, "start": p.index, "end": p.index})
            continue

        if cur and cur_size + len(piece) > max_chars:
            flush()
        if cur_start is None:
            cur_start = p.index
        cur_end = p.index
        cur.append(piece)
        cur_size += len(piece)

    flush()
    return chunks
