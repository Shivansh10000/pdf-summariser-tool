"""pdfsum — a local, frugal PDF summariser.

Pipeline: validate -> extract -> (smart) vision -> structure -> chunk ->
summarise (map/reduce via Gemini free tier) -> render styled PDF.

Nothing here talks to the network at import time. The Gemini client is only
constructed when summarisation/vision actually runs.
"""

__version__ = "0.1.0"
