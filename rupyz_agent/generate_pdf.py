#!/usr/bin/env python3
"""
Rupyz AI Outreach Agent  -  Implementation Guide PDF Generator
"""

import urllib.request
from pathlib import Path
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import inch, mm
from reportlab.lib.colors import HexColor, white, black
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_LEFT, TA_CENTER, TA_RIGHT, TA_JUSTIFY
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, PageBreak, Table, TableStyle,
    KeepTogether, HRFlowable
)
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfbase import pdfmetrics
from reportlab.platypus.flowables import Flowable

# -- Fonts --------------------------------------------------------------------

FONT_DIR = Path("/tmp/fonts")
FONT_DIR.mkdir(exist_ok=True)

FONTS = {
    "DMSans": "https://github.com/google/fonts/raw/main/ofl/dmsans/DMSans%5Bopsz%2Cwght%5D.ttf",
    "NotoSans": "https://github.com/google/fonts/raw/main/ofl/notosans/NotoSans%5Bwdth%2Cwght%5D.ttf",
}

def download_font(name, url):
    path = FONT_DIR / f"{name}.ttf"
    if not path.exists():
        try:
            urllib.request.urlretrieve(url, path)
        except Exception as e:
            print(f"Font download failed for {name}: {e}")
            return False
    try:
        pdfmetrics.registerFont(TTFont(name, str(path)))
        return True
    except Exception as e:
        print(f"Font registration failed for {name}: {e}")
        return False

font_ok = {}
for name, url in FONTS.items():
    font_ok[name] = download_font(name, url)

HEADING_FONT = "DMSans" if font_ok.get("DMSans") else "Helvetica-Bold"
BODY_FONT    = "NotoSans" if font_ok.get("NotoSans") else "Helvetica"
CODE_FONT    = "Courier"

# -- Color Palette -------------------------------------------------------------

NAVY        = HexColor("#0D1B3E")   # primary dark navy
BLUE        = HexColor("#1E3A8A")   # section header bg
MID_BLUE    = HexColor("#2563EB")   # accent
LIGHT_BLUE  = HexColor("#DBEAFE")   # callout bg / alt row
TEAL        = HexColor("#0D9488")   # pipeline accent
ORANGE      = HexColor("#EA580C")   # warning/hot
GREEN       = HexColor("#16A34A")   # success/warm
GRAY_DARK   = HexColor("#1F2937")   # body text
GRAY_MID    = HexColor("#6B7280")   # muted
GRAY_LIGHT  = HexColor("#F3F4F6")   # alt rows
BORDER      = HexColor("#CBD5E1")   # table borders
WHITE       = white

PAGE_W, PAGE_H = A4
MARGIN = 0.75 * inch

# -- Styles --------------------------------------------------------------------

styles = getSampleStyleSheet()

def S(name, parent="Normal", **kwargs):
    base = styles.get(parent, styles["Normal"])
    return ParagraphStyle(name, parent=base, fontName=BODY_FONT, **kwargs)

# Base styles
normal_style = S("NormalCustom", fontSize=9.5, leading=14, textColor=GRAY_DARK, spaceAfter=4)
body_style   = S("Body", fontSize=9.5, leading=14.5, textColor=GRAY_DARK, spaceAfter=6, firstLineIndent=0)
small_style  = S("Small", fontSize=8.5, leading=12, textColor=GRAY_MID, spaceAfter=3)
caption_style= S("Caption", fontSize=8, leading=11, textColor=GRAY_MID, spaceAfter=2, alignment=TA_CENTER)

# Heading styles
h1_style = ParagraphStyle("H1", fontName=HEADING_FONT, fontSize=18, leading=22,
                            textColor=WHITE, spaceAfter=2, spaceBefore=0)
h2_style = ParagraphStyle("H2", fontName=HEADING_FONT, fontSize=13, leading=17,
                            textColor=NAVY, spaceAfter=6, spaceBefore=12)
h3_style = ParagraphStyle("H3", fontName=HEADING_FONT, fontSize=11, leading=14,
                            textColor=BLUE, spaceAfter=4, spaceBefore=8)
h4_style = ParagraphStyle("H4", fontName=HEADING_FONT, fontSize=10, leading=13,
                            textColor=GRAY_DARK, spaceAfter=3, spaceBefore=5)

# Bullet styles
bullet_style = S("Bullet", fontSize=9.5, leading=14, textColor=GRAY_DARK,
                  leftIndent=14, firstLineIndent=0, spaceAfter=3,
                  bulletIndent=4)
sub_bullet_style = S("SubBullet", fontSize=9, leading=13, textColor=GRAY_DARK,
                      leftIndent=26, firstLineIndent=0, spaceAfter=2)

# Code / pipeline style
code_style = ParagraphStyle("Code", fontName=CODE_FONT, fontSize=8.5, leading=13,
                              textColor=HexColor("#1E293B"), backColor=HexColor("#F8FAFC"),
                              leftIndent=10, rightIndent=10, spaceAfter=2,
                              borderPadding=(5, 8, 5, 8))

# Callout style
callout_style = S("Callout", fontSize=9, leading=13.5, textColor=HexColor("#1E3A8A"),
                   leftIndent=10, rightIndent=10, spaceAfter=4,
                   backColor=LIGHT_BLUE, borderPadding=(6, 8, 6, 8))

# Table header
tbl_hdr = ParagraphStyle("TblHdr", fontName=HEADING_FONT, fontSize=9, leading=12,
                           textColor=WHITE)
tbl_cell= S("TblCell", fontSize=9, leading=13, textColor=GRAY_DARK)
tbl_cell_sm = S("TblCellSm", fontSize=8.5, leading=12, textColor=GRAY_DARK)
tbl_note= S("TblNote", fontSize=8, leading=11.5, textColor=GRAY_MID)

footnote_style = S("Footnote", fontSize=7.5, leading=10, textColor=GRAY_MID)
page_num_style = S("PageNum", fontSize=8, leading=10, textColor=GRAY_MID, alignment=TA_RIGHT)

# -- Custom Flowables ---------------------------------------------------------

class SectionHeader(Flowable):
    """Full-width dark blue section header band."""
    def __init__(self, number, title, subtitle="", width=None):
        super().__init__()
        self.number = number
        self.title = title
        self.subtitle = subtitle
        self.width = width or (PAGE_W - 2 * MARGIN)
        self.height = 38 if not subtitle else 50

    def draw(self):
        c = self.canv
        c.setFillColor(BLUE)
        c.rect(0, 0, self.width, self.height, fill=1, stroke=0)
        c.setFillColor(WHITE)
        c.setFont(HEADING_FONT, 12)
        label = f"SECTION {self.number}" if self.number else ""
        if label:
            c.setFont(BODY_FONT, 8)
            c.drawString(12, self.height - 14, label)
            c.setFont(HEADING_FONT, 13)
            c.drawString(12, self.height - 30, self.title)
        else:
            c.setFont(HEADING_FONT, 13)
            c.drawString(12, self.height - 28, self.title)
        if self.subtitle:
            c.setFont(BODY_FONT, 9)
            c.setFillColor(LIGHT_BLUE)
            c.drawString(12, self.height - 44, self.subtitle)

