#!/usr/bin/env python3
"""Convert HANDOVER.md to a Word document."""

import sys
sys.path.insert(0, f"{__import__('os').environ.get('TMPDIR', '/tmp')}/pkgs")

from docx import Document
from docx.shared import Pt, RGBColor, Inches
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.oxml import OxmlElement
import re

HANDOVER_MD = "/Users/leckiej/Documents/sandbox/pro-bankruptcy-risk-score/handoff/HANDOVER.md"
OUTPUT_DOCX = "/Users/leckiej/Documents/sandbox/pro-bankruptcy-risk-score/handoff/HANDOVER.docx"

BRAND_BLUE = RGBColor(0x1A, 0x4F, 0x8A)
BRAND_DARK = RGBColor(0x1A, 0x1A, 0x2E)
LIGHT_GRAY = RGBColor(0xF5, 0xF5, 0xF5)
MID_GRAY   = RGBColor(0xCC, 0xCC, 0xCC)
CODE_BG    = RGBColor(0xF0, 0xF0, 0xF0)


def set_cell_bg(cell, rgb: RGBColor):
    tc = cell._tc
    tcPr = tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    # RGBColor stores as a 3-tuple; index directly
    r, g, b = rgb[0], rgb[1], rgb[2]
    hex_color = f"{r:02X}{g:02X}{b:02X}"
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), hex_color)
    tcPr.append(shd)


def set_cell_border(cell, sides=("top", "bottom", "left", "right")):
    tc = cell._tc
    tcPr = tc.get_or_add_tcPr()
    tcBorders = OxmlElement("w:tcBorders")
    for side in sides:
        el = OxmlElement(f"w:{side}")
        el.set(qn("w:val"), "single")
        el.set(qn("w:sz"), "4")
        el.set(qn("w:space"), "0")
        el.set(qn("w:color"), "CCCCCC")
        tcBorders.append(el)
    tcPr.append(tcBorders)


def add_table(doc, headers, rows):
    n_cols = len(headers)
    table = doc.add_table(rows=1 + len(rows), cols=n_cols)
    table.style = "Table Grid"

    # Header row
    hdr_row = table.rows[0]
    for i, h in enumerate(headers):
        cell = hdr_row.cells[i]
        cell.text = h
        set_cell_bg(cell, BRAND_BLUE)
        set_cell_border(cell)
        p = cell.paragraphs[0]
        run = p.runs[0] if p.runs else p.add_run(h)
        run.font.bold = True
        run.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
        run.font.size = Pt(9)
        p.alignment = WD_ALIGN_PARAGRAPH.LEFT

    # Data rows
    for r_idx, row_data in enumerate(rows):
        row = table.rows[r_idx + 1]
        bg = LIGHT_GRAY if r_idx % 2 == 0 else RGBColor(0xFF, 0xFF, 0xFF)
        for c_idx, cell_text in enumerate(row_data):
            cell = row.cells[c_idx]
            cell.text = cell_text
            set_cell_bg(cell, bg)
            set_cell_border(cell)
            p = cell.paragraphs[0]
            if p.runs:
                p.runs[0].font.size = Pt(9)
            else:
                run = p.add_run(cell_text)
                run.font.size = Pt(9)

    doc.add_paragraph()


