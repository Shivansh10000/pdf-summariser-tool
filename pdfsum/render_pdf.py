"""Step 7 — assemble the final, book-like summary PDF.

Uses ReportLab (pure-pip, no system deps). Produces:
  * a title page,
  * a clickable table of contents with page numbers (chapters + their sections),
  * PDF outline bookmarks (the sidebar in PDF viewers),
  * page numbers in the footer,
  * the per-unit summaries with Markdown rendered to real formatting.

A small, dependency-free Markdown -> flowables converter handles the subset the
model actually emits: headings, bold/italic/code, bullet & numbered lists,
fenced code, tables, and horizontal rules.
"""

from __future__ import annotations

import html
import re
from typing import Callable, Dict, List

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import cm
from reportlab.platypus import (
    BaseDocTemplate,
    Frame,
    PageBreak,
    PageTemplate,
    Paragraph,
    Preformatted,
    Spacer,
    Table,
    TableStyle,
)
from reportlab.platypus.flowables import HRFlowable
from reportlab.platypus.tableofcontents import TableOfContents

from .datatypes import UnitSummary

KeyFn = Callable[[], str]


# ---------------------------------------------------------------------------
# Document template with TOC capture + bookmarks + footer
# ---------------------------------------------------------------------------
class _BookDoc(BaseDocTemplate):
    def __init__(self, filename: str, **kw):
        super().__init__(
            filename,
            pagesize=A4,
            leftMargin=2.2 * cm,
            rightMargin=2.2 * cm,
            topMargin=2.0 * cm,
            bottomMargin=2.0 * cm,
            title=kw.get("doc_title", "Summary"),
        )
        frame = Frame(self.leftMargin, self.bottomMargin, self.width, self.height, id="main")
        self.addPageTemplates([PageTemplate(id="book", frames=[frame], onPage=self._footer)])

    def afterFlowable(self, flowable) -> None:
        """Register TOC entries + outline bookmarks for tagged headings."""
        key = getattr(flowable, "_bm_key", None)
        level = getattr(flowable, "_toc_level", None)
        if isinstance(flowable, Paragraph) and key is not None and level is not None:
            text = flowable.getPlainText()
            self.canv.bookmarkPage(key)
            self.canv.addOutlineEntry(text, key, level=level, closed=(level > 0))
            self.notify("TOCEntry", (level, text, self.page, key))

    def _footer(self, canvas, doc) -> None:
        canvas.saveState()
        canvas.setFont("Helvetica", 8)
        canvas.setFillColor(colors.grey)
        canvas.drawCentredString(self.pagesize[0] / 2.0, 1.1 * cm, str(doc.page))
        canvas.restoreState()


# ---------------------------------------------------------------------------
# Styles
# ---------------------------------------------------------------------------
def _build_styles() -> Dict[str, ParagraphStyle]:
    return {
        "Title": ParagraphStyle(
            "Title", fontName="Helvetica-Bold", fontSize=26, leading=32,
            alignment=TA_CENTER, spaceAfter=14,
        ),
        "Subtitle": ParagraphStyle(
            "Subtitle", fontName="Helvetica", fontSize=13, leading=18,
            alignment=TA_CENTER, textColor=colors.grey,
        ),
        "TOCHeading": ParagraphStyle(
            "TOCHeading", fontName="Helvetica-Bold", fontSize=18, leading=22, spaceAfter=12,
        ),
        "ChapterTitle": ParagraphStyle(
            "ChapterTitle", fontName="Helvetica-Bold", fontSize=18, leading=23,
            spaceBefore=6, spaceAfter=4, textColor=colors.HexColor("#1a3a5c"),
        ),
        "SectionTitle": ParagraphStyle(
            "SectionTitle", fontName="Helvetica-Bold", fontSize=13.5, leading=18,
            spaceBefore=12, spaceAfter=4, textColor=colors.HexColor("#244b6b"),
        ),
        "SubSection": ParagraphStyle(
            "SubSection", fontName="Helvetica-Bold", fontSize=11.5, leading=15,
            spaceBefore=8, spaceAfter=2, textColor=colors.HexColor("#333333"),
        ),
        "Body": ParagraphStyle(
            "Body", fontName="Helvetica", fontSize=10.5, leading=15,
            alignment=TA_JUSTIFY, spaceAfter=4,
        ),
        "Bullet": ParagraphStyle(
            "Bullet", fontName="Helvetica", fontSize=10.5, leading=15,
            leftIndent=18, bulletIndent=6, spaceAfter=2,
        ),
        "Note": ParagraphStyle(
            "Note", fontName="Helvetica-Oblique", fontSize=9, leading=12,
            textColor=colors.grey, spaceAfter=10,
        ),
        "Code": ParagraphStyle(
            "Code", fontName="Courier", fontSize=8.5, leading=11,
            backColor=colors.HexColor("#f4f4f4"), borderPadding=4, spaceAfter=6,
        ),
    }