class PipelineBox(Flowable):
    """Renders the 6-agent pipeline diagram as a visual flowable."""
    def __init__(self, width=None):
        super().__init__()
        self.width = width or (PAGE_W - 2 * MARGIN)
        self.height = 600

    def draw(self):
        c = self.canv
        w = self.width
        cx = w / 2
        box_w = w * 0.78
        box_x = (w - box_w) / 2
        box_h = 42
        gap_h = 16   # gap between boxes (for arrow)
        step_h = box_h + gap_h

        steps = [
            ("INPUT",      "[Existing Client List CSV]",     "",    NAVY,  WHITE),
            ("AGENT 1",    "ICP Extractor",                  "Analyzes 85+ existing clients  ->  ICP Profile + Persona Map", BLUE,  WHITE),
            ("AGENT 2",    "Lookalike Discovery",            "LinkedIn, IndiaMART, SERP, Trade Directories  ->  500-1000 companies/week", BLUE,  WHITE),
            ("AGENT 3",    "Signal Enrichment",              "Website analysis, job posts, news  ->  Pain scores + contacts + timing signals", BLUE,  WHITE),
            ("AGENT 4",    "Lead Scoring Engine",            "Fit + Pain + Reachability + Timing  ->  Ranked leads (Hot / Warm / Cold)", BLUE,  WHITE),
            ("AGENT 5",    "Personalization Engine",         "Per persona, per channel  ->  Custom Email, LinkedIn, WhatsApp, Voice scripts", TEAL,  WHITE),
            ("AGENT 6",    "Multi-Channel Engagement",       "21-day automated: Email -> LinkedIn -> WhatsApp -> Voice", TEAL,  WHITE),
            ("CLASSIFIER", "Reply Classifier",               "Positive / Neutral / Negative routing", HexColor("#7C3AED"), WHITE),
            ("HANDOFF",    "Human Handoff",                  "Slack alert + CRM task + Demo booking", ORANGE, WHITE),
            ("HUMAN",      "Sales Rep  -  Demo & Close",         "",    GREEN,  WHITE),
        ]

        # In ReportLab: (0,0) = bottom-left; y increases upward
        # Draw from top (high y) downward

        tag_col_w = 84   # width reserved for the left tag column
        text_x = box_x + tag_col_w + 8  # text starts after tag column

        for i, (tag, title, sub, bg, fg) in enumerate(steps):
            box_top_y    = self.height - i * step_h
            box_bottom_y = box_top_y - box_h

            # --- Draw full box ---
            c.setFillColor(bg)
            c.roundRect(box_x, box_bottom_y, box_w, box_h, 5, fill=1, stroke=0)

            # --- Left tag column (solid dark overlay) ---
            # Use a darker solid color derived from the box bg, not alpha
            from reportlab.lib.colors import HexColor as HC
            dark_overlay = HexColor("#00000033")  # not used; paint solid black at low opacity via direct CMYK
            # Instead: fill with a slightly darker version of bg by drawing a black rect at low opacity
            # Most reliable: just draw the tag text in a contrasting solid color directly
            # Draw a thin darker rect as the left badge strip using the box bg darkened
            c.saveState()
            c.setFillColor(HexColor("#00000000"))  # transparent fill
            c.setStrokeColor(WHITE)
            c.setStrokeAlpha(0.3)
            c.setLineWidth(0.5)
            c.line(box_x + tag_col_w, box_bottom_y + 4, box_x + tag_col_w, box_top_y - 4)
            c.restoreState()

            # Tag text (centered in left column)  -  solid white, no alpha
            c.saveState()
            c.setFillColor(white)
            tag_font_size = 7
            c.setFont(HEADING_FONT, tag_font_size)
            tag_w = c.stringWidth(tag, HEADING_FONT, tag_font_size)
            c.drawString(box_x + (tag_col_w - tag_w) / 2, box_bottom_y + box_h / 2 - tag_font_size / 2, tag)
            c.restoreState()

            # --- Title and subtitle on right side ---
            c.setFillColor(WHITE)
            max_text_w = box_w - tag_col_w - 16

            if sub:
                # Title at top of text area
                c.setFont(HEADING_FONT, 10)
                c.drawString(text_x, box_top_y - 16, title)
                # Subtitle below title
                c.setFont(BODY_FONT, 7.5)
                c.setFillColor(LIGHT_BLUE)
                words = sub.split()
                line, lines_out = "", []
                for word in words:
                    test = (line + " " + word).strip()
                    if c.stringWidth(test, BODY_FONT, 7.5) < max_text_w:
                        line = test
                    else:
                        lines_out.append(line)
                        line = word
                if line:
                    lines_out.append(line)
                for li_idx, ln in enumerate(lines_out[:2]):
                    c.drawString(text_x, box_top_y - 28 - li_idx * 11, ln)
                c.setFillAlpha(1.0)
            else:
                # Title vertically centered
                c.setFont(HEADING_FONT, 10.5)
                c.drawString(text_x, box_bottom_y + box_h / 2 - 5, title)

            # --- Arrow pointing DOWN between boxes ---
            if i < len(steps) - 1:
                arrow_start_y = box_bottom_y
                arrow_end_y   = box_bottom_y - gap_h + 2
                mid = cx
                c.setStrokeColor(GRAY_MID)
                c.setFillColor(GRAY_MID)
                c.setLineWidth(1.5)
                c.line(mid, arrow_start_y, mid, arrow_end_y + 5)
                # Arrowhead pointing DOWN
                ap = c.beginPath()
                ap.moveTo(mid - 5, arrow_end_y + 5)
                ap.lineTo(mid + 5, arrow_end_y + 5)
                ap.lineTo(mid,     arrow_end_y - 1)
                ap.close()
                c.setLineWidth(0)
                c.drawPath(ap, fill=1, stroke=0)

class CalloutBox(Flowable):
    """Coloured callout / info box."""
    def __init__(self, text, width=None, bg=LIGHT_BLUE, border=MID_BLUE, label="ℹ NOTE"):
        super().__init__()
        self.text = text
        self.width = width or (PAGE_W - 2 * MARGIN)
        self.bg = bg
        self.border = border
        self.label = label
        self.height = 48

    def draw(self):
        c = self.canv
        c.setFillColor(self.bg)
        c.roundRect(0, 0, self.width, self.height, 5, fill=1, stroke=0)
        c.setFillColor(self.border)
        c.roundRect(0, 0, 4, self.height, 2, fill=1, stroke=0)
        c.setFont(HEADING_FONT, 8)
        c.setFillColor(self.border)
        c.drawString(12, self.height - 14, self.label)
        c.setFont(BODY_FONT, 8.5)
        c.setFillColor(GRAY_DARK)
        # Simple line wrap
        words = self.text.split()
        line, lines, max_w = "", [], self.width - 24
        for w in words:
            test = (line + " " + w).strip()
            if c.stringWidth(test, BODY_FONT, 8.5) < max_w:
                line = test
            else:
                lines.append(line)
                line = w
        if line:
            lines.append(line)
        for i, ln in enumerate(lines[:2]):
            c.drawString(12, self.height - 26 - i * 12, ln)

class ChecklistItem(Flowable):
    """Renders a checkbox list item with text wrapping."""
    def __init__(self, text, width=None, checked=False):
        super().__init__()
        self.text = text
        self._width = width or (PAGE_W - 2 * MARGIN)
        self.checked = checked
        # Use a Paragraph to measure wrapped height
        self._para_style = ParagraphStyle(
            "_ChkPara", fontName=BODY_FONT, fontSize=9.5, leading=14,
            textColor=GRAY_DARK, leftIndent=0, rightIndent=0
        )
        self._para = Paragraph(text, self._para_style)
        para_w = self._width - 20
        para_h = self._para.wrap(para_w, 1000)[1]
        self.height = max(18, para_h + 4)
        self.width = self._width

    def draw(self):
        c = self.canv
        # Checkbox square
        c.setStrokeColor(BLUE)
        c.setFillColor(WHITE)
        c.setLineWidth(1.2)
        c.rect(2, self.height - 14, 11, 11, fill=1, stroke=1)
        if self.checked:
            c.setStrokeColor(GREEN)
            c.setLineWidth(1.5)
            c.line(4, self.height - 8, 7, self.height - 11)
            c.line(7, self.height - 11, 12, self.height - 4)
        # Draw wrapped paragraph
        self._para.drawOn(c, 18, 0)

# -- Helper functions ---------------------------------------------------------

def hr(color=BORDER, thickness=0.5, spaceBefore=6, spaceAfter=6):
    return HRFlowable(width="100%", thickness=thickness, color=color,
                      spaceBefore=spaceBefore, spaceAfter=spaceAfter)

def p(text, style=None):
    return Paragraph(text, style or body_style)

def h2(text):
    return Paragraph(text, h2_style)

def h3(text):
    return Paragraph(text, h3_style)

def h4(text):
    return Paragraph(text, h4_style)

def bullet(text, sub=False):
    st = sub_bullet_style if sub else bullet_style
    return Paragraph(f"• {text}", st)

def sp(h=6):
    return Spacer(1, h)

