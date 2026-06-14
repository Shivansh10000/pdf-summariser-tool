# PDF Summariser

A local, frugal command-line tool that turns large PDFs (textbooks, medical
references, manuals — tested target up to ~600 MB) into a clean, **book-like
summary PDF** with a clickable contents page.

It runs entirely on your machine and uses the **free tier of Google Gemini**
for the actual summarisation, so it costs nothing to run (within the free
daily quota). The source PDF is never modified.

---

## What it does

1. **Validates** that the file is a real, openable PDF (and unlocks encrypted ones).
2. **Extracts** the text page-by-page (streaming, so a 600 MB file never loads
   fully into RAM) and saves it to `saved-pdfs/<book>/<book>.txt`.
3. **Smart vision (selective):** only pages that are *scanned* (image-only) or
   *diagram-heavy* are sent to Gemini's multimodal model — scanned pages get
   OCR'd, diagrams get described — then folded back into the text. Plain text
   pages cost nothing extra.
4. **Detects structure** for chapter modes: embedded table of contents →
   heading detection → (fallback) asks you for page ranges.
5. **Summarises** using a map/reduce strategy at your chosen depth, chunking
   intelligently to fit Gemini's huge 1M-token context window.
6. **Renders** a styled PDF: title page + clickable contents + per-chapter
   summaries + page numbers + PDF outline bookmarks. Also writes the Markdown.

If a long run is interrupted or hits the daily quota, **just run it again** —
it resumes from a checkpoint instead of starting over.

---

## Architecture

```
pdf-summarise-tool/
├── summarise.py          # entry point — interactive terminal menu + orchestrator
├── requirements.txt
├── .env.example          # template for your GEMINI_API_KEY
├── README.md             # this file
├── saved-pdfs/           # generated outputs (gitignored) — one subfolder per book
└── pdfsum/               # the package
    ├── config.py         # all tunable knobs (models, limits, thresholds)
    ├── datatypes.py      # PageInfo / Unit / UnitSummary dataclasses
    ├── errors.py         # typed exceptions
    ├── validate.py       # Step 1: magic-byte + PyMuPDF validation, password
    ├── extract.py        # Step 2: per-page text + scanned/diagram flags + save .txt
    ├── vision.py         # Step 3: smart-selective vision (only flagged pages)
    ├── structure.py      # Step 4: chapter detection (TOC → heuristic → ask)
    ├── chunk.py          # Step 5: token-aware page packing
    ├── llm.py            # Gemini client: rate limiting, backoff, model routing
    ├── prompts.py        # brief / comprehensive / detailed prompt templates
    ├── summarizer.py     # Step 6: map/reduce summarisation + cross-chapter dedup
    ├── checkpoint.py     # resumable per-step cache (cleaned on success)
    └── render_pdf.py     # Step 7: assemble the styled summary PDF
```

**Why these tools**

| Concern | Choice | Reason |
|---|---|---|
| PDF parsing | PyMuPDF (`pymupdf`) | fastest (~180 pages/sec), streams big files, reads TOC, renders pages |
| LLM | Gemini 2.5 Flash / Flash-Lite | free tier, 1M-token context (fewer chunks), multimodal (diagrams) |
| Output PDF | ReportLab | pure-pip (no Homebrew deps), clickable TOC + bookmarks + page numbers |

---

## Setup runbook (we run these one at a time)

> Prerequisite: Python 3.10+. Get the project onto the machine and `cd` into it.
> All commands below are run from inside the project directory.
>
> ```bash
> git clone <your-repo-url> pdf-summarise-tool   # or copy the folder over
> cd pdf-summarise-tool
> ```

### Step 1 — Create a virtual environment
Keeps these packages isolated from your system Python.
```bash
python3 -m venv .venv
source .venv/bin/activate
```
You should now see `(.venv)` at the start of your prompt.

### Step 2 — Install dependencies
```bash
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```
Installs 4 packages: `pymupdf`, `google-genai`, `reportlab`, `python-dotenv`.

### Step 3 — Get a free Gemini API key
1. Visit <https://aistudio.google.com/apikey> (sign in with a Google account).
2. Click **Create API key** — no credit card required.
3. Copy the key.

### Step 4 — Save your key
```bash
cp .env.example .env
```
Then open `.env` and replace `your_key_here` with your real key.
(Alternatively, export it for the session: `export GEMINI_API_KEY="...".`)

