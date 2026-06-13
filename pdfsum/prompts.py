"""All prompt text + prompt builders live here so wording is easy to tune.

The three depth levels follow the user's spec exactly:
  brief         -> core logic/knowledge only, no examples, no fluff.
  comprehensive -> important content + a little extra, at most one key example.
  detailed      -> everything in the source incl. all examples, each kept brief.
"""

from __future__ import annotations

from typing import List, Optional

from . import config

# ---------------------------------------------------------------------------
# System instruction (shared by every text call)
# ---------------------------------------------------------------------------
SYSTEM = (
    "You are an expert at summarising dense technical, academic and medical books. "
    "You are faithful and precise: you never invent facts, never add information that "
    "is not supported by the source text, and you preserve exact terminology, drug "
    "names, dosages, values, and definitions. You write clean, well-structured Markdown "
    "using ## and ### headings and - bullet points. When the source text contains a "
    "bracketed figure/diagram description, you fold its knowledge into the summary. "
    "You do not write meta-commentary such as 'Here is the summary'."
)

# ---------------------------------------------------------------------------
# Per-level depth instructions
# ---------------------------------------------------------------------------
LEVEL_INSTRUCTIONS = {
    config.LEVEL_BRIEF: (
        "DEPTH = BRIEF.\n"
        "- Capture ONLY the most important logic, principles and knowledge.\n"
        "- Cover every key concept/mechanism, but state each as tightly as possible.\n"
        "- SKIP all examples, case studies, anecdotes, and filler entirely.\n"
        "- Aim for maximum signal in minimum words."
    ),
    config.LEVEL_COMPREHENSIVE: (
        "DEPTH = COMPREHENSIVE.\n"
        "- Capture all important concepts plus a little supporting detail for each.\n"
        "- Include AT MOST ONE example per concept, and only when it genuinely aids "
        "understanding; keep that example to one or two lines.\n"
        "- Still concise overall, but a bit richer than a bare-bones summary."
    ),
    config.LEVEL_DETAILED: (
        "DEPTH = DETAILED.\n"
        "- Cover EVERYTHING present in the source: every concept, mechanism, and logic step.\n"
        "- Include ALL examples and worked cases, but compress each to its essential "
        "logic so it still reads as a summary, not a transcript.\n"
        "- Preserve structure and the order ideas are presented in."
    ),
}

# Extra guidance for deep (option 3) per-section reading.
DEEP_EXTRA = (
    "MODE = DEEP SECTION-BY-SECTION.\n"
    "- Work through this material section by section. Use ### sub-headings for each "
    "distinct topic, mechanism, or section you encounter.\n"
    "- Do not let any sub-topic, mechanism, classification, or example's core logic be "
    "dropped — compress, but do not omit."
)

# ---------------------------------------------------------------------------
# Vision prompts
# ---------------------------------------------------------------------------
VISION_SCANNED = (
    "This is a scanned page from a book (image only). Transcribe ALL readable text "
    "accurately as plain text, preserving headings, lists and order. If the page also "
    "contains diagrams or figures, add a short factual description of each after the "
    "transcription. Output only the transcription and figure notes — no commentary."
)

VISION_DIAGRAM = (
    "This book page contains a diagram, figure, chart or table. In 3-8 sentences, "
    "explain what it conveys: its components, the relationships / flow / logic it "
    "shows, and the key takeaway a learner should gain from it. Be specific and "
    "factual; do not speculate beyond what is visible. Output only the description."
)


# ---------------------------------------------------------------------------
# Builders
# ---------------------------------------------------------------------------
def _join(parts: List[str]) -> str:
    return "\n\n".join(p for p in parts if p)


def build_map_prompt(
    level: str,
    mode: str,
    unit_title: str,
    chunk_text: str,
    running_context: str = "",
    custom_prompt: str = "",
    covered_concepts: str = "",
) -> str:
    """Prompt for summarising a single chunk of a unit."""
    parts = [f'You are summarising part of the section titled: "{unit_title}".']

    if running_context:
        parts.append(
            "CONTEXT FROM THE PREVIOUS PART (for continuity only — continue coherently, "
            "do NOT repeat it):\n" + running_context
        )
    if covered_concepts:
        parts.append(
            "CONCEPTS ALREADY EXPLAINED EARLIER IN THIS BOOK (do not re-explain these in "
            "depth; refer to them briefly if needed):\n" + covered_concepts
        )

    parts.append(LEVEL_INSTRUCTIONS[level])
    if mode == config.MODE_DEEP:
        parts.append(DEEP_EXTRA)

    if custom_prompt:
        parts.append(
            "USER'S CUSTOM INSTRUCTION (highest priority — follow it strictly):\n"
            + custom_prompt
        )

    parts.append('TEXT TO SUMMARISE:\n"""\n' + chunk_text + '\n"""')
    parts.append(
        "Write the summary in clean Markdown (## / ### headings, - bullets). "
        "Start directly with the content."
    )
    return _join(parts)


def build_reduce_prompt(
    level: str,
    unit_title: str,
    partials: List[str],
    custom_prompt: str = "",
) -> str:
    """Prompt for merging several partial summaries into one unit summary."""
    parts = [
        f'You are merging several partial summaries of "{unit_title}" into ONE coherent '
        "summary. Remove duplication, order ideas logically, and preserve every unique "
        "piece of knowledge from the parts. Keep the same depth level described below."
    ]
    parts.append(LEVEL_INSTRUCTIONS[level])
    if custom_prompt:
        parts.append(
            "USER'S CUSTOM INSTRUCTION (highest priority — follow it strictly):\n"
            + custom_prompt
        )

    joined = "\n\n".join(
        f"----- PARTIAL SUMMARY {i + 1} -----\n{p}" for i, p in enumerate(partials)
    )
    parts.append(joined)
    parts.append(
        "Output the single merged summary in clean Markdown. Start directly with the "
        "content — do not mention that these were partial summaries."
    )
    return _join(parts)


def build_concepts_prompt(unit_title: str, unit_summary: str) -> str:
    """Ask for a compact concept list to carry forward for cross-chapter dedup."""
    return _join(
        [
            f'From the summary of "{unit_title}" below, list the distinct concepts/topics '
            "it explained, as a short comma-separated list of noun phrases (max ~20 items). "
            "Output only the list.",
            unit_summary[:8000],
        ]
    )