# ---------------------------------------------------------------------------
# Inline + block Markdown -> flowables
# ---------------------------------------------------------------------------
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
_BULLET_RE = re.compile(r"^(\s*)[-*+]\s+(.*)$")
_ORDERED_RE = re.compile(r"^(\s*)(\d+)[.)]\s+(.*)$")
_HR_RE = re.compile(r"^\s*([-*_])\1{2,}\s*$")
_TABLE_SEP_RE = re.compile(r"^\s*\|?[\s:|-]*-{2,}[\s:|-]*\|?\s*$")


def _inline(text: str) -> str:
    """Convert inline Markdown to ReportLab's mini-markup (escaped + tagged)."""
    t = html.escape(text, quote=False)
    t = re.sub(r"`([^`]+)`", r'<font face="Courier">\1</font>', t)
    t = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", t)
    t = re.sub(r"__([^_]+)__", r"<b>\1</b>", t)
    t = re.sub(r"(?<![\*\w])\*([^*\n]+)\*(?![\*\w])", r"<i>\1</i>", t)
    t = re.sub(r"(?<![_\w])_([^_\n]+)_(?![_\w])", r"<i>\1</i>", t)
    # Links [text](url) -> underlined link
    t = re.sub(r"\[([^\]]+)\]\((https?://[^)]+)\)", r'<a href="\2"><u>\1</u></a>', t)
    return t


def _make_table(rows: List[List[str]], styles) -> Table:
    data = [[Paragraph(_inline(c), styles["Body"]) for c in row] for row in rows]
    tbl = Table(data, hAlign="LEFT")
    tbl.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#bbbbbb")),
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eef2f6")),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ]
        )
    )
    return tbl


def _split_table_row(line: str) -> List[str]:
    cells = line.strip().strip("|").split("|")
    return [c.strip() for c in cells]


