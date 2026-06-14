#!/usr/bin/env python3
"""PDF Summariser — interactive terminal tool.

Run:  python summarise.py  [optional/path/to/file.pdf]

Walks you through: validate -> extract -> choose mode/level/custom-prompt ->
smart vision -> summarise (Gemini free tier) -> styled summary PDF.

Nothing destructive happens: the source PDF is never modified. Outputs are
written next to the source (book.txt, book_summary_<level>.md/.pdf).
"""

from __future__ import annotations

import os
import re
import sys
from getpass import getpass

# ---------------------------------------------------------------------------
# Friendly dependency guard
# ---------------------------------------------------------------------------
try:
    from pdfsum import config, extract, render_pdf, structure, validate, vision
    from pdfsum import summarizer as summ
    from pdfsum.chunk import chunk_pages
    from pdfsum.checkpoint import Checkpoint, make_run_key
    from pdfsum.errors import (
        DependencyMissing,
        MissingApiKey,
        PasswordRequired,
        QuotaExhausted,
        ValidationError,
        WrongPassword,
    )
    from pdfsum.llm import GeminiClient
except ImportError as exc:
    sys.stderr.write(
        "\n[!] A required package is missing: {}\n"
        "    Install dependencies first:\n"
        "        python -m pip install -r requirements.txt\n\n".format(exc)
    )
    sys.exit(1)


# ---------------------------------------------------------------------------
# Output location — everything generated lives under the project's saved-pdfs/
# (one subfolder per book), regardless of where the source PDF lives.
# ---------------------------------------------------------------------------
PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
SAVED_DIR = os.path.join(PROJECT_ROOT, "saved-pdfs")