def make_table(data, col_widths, header_bg=BLUE, alt_row=True, style_extras=None):
    """Create a styled table with dark header. Wraps string cells in Paragraphs."""
    available = PAGE_W - 2 * MARGIN
    # Scale col_widths to fit available
    total = sum(col_widths)
    col_widths = [c / total * available for c in col_widths]

    # Wrap plain string cells in Paragraph objects for proper wrapping
    wrapped = []
    for ri, row in enumerate(data):
        new_row = []
        for ci, cell in enumerate(row):
            if isinstance(cell, str):
                if ri == 0:
                    new_row.append(Paragraph(cell, tbl_hdr))
                else:
                    new_row.append(Paragraph(cell, tbl_cell_sm))
            else:
                new_row.append(cell)
        wrapped.append(new_row)

    table = Table(wrapped, colWidths=col_widths, repeatRows=1)
    base_style = [
        ("BACKGROUND",   (0, 0), (-1, 0),  header_bg),
        ("TEXTCOLOR",    (0, 0), (-1, 0),  WHITE),
        ("FONTNAME",     (0, 0), (-1, 0),  HEADING_FONT),
        ("FONTSIZE",     (0, 0), (-1, 0),  9),
        ("BOTTOMPADDING",(0, 0), (-1, 0),  7),
        ("TOPPADDING",   (0, 0), (-1, 0),  7),
        ("FONTNAME",     (0, 1), (-1, -1), BODY_FONT),
        ("FONTSIZE",     (0, 1), (-1, -1), 9),
        ("TOPPADDING",   (0, 1), (-1, -1), 5),
        ("BOTTOMPADDING",(0, 1), (-1, -1), 5),
        ("LEFTPADDING",  (0, 0), (-1, -1), 8),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ("ALIGN",        (0, 0), (-1, -1), "LEFT"),
        ("VALIGN",       (0, 0), (-1, -1), "MIDDLE"),
        ("GRID",         (0, 0), (-1, -1), 0.4, BORDER),
    ]
    if alt_row:
        for i in range(1, len(data)):
            if i % 2 == 0:
                base_style.append(("BACKGROUND", (0, i), (-1, i), GRAY_LIGHT))
    if style_extras:
        base_style.extend(style_extras)
    table.setStyle(TableStyle(base_style))
    return table

# -- Page template callbacks ---------------------------------------------------

def cover_page_cb(canvas, doc):
    """Cover page  -  full bleed dark header, no footer."""
    pass

def later_pages_cb(canvas, doc):
    """All pages after cover: header stripe + footer."""
    canvas.saveState()
    w, h = A4
    # Top header bar
    canvas.setFillColor(NAVY)
    canvas.rect(0, h - 28, w, 28, fill=1, stroke=0)
    canvas.setFillColor(WHITE)
    canvas.setFont(HEADING_FONT, 8)
    canvas.drawString(MARGIN, h - 17, "Rupyz AI Outreach Agent  -  Implementation Guide")
    canvas.setFont(BODY_FONT, 8)
    canvas.drawRightString(w - MARGIN, h - 17, "CONFIDENTIAL | June 2026")

    # Bottom footer bar
    canvas.setFillColor(GRAY_LIGHT)
    canvas.rect(0, 0, w, 30, fill=1, stroke=0)
    canvas.setFillColor(GRAY_MID)
    canvas.setFont(BODY_FONT, 7.5)
    canvas.drawString(MARGIN, 10, "Prepared for Akshay Gupta, Co-Founder, rupyz  |  rupyz.com")
    canvas.drawRightString(w - MARGIN, 10, f"Page {doc.page}")
    canvas.restoreState()

# -- Build story ---------------------------------------------------------------

