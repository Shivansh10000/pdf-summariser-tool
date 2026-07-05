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
import sys
from getpass import getpass

# ---------------------------------------------------------------------------
# Friendly dependency guard
# ---------------------------------------------------------------------------
try:
    from pdfsum import config, extract, output, partial, render_pdf, structure, validate, vision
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
    reduce_calls = 0
    for unit in units:
        nchunks = max(1, len(chunk_pages(unit.pages(pages))))
        map_calls += nchunks
        if nchunks > 1:  # single-chunk units need no reduce/merge call
            reduce_calls += 1
    return map_calls + reduce_calls + vision_pages


def do_export(doc, pages, out_dir, book_name) -> None:
    """Build a PDF from the chapters already cached (no API calls)."""
    rule("  Exporting completed chapters")
    res = partial.export_pdf(doc, pages, out_dir, book_name)
    if not res or res["complete"] == 0:
        print("  Nothing completed to export yet.")
        return
    print(
        f"  Exported {res['complete']} chapter(s)."
        + (f" ({res['incomplete']} partial unit(s) skipped.)" if res["incomplete"] else "")
    )
    print(f"  Saved to: {out_dir}")
    print(f"    - {os.path.basename(res['pdf'])}")
    print(f"    - {os.path.basename(res['md'])}")