# ---------------------------------------------------------------------------
# Small interactive helpers
# ---------------------------------------------------------------------------
def ask(prompt: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    try:
        val = input(f"{prompt}{suffix}: ").strip()
    except EOFError:
        val = ""
    return val or default


def ask_yesno(prompt: str, default: bool = True) -> bool:
    d = "Y/n" if default else "y/N"
    val = input(f"{prompt} [{d}]: ").strip().lower()
    if not val:
        return default
    return val in ("y", "yes")


def ask_choice(prompt: str, options: list[tuple[str, str]], default_index: int = 0) -> str:
    """options = [(value, label), ...]; returns the chosen value."""
    print(f"\n{prompt}")
    for i, (_, label) in enumerate(options, start=1):
        marker = " (default)" if i - 1 == default_index else ""
        print(f"  {i}. {label}{marker}")
    while True:
        raw = input(f"Choose 1-{len(options)} [{default_index + 1}]: ").strip()
        if not raw:
            return options[default_index][0]
        if raw.isdigit() and 1 <= int(raw) <= len(options):
            return options[int(raw) - 1][0]
        print("  Please enter a valid number.")


def progress(i: int, n: int, desc: str) -> None:
    pct = int(i * 100 / n) if n else 100
    sys.stdout.write(f"\r  {desc}: {i}/{n} ({pct}%)   ")
    sys.stdout.flush()
    if n == 0 or i >= n:
        sys.stdout.write("\n")


def rule(title: str = "") -> None:
    line = "=" * 64
    print(f"\n{line}")
    if title:
        print(title)
        print(line)


def safe_name(name: str) -> str:
    """Filesystem-safe folder/file stem derived from the book's filename."""
    name = re.sub(r"[^\w\-. ]", "_", name.strip())
    name = re.sub(r"\s+", "_", name)
    name = name.strip("._")
    return (name or "book")[:120]


# ---------------------------------------------------------------------------
# Pipeline steps
# ---------------------------------------------------------------------------
def open_pdf_interactive(raw_path: str):
    try:
        return validate.open_pdf(raw_path)
    except PasswordRequired:
        print("  This PDF is encrypted.")
        for attempt in range(3):
            pw = getpass("  Password: ")
            try:
                return validate.open_pdf(raw_path, password=pw)
            except WrongPassword:
                print("  Incorrect password.")
        raise ValidationError("Could not unlock the PDF after 3 attempts.")


def estimate_calls(units, pages, vision_pages: int) -> int:
    map_calls = 0
    for unit in units:
        map_calls += max(1, len(chunk_pages(unit.pages(pages))))
    reduce_calls = sum(1 for u in units)  # rough: ~1 reduce per multi-chunk unit
    return map_calls + reduce_calls + vision_pages


def main() -> int:
    rule("  PDF SUMMARISER  (local · Gemini free tier)")

    # Optional .env so GEMINI_API_KEY can live in a file.
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except Exception:  # noqa: BLE001 - dotenv is optional
        pass

    # --- 1. Input + validate ------------------------------------------------
    raw_path = sys.argv[1] if len(sys.argv) > 1 else ask("Enter the full path to your PDF")
    try:
        doc = open_pdf_interactive(raw_path)
    except ValidationError as exc:
        print(f"\n[!] {exc}")
        return 1

    info = validate.describe(doc, raw_path)
    book_name = safe_name(os.path.splitext(os.path.basename(info["path"]))[0])
    out_dir = os.path.join(SAVED_DIR, book_name)
    os.makedirs(out_dir, exist_ok=True)
    print(
        f"\n  Valid PDF: {info['pages']} pages · {info['size_mb']} MB"
        f"{' · has embedded TOC' if info['has_toc'] else ''}"
    )
    if info["title"]:
        print(f"  Title metadata: {info['title']}")

    # --- 2. Extract text ----------------------------------------------------
    rule("  Step 1/5 — Extracting text")
    pages = extract.extract_pages(doc, progress=lambda i, n: progress(i, n, "Reading pages"))
    txt_path = os.path.join(out_dir, f"{book_name}.txt")
    extract.save_text(pages, txt_path, use_vision=False)
    st = extract.stats(pages)
    print(f"  Saved extracted text -> {txt_path}")
    print(
        f"  ~{st['est_tokens']:,} tokens of text · "
        f"{st['scanned']} scanned page(s) · {st['diagram']} diagram-heavy page(s)"
    )

    # --- 3. Options ---------------------------------------------------------
    rule("  Step 2/5 — Choose how to summarise")
    mode = ask_choice(
        "How should the book be summarised?",
        [
            (config.MODE_WHOLE, "Whole document — one comprehensive summary"),
            (config.MODE_CHAPTER, "Chapter-wise — split into chapters, summary per chapter"),
            (config.MODE_DEEP, "Deep — chapter-wise + section-by-section detailed reading"),
        ],
        default_index=1,
    )
    level = ask_choice(
        "How comprehensive should each summary be?",
        [
            (config.LEVEL_BRIEF, "Brief — core logic only, no examples"),
            (config.LEVEL_COMPREHENSIVE, "Comprehensive — key content + at most one example"),
            (config.LEVEL_DETAILED, "Detailed — everything incl. examples, each kept brief"),
        ],
        default_index=1,
    )
    custom_prompt = ask(
        '\nOptional custom instruction (e.g. "skip repeated explanations across chapters"),'
        "\nor press Enter to skip"
    )

    vision_candidates = st["vision_candidates"]
    do_vision = False
    if vision_candidates > 0:
        do_vision = ask_yesno(
            f"\nAnalyse {vision_candidates} diagram/scanned page(s) with the vision model?",
            default=True,
        )

    # --- 4. Build client (needs API key) -----------------------------------
    try:
        client = GeminiClient()
    except (MissingApiKey, DependencyMissing) as exc:
        print(f"\n[!] {exc}")
        return 1

    # --- 5. Detect structure ------------------------------------------------
    rule("  Step 3/5 — Detecting structure")
    units, method = structure.detect_units(
        doc,
        pages,
        mode,
        ask_ranges=lambda: ask(
            "  Could not auto-detect chapters. Enter page ranges, e.g. '1-40, 41-120, 121-200'\n"
            "  (or just chapter start pages '1, 41, 121')\n  Ranges"
        ),
    )
    print(f"  Structure via: {method}")
    print(f"  {len(units)} unit(s):")
    for u in units[:12]:
        print(f"    - {u.title[:60]}  (pages {u.start + 1}-{u.end + 1})")
    if len(units) > 12:
        print(f"    ... and {len(units) - 12} more")

    # --- Plan confirmation --------------------------------------------------
    mode_label = {
        config.MODE_WHOLE: "Whole document",
        config.MODE_CHAPTER: "Chapter-wise",
        config.MODE_DEEP: "Deep section-by-section",
    }[mode]
    vision_n = len(vision.select_vision_pages(pages)) if do_vision else 0
    est = estimate_calls(units, pages, vision_n)
    rule("  Plan")
    print(f"  Mode      : {mode_label}")
    print(f"  Depth     : {level}")
    print(f"  Vision    : {'on — ' + str(vision_n) + ' page(s)' if do_vision else 'off'}")
    print(f"  Custom    : {custom_prompt or '(none)'}")
    print(f"  Est. model calls: ~{est} (free-tier daily caps: Flash-Lite 1000, Flash 250)")
    if not ask_yesno("\nProceed?", default=True):
        print("  Cancelled. Your extracted .txt is saved.")
        return 0

    # --- Checkpoint ---------------------------------------------------------
    run_key = make_run_key(info["path"], mode, level, custom_prompt, do_vision)
    cp = Checkpoint(out_dir, run_key, enabled=True)
    if cp.count() > 0:
        print(f"  Resuming from checkpoint ({cp.count()} cached step(s)).")

    try:
        # --- 6. Vision ------------------------------------------------------
        if do_vision:
            rule("  Step 4/5 — Smart vision (diagrams & scanned pages)")
            vision.run_vision(
                pages, doc, client, checkpoint=cp,
                progress=lambda i, n: progress(i, n, "Analysing pages"),
            )
            extract.save_text(pages, txt_path, use_vision=True)  # enrich the .txt
            print(f"  Updated {txt_path} with figure descriptions.")

        # --- 7. Summarise ---------------------------------------------------
        rule("  Step 5/5 — Summarising")
        summarizer = summ.Summarizer(client, level, mode, custom_prompt, checkpoint=cp)
        unit_summaries = []
        for idx, unit in enumerate(units, start=1):
            print(f"  [{idx}/{len(units)}] {unit.title[:50]}")
            us = summarizer.summarise_unit(
                unit, pages,
                progress=lambda i, n: progress(i, n, "    chunks"),
            )
            unit_summaries.append(us)

    except QuotaExhausted as exc:
        print(f"\n[!] {exc}")
        print("    Progress is saved — just re-run the same command later to resume.")
        doc.close()
        return 2
    except KeyboardInterrupt:
        print("\n\n[!] Interrupted. Progress is checkpointed — re-run to resume.")
        doc.close()
        return 130

    # --- 8. Render ----------------------------------------------------------
    rule("  Building output PDF")
    md_path = os.path.join(out_dir, f"{book_name}_summary_{level}.md")
    pdf_path = os.path.join(out_dir, f"{book_name}_summary_{level}.pdf")
    render_pdf.save_markdown(md_path, book_name, level, unit_summaries)
    footer = f"Generated from {info['pages']} pages · {len(units)} unit(s)"
    render_pdf.render_summary_pdf(pdf_path, book_name, level, mode_label, unit_summaries, footer)

    # --- 9. Cleanup ---------------------------------------------------------
    cp.clear()
    doc.close()

    calls = ", ".join(f"{m}: {c}" for m, c in client.calls.items()) or "0"
    rule("  Done")
    print(f"  Model calls used -> {calls}")
    print(f"  Saved to: {out_dir}")
    print(f"    - {os.path.basename(txt_path)}   (raw extracted text)")
    print(f"    - {os.path.basename(md_path)}   (summary markdown)")
    print(f"    - {os.path.basename(pdf_path)}   (summary PDF)")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nAborted.")
        sys.exit(130)
