"""Step 1 — validate the input is a real, openable PDF.

Returns an open PyMuPDF document. Encryption is surfaced as a typed exception
so the CLI can prompt for a password and retry.
"""

from __future__ import annotations

import os
from typing import Optional

import fitz  # PyMuPDF

from .errors import PasswordRequired, ValidationError, WrongPassword


def _clean_path(raw: str) -> str:
    """Normalise a path the user typed/pasted (quotes, ~, trailing spaces)."""
    p = (raw or "").strip()
    # Strip a single pair of surrounding quotes (common when drag-dropping).
    if len(p) >= 2 and p[0] == p[-1] and p[0] in ("'", '"'):
        p = p[1:-1]
    # Terminals escape spaces as "\ " when you drag a file in.
    p = p.replace("\\ ", " ")
    return os.path.expanduser(p)


def open_pdf(raw_path: str, password: Optional[str] = None) -> "fitz.Document":
    """Validate and open a PDF, returning the authenticated document.

    Raises:
        ValidationError: not a usable PDF.
        PasswordRequired: encrypted and no/blank password supplied.
        WrongPassword: supplied password did not unlock it.
    """
    path = _clean_path(raw_path)
    if not path:
        raise ValidationError("No file path was provided.")
    if not os.path.exists(path):
        raise ValidationError(f"File does not exist:\n  {path}")
    if not os.path.isfile(path):
        raise ValidationError(f"Path is not a file:\n  {path}")

    size = os.path.getsize(path)
    if size == 0:
        raise ValidationError("File is empty (0 bytes).")

    # Magic-byte sniff. The "%PDF" marker is allowed a little slack at the very
    # start of the file (some PDFs carry leading whitespace / a BOM).
    with open(path, "rb") as fh:
        head = fh.read(1024)
    if b"%PDF" not in head:
        raise ValidationError(
            "This file does not look like a PDF (no %PDF header found)."
        )

    try:
        doc = fitz.open(path)
    except Exception as exc:  # noqa: BLE001 - surface any libmupdf failure cleanly
        raise ValidationError(f"PyMuPDF could not open the file: {exc}") from exc

    if doc.needs_pass:
        if not password:
            raise PasswordRequired("This PDF is encrypted — a password is required.")
        if not doc.authenticate(password):
            raise WrongPassword("Incorrect password for this PDF.")

    if doc.page_count == 0:
        raise ValidationError("PDF opened but has zero pages.")

    return doc


def describe(doc: "fitz.Document", path: str) -> dict:
    """A small summary dict for printing to the user after validation."""
    meta = doc.metadata or {}
    return {
        "path": _clean_path(path),
        "pages": doc.page_count,
        "size_mb": round(os.path.getsize(_clean_path(path)) / (1024 * 1024), 1),
        "title": meta.get("title") or "",
        "author": meta.get("author") or "",
        "has_toc": len(doc.get_toc(simple=True)) > 0,
    }