def md_to_flowables(md_text: str, styles, new_key: KeyFn) -> list:
    """Convert one unit's Markdown into a list of ReportLab flowables."""
    flow: list = []
    lines = md_text.replace("\r\n", "\n").split("\n")
    i, n = 0, len(lines)
    para: List[str] = []

    def flush_para() -> None:
        nonlocal para
        if para:
            text = " ".join(s.strip() for s in para).strip()
            if text:
                flow.append(Paragraph(_inline(text), styles["Body"]))
            para = []

    while i < n:
        line = lines[i]
        stripped = line.strip()

        # Fenced code block
        if stripped.startswith("```"):
            flush_para()
            i += 1
            code_lines: List[str] = []
            while i < n and not lines[i].strip().startswith("```"):
                code_lines.append(lines[i])
                i += 1
            i += 1  # skip closing fence
            if code_lines:
                safe = "\n".join(code_lines)
                flow.append(Preformatted(safe, styles["Code"]))
            continue

        # Blank line -> paragraph break
        if not stripped:
            flush_para()
            i += 1
            continue

        # Horizontal rule
        if _HR_RE.match(stripped):
            flush_para()
            flow.append(Spacer(1, 4))
            flow.append(HRFlowable(width="100%", thickness=0.5, color=colors.HexColor("#cccccc")))
            flow.append(Spacer(1, 4))
            i += 1
            continue

        # Heading
        m = _HEADING_RE.match(stripped)
        if m:
            flush_para()
            depth = len(m.group(1))
            text = m.group(2).strip()
            if depth <= 2:
                style, toc_level = styles["SectionTitle"], 1
            else:
                style, toc_level = styles["SubSection"], None
            p = Paragraph(_inline(text), style)
            if toc_level is not None:
                p._bm_key = new_key()
                p._toc_level = toc_level
            flow.append(p)
            i += 1
            continue

        # Table (header row followed by a separator row)
        if "|" in line and i + 1 < n and _TABLE_SEP_RE.match(lines[i + 1]) and "|" in lines[i + 1]:
            flush_para()
            header = _split_table_row(line)
            rows = [header]
            i += 2
            while i < n and "|" in lines[i] and lines[i].strip():
                rows.append(_split_table_row(lines[i]))
                i += 1
            width = len(header)
            rows = [r + [""] * (width - len(r)) if len(r) < width else r[:width] for r in rows]
            flow.append(_make_table(rows, styles))
            flow.append(Spacer(1, 6))
            continue

        # Bullet list item
        mb = _BULLET_RE.match(line)
        if mb:
            flush_para()
            indent = len(mb.group(1))
            text = mb.group(2).strip()
            style = ParagraphStyle("b", parent=styles["Bullet"], leftIndent=18 + (indent // 2) * 14)
            flow.append(Paragraph(_inline(text), style, bulletText="•"))
            i += 1
            continue

        # Ordered list item
        mo = _ORDERED_RE.match(line)
        if mo:
            flush_para()
            indent = len(mo.group(1))
            num = mo.group(2)
            text = mo.group(3).strip()
            style = ParagraphStyle("o", parent=styles["Bullet"], leftIndent=20 + (indent // 2) * 14)
            flow.append(Paragraph(_inline(text), style, bulletText=f"{num}."))
            i += 1
            continue

        # Plain paragraph text
        para.append(stripped)
        i += 1

    flush_para()
    return flow


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------
def render_summary_pdf(
    out_path: str,
    book_title: str,
    level: str,
    mode_label: str,
    units: List[UnitSummary],
    footer_note: str = "",
) -> str:
    """Build the final PDF at ``out_path``. Returns the path."""
    styles = _build_styles()
    counter = {"n": 0}

    def new_key() -> str:
        counter["n"] += 1
        return f"bm{counter['n']}"

    doc = _BookDoc(out_path, doc_title=f"{book_title} — Summary")
    story: list = []

    # --- Title page ---
    story.append(Spacer(1, 6 * cm))
    story.append(Paragraph(html.escape(book_title), styles["Title"]))
    story.append(Spacer(1, 0.4 * cm))
    story.append(Paragraph(f"{level.capitalize()} summary · {mode_label}", styles["Subtitle"]))
    if footer_note:
        story.append(Spacer(1, 0.3 * cm))
        story.append(Paragraph(html.escape(footer_note), styles["Subtitle"]))
    story.append(PageBreak())

    # --- Contents ---
    story.append(Paragraph("Contents", styles["TOCHeading"]))
    toc = TableOfContents()
    toc.levelStyles = [
        ParagraphStyle(
            "TOCL0", fontName="Helvetica-Bold", fontSize=12, leading=20,
            leftIndent=4, firstLineIndent=0, spaceBefore=6,
        ),
        ParagraphStyle(
            "TOCL1", fontName="Helvetica", fontSize=10, leading=15,
            leftIndent=22, firstLineIndent=0,
        ),
    ]
    story.append(toc)
    story.append(PageBreak())

    # --- Body ---
    for idx, unit in enumerate(units):
        title_p = Paragraph(html.escape(unit.title), styles["ChapterTitle"])
        title_p._bm_key = new_key()
        title_p._toc_level = 0
        story.append(title_p)
        story.append(
            Paragraph(f"Pages {unit.start_page + 1}–{unit.end_page + 1}", styles["Note"])
        )
        story.extend(md_to_flowables(unit.markdown, styles, new_key))
        if idx != len(units) - 1:
            story.append(PageBreak())

    # multiBuild runs two passes so the TOC can learn real page numbers.
    doc.multiBuild(story)
    return out_path


def save_markdown(out_path: str, book_title: str, level: str, units: List[UnitSummary]) -> str:
    """Write the combined Markdown alongside the PDF (useful + paste-able)."""
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write(f"# {book_title} — {level.capitalize()} Summary\n\n")
        fh.write("## Contents\n\n")
        for unit in units:
            fh.write(f"- {unit.title} (pages {unit.start_page + 1}–{unit.end_page + 1})\n")
        fh.write("\n---\n\n")
        for unit in units:
            fh.write(f"\n# {unit.title}\n")
            fh.write(f"*Pages {unit.start_page + 1}–{unit.end_page + 1}*\n\n")
            fh.write(unit.markdown.strip())
            fh.write("\n\n")
    return out_path
