"""Typed exceptions so the CLI can react differently per failure mode."""

from __future__ import annotations


class PdfSumError(Exception):
    """Base class for all tool errors."""


class ValidationError(PdfSumError):
    """The input is not a usable PDF (missing, empty, wrong magic bytes...)."""


class PasswordRequired(PdfSumError):
    """The PDF is encrypted and needs a password to open."""


class WrongPassword(PdfSumError):
    """The supplied password did not unlock the PDF."""


class MissingApiKey(PdfSumError):
    """No Gemini API key was found in the environment / .env."""


class QuotaExhausted(PdfSumError):
    """The Gemini free-tier daily quota looks exhausted.

    Raised so the orchestrator can stop gracefully and tell the user to resume
    later — the checkpoint means no completed work is lost.
    """


class DependencyMissing(PdfSumError):
    """A required third-party package is not installed."""