def parse_md_and_build_doc(md_path, output_path):
    with open(md_path) as f:
        lines = f.readlines()

    doc = Document()

    # Page margins
    for section in doc.sections:
        section.top_margin = Inches(1)
        section.bottom_margin = Inches(1)
        section.left_margin = Inches(1.2)
        section.right_margin = Inches(1.2)

    # Default body style
    style = doc.styles["Normal"]
    style.font.name = "Calibri"
    style.font.size = Pt(10.5)

    i = 0
    while i < len(lines):
        line = lines[i].rstrip("\n")

        # Blank line
        if not line.strip():
            i += 1
            continue

        # Horizontal rule
        if line.strip() in ("---", "***", "___"):
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(4)
            p.paragraph_format.space_after = Pt(4)
            run = p.add_run()
            run.font.size = Pt(1)
            # add a bottom border to the paragraph
            pPr = p._p.get_or_add_pPr()
            pBdr = OxmlElement("w:pBdr")
            bottom = OxmlElement("w:bottom")
            bottom.set(qn("w:val"), "single")
            bottom.set(qn("w:sz"), "6")
            bottom.set(qn("w:space"), "1")
            bottom.set(qn("w:color"), "AAAAAA")
            pBdr.append(bottom)
            pPr.append(pBdr)
            i += 1
            continue

        # Code block
        if line.strip().startswith("```"):
            code_lines = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                code_lines.append(lines[i].rstrip("\n"))
                i += 1
            i += 1  # consume closing ```
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Inches(0.3)
            p.paragraph_format.space_before = Pt(4)
            p.paragraph_format.space_after = Pt(4)
            run = p.add_run("\n".join(code_lines))
            run.font.name = "Courier New"
            run.font.size = Pt(8.5)
            run.font.color.rgb = RGBColor(0x2D, 0x2D, 0x2D)
            # light bg shading on the paragraph
            pPr = p._p.get_or_add_pPr()
            shd = OxmlElement("w:shd")
            shd.set(qn("w:val"), "clear")
            shd.set(qn("w:color"), "auto")
            shd.set(qn("w:fill"), "F0F0F0")
            pPr.append(shd)
            continue

        # Table (detect by leading |)
        if line.strip().startswith("|"):
            table_lines = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                table_lines.append(lines[i].rstrip("\n"))
                i += 1
            # Parse headers
            headers = [c.strip() for c in table_lines[0].strip("|").split("|")]
            rows = []
            for tl in table_lines[2:]:  # skip separator row
                rows.append([c.strip() for c in tl.strip("|").split("|")])
            add_table(doc, headers, rows)
            continue

        # Headings
        m = re.match(r"^(#{1,4})\s+(.*)", line)
        if m:
            level = len(m.group(1))
            text = m.group(2)
            if level == 1:
                p = doc.add_heading(text, level=0)
                p.runs[0].font.color.rgb = BRAND_DARK
                p.runs[0].font.size = Pt(20)
            elif level == 2:
                p = doc.add_heading(text, level=1)
                p.runs[0].font.color.rgb = BRAND_BLUE
                p.runs[0].font.size = Pt(14)
            elif level == 3:
                p = doc.add_heading(text, level=2)
                p.runs[0].font.color.rgb = BRAND_DARK
                p.runs[0].font.size = Pt(12)
            else:
                p = doc.add_heading(text, level=3)
                p.runs[0].font.size = Pt(11)
            i += 1
            continue

        # Bullet / list
        m = re.match(r"^(\s*)[*\-]\s+(.*)", line)
        if m:
            indent = len(m.group(1))
            text = m.group(2)
            style_name = "List Bullet" if indent == 0 else "List Bullet 2"
            p = doc.add_paragraph(style=style_name)
            add_inline_formatting(p, text)
            i += 1
            continue

        # Bold line acting as a sub-heading
        if re.match(r"^\*\*[^*]+\*\*$", line.strip()):
            text = line.strip().strip("*")
            p = doc.add_paragraph()
            run = p.add_run(text)
            run.bold = True
            run.font.size = Pt(10.5)
            run.font.color.rgb = BRAND_DARK
            i += 1
            continue

        # Normal paragraph
        p = doc.add_paragraph()
        p.paragraph_format.space_after = Pt(4)
        add_inline_formatting(p, line.strip())
        i += 1

    doc.save(output_path)
    print(f"Saved: {output_path}")


def add_inline_formatting(p, text):
    """Parse **bold** and `code` inline and add runs."""
    pattern = re.compile(r"(\*\*.*?\*\*|`.*?`)")
    parts = pattern.split(text)
    for part in parts:
        if part.startswith("**") and part.endswith("**"):
            run = p.add_run(part[2:-2])
            run.bold = True
            run.font.size = Pt(10.5)
        elif part.startswith("`") and part.endswith("`"):
            run = p.add_run(part[1:-1])
            run.font.name = "Courier New"
            run.font.size = Pt(9.5)
            run.font.color.rgb = RGBColor(0x8B, 0x00, 0x00)
        else:
            run = p.add_run(part)
            run.font.size = Pt(10.5)


if __name__ == "__main__":
    parse_md_and_build_doc(HANDOVER_MD, OUTPUT_DOCX)