### Step 5 — First run (smoke test on a small PDF)
Start with a **small** PDF (a few pages) to confirm everything works before
pointing it at a 600 MB book.
```bash
python summarise.py
# or pass the path directly:
python summarise.py /path/to/small.pdf
```
Follow the prompts. Outputs land in `saved-pdfs/<book-name>/` inside the project.

### Step 6 — Real run
Run it on your actual book and pick the mode/level/custom prompt you want.

---

## Using the tool

When you run `python summarise.py`, it asks, in order:

1. **PDF path** (or pass it as an argument / drag the file into the terminal).
2. **Mode:**
   - **Whole document** — one comprehensive summary.
   - **Chapter-wise** — split into chapters, one summary each.
   - **Deep** — chapter-wise *plus* careful section-by-section reading
     (best for 100+ page medical chapters).
3. **Depth:**
   - **Brief** — core logic/knowledge only; skips examples and fluff.
   - **Comprehensive** — key content + a little extra; at most one example.
   - **Detailed** — covers everything including all examples, each kept brief.
4. **Custom instruction** (optional) — free-text, applied to every summary.
   Example: *"skip repeated explanations across chapters"* (the tool detects
   de-dup intent and carries a list of already-covered concepts forward).
5. **Vision** — whether to analyse the detected diagram/scanned pages.

It then shows a **plan** (mode, depth, vision page count, estimated model
calls) and asks you to confirm before making any API calls.

### Outputs

All generated files go into a per-book folder **inside the project**:
`saved-pdfs/<book-name>/` (gitignored; the folder name is derived from the
source PDF's filename). For example, a source file `Anatomy.pdf` produces:

- `saved-pdfs/Anatomy/Anatomy.txt` — extracted text (enriched with figure descriptions if vision ran).
- `saved-pdfs/Anatomy/Anatomy_summary_<level>.md` — the combined summary as Markdown.
- `saved-pdfs/Anatomy/Anatomy_summary_<level>.pdf` — the final styled, book-like summary.

---

## How the free tier is respected

- **Model routing:** Flash-Lite (1000 calls/day) for the bulk "map" pass;
  Flash (250/day) for the higher-quality "reduce" + vision steps.
- **Rate limiting:** built-in pacing for requests-per-minute *and* the shared
  250k tokens-per-minute budget, plus exponential backoff on `429`/`5xx`.
- **Daily quota:** if the daily limit is hit, the tool stops cleanly and tells
  you to resume later — your completed work is checkpointed.
- **Rough budget:** a ~600 MB / ~2000-page book ≈ ~1M tokens of text → on the
  order of ~10–30 model calls for text. Diagram pages add one call each, which
  is why vision is *selective* and capped (see `MAX_VISION_PAGES` in config).

> Note: Google adjusts free-tier limits periodically. Check
> <https://ai.google.dev/gemini-api/docs/rate-limits> for current numbers.

---

## Tuning

All knobs live in `pdfsum/config.py`, including:
- `MODEL_BULK` / `MODEL_QUALITY` / `MODEL_VISION`
- `MAP_CHUNK_TOKENS` (chunk size), `MAX_OUTPUT_TOKENS`
- `DIAGRAM_AREA_THRESHOLD`, `SCANNED_*` thresholds, `MAX_VISION_PAGES`
- `TPM_LIMIT`, per-model RPM, retry/backoff settings

---

## Troubleshooting

| Symptom | Fix |
|---|---|
| `A required package is missing` | Re-run Step 2 (and make sure the venv is active). |
| `No Gemini API key found` | Do Step 4, or `export GEMINI_API_KEY=...`. |
| `This PDF is encrypted` | Enter the password when prompted. |
| Couldn't auto-detect chapters | You'll be asked to type page ranges, e.g. `1-40, 41-120`. |
| Hit daily quota | Re-run the same command later — it resumes from checkpoint. |
| Output PDF looks plain | The model emits Markdown; very unusual formatting may render as plain text. |

---

## Notes & limits

- No data is retained after a successful run except the output files; the
  resumable cache (`.pdfsum_cache/`) is deleted on completion.
- PyMuPDF is AGPL-licensed — fine for personal/local use.
- Summaries are only as accurate as the source text + the model; always verify
  critical facts (especially medical ones) against the original.