def handle_existing_run(doc, pages, out_dir, book_name):
    """If this book has earlier progress, offer export/continue/new.

    Returns "EXPORTED" (caller should exit), a settings dict to resume with, or
    None to proceed with a fresh set of prompts.
    """
    found = partial.summary_run_dir(out_dir)
    if not found:
        return None

    prior = output.read_manifest(out_dir)
    _level, done_list, _stats = partial.reconstruct(doc, pages, found[1], config.MIN_UNIT_CHARS)
    done = len(done_list)
    total = prior.get("total_units") if prior else None

    rule("  Earlier progress found")
    if prior:
        print(
            f"  Previous run: {prior.get('mode')} / {prior.get('level')} · "
            f"{done}{('/' + str(total)) if total else ''} chapter(s) done so far."
        )
    else:
        print(f"  {done} chapter(s) already summarised in the cache.")

    # First, the simple y/n the user wants: continue with the same params?
    if ask_yesno("Continue where you left off and update the same PDF?", default=True):
        if prior:
            return prior  # resume with saved settings, no re-asking
        print("  (No saved settings on file — re-enter the SAME answers as before to resume.)")
        return None

    # Said no -> secondary choice.
    action = ask_choice(
        "OK — what would you like to do instead?",
        [
            ("export", "Export the chapters done so far to a PDF, then exit"),
            ("new", "Start a new summary (choose settings again)"),
        ],
        default_index=0,
    )
    if action == "export":
        do_export(doc, pages, out_dir, book_name)
        return "EXPORTED"
    return None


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
    book_name = output.safe_name(os.path.splitext(os.path.basename(info["path"]))[0])
    out_dir = output.out_dir_for(book_name)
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

    # --- 3. Existing progress? offer export / continue / new ----------------
    preset = handle_existing_run(doc, pages, out_dir, book_name)
    if preset == "EXPORTED":
        doc.close()
        return 0

    # --- 4. Options ---------------------------------------------------------
    rule("  Step 2/5 — Choose how to summarise")
    if preset:
        mode = preset["mode"]
        level = preset["level"]
        custom_prompt = preset.get("custom_prompt", "")
        do_vision = bool(preset.get("vision", False))
        print(
            f"  Resuming saved settings → mode={mode}, depth={level}, "
            f"vision={'on' if do_vision else 'off'}, custom={custom_prompt or '(none)'}"
        )
    else:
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

    # Drop near-empty / front-matter units (Cover, Copyright, dividers) so we
    # don't spend model calls on them (chapter/deep modes only).
    if mode != config.MODE_WHOLE:
        kept = [
            u
            for u in units
            if not structure.is_front_matter(u.title)
            and sum(p.char_count for p in u.pages(pages)) >= config.MIN_UNIT_CHARS
        ]
        dropped = len(units) - len(kept)
        if kept and dropped:
            units = kept
            print(f"  Skipped {dropped} front-matter / near-empty unit(s).")

    # Pack many chapters into each call-sized block (fewer API calls).
    if mode != config.MODE_WHOLE and config.COALESCE_UNITS and len(units) > 1:
        n_before = len(units)
        units = structure.coalesce_units(units, pages, config.MAP_CHUNK_CHARS)
        if len(units) < n_before:
            print(f"  Packed {n_before} chapters into {len(units)} large call-sized block(s).")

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

    # Record settings so a later run can offer to continue/export this one.
    output.write_manifest(
        out_dir,
        {
            "run_key": run_key,
            "mode": mode,
            "level": level,
            "custom_prompt": custom_prompt,
            "vision": do_vision,
            "book_name": book_name,
            "source_path": info["path"],
            "total_units": len(units),
        },
    )

    # --- 6+7. Process: vision + summarise (resumable, stops on quota) -------
    unit_summaries = []   # everything done so far (cached prior runs + this run)
    today_units = []      # only the chapters that consumed API calls this run
    stopped = False
    try:
        if do_vision:
            rule("  Step 4/5 — Smart vision (diagrams & scanned pages)")
            vision.run_vision(
                pages, doc, client, checkpoint=cp,
                progress=lambda i, n: progress(i, n, "Analysing pages"),
            )
            extract.save_text(pages, txt_path, use_vision=True)  # enrich the .txt
            print(f"  Updated {txt_path} with figure descriptions.")

        rule("  Step 5/5 — Summarising")
        summarizer = summ.Summarizer(client, level, mode, custom_prompt, checkpoint=cp)
        for idx, unit in enumerate(units, start=1):
            print(f"  [{idx}/{len(units)}] {unit.title[:50]}")
            before = sum(client.calls.values())
            us = summarizer.summarise_unit(
                unit, pages, progress=lambda i, n: progress(i, n, "    chunks")
            )
            unit_summaries.append(us)
            if sum(client.calls.values()) > before:  # API used -> done this run
                today_units.append(us)
    except QuotaExhausted as exc:
        stopped = True
        print(f"\n[!] {exc}")
    except KeyboardInterrupt:
        stopped = True
        print("\n\n[!] Interrupted — saving everything done so far.")
    except Exception as exc:  # noqa: BLE001 - never lose the PDF over a transient error
        stopped = True
        print(f"\n[!] Run stopped on an unexpected error: {type(exc).__name__}: {exc}")
        print("    Everything completed so far is saved; just re-run to continue.")

    # --- 8. Refresh the cumulative PDF (every run, even if stopped) ----------
    if not unit_summaries:
        print("\n  No chapters completed yet — nothing to write (quota may be exhausted).")
        doc.close()
        return 2 if stopped else 0

    rule("  Updating output PDF")
    md_path = os.path.join(out_dir, f"{book_name}_summary_{level}.md")
    pdf_path = os.path.join(out_dir, f"{book_name}_summary_{level}.pdf")
    done = len(unit_summaries)
    footer = f"{done} of {len(units)} chapters summarised so far"
    render_pdf.save_markdown(md_path, book_name, level, unit_summaries)
    render_pdf.render_summary_pdf(pdf_path, book_name, level, mode_label, unit_summaries, footer)
    doc.close()

    # --- 9. Progress report -------------------------------------------------
    pages_today = sum(u.end_page - u.start_page + 1 for u in today_units)
    pages_done = sum(u.end_page - u.start_page + 1 for u in unit_summaries)
    remaining = len(units) - done
    nkeys = len(getattr(client, "_keys", [None]))
    calls = ", ".join(f"{m}: {c}" for m, c in client.calls.items()) or "0"

    rule("  Done for now" if stopped else "  Done — book complete!")
    print(f"  Model calls this run -> {calls}")
    print(f"  Today: {len(today_units)} chapter(s), ~{pages_today} page(s).")
    print(f"  Total: {done}/{len(units)} chapter(s) done (~{pages_done} pages). Remaining: {remaining}.")
    if remaining > 0 and len(today_units) > 0:
        days = (remaining + len(today_units) - 1) // len(today_units)
        print(f"  At ~{len(today_units)} chapter(s)/run across {nkeys} key(s) → ~{days} more run(s) to finish.")
    print(f"  Saved to: {out_dir}")
    print(f"    - {os.path.basename(txt_path)}   (raw extracted text)")
    print(f"    - {os.path.basename(md_path)}   (summary markdown)")
    print(f"    - {os.path.basename(pdf_path)}   (summary PDF — updated)")
    if stopped:
        print("\n  Re-run the SAME command (answer 'y' to continue) to resume — the PDF grows each run.")
        return 2
    print("\n  All chapters done. 🎉  (Delete the .pdfsum_cache folder if you want to free the cache.)")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nAborted.")
        sys.exit(130)
