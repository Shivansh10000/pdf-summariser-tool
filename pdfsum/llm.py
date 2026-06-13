"""Gemini client wrapper: rate limiting, retries, model routing.

Wraps the official ``google-genai`` SDK. The rest of the codebase only uses two
methods: ``generate_text`` and ``generate_vision``. The wrapper handles:
  * per-model requests-per-minute pacing,
  * a shared tokens-per-minute budget (rolling 60s window),
  * exponential backoff on transient 429 / 5xx errors,
  * promoting a *daily* quota 429 to QuotaExhausted so the run can checkpoint
    and stop cleanly.
"""

from __future__ import annotations

import os
import random
import time
from collections import deque
from typing import Deque, Dict, Optional, Tuple

from . import config
from .errors import DependencyMissing, MissingApiKey, QuotaExhausted


def _est_tokens_from_chars(*texts: str) -> int:
    chars = sum(len(t) for t in texts if t)
    return chars // config.CHARS_PER_TOKEN


class RateLimiter:
    """Combined RPM (per-model) + TPM (shared) pacer.

    ``acquire`` blocks until it is safe to make a call of the given estimated
    token size, then records the call.
    """

    def __init__(self) -> None:
        self._token_events: Deque[Tuple[float, int]] = deque()  # (ts, tokens)
        self._last_call: Dict[str, float] = {}

    def acquire(self, model: str, est_tokens: int) -> None:
        est_tokens = min(est_tokens, config.TPM_LIMIT)  # never wait forever
        rpm = config.MODEL_RPM.get(model, config.DEFAULT_RPM)
        min_interval = 60.0 / max(rpm, 1)

        while True:
            now = time.time()
            # Drop token events older than the 60s window.
            while self._token_events and now - self._token_events[0][0] > 60.0:
                self._token_events.popleft()
            window_tokens = sum(t for _, t in self._token_events)

            wait_rpm = min_interval - (now - self._last_call.get(model, 0.0))
            wait_tpm = 0.0
            if self._token_events and window_tokens + est_tokens > config.TPM_LIMIT:
                # Wait until the oldest event ages out of the window.
                wait_tpm = 60.0 - (now - self._token_events[0][0]) + 0.05

            wait = max(wait_rpm, wait_tpm, 0.0)
            if wait <= 0:
                break
            time.sleep(min(wait, 5.0))

        now = time.time()
        self._last_call[model] = now
        self._token_events.append((now, est_tokens))


class GeminiClient:
    def __init__(self, api_key: Optional[str] = None) -> None:
        try:
            from google import genai
            from google.genai import types
        except ImportError as exc:  # pragma: no cover - guidance path
            raise DependencyMissing(
                "The 'google-genai' package is not installed. "
                "Run: pip install google-genai"
            ) from exc

        key = api_key or os.environ.get(config.ENV_API_KEY)
        if not key:
            raise MissingApiKey(
                f"No Gemini API key found. Set {config.ENV_API_KEY} in your environment "
                "or .env file. Get a free key at https://aistudio.google.com/apikey"
            )

        self._types = types
        self.client = genai.Client(api_key=key)
        self.limiter = RateLimiter()
        # Lightweight call counters for end-of-run reporting.
        self.calls: Dict[str, int] = {}

    # -- public API --------------------------------------------------------
    def generate_text(
        self,
        prompt: str,
        system: Optional[str] = None,
        model: Optional[str] = None,
        max_output_tokens: Optional[int] = None,
    ) -> str:
        model = model or config.MODEL_BULK
        max_out = max_output_tokens or config.MAX_OUTPUT_TOKENS
        est = _est_tokens_from_chars(prompt, system or "") + max_out
        cfg = self._types.GenerateContentConfig(
            temperature=config.TEMPERATURE,
            max_output_tokens=max_out,
            system_instruction=system or None,
        )
        return self._call(model, prompt, cfg, est)

    def generate_vision(
        self,
        prompt: str,
        image_png: bytes,
        model: Optional[str] = None,
    ) -> str:
        model = model or config.MODEL_VISION
        image_part = self._types.Part.from_bytes(data=image_png, mime_type="image/png")
        # A rendered page image is roughly ~1.5k tokens; budget generously.
        est = _est_tokens_from_chars(prompt) + 1500 + config.MAX_OUTPUT_TOKENS
        cfg = self._types.GenerateContentConfig(
            temperature=config.TEMPERATURE,
            max_output_tokens=config.MAX_OUTPUT_TOKENS,
        )
        return self._call(model, [prompt, image_part], cfg, est)

    # -- internals ---------------------------------------------------------
    def _call(self, model: str, contents, cfg, est_tokens: int) -> str:
        last_exc: Optional[Exception] = None
        for attempt in range(config.MAX_RETRIES):
            self.limiter.acquire(model, est_tokens)
            try:
                resp = self.client.models.generate_content(
                    model=model, contents=contents, config=cfg
                )
                self.calls[model] = self.calls.get(model, 0) + 1
                return self._text_of(resp)
            except QuotaExhausted:
                raise
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                code = self._status_code(exc)
                if code == 429:
                    if self._looks_daily(exc):
                        raise QuotaExhausted(
                            f"Daily free-tier quota for {model} appears exhausted. "
                            "Your progress is checkpointed — re-run later to resume."
                        ) from exc
                    self._sleep_backoff(attempt)
                    continue
                if code in (500, 502, 503, 504) or code is None:
                    self._sleep_backoff(attempt)
                    continue
                raise  # genuine client error (bad request, auth, etc.)
        assert last_exc is not None
        raise last_exc

    def _text_of(self, resp) -> str:
        text = getattr(resp, "text", None)
        if text:
            return text
        # Fall back to walking candidates/parts if .text is empty.
        try:
            chunks = []
            for cand in getattr(resp, "candidates", None) or []:
                content = getattr(cand, "content", None)
                for part in getattr(content, "parts", None) or []:
                    t = getattr(part, "text", None)
                    if t:
                        chunks.append(t)
            if chunks:
                return "\n".join(chunks)
        except Exception:  # noqa: BLE001
            pass
        return ""  # blocked / empty — caller treats as "nothing to add"

    @staticmethod
    def _status_code(exc: Exception) -> Optional[int]:
        code = getattr(exc, "code", None)
        if isinstance(code, int):
            return code
        msg = str(exc)
        for needle in ("429", "503", "500", "502", "504"):
            if needle in msg:
                return int(needle)
        return None

    @staticmethod
    def _looks_daily(exc: Exception) -> bool:
        msg = str(exc).lower()
        return "perday" in msg or "per day" in msg or "free_tier" in msg and "day" in msg

    @staticmethod
    def _sleep_backoff(attempt: int) -> None:
        delay = min(
            config.BACKOFF_BASE_SECONDS * (2 ** attempt),
            config.BACKOFF_MAX_SECONDS,
        )
        delay += random.uniform(0, delay * 0.25)  # jitter
        time.sleep(delay)
