"""Step 6 — map/reduce summarisation per unit.

For each unit (whole book / chapter / section):
  map:    summarise each chunk, carrying a short running context forward.
  reduce: merge the chunk summaries into one, hierarchically if there are many.

Optional cross-chapter de-duplication: only enabled when the user's custom
prompt actually asks to avoid repetition (keyword sniff), so it never silently
strips content the user wanted in a normal run.
"""

from __future__ import annotations

import re
from typing import Callable, List, Optional

from . import config, prompts
from .chunk import chunk_pages
from .datatypes import PageInfo, Unit, UnitSummary

ProgressFn = Optional[Callable[[int, int], None]]

_DEDUP_HINTS = re.compile(
    r"\b(repeat|repeated|repetition|duplicate|duplicat|redundan|again|already (covered|explained)|don'?t re-?explain|skip.*(explanation|repeat))",
    re.IGNORECASE,
)


def wants_dedup(custom_prompt: str) -> bool:
    """True if the custom prompt implies cross-chapter de-duplication."""
    return bool(custom_prompt and _DEDUP_HINTS.search(custom_prompt))


class Summarizer:
    def __init__(
        self,
        client,
        level: str,
        mode: str,
        custom_prompt: str = "",
        checkpoint=None,
    ) -> None:
        self.client = client
        self.level = level
        self.mode = mode
        self.custom = custom_prompt or ""
        self.cp = checkpoint
        self.dedup = wants_dedup(self.custom)
        self.covered: List[str] = []  # concept lists from earlier chapters

    # -- public ------------------------------------------------------------
    def summarise_unit(self, unit: Unit, pages: List[PageInfo], progress: ProgressFn = None) -> UnitSummary:
        chunks = chunk_pages(unit.pages(pages))
        partials: List[str] = []
        running = ""

        for idx, ch in enumerate(chunks):
            key = f"map::{unit.start}-{unit.end}::{self.level}::{idx}"
            cached = self.cp.get(key) if self.cp else None
            if cached is not None:
                out = cached
            else:
                prompt = prompts.build_map_prompt(
                    level=self.level,
                    mode=self.mode,
                    unit_title=unit.title,
                    chunk_text=ch["text"],
                    running_context=running,
                    custom_prompt=self.custom,
                    covered_concepts=self._covered_text(),
                )
                out = self.client.generate_text(prompt, system=prompts.SYSTEM, model=config.MODEL_BULK)
                if self.cp:
                    self.cp.set(key, out)
            partials.append(out)
            running = out[-config.RUNNING_CONTEXT_CHARS:]
            if progress:
                progress(idx + 1, len(chunks))

        markdown = self._reduce(unit, partials).strip()
        if not markdown:
            markdown = "_(No summarisable text found in this section.)_"
        if self.dedup:
            self._update_covered(unit, markdown)

        return UnitSummary(
            title=unit.title,
            level=unit.level,
            markdown=markdown,
            start_page=unit.start,
            end_page=unit.end,
        )

    # -- internals ---------------------------------------------------------
    def _covered_text(self) -> str:
        if not (self.dedup and self.covered):
            return ""
        return ", ".join(self.covered)[:4000]

    def _reduce(self, unit: Unit, partials: List[str]) -> str:
        partials = [p for p in partials if p and p.strip()]
        if not partials:
            return ""
        if len(partials) == 1:
            return partials[0]

        round_no = 0
        while len(partials) > 1:
            combined = sum(len(p) for p in partials)
            if combined <= config.REDUCE_CHUNK_CHARS:
                key = f"reduce::{unit.start}-{unit.end}::{self.level}::final::{round_no}"
                cached = self.cp.get(key) if self.cp else None
                if cached is not None:
                    return cached
                prompt = prompts.build_reduce_prompt(self.level, unit.title, partials, self.custom)
                out = self.client.generate_text(prompt, system=prompts.SYSTEM, model=config.MODEL_QUALITY)
                if self.cp:
                    self.cp.set(key, out)
                return out

            # Too big for one reduce: batch and reduce a level down.
            batches = self._batch(partials, config.REDUCE_CHUNK_CHARS)
            next_round: List[str] = []
            for bi, batch in enumerate(batches):
                if len(batch) == 1:
                    next_round.append(batch[0])
                    continue
                key = f"reduce::{unit.start}-{unit.end}::{self.level}::r{round_no}::b{bi}"
                cached = self.cp.get(key) if self.cp else None
                if cached is not None:
                    next_round.append(cached)
                    continue
                prompt = prompts.build_reduce_prompt(self.level, unit.title, batch, self.custom)
                out = self.client.generate_text(prompt, system=prompts.SYSTEM, model=config.MODEL_QUALITY)
                if self.cp:
                    self.cp.set(key, out)
                next_round.append(out)
            partials = next_round
            round_no += 1

        return partials[0]

    @staticmethod
    def _batch(items: List[str], max_chars: int) -> List[List[str]]:
        batches: List[List[str]] = []
        cur: List[str] = []
        size = 0
        for it in items:
            if cur and size + len(it) > max_chars:
                batches.append(cur)
                cur, size = [], 0
            cur.append(it)
            size += len(it)
        if cur:
            batches.append(cur)
        return batches

    def _update_covered(self, unit: Unit, markdown: str) -> None:
        key = f"concepts::{unit.start}-{unit.end}"
        cached = self.cp.get(key) if self.cp else None
        if cached is not None:
            concepts = cached
        else:
            try:
                concepts = self.client.generate_text(
                    prompts.build_concepts_prompt(unit.title, markdown),
                    system=prompts.SYSTEM,
                    model=config.MODEL_BULK,
                    max_output_tokens=512,
                )
            except Exception:  # noqa: BLE001 - dedup is best-effort
                concepts = ""
            if self.cp:
                self.cp.set(key, concepts)
        if concepts and concepts.strip():
            self.covered.append(concepts.strip())