def build_story():
    story = []

    # ════════════════════════════════════════════════════════════════════════
    # COVER PAGE
    # ════════════════════════════════════════════════════════════════════════
    story.append(Spacer(1, 3.8 * inch))

    cover_title_style = ParagraphStyle(
        "CoverTitle", fontName=HEADING_FONT, fontSize=32, leading=40,
        textColor=NAVY, alignment=TA_CENTER, spaceAfter=8
    )
    cover_sub_style = ParagraphStyle(
        "CoverSub", fontName=BODY_FONT, fontSize=15, leading=22,
        textColor=MID_BLUE, alignment=TA_CENTER, spaceAfter=4
    )
    cover_meta_style = ParagraphStyle(
        "CoverMeta", fontName=BODY_FONT, fontSize=10.5, leading=16,
        textColor=GRAY_MID, alignment=TA_CENTER, spaceAfter=3
    )
    cover_tag_style = ParagraphStyle(
        "CoverTag", fontName=HEADING_FONT, fontSize=11, leading=15,
        textColor=TEAL, alignment=TA_CENTER, spaceAfter=3
    )

    story.append(Paragraph("Rupyz AI Outreach Agent", cover_title_style))
    story.append(sp(6))
    story.append(Paragraph("End-to-End Automated Lead Generation System", cover_sub_style))
    story.append(sp(24))

    # Decorative divider
    story.append(HRFlowable(width="60%", thickness=2, color=MID_BLUE,
                             spaceBefore=0, spaceAfter=24, hAlign="CENTER"))

    story.append(Paragraph("IMPLEMENTATION GUIDE", cover_tag_style))
    story.append(sp(36))

    meta_data = [
        ["Prepared for", "Akshay Gupta, Co-Founder, rupyz"],
        ["Date", "June 2026"],
        ["Version", "1.0  -  Initial Release"],
        ["Classification", "Confidential"],
    ]
    meta_table = Table(meta_data, colWidths=[100, 250])
    meta_table.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (0, -1), HEADING_FONT),
        ("FONTNAME", (1, 0), (1, -1), BODY_FONT),
        ("FONTSIZE", (0, 0), (-1, -1), 10),
        ("TEXTCOLOR", (0, 0), (0, -1), GRAY_MID),
        ("TEXTCOLOR", (1, 0), (1, -1), GRAY_DARK),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("LINEBELOW", (0, 0), (-1, -2), 0.3, BORDER),
    ]))
    story.append(KeepTogether([meta_table]))

    story.append(sp(48))
    rupyz_badge = ParagraphStyle("RupyzBadge", fontName=HEADING_FONT, fontSize=11,
                                  textColor=WHITE, alignment=TA_CENTER)

    badge_data = [["rupyz  -  B2B SaaS for FMCG/CPG Brands in India"]]
    badge_tbl = Table(badge_data, colWidths=[PAGE_W - 2 * MARGIN])
    badge_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), NAVY),
        ("FONTNAME", (0, 0), (-1, -1), HEADING_FONT),
        ("FONTSIZE", (0, 0), (-1, -1), 11),
        ("TEXTCOLOR", (0, 0), (-1, -1), WHITE),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("TOPPADDING", (0, 0), (-1, -1), 10),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 10),
    ]))
    story.append(badge_tbl)
    story.append(sp(12))

    stats_data = [["85+ Brands", "6,500+ Distributors", "250,000+ Retailers", "$1.2M Seed Funded"]]
    stats_tbl = Table(stats_data, colWidths=[(PAGE_W - 2 * MARGIN) / 4] * 4)
    stats_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), LIGHT_BLUE),
        ("FONTNAME", (0, 0), (-1, -1), HEADING_FONT),
        ("FONTSIZE", (0, 0), (-1, -1), 9.5),
        ("TEXTCOLOR", (0, 0), (-1, -1), BLUE),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("TOPPADDING", (0, 0), (-1, -1), 7),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
        ("GRID", (0, 0), (-1, -1), 0.3, BORDER),
    ]))
    story.append(stats_tbl)

    story.append(PageBreak())

    # ════════════════════════════════════════════════════════════════════════
    # SECTION 1: EXECUTIVE SUMMARY
    # ════════════════════════════════════════════════════════════════════════
    story.append(SectionHeader("1", "Executive Summary",
                               "What this system does and why it matters"))
    story.append(sp(10))

    story.append(h3("Overview"))
    story.append(p(
        "The Rupyz AI Outreach Agent is a fully automated, multi-agent lead generation "
        "system purpose-built for rupyz's go-to-market motion. It identifies FMCG/CPG brands "
        "that match rupyz's ideal customer profile, enriches them with buying signals, scores "
        "and prioritises them, then executes personalised multi-channel outreach sequences  -  "
        "all without manual SDR effort. Human sales reps only engage when a lead is warm, "
        "qualified, and ready for a demo."
    ))
    story.append(sp(4))

    story.append(h3("Expected Outcomes"))
    outcomes = [
        ["Metric", "Conservative", "Target", "Stretch"],
        ["Leads discovered / week", "200", "350", "500+"],
        ["Leads qualified (score >60) / week", "40", "65", "80+"],
        ["Email open rate", "25%", "33%", "40%"],
        ["Email reply rate", "4%", "7%", "10%"],
        ["Demo bookings / month", "8", "18", "30+"],
        ["Demo-to-close rate", "15%", "25%", "35%"],
        ["Monthly qualified pipeline", "₹15L", "₹35L", "₹60L+"],
    ]
    extras = [
        ("TEXTCOLOR", (1, 1), (1, -1), GRAY_MID),
        ("TEXTCOLOR", (2, 1), (2, -1), MID_BLUE),
        ("FONTNAME", (2, 1), (2, -1), HEADING_FONT),
        ("TEXTCOLOR", (3, 1), (3, -1), GREEN),
    ]
    story.append(make_table(outcomes, [2.5, 1.3, 1.3, 1.3], style_extras=extras))
    story.append(sp(4))
    story.append(p("Benchmarks based on industry-standard B2B SaaS outreach performance for "
                   "mid-market Indian FMCG brands (50-500 CR turnover segment).", small_style))
    story.append(sp(8))

    story.append(h3("3-Phase Rollout Overview"))
    phases = [
        ["Phase", "Timeline", "Focus", "Key Milestone"],
        ["Phase 1  -  Foundation", "Weeks 1-4", "ICP extraction, first 200 discovery leads, message drafting", "ICP profile approved"],
        ["Phase 2  -  Email + LinkedIn", "Weeks 5-8", "Email sequences + LinkedIn connections for top 50 hot leads", "10-15 demo bookings"],
        ["Phase 3  -  Full Automation", "Weeks 9-12", "WhatsApp + Voice AI + auto-handoff + live dashboard", "30-50 qualified leads/month"],
    ]
    story.append(make_table(phases, [2, 1.3, 3.5, 2]))
    story.append(sp(8))

    tech_block = [h3("Key Technologies")]
    tech_items = [
        ("AI Engine", "OpenAI GPT-4o for ICP analysis, message personalisation, and reply classification"),
        ("Orchestration", "n8n (recommended) for workflow automation  -  self-hosted or cloud"),
        ("Lead Discovery", "SerpAPI + LinkedIn SERP for lookalike company discovery"),
        ("Enrichment", "Apollo.io / Hunter.io for verified contact emails"),
        ("Outreach", "Gmail API / Smartlead (email), PhantomBuster (LinkedIn), Gupshup/360Dialog (WhatsApp)"),
        ("Voice AI", "Retell AI / Bland AI for AI-driven outbound calls"),
        ("CRM", "HubSpot Free or Zoho CRM for pipeline tracking"),
    ]
    for tech, desc in tech_items:
        tech_block.append(p(f"<b>{tech}:</b> {desc}"))
    story.append(KeepTogether(tech_block))

    story.append(PageBreak())

    # ════════════════════════════════════════════════════════════════════════
    # SECTION 2: SYSTEM ARCHITECTURE
    # ════════════════════════════════════════════════════════════════════════
    story.append(SectionHeader("2", "System Architecture", "The 6-agent AI pipeline"))
    story.append(sp(10))

    story.append(h3("Agent Pipeline Overview"))
    story.append(p(
        "The system is composed of six specialised AI agents operating in sequence, "
        "supported by a reply classifier and automated human-handoff layer. Each agent "
        "has a defined input, processing logic, and output  -  enabling modular testing "
        "and incremental rollout."
    ))
    story.append(sp(8))

    story.append(PipelineBox())
    story.append(sp(10))

    story.append(CalloutBox(
        "Each agent in the pipeline can be paused, reviewed, and tuned independently. "
        "Start with Agents 1-4 in Phase 1, add Agents 5-6 in Phase 2, and activate "
        "the full handoff workflow in Phase 3.",
        label="KEY DESIGN PRINCIPLE"
    ))

    story.append(PageBreak())

    # ════════════════════════════════════════════════════════════════════════
    # SECTION 3: ICP & TARGET PERSONA
    # ════════════════════════════════════════════════════════════════════════
    story.append(SectionHeader("3", "ICP & Target Persona",
                               "Who to target and how to message them"))
    story.append(sp(10))

    story.append(h3("Ideal Company Profile (ICP)"))
    icp_data = [
        ["Dimension", "Ideal Target", "Disqualify If"],
        ["Industry", "FMCG, F&B, personal care, household, pharma OTC, agri-inputs, consumer electronics accessories", "Pure services, B2C DTC only, SaaS, manufacturing (no field sales)"],
        ["Revenue", "₹10 Cr - ₹500 Cr annual turnover", "< ₹5 Cr (too early) or > ₹1,000 Cr (enterprise sales cycle)"],
        ["Distribution", "Uses distributors + stockists + retailer network", "Direct-to-consumer only, no channel partners"],
        ["Field Sales", "Has field sales team (ASMs, SOs, TSIs)", "No field team, fully e-commerce native"],
        ["Geography", "Pan-India, Regional (North/West/South focus), Tier 1 + Tier 2", "International only, single-city micro-brand"],
        ["Tech Maturity", "Using Excel, WhatsApp groups, or basic ERP for order management", "Already on advanced field sales SaaS (competitor)"],
        ["Team Size", "20-500 employees, 5-100 person field team", "< 10 employees or > 2,000 (big enterprise)"],
    ]
    story.append(make_table(icp_data, [1.5, 3.2, 3.2],
                             style_extras=[("FONTSIZE", (0, 1), (-1, -1), 8.5)]))
    story.append(sp(10))

    story.append(h3("Target Categories"))
    cats_ok = [
        "FMCG  -  staples, snacks, beverages, dairy",
        "Food & Beverage  -  packaged foods, regional brands",
        "Personal Care  -  skincare, hair care, hygiene",
        "Household Products  -  cleaning, home care",
        "Pharma OTC  -  ayurveda, supplements, wellness",
        "Agri-Inputs  -  seeds, fertilisers, crop protection",
        "Consumer Electronics Accessories  -  cables, chargers, accessories",
    ]
    cats_avoid = [
        "Pure B2C DTC (no distributors)",
        "SaaS / IT / Services companies",
        "Luxury / premium fashion (different distribution model)",
        "Industrial B2B (steel, chemicals  -  different sales motion)",
        "Already on competitor platforms (DealerMate, Dista, etc.)",
    ]

    col1 = [[Paragraph("<b>Target Categories</b>", h4_style)]]
    col2 = [[Paragraph("<b>Categories to Avoid</b>", h4_style)]]
    for c in cats_ok:
        col1.append([bullet(c)])
    for c in cats_avoid:
        col2.append([bullet(c)])

    # Pad to equal length
    while len(col1) < len(col2): col1.append([sp(2)])
    while len(col2) < len(col1): col2.append([sp(2)])

    cat_data = [[Table(col1, colWidths=[(PAGE_W - 2*MARGIN)*0.48]),
                 Table(col2, colWidths=[(PAGE_W - 2*MARGIN)*0.48])]]
    cat_tbl = Table(cat_data, colWidths=[(PAGE_W - 2*MARGIN)*0.50,
                                          (PAGE_W - 2*MARGIN)*0.50])
    cat_tbl.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
    ]))
    story.append(cat_tbl)
    story.append(sp(10))

    story.append(h3("Geographic Priority"))
    geo_data = [
        ["Priority", "Cities / Regions", "Rationale"],
        ["Tier 1  -  Primary", "Mumbai, Delhi NCR, Bengaluru, Chennai, Hyderabad, Ahmedabad, Kolkata, Pune", "Highest density of FMCG HQs and regional offices"],
        ["Tier 2  -  High Value", "Surat, Jaipur, Lucknow, Chandigarh, Indore, Coimbatore, Nagpur, Kochi, Bhubaneswar", "Strong regional brands, lower competition, faster sales cycles"],
        ["Tier 2  -  Emerging", "Patna, Raipur, Guwahati, Visakhapatnam, Varanasi, Agra, Jodhpur", "Underserved market, high distribution complexity pain"],
    ]
    story.append(make_table(geo_data, [1.6, 3.4, 2.8]))
    story.append(sp(10))

    story.append(h3("Buyer Personas"))
    personas = [
        ["#", "Job Title", "Primary Pain Points", "Messaging Hook"],
        ["P1", "National Sales Manager / VP Sales",
         "No visibility on field activity; distributors not reporting; manual beat plans",
         "\"Get real-time visibility on every SO, every visit, every order  -  without chasing Excel sheets.\""],
        ["P2", "Founder / Co-Founder (SMB brand)",
         "Managing distributors on WhatsApp groups; orders mismanaged; no data on retailer coverage",
         "\"85 FMCG brands like yours replaced WhatsApp distribution chaos with rupyz in < 2 weeks.\""],
        ["P3", "Head of Distribution / Trade Marketing",
         "Scheme leakage, secondary data gaps, distributor claims disputes",
         "\"Track scheme utilisation and secondary sell-through in real time  -  no more claim disputes.\""],
        ["P4", "CFO / Finance Head",
         "Manual invoicing, delayed Tally reconciliation, distributor outstanding management",
         "\"Auto-sync every distributor order to Tally. Zero manual entries, zero month-end chaos.\""],
        ["P5", "IT / Digital Transformation Head",
         "Evaluating field sales tools; need API integrations; data security concerns",
         "\"Rupyz integrates with Tally, SAP lite, and WhatsApp Business API out of the box. No custom dev.\""],
    ]
    story.append(make_table(personas, [0.3, 1.6, 2.8, 3.2],
                             style_extras=[("FONTSIZE", (0, 1), (-1, -1), 8.5),
                                           ("FONTNAME", (2, 1), (2, -1), BODY_FONT),
                                           ("FONTNAME", (3, 1), (3, -1), BODY_FONT)]))

    story.append(PageBreak())

    # ════════════════════════════════════════════════════════════════════════
    # SECTION 4: LEAD SCORING SYSTEM
    # ════════════════════════════════════════════════════════════════════════
    story.append(SectionHeader("4", "Lead Scoring System",
                               "Quantified prioritisation across 4 dimensions"))
    story.append(sp(10))

    story.append(p(
        "Every lead receives a composite score from 0-100 across four equally-weighted "
        "dimensions. Hot leads (80+) receive immediate personalised outreach; warm leads "
        "(60-79) enter the standard 21-day sequence; cold leads (40-59) are added to a "
        "90-day nurture track; leads scoring below 40 are disqualified."
    ))
    story.append(sp(8))

    scoring_data = [
        ["Dimension", "Weight", "Signal", "Score Criteria"],
        ["Fit Score", "0-25",
         "Industry category, distribution model, company size",
         "25: Perfect match (FMCG + distributor + 20-500 employees)\n"
         "18: Good match (F&B/personal care, indirect distribution)\n"
         "10: Partial match (adjacent category, unclear distribution)\n"
         "0-5: Poor fit (wrong industry or too small/large)"],
        ["Pain Score", "0-25",
         "WhatsApp order groups, Excel tracking, manual invoicing, distributor chaos signals",
         "25: Active pain signals (job posts for \"distributor exec\", WhatsApp mentions)\n"
         "18: Likely pain (no tech stack visible, traditional brand)\n"
         "10: Moderate (some tech but distribution gaps)\n"
         "0-5: Low pain (already has tool or too tech-advanced)"],
        ["Reachability Score", "0-25",
         "LinkedIn presence, verified email, phone availability, website quality",
         "25: Decision-maker on LinkedIn + verified email + phone\n"
         "18: LinkedIn present + email found\n"
         "10: Email only, no LinkedIn\n"
         "0-5: No contact found, low web presence"],
        ["Timing Score", "0-25",
         "Recent funding, expansion news, hiring signals, new product launches",
         "25: Funding announced OR hiring sales team OR new SKU launch\n"
         "18: Geographic expansion news OR distributor conference\n"
         "10: General growth signals (revenue news, awards)\n"
         "0-5: No recent signals"],
    ]
    story.append(make_table(scoring_data, [1.8, 0.8, 2.2, 3.0],
                             style_extras=[("FONTSIZE", (0, 1), (-1, -1), 8.5),
                                           ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    story.append(sp(10))

    story.append(h3("Lead Tier Classification"))
    tier_data = [
        ["Tier", "Score Range", "Action", "SLA"],
        ["HOT", "80-100", "Immediate personalised outreach  -  priority sequence, human review before send", "Same day"],
        ["WARM", "60-79", "Standard 21-day automated sequence  -  email > LinkedIn > WhatsApp", "Within 48 hours"],
        ["COLD", "40-59", "90-day nurture track  -  monthly touch, content-driven", "Within 1 week"],
        ["DISQUALIFY", "< 40", "Remove from active pipeline  -  archive for future re-scoring", "Archived"],
    ]
    extras = [
        ("BACKGROUND", (0, 1), (-1, 1), HexColor("#FEF3C7")),
        ("BACKGROUND", (0, 2), (-1, 2), HexColor("#EFF6FF")),
        ("BACKGROUND", (0, 3), (-1, 3), GRAY_LIGHT),
        ("BACKGROUND", (0, 4), (-1, 4), HexColor("#FEE2E2")),
        ("TEXTCOLOR", (0, 1), (0, 1), ORANGE),
        ("TEXTCOLOR", (0, 2), (0, 2), MID_BLUE),
        ("TEXTCOLOR", (0, 3), (0, 3), GRAY_MID),
        ("FONTNAME", (0, 1), (0, -1), HEADING_FONT),
    ]
    story.append(make_table(tier_data, [1.4, 1.2, 3.8, 1.4], alt_row=False, style_extras=extras))
    story.append(sp(8))

    story.append(CalloutBox(
        "Score thresholds should be recalibrated after the first 200 leads are processed. "
        "If the hot/warm conversion rate is below 15%, tighten fit criteria. "
        "If discovery volume is too low, widen category matching rules.",
        label="CALIBRATION NOTE", bg=HexColor("#FEF9EE"), border=ORANGE
    ))

    story.append(PageBreak())

    # ════════════════════════════════════════════════════════════════════════
    # SECTION 5: OUTREACH SEQUENCES
    # ════════════════════════════════════════════════════════════════════════
    story.append(SectionHeader("5", "Outreach Sequences",
                               "21-day multi-channel engagement calendar"))
    story.append(sp(10))

    story.append(h3("21-Day Sequence Calendar"))
    seq_data = [
        ["Day", "Channel", "Action", "Applies To"],
        ["Day 1",   "Email",     "Cold outreach  -  value proposition intro",         "All qualified leads"],
        ["Day 3",   "LinkedIn",  "Connection request with personalised note",        "All leads with LinkedIn"],
        ["Day 5",   "LinkedIn",  "Follow-up DM if connected (reference email)",      "Accepted connections"],
        ["Day 7",   "WhatsApp",  "Warm message via Business API",                    "Hot/Warm + opted-in only"],
        ["Day 10",  "Voice",     "AI voice call  -  brief intro + booking ask",        "Hot leads only"],
        ["Day 14",  "Email",     "Follow-up #2 or breakup email",                   "No reply leads"],
        ["Day 21",  "Email",     "Final nurture  -  case study / ROI content",         "Still-engaged leads"],
    ]
    story.append(make_table(seq_data, [0.7, 1.1, 3.4, 2.5]))
    story.append(sp(10))

    # Example messages
    story.append(h3("Example Messages"))

    # Email Day 1
    story.append(h4("Day 1  -  Cold Email"))
    email1 = [
        ["Subject: How {{Brand_Name}} brands reduced distributor chaos by 60%"],
        ["Hi {{First_Name}},"],
        [""],
        ["I noticed {{Company_Name}} distributes {{Product_Category}} across {{Region}}  -  managing {{Distributor_Count}} distributors with a field team doing weekly beats."],
        [""],
        ["Most brands at your scale are managing secondary orders over WhatsApp and chasing Excel reports from ASMs. Sound familiar?"],
        [""],
        ["Rupyz helps FMCG brands like yours:"],
        ["  • Replace WhatsApp order groups with a B2B storefront for distributors"],
        ["  • Track every field visit, beat plan, and outlet in real time"],
        ["  • Auto-sync orders to Tally  -  zero manual entries"],
        [""],
        ["We're already working with 85+ brands including brands in {{Industry_Vertical}}."],
        [""],
        ["Worth a 20-minute call to see if we can add similar value for {{Company_Name}}?"],
        [""],
        ["[Book a slot -> calendly.com/rupyz/demo]"],
        [""],
        ["Best,\n{{Sender_Name}}\nrupyz | rupyz.com"],
    ]
    email_tbl = Table([[Paragraph(row[0], code_style)] for row in email1],
                      colWidths=[PAGE_W - 2 * MARGIN])
    email_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), HexColor("#F8FAFC")),
        ("LEFTPADDING", (0, 0), (-1, -1), 10),
        ("RIGHTPADDING", (0, 0), (-1, -1), 10),
        ("TOPPADDING", (0, 0), (-1, -1), 1),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
        ("LINEABOVE", (0, 0), (-1, 0), 1, BORDER),
        ("LINEBELOW", (0, -1), (-1, -1), 1, BORDER),
        ("LINEBEFORE", (0, 0), (0, -1), 3, MID_BLUE),
    ]))
    story.append(email_tbl)
    story.append(sp(8))

    # LinkedIn Day 3
    story.append(h4("Day 3  -  LinkedIn Connection Request"))
    li1 = (
        "Hi {{First_Name}}, I work with FMCG/CPG brands helping them streamline "
        "distributor management and field sales  -  came across {{Company_Name}} and thought "
        "there might be synergies. Would love to connect!"
    )
    story.append(p(li1, code_style))
    story.append(sp(4))

    story.append(h4("Day 5  -  LinkedIn Follow-Up DM (if connected)"))
    li2 = (
        "Thanks for connecting, {{First_Name}}! I sent you an email a couple of days ago "
        "about how rupyz helps brands like {{Company_Name}} replace WhatsApp distribution "
        "chaos with an automated B2B ordering system. Did it land in your inbox? Happy to "
        "share a 2-min product walkthrough if useful."
    )
    story.append(p(li2, code_style))
    story.append(sp(8))

    # WhatsApp
    story.append(h4("Day 7  -  WhatsApp (Hot/Warm leads, opted-in only)"))
    wa_data = [
        ["WhatsApp Template Message (must be pre-approved via Business API)"],
        ["Hi {{First_Name}}, this is {{Sender_Name}} from rupyz. "],
        [""],
        ["Quick question  -  is {{Company_Name}} currently managing distributor orders over WhatsApp or Excel?"],
        [""],
        ["If yes, we might be able to save your team 10+ hours/week. I shared more detail over email  -  did you get a chance to check?"],
        [""],
        ["Happy to send a 2-min video walkthrough if helpful. Just reply YES and I'll send it right away."],
    ]
    wa_tbl = Table([[Paragraph(r[0], code_style)] for r in wa_data],
                   colWidths=[PAGE_W - 2 * MARGIN])
    wa_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), HexColor("#F0FDF4")),
        ("LEFTPADDING", (0, 0), (-1, -1), 10),
        ("RIGHTPADDING", (0, 0), (-1, -1), 10),
        ("TOPPADDING", (0, 0), (-1, -1), 1),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
        ("LINEABOVE", (0, 0), (-1, 0), 1, BORDER),
        ("LINEBELOW", (0, -1), (-1, -1), 1, BORDER),
        ("LINEBEFORE", (0, 0), (0, -1), 3, GREEN),
    ]))
    story.append(wa_tbl)
    story.append(sp(8))

    # Voice
    story.append(h4("Day 10  -  AI Voice Call Script (Retell AI / Bland AI)"))
    voice_lines = [
        "AGENT: \"Hi, am I speaking with {{First_Name}}?\"",
        "       [CONFIRM]",
        "AGENT: \"Great! This is [AI Name] calling on behalf of rupyz  -  we help FMCG brands",
        "        digitise their distributor and field sales operations.\"",
        "       \"I noticed {{Company_Name}} is distributing {{Product_Category}} and wanted",
        "        to check if managing secondary orders and field reporting is a current challenge.\"",
        "       [LISTEN  -  if yes, continue; if no, offer email info]",
        "AGENT: \"We've helped brands similar to yours cut manual reporting by 70% and get",
        "        real-time visibility on every distributor. Would you be open to a 20-minute",
        "        product walkthrough with our team this week?\"",
        "       [IF YES -> Book demo via calendar link]",
        "       [IF NO  -> Offer to send case study, set 30-day follow-up]",
    ]
    voice_tbl = Table([[Paragraph(ln, code_style)] for ln in voice_lines],
                      colWidths=[PAGE_W - 2 * MARGIN])
    voice_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), HexColor("#FDF4FF")),
        ("LEFTPADDING", (0, 0), (-1, -1), 10),
        ("RIGHTPADDING", (0, 0), (-1, -1), 10),
        ("TOPPADDING", (0, 0), (-1, -1), 1),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
        ("LINEABOVE", (0, 0), (-1, 0), 1, BORDER),
        ("LINEBELOW", (0, -1), (-1, -1), 1, BORDER),
        ("LINEBEFORE", (0, 0), (0, -1), 3, HexColor("#7C3AED")),
    ]))
    story.append(voice_tbl)
    story.append(sp(8))

    # Breakup email
    story.append(h4("Day 14  -  Breakup / Follow-Up Email #2"))
    breakup = [
        ["Subject: Should I close your file, {{First_Name}}?"],
        [""],
        ["Hi {{First_Name}},"],
        [""],
        ["I've reached out a couple of times  -  happy to take the hint if the timing isn't right. :)"],
        [""],
        ["Before I do, one question: is managing distributor orders and field sales reporting currently a priority for {{Company_Name}}?"],
        [""],
        ["If yes -> 20 minutes with our team could change how you run distribution."],
        ["If not yet -> I'll circle back in 60 days when it might be more relevant."],
        [""],
        ["Either way, no hard feelings. Just let me know!"],
        [""],
        ["-> Book a slot: calendly.com/rupyz/demo"],
        [""],
        ["{{Sender_Name}} | rupyz"],
    ]
    breakup_tbl = Table([[Paragraph(r[0], code_style)] for r in breakup],
                        colWidths=[PAGE_W - 2 * MARGIN])
    breakup_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), HexColor("#F8FAFC")),
        ("LEFTPADDING", (0, 0), (-1, -1), 10),
        ("RIGHTPADDING", (0, 0), (-1, -1), 10),
        ("TOPPADDING", (0, 0), (-1, -1), 1),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
        ("LINEABOVE", (0, 0), (-1, 0), 1, BORDER),
        ("LINEBELOW", (0, -1), (-1, -1), 1, BORDER),
        ("LINEBEFORE", (0, 0), (0, -1), 3, ORANGE),
    ]))
    story.append(breakup_tbl)

    story.append(PageBreak())

    # ════════════════════════════════════════════════════════════════════════
    # SECTION 6: TECH STACK & INTEGRATIONS
    # ════════════════════════════════════════════════════════════════════════
    story.append(SectionHeader("6", "Tech Stack & Integrations",
                               "Recommended tools with costs and alternatives"))
    story.append(sp(10))

    story.append(p(
        "All tools listed are evaluated for India-readiness, API accessibility, and "
        "cost-effectiveness for a team of 2-5 operators. Costs are estimated monthly "
        "at operational scale (post-Phase 1). Free tiers noted where available."
    ))
    story.append(sp(6))

    stack_data = [
        ["Component", "Tool (Recommended)", "Alternatives", "Purpose", "Est. Cost/Mo"],
        ["Orchestration", "n8n (self-hosted)", "LangGraph, Make.com", "Workflow automation, agent coordination", "Free (self-hosted) / $20+ cloud"],
        ["AI Engine", "OpenAI GPT-4o", "Claude 3.5, Gemini 1.5", "ICP analysis, personalization, reply classification", "~$50-150"],
        ["Lead Discovery", "SerpAPI", "Bright Data, ScaleSerp", "Google SERP + LinkedIn SERP for lookalike companies", "~$50/mo (1k queries)"],
        ["Email Enrichment", "Apollo.io", "Hunter.io, Clearbit", "Find verified decision-maker emails + phone", "$49-$99/mo"],
        ["Email Sending", "Smartlead", "Instantly, Gmail API", "Warm inboxes + automated email sequences", "$39-$79/mo"],
        ["LinkedIn Outreach", "PhantomBuster", "Dux-Soup, Expandi", "Semi-automated connection requests + DMs", "$56-$139/mo"],
        ["WhatsApp", "360Dialog", "Twilio, Gupshup", "WhatsApp Business API (India-optimised)", "₹5,000-₹15,000/mo"],
        ["Voice AI", "Retell AI", "Bland AI, ElevenLabs", "Outbound AI voice calls with booking capability", "$50-$200/mo"],
        ["CRM", "HubSpot Free", "Zoho CRM, Pipedrive", "Lead tracking, pipeline visibility, deal management", "Free / $20+/mo"],
        ["Notifications", "Slack webhook", "MS Teams, Telegram bot", "Human handoff alerts, positive reply routing", "Free"],
        ["Data Storage", "Airtable", "Google Sheets, PostgreSQL", "Lead database, enrichment store, scoring logs", "Free / $10-20/mo"],
    ]
    story.append(make_table(stack_data, [1.5, 1.4, 1.4, 2.3, 1.5],
                             style_extras=[("FONTSIZE", (0, 0), (-1, -1), 8.5),
                                           ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    story.append(sp(8))

    story.append(h3("Estimated Total Monthly Cost"))
    cost_data = [
        ["Tier", "Monthly Spend", "What's Included"],
        ["Starter (Phase 1-2)", "₹12,000 - ₹20,000", "n8n self-hosted + OpenAI + SerpAPI + Apollo (free tier) + Gmail API"],
        ["Standard (Phase 3)", "₹25,000 - ₹45,000", "All above + Smartlead + PhantomBuster + 360Dialog WhatsApp"],
        ["Full Scale", "₹50,000 - ₹80,000", "All tools at operational limits + Retell AI voice + HubSpot paid + dedicated Airtable"],
    ]
    extras_cost = [
        ("BACKGROUND", (0, 1), (-1, 1), HexColor("#F0FDF4")),
        ("BACKGROUND", (0, 2), (-1, 2), HexColor("#EFF6FF")),
        ("BACKGROUND", (0, 3), (-1, 3), HexColor("#FEF3C7")),
        ("FONTNAME", (0, 1), (0, -1), HEADING_FONT),
    ]
    story.append(make_table(cost_data, [1.6, 1.8, 4.5], alt_row=False, style_extras=extras_cost))
    story.append(sp(6))
    story.append(CalloutBox(
        "All costs above are estimates as of June 2026 and subject to change. "
        "WhatsApp Business API pricing depends on conversation volume (utility vs. marketing). "
        "Recommend starting with free tiers in Phase 1 to validate ROI before scaling spend.",
        label="PRICING NOTE", bg=HexColor("#FEF9EE"), border=ORANGE
    ))

    story.append(PageBreak())

    # ════════════════════════════════════════════════════════════════════════
    # SECTION 7: PHASE ROLLOUT PLAN
    # ════════════════════════════════════════════════════════════════════════
    story.append(SectionHeader("7", "Phase Rollout Plan",
                               "12-week implementation roadmap"))
    story.append(sp(10))

    phases_detail = [
        {
            "phase": "Phase 1  -  Foundation",
            "timeline": "Weeks 1-4",
            "goal": "Validate ICP, first 200 leads, approve messages",
            "color": BLUE,
            "tasks": [
                "Export existing 85+ client list to structured CSV (company, category, size, region)",
                "Deploy n8n instance (cloud recommended for Phase 1)",
                "Configure OpenAI API key and ICP extraction workflow",
                "Run ICP Extractor on client list -> generate ICP profile document",
                "Sales team review and validation session (1 hour)",
                "Run first 200-company discovery via SerpAPI + LinkedIn SERP",
                "Manual review of scoring model with sales team",
                "Draft first set of personalised email + LinkedIn messages",
                "Approve message copy with Akshay / sales lead",
                "Set up HubSpot Free CRM + Slack channel for handoffs",
            ],
            "milestone": "ICP profile approved + first 200 enriched leads in database",
            "kpis": ["200 companies discovered", "Top 50 hot leads identified", "Message copy approved"],
        },
        {
            "phase": "Phase 2  -  Email + LinkedIn",
            "timeline": "Weeks 5-8",
            "goal": "Launch email + LinkedIn sequences, target 10-15 demo bookings",
            "color": TEAL,
            "tasks": [
                "Set up Smartlead / Gmail API email sending infrastructure (warm inboxes)",
                "Launch email sequences for top 50 hot leads",
                "Start LinkedIn connection campaign via PhantomBuster (20-30 connections/day)",
                "Monitor open rates, reply rates, and connection acceptance rates daily",
                "Run reply classifier on all replies (positive/neutral/negative)",
                "Route positive replies to Slack -> manual booking",
                "Tune personalisation based on which messages get best response",
                "Scale to 100 active leads by Week 7",
                "Review scoring model  -  recalibrate based on actual conversion data",
                "Set up weekly review meeting (30 min) to assess funnel health",
            ],
            "milestone": "10-15 demo bookings generated from first batch",
            "kpis": ["50 leads in active sequence", "30%+ email open rate", "5%+ reply rate"],
        },
        {
            "phase": "Phase 3  -  Full Automation",
            "timeline": "Weeks 9-12",
            "goal": "All channels live, 30-50 qualified leads/month, full dashboard",
            "color": GREEN,
            "tasks": [
                "Integrate 360Dialog WhatsApp Business API (get WABA approval  -  allow 2 weeks)",
                "Deploy Retell AI / Bland AI voice agent with booking workflow",
                "Automate positive-reply -> CRM task -> Slack alert -> demo booking flow",
                "Build pipeline dashboard in Airtable / HubSpot (weekly review metrics)",
                "Scale discovery to 500 companies/week",
                "Run full 21-day sequences across all channels for hot/warm leads",
                "Implement A/B testing on subject lines and message hooks",
                "Set up monthly re-scoring of cold leads",
                "Train sales reps on handoff protocol and demo prep with AI context",
                "Document standard operating procedures for ongoing operation",
            ],
            "milestone": "30-50 qualified leads/month with full pipeline visibility",
            "kpis": ["500 leads/week discovered", "30-50 qualified leads/month", "₹35L+ monthly pipeline"],
        },
    ]

    for ph in phases_detail:
        # Phase header
        ph_hdr_data = [[Paragraph(ph["phase"], h2_style),
                        Paragraph(ph["timeline"], ParagraphStyle("PhTime", fontName=HEADING_FONT,
                                   fontSize=11, textColor=ph["color"], alignment=TA_RIGHT))]]
        ph_hdr_tbl = Table(ph_hdr_data, colWidths=[(PAGE_W-2*MARGIN)*0.65, (PAGE_W-2*MARGIN)*0.35])
        ph_hdr_tbl.setStyle(TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("TOPPADDING", (0, 0), (-1, -1), 0),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("LINEBELOW", (0, 0), (-1, -1), 1.5, ph["color"]),
        ]))
        story.append(ph_hdr_tbl)
        story.append(sp(4))
        story.append(p(f"<b>Goal:</b> {ph['goal']}"))
        story.append(sp(2))

        for task in ph["tasks"]:
            story.append(bullet(task))
        story.append(sp(4))

        # KPIs + Milestone
        kpi_str = " &nbsp;|&nbsp; ".join(ph["kpis"])
        milestone_data = [
            [Paragraph(f"<b>Milestone:</b> {ph['milestone']}", tbl_cell),
             Paragraph(f"<b>KPIs:</b> {kpi_str}", tbl_cell)]
        ]
        ms_tbl = Table(milestone_data, colWidths=[(PAGE_W-2*MARGIN)*0.52, (PAGE_W-2*MARGIN)*0.48])
        ms_tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), LIGHT_BLUE),
            ("LEFTPADDING", (0, 0), (-1, -1), 8),
            ("RIGHTPADDING", (0, 0), (-1, -1), 8),
            ("TOPPADDING", (0, 0), (-1, -1), 6),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ("FONTSIZE", (0, 0), (-1, -1), 8.5),
            ("GRID", (0, 0), (-1, -1), 0.3, BORDER),
        ]))
        story.append(ms_tbl)
        story.append(sp(12))

    story.append(PageBreak())

    # ════════════════════════════════════════════════════════════════════════
    # SECTION 8: COMPLIANCE & BEST PRACTICES
    # ════════════════════════════════════════════════════════════════════════
    story.append(SectionHeader("8", "Compliance & Best Practices",
                               "India data privacy, channel limits, and legal requirements"))
    story.append(sp(10))

    compliance_items = [
        ("Email  -  DPDP Act Compliance", [
            "Include a clear unsubscribe link in every email (one-click opt-out)",
            "Do not email personal addresses  -  only business/professional emails",
            "Honour India's Digital Personal Data Protection (DPDP) Act 2023  -  process data for legitimate business purpose only",
            "Store explicit consent records if sending marketing (vs. transactional) communications",
            "Delete personal data on request within 30 days",
        ]),
        ("WhatsApp  -  Business API Rules", [
            "Only message contacts who have explicitly opted in via WABA consent flow",
            "All outbound templates must be pre-approved by Meta before use",
            "Do not send promotional messages without opt-in  -  this can get your WABA banned",
            "Use 360Dialog or Gupshup (India-compliant BSPs) for reliable template approval",
            "Maintain a message frequency cap  -  max 1 message per 48 hours per contact",
        ]),
        ("LinkedIn  -  Connection & Messaging Limits", [
            "Do not send more than 20-30 connection requests per day per account",
            "Avoid generic mass messages  -  personalise every note to avoid spam flags",
            "Do not use LinkedIn scraping tools that violate LinkedIn ToS",
            "PhantomBuster operates in compliant semi-automated mode  -  configure with daily limits",
            "Monitor account health weekly  -  reduce send rate if warnings appear",
        ]),
        ("Voice AI  -  DND & Call Hours", [
            "Only call during business hours: 9 AM - 6 PM IST, Monday-Saturday",
            "Check India's DND (Do Not Disturb) registry before calling consumer numbers",
            "Always identify the caller as AI at the start of the call (required by TRAI regulations)",
            "Provide an option to be removed from call list within the first 30 seconds",
            "Log all call outcomes for compliance records",
        ]),
    ]

    for title, items in compliance_items:
        story.append(h3(title))
        for item in items:
            story.append(bullet(item))
        story.append(sp(4))

    story.append(PageBreak())

    # ════════════════════════════════════════════════════════════════════════
    # SECTION 9: SUCCESS METRICS
    # ════════════════════════════════════════════════════════════════════════
    story.append(SectionHeader("9", "Success Metrics",
                               "KPI dashboard and performance benchmarks"))
    story.append(sp(10))

    story.append(p(
        "Track these metrics weekly in the pipeline dashboard. Review with the sales team "
        "every Monday. Adjust discovery parameters, scoring thresholds, or message copy "
        "if any metric falls below the Conservative target for two consecutive weeks."
    ))
    story.append(sp(8))

    kpi_data = [
        ["KPI", "Measurement Frequency", "Conservative", "Target", "Stretch"],
        ["Leads discovered / week", "Weekly", "200", "350", "500+"],
        ["Leads qualified (score >60) / week", "Weekly", "40", "65", "80+"],
        ["Email open rate", "Per campaign", "25%", "33%", "40%"],
        ["Email reply rate", "Per campaign", "4%", "7%", "10%"],
        ["LinkedIn connection acceptance rate", "Weekly", "20%", "30%", "40%"],
        ["LinkedIn DM reply rate", "Weekly", "5%", "10%", "15%"],
        ["WhatsApp response rate", "Per blast", "15%", "25%", "35%"],
        ["Voice call pick-up rate", "Per batch", "20%", "35%", "50%"],
        ["Demo bookings / month", "Monthly", "8", "18", "30+"],
        ["Demo-to-close rate", "Monthly", "15%", "25%", "35%"],
        ["Monthly pipeline value generated", "Monthly", "₹15L", "₹35L", "₹60L+"],
        ["Cost per demo booked", "Monthly", "₹5,000", "₹2,500", "₹1,500"],
    ]
    extras_kpi = [
        ("TEXTCOLOR", (2, 1), (2, -1), GRAY_MID),
        ("TEXTCOLOR", (3, 1), (3, -1), MID_BLUE),
        ("FONTNAME", (3, 1), (3, -1), HEADING_FONT),
        ("TEXTCOLOR", (4, 1), (4, -1), GREEN),
        ("FONTNAME", (4, 1), (4, -1), HEADING_FONT),
    ]
    story.append(make_table(kpi_data, [2.5, 1.5, 1.2, 1.2, 1.2],
                             style_extras=extras_kpi))
    story.append(sp(8))

    story.append(h3("Monthly Pipeline Target"))
    story.append(p(
        "Set your monthly pipeline target based on your current average deal size and "
        "sales cycle. Placeholder: <b>₹[X] Lakhs per month</b>. "
        "To calculate: Target Closed Deals/Month × Average Contract Value (ACV). "
        "Example: 5 deals × ₹7L ACV = ₹35L/month pipeline target."
    ))

    story.append(PageBreak())

    # ════════════════════════════════════════════════════════════════════════
    # SECTION 10: QUICK START CHECKLIST
    # ════════════════════════════════════════════════════════════════════════
    story.append(SectionHeader("10", "Quick Start Checklist",
                               "Step-by-step guide to go live"))
    story.append(sp(10))

    story.append(p(
        "Complete these steps in order. Estimated time to complete Phase 1 setup: "
        "3-5 working days for a technical co-founder or developer. "
        "Tick each box as you complete it."
    ))
    story.append(sp(10))

    checklist_phases = [
        ("Phase 1  -  Foundation Setup (Days 1-5)", [
            "Export existing client list to CSV (columns: company_name, industry, city, revenue_range, distributor_count, contact_name, contact_title, email, linkedin_url)",
            "Set up n8n instance  -  cloud (n8n.cloud) recommended for quick start, or self-hosted on a VPS",
            "Configure API keys: OpenAI API key, SerpAPI key, Apollo.io API key, SMTP credentials",
            "Connect CRM  -  HubSpot Free (free for up to 1M contacts) or Zoho CRM",
            "Connect Slack workspace and create #rupyz-hot-leads channel for handoff alerts",
            "Run ICP Extractor workflow on client list CSV  -  review output ICP profile document",
            "Schedule 1-hour ICP validation session with sales team (Dhaval + Akshay)",
            "Configure LinkedIn account for outreach (use a secondary / SDR account)",
            "Set up WhatsApp Business API via 360Dialog  -  allow 5-7 days for Meta approval",
        ]),
        ("Phase 2  -  First Batch (Days 6-10)", [
            "Run first discovery batch  -  200 companies via SerpAPI + LinkedIn SERP",
            "Review enriched leads and scoring results  -  manual spot-check of top 20 leads",
            "Approve first set of personalised email messages with team",
            "Set up Smartlead account  -  configure sending domain, warm-up schedule",
            "Launch Phase 1 email sequence for top 50 hot leads",
            "Monitor deliverability and open rates for first 48 hours",
            "Set up weekly review meeting (every Monday, 30 min) to monitor pipeline metrics",
        ]),
        ("Phase 3  -  Full Launch (Weeks 3-4)", [
            "Launch LinkedIn connection campaign via PhantomBuster (25 connections/day)",
            "Activate WhatsApp sequences for opted-in warm/hot leads once WABA approved",
            "Deploy Retell AI / Bland AI voice agent for hot leads (Day 10 of sequence)",
            "Build pipeline dashboard in Airtable or HubSpot  -  share link with team",
            "Scale discovery to 200+ companies/week",
            "Review and tune scoring model based on first 200 leads' actual response data",
            "Document all workflows and SOPs for ongoing operation by the team",
        ]),
    ]

    for phase_title, items in checklist_phases:
        story.append(h3(phase_title))
        story.append(sp(4))
        for item in items:
            story.append(ChecklistItem(item))
            story.append(sp(2))
        story.append(sp(8))

    story.append(sp(12))
    story.append(hr(BORDER, thickness=1))
    story.append(sp(8))

    closing_style = ParagraphStyle("Closing", fontName=HEADING_FONT, fontSize=11,
                                    textColor=NAVY, alignment=TA_CENTER, spaceAfter=4)
    story.append(Paragraph("Ready to build? Start with Step 1 today.", closing_style))
    story.append(sp(4))
    story.append(p("Questions or implementation support: reach out to the rupyz team or "
                   "your technical advisor. This guide is designed to be self-sufficient  -  "
                   "each section maps directly to a build sprint.", normal_style))
    story.append(sp(16))

    footer_data = [["rupyz.com", "B2B SaaS for FMCG/CPG Brands", "Prepared June 2026"]]
    footer_tbl = Table(footer_data, colWidths=[(PAGE_W - 2*MARGIN)/3]*3)
    footer_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), NAVY),
        ("TEXTCOLOR", (0, 0), (-1, -1), WHITE),
        ("FONTNAME", (0, 0), (-1, -1), BODY_FONT),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("ALIGN", (0, 0), (0, 0), "LEFT"),
        ("ALIGN", (1, 0), (1, 0), "CENTER"),
        ("ALIGN", (2, 0), (2, 0), "RIGHT"),
        ("TOPPADDING", (0, 0), (-1, -1), 8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
        ("LEFTPADDING", (0, 0), (-1, -1), 10),
        ("RIGHTPADDING", (0, 0), (-1, -1), 10),
    ]))
    story.append(footer_tbl)

    return story


