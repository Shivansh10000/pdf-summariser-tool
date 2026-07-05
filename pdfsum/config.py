"""Central configuration — all tunable knobs live here.

Keep this file dependency-free so every other module can import it cheaply.
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# Models (Gemini free tier, mid-2026)
# ---------------------------------------------------------------------------
# Flash-Lite has the most generous daily quota -> use it for the bulk "map"
# pass over the whole book. Flash is higher quality -> use it for the "reduce"
# (stitching) pass and for vision, where quality matters most.
# NOTE: everything is routed to Flash-Lite to stay inside the larger ~1000/day
# free pool (Flash is only ~250/day and exhausts fast on huge books). Flash-Lite
# is also multimodal, so it handles vision too. To trade quota for quality on
# the reduce/vision steps, set these back to "gemini-2.5-flash".
MODEL_BULK = "gemini-2.5-flash-lite"
MODEL_QUALITY = "gemini-2.5-flash-lite"
MODEL_VISION = "gemini-2.5-flash-lite"

# Per-model requests-per-minute ceilings (free tier). Used by the rate limiter.
MODEL_RPM = {
    "gemini-2.5-flash-lite": 15,
    "gemini-2.5-flash": 10,
    "gemini-2.5-pro": 5,
}
DEFAULT_RPM = 10

# Shared tokens-per-minute ceiling across the free tier. We keep a safety
# margin below the published 250k so a slightly-off local token estimate
# does not trip a 429.
TPM_LIMIT = 230_000

# Daily request ceilings (informational — used for friendly messaging only).
MODEL_RPD = {
    "gemini-2.5-flash-lite": 1000,
    "gemini-2.5-flash": 250,
}

# ---------------------------------------------------------------------------
# Token / chunking maths
# ---------------------------------------------------------------------------
# Rough local estimate; good enough for budgeting (we never need exactness).
CHARS_PER_TOKEN = 4

# Target size of one "map" chunk, in tokens. Deliberately large so each API
# call covers as much of the book as possible (fewer calls = friendlier to a
# tight daily quota). ~180k tokens ~= 720k characters, which with the output
# budget still fits under the 250k tokens/minute cap for a single request.
MAP_CHUNK_TOKENS = 180_000
MAP_CHUNK_CHARS = MAP_CHUNK_TOKENS * CHARS_PER_TOKEN

# When combining many chunk-summaries in the "reduce" pass, cap how much text
# we feed into a single reduce call; if exceeded we reduce hierarchically.
REDUCE_CHUNK_CHARS = 360_000  # ~90k tokens

# Cap on output tokens per call. Larger so a big multi-chapter chunk can still
# produce a reasonably complete summary. (input + output stays under the TPM cap.)
MAX_OUTPUT_TOKENS = 12288

# Continuity: how much of the previous chunk-summary tail to carry forward as
# "running context" so the next chunk reads coherently.
RUNNING_CONTEXT_CHARS = 1500

# ---------------------------------------------------------------------------
# Vision / page analysis thresholds
# ---------------------------------------------------------------------------
# A page is "diagram-heavy" (worth sending to vision) when images cover at
# least this fraction of the page area.
DIAGRAM_AREA_THRESHOLD = 0.40

# A page is treated as "scanned" (image-only, needs OCR) when it has almost no
# extractable text but is largely covered by an image.
SCANNED_TEXT_THRESHOLD = 60          # characters
SCANNED_IMAGE_AREA_THRESHOLD = 0.50  # fraction of page covered

# DPI used when rendering a page to an image for the vision model. 150 is a
# good legibility/size trade-off; higher costs more tokens for little gain.
VISION_DPI = 150

# Hard safety cap so a pathological book cannot fire thousands of vision calls
# and exhaust the daily quota in one run. 0 = unlimited.
MAX_VISION_PAGES = 400

# ---------------------------------------------------------------------------
# Retry / backoff
# ---------------------------------------------------------------------------
MAX_RETRIES = 8              # ride out transient 503 "model overloaded" spikes
BACKOFF_BASE_SECONDS = 4.0   # 4, 8, 16, 32, ... with jitter
BACKOFF_MAX_SECONDS = 120.0
TEMPERATURE = 0.2            # low — we want faithful summaries, not creativity

# ---------------------------------------------------------------------------
# Modes & levels (string keys used across the codebase)
# ---------------------------------------------------------------------------
MODE_WHOLE = "whole"      # option 1: one comprehensive summary
MODE_CHAPTER = "chapter"  # option 2: chapter-wise
MODE_DEEP = "deep"        # option 3: chapter-wise + deep per-section reading

LEVEL_BRIEF = "brief"
LEVEL_COMPREHENSIVE = "comprehensive"
LEVEL_DETAILED = "detailed"
LEVELS = (LEVEL_BRIEF, LEVEL_COMPREHENSIVE, LEVEL_DETAILED)

# ---------------------------------------------------------------------------
# Structure
# ---------------------------------------------------------------------------
# Skip chapter units with fewer than this many characters of text — avoids
# spending model calls on front-matter (Cover, Copyright, Dedication, blank
# dividers). Whole-document mode is never filtered.
MIN_UNIT_CHARS = 400

# Pack consecutive chapters together into ~MAP_CHUNK_CHARS-sized blocks so each
# API call covers many chapters at once (fewer calls). Set False to summarise
# strictly one chapter per call.
COALESCE_UNITS = True

# ---------------------------------------------------------------------------
# Misc
# ---------------------------------------------------------------------------
ENV_API_KEY = "GEMINI_API_KEY"
CHECKPOINT_DIRNAME = ".pdfsum_cache"
