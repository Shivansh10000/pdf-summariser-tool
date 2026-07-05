"""Shared output-location helpers + a tiny run manifest.

Everything generated lives under <project>/saved-pdfs/<book_name>/. The manifest
records the settings of a run so a later invocation can offer to *continue* it
(resume) or *export* what's done — without re-asking every question.
"""

from __future__ import annotations

import json
import os
import re

# Project root = the folder that contains the `pdfsum` package (and summarise.py).
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAVED_DIR = os.path.join(PROJECT_ROOT, "saved-pdfs")

_MANIFEST = "run_manifest.json"


def safe_name(name: str) -> str:
    """Filesystem-safe folder/file stem derived from the book's filename."""
    name = re.sub(r"[^\w\-. ]", "_", name.strip())
    name = re.sub(r"\s+", "_", name)
    name = name.strip("._")
    return (name or "book")[:120]


def out_dir_for(book_name: str) -> str:
    return os.path.join(SAVED_DIR, safe_name(book_name))


def manifest_path(out_dir: str) -> str:
    return os.path.join(out_dir, _MANIFEST)


def read_manifest(out_dir: str) -> dict | None:
    path = manifest_path(out_dir)
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:  # noqa: BLE001 - corrupt manifest -> treat as absent
        return None


def write_manifest(out_dir: str, data: dict) -> None:
    os.makedirs(out_dir, exist_ok=True)
    path = manifest_path(out_dir)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
    os.replace(tmp, path)