# -- Main ----------------------------------------------------------------------

def main():
    output_path = "/home/user/workspace/rupyz_agent/Rupyz_AI_Outreach_Agent_Guide.pdf"
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)

    doc = SimpleDocTemplate(
        output_path,
        pagesize=A4,
        leftMargin=MARGIN,
        rightMargin=MARGIN,
        topMargin=MARGIN + 20,
        bottomMargin=MARGIN + 30,
        title="Rupyz AI Outreach Agent  -  Implementation Guide",
        author="Perplexity Computer",
    )

    story = build_story()

    def first_page(canvas, doc):
        canvas.saveState()
        w, h = A4
        # Full bleed navy header block
        canvas.setFillColor(NAVY)
        canvas.rect(0, h - 3.5*inch, w, 3.5*inch, fill=1, stroke=0)
        # Accent teal stripe
        canvas.setFillColor(TEAL)
        canvas.rect(0, h - 3.5*inch - 6, w, 6, fill=1, stroke=0)
        # Footer bar
        canvas.setFillColor(GRAY_LIGHT)
        canvas.rect(0, 0, w, 30, fill=1, stroke=0)
        canvas.setFillColor(GRAY_MID)
        canvas.setFont(BODY_FONT, 7.5)
        canvas.drawString(MARGIN, 10, "Prepared for Akshay Gupta, Co-Founder, rupyz  |  rupyz.com")
        canvas.drawRightString(w - MARGIN, 10, "Confidential  -  June 2026")
        # White rupyz text in header
        canvas.setFillColor(TEAL)
        canvas.setFont(HEADING_FONT, 11)
        canvas.drawString(MARGIN, h - 0.6*inch, "rupyz")
        canvas.setFillColor(WHITE)
        canvas.setFont(BODY_FONT, 9)
        canvas.drawString(MARGIN + 52, h - 0.6*inch, "B2B SaaS for FMCG/CPG Brands in India")
        canvas.restoreState()

    doc.build(story, onFirstPage=first_page, onLaterPages=later_pages_cb)
    print(f"PDF generated: {output_path}")


if __name__ == "__main__":
    main()
