"""Reconstruct finished chapter summaries straight from the resumable cache.

This lets us export a PDF of the chapters completed so far — without resuming
or making any API calls. It works even with no manifest, because every cache
entry stores its own logical key (e.g. "map::20-31::brief::0"), so we can parse
out which page-ranges have a complete summary.
"""

from __future__ import annotations

import json
import os
import re
from typing import Dict, List, Optional, Tuple

from . import config, structure
from .datatypes import UnitSummary

_MAP_RE = re.compile(r"^map::(\d+)-(\d+)::([^:]+)::(\d+)$")
_FINAL_RE = re.compile(r"^reduce::(\d+)-(\d+)::([^:]+)::final::(\d+)$")


def find_run_dirs(out_dir: str) -> List[str]:
    base = os.path.join(out_dir, config.CHECKPOINT_DIRNAME)
    if not os.path.isdir(base):
        return []
    return [os.path.join(base, d) for d in os.listdir(base) if os.path.isdir(os.path.join(base, d))]


def load_keyvals(run_dir: str) -> Dict[str, str]:
    kv: Dict[str, str] = {}
    for fn in os.listdir(run_dir):
        if not fn.endswith(".json"):
            continue
        try:
            with open(os.path.join(run_dir, fn), "r", encoding="utf-8") as fh:
                obj = json.load(fh)
            kv[obj["key"]] = obj["value"]
        except Exception:  # noqa: BLE001 - skip corrupt/temp files
            continue
    return kv


def summary_run_dir(out_dir: str) -> Optional[Tuple[str, Dict[str, str]]]:
    """Pick the cache dir that actually holds chapter summaries (most map/reduce keys)."""
    best: Optional[Tuple[str, Dict[str, str]]] = None
    best_n = 0
    for d in find_run_dirs(out_dir):
        kv = load_keyvals(d)
        n = sum(1 for k in kv if k.startswith("map::") or k.startswith("reduce::"))
        if n > best_n:
            best_n = n
            best = (d, kv)
    return best


def _toc_titles(doc) -> Dict[int, str]:
    titles: Dict[int, str] = {}
    try:
        for _level, title, page in doc.get_toc(simple=True):
            if page >= 1:
                titles.setdefault(page - 1, (title or "").strip())  # 1-based -> 0-based
    except Exception:  # noqa: BLE001
        pass
    return titles


def reconstruct(doc, pages, kv: Dict[str, str], min_chars: int = 0) -> Tuple[Optional[str], List[UnitSummary], dict]:
    """Return (level, completed UnitSummaries, stats) from cached key/values."""
    groups: Dict[Tuple[int, int], dict] = {}
    level: Optional[str] = None

    for key, val in kv.items():
        m = _MAP_RE.match(key)
        if m:
            s, e, lvl, idx = int(m.group(1)), int(m.group(2)), m.group(3), int(m.group(4))
            level = level or lvl
            groups.setdefault((s, e), {"maps": {}, "final": None})["maps"][idx] = val
            continue
        m = _FINAL_RE.match(key)
        if m:
            s, e, lvl = int(m.group(1)), int(m.group(2)), m.group(3)
            level = level or lvl
            groups.setdefault((s, e), {"maps": {}, "final": None})["final"] = val

    titles = _toc_titles(doc)
    summaries: List[UnitSummary] = []
    incomplete = 0

    for (s, e), g in groups.items():
        if g["final"]:
            markdown = g["final"]
        elif len(g["maps"]) == 1:
            markdown = next(iter(g["maps"].values()))
        else:
            incomplete += 1  # multi-chunk unit that never finished its merge
            continue
        if not markdown or not markdown.strip():
            continue
        if min_chars and pages:
            chars = sum(pages[i].char_count for i in range(s, min(e + 1, len(pages))))
            if chars < min_chars:
                continue  # near-empty unit
        title = titles.get(s) or f"Pages {s + 1}-{e + 1}"
        if structure.is_front_matter(title):
            continue  # Cover / Copyright / Contributors / Index / ...
        summaries.append(
            UnitSummary(title=title, level=1, markdown=markdown.strip(), start_page=s, end_page=e)
        )

    summaries.sort(key=lambda u: u.start_page)
    return level, summaries, {"complete": len(summaries), "incomplete": incomplete}


def export_pdf(doc, pages, out_dir: str, book_name: str, min_chars: int = config.MIN_UNIT_CHARS) -> Optional[dict]:
    """Build a partial summary PDF from the cache. Returns paths+counts, or None."""
    from . import render_pdf  # local import: only needed when actually exporting

    found = summary_run_dir(out_dir)
    if not found:
        return None
    _run_dir, kv = found
    level, summaries, stats = reconstruct(doc, pages, kv, min_chars)
    if not summaries:
        return {"complete": 0, "incomplete": stats["incomplete"], "pdf": None, "md": None, "level": None}

    level = level or "partial"
    md_path = os.path.join(out_dir, f"{book_name}_summary_{level}_partial.md")
    pdf_path = os.path.join(out_dir, f"{book_name}_summary_{level}_partial.pdf")
    render_pdf.save_markdown(md_path, book_name, level, summaries)
    render_pdf.render_summary_pdf(
        pdf_path, book_name, level, "Chapter-wise (partial export)", summaries,
        f"Partial export — {stats['complete']} chapter(s) summarised so far",
    )
    return {
        "complete": stats["complete"],
        "incomplete": stats["incomplete"],
        "pdf": pdf_path,
        "md": md_path,
        "level": level,
    }
