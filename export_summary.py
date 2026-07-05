#!/usr/bin/env python3
"""Export the chapters summarised so far into a PDF — no resuming, no API calls.

Reads the resumable cache for a book and renders a "partial" summary PDF of
every chapter that has already finished. Useful to grab progress mid-run or
after a quota stop.

Usage:
    python export_summary.py [/path/to/book.pdf]
"""

from __future__ import annotations

import os
import sys
from getpass import getpass

try:
    from pdfsum import extract, output, partial, validate
    from pdfsum.errors import PasswordRequired, ValidationError, WrongPassword
except ImportError as exc:  # pragma: no cover - guidance path
    sys.stderr.write(
        f"\n[!] Missing dependency: {exc}\n"
        "    python -m pip install -r requirements.txt\n\n"
    )
    sys.exit(1)


def _open(path: str):
    try:
        return validate.open_pdf(path)
    except PasswordRequired:
        print("  This PDF is encrypted.")
        for _ in range(3):
            try:
                return validate.open_pdf(path, password=getpass("  Password: "))
            except WrongPassword:
                print("  Incorrect password.")
    raise ValidationError("Could not unlock the PDF.")


def main() -> int:
    raw = sys.argv[1] if len(sys.argv) > 1 else input("Path to the PDF: ").strip()
    try:
        doc = _open(raw)
    except ValidationError as exc:
        print(f"[!] {exc}")
        return 1

    cleaned = raw.strip().strip('"').strip("'")
    book_name = output.safe_name(os.path.splitext(os.path.basename(cleaned))[0])
    out_dir = os.path.join(output.SAVED_DIR, book_name)
    if not os.path.isdir(out_dir):
        print(f"[!] No saved data found for this book at:\n    {out_dir}")
        return 1

    print("  Reading pages (needed for chapter titles / filtering)...")
    pages = extract.extract_pages(doc)
    res = partial.export_pdf(doc, pages, out_dir, book_name)
    doc.close()

    if not res or res["complete"] == 0:
        print("  No completed chapters found in the cache yet.")
        return 1

    print(f"\n  Exported {res['complete']} completed chapter(s).")
    if res["incomplete"]:
        print(f"  ({res['incomplete']} partially-summarised unit(s) skipped.)")
    print("  Files:")
    print(f"    - {res['pdf']}")
    print(f"    - {res['md']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
