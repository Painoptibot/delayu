# -*- coding: utf-8 -*-
"""Build Word docs for Russian software registry response (Sep 2026)."""
from __future__ import annotations

import re
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "docs" / "registry"
OUT = ROOT / "docs" / "word"

COLOR_PRIMARY = RGBColor(0x1A, 0x47, 0x7A)
COLOR_MUTED = RGBColor(0x5A, 0x5A, 0x5A)
HDR = "1A477A"
ALT = "F2F6FA"


def set_cell_shading(cell, fill_hex: str) -> None:
    tc = cell._tc
    tc_pr = tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:fill"), fill_hex)
    shd.set(qn("w:val"), "clear")
    tc_pr.append(shd)


def setup(doc: Document) -> None:
    normal = doc.styles["Normal"]
    normal.font.name = "Times New Roman"
    normal.font.size = Pt(11)
    for level, size in [(1, 16), (2, 13), (3, 12)]:
        h = doc.styles[f"Heading {level}"]
        h.font.name = "Times New Roman"
        h.font.bold = True
        h.font.size = Pt(size)
        h.font.color.rgb = COLOR_PRIMARY
    for s in doc.sections:
        s.top_margin = Cm(2)
        s.bottom_margin = Cm(2)
        s.left_margin = Cm(2.5)
        s.right_margin = Cm(2)


def add_footer(doc: Document, text: str) -> None:
    p = doc.sections[0].footer.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = p.add_run(text)
    r.font.size = Pt(9)
    r.font.name = "Times New Roman"
    r.font.color.rgb = COLOR_MUTED


def add_runs(paragraph, text: str, size: int = 11) -> None:
    parts = re.split(r"(\*\*[^*]+\*\*)", text)
    for part in parts:
        if part.startswith("**") and part.endswith("**"):
            run = paragraph.add_run(part[2:-2])
            run.bold = True
        else:
            run = paragraph.add_run(part)
        run.font.name = "Times New Roman"
        run.font.size = Pt(size)


def add_table(doc: Document, headers: list[str], rows: list[list[str]]) -> None:
    table = doc.add_table(rows=1 + len(rows), cols=len(headers))
    table.style = "Table Grid"
    for i, h in enumerate(headers):
        cell = table.rows[0].cells[i]
        cell.text = h
        set_cell_shading(cell, HDR)
        for p in cell.paragraphs:
            for run in p.runs:
                run.bold = True
                run.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
                run.font.size = Pt(8)
                run.font.name = "Times New Roman"
    for ri, row in enumerate(rows):
        for ci, val in enumerate(row):
            cell = table.rows[ri + 1].cells[ci]
            cell.text = val
            if ri % 2:
                set_cell_shading(cell, ALT)
            for p in cell.paragraphs:
                for run in p.runs:
                    run.font.size = Pt(8)
                    run.font.name = "Times New Roman"
    doc.add_paragraph()


def parse_md_table(lines: list[str], start: int) -> tuple[list[str], list[list[str]], int]:
    headers = [c.strip() for c in lines[start].strip().strip("|").split("|")]
    i = start + 1
    if i < len(lines) and re.match(r"^\|[\s\-:|]+\|$", lines[i].strip()):
        i += 1
    rows: list[list[str]] = []
    while i < len(lines) and lines[i].strip().startswith("|"):
        rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
        i += 1
    return headers, rows, i


def md_to_docx(md_path: Path, out_path: Path, footer: str) -> Path:
    text = md_path.read_text(encoding="utf-8")
    lines = text.splitlines()
    doc = Document()
    setup(doc)
    add_footer(doc, footer)
    i = 0
    in_code = False
    code_buf: list[str] = []
    while i < len(lines):
        line = lines[i]
        if line.startswith("```"):
            if in_code:
                p = doc.add_paragraph()
                r = p.add_run("\n".join(code_buf))
                r.font.name = "Consolas"
                r.font.size = Pt(9)
                code_buf = []
                in_code = False
            else:
                in_code = True
            i += 1
            continue
        if in_code:
            code_buf.append(line)
            i += 1
            continue
        if line.startswith("# "):
            doc.add_heading(line[2:].strip(), level=1)
        elif line.startswith("## "):
            doc.add_heading(line[3:].strip(), level=2)
        elif line.startswith("### "):
            doc.add_heading(line[4:].strip(), level=3)
        elif line.strip().startswith("|") and i + 1 < len(lines) and re.match(r"^\|[\s\-:|]+\|$", lines[i + 1].strip()):
            headers, rows, i = parse_md_table(lines, i)
            add_table(doc, headers, rows)
            continue
        elif line.startswith("> "):
            p = doc.add_paragraph()
            add_runs(p, line[2:].strip())
            p.runs[0].italic = True if p.runs else None
        elif line.startswith("- ") or line.startswith("* "):
            p = doc.add_paragraph(style="List Bullet")
            add_runs(p, line[2:])
        elif re.match(r"^\d+\.\s", line):
            p = doc.add_paragraph(style="List Number")
            add_runs(p, re.sub(r"^\d+\.\s", "", line))
        elif line.strip() == "---" or not line.strip():
            pass
        else:
            p = doc.add_paragraph()
            add_runs(p, line)
        i += 1
    OUT.mkdir(parents=True, exist_ok=True)
    doc.save(out_path)
    return out_path


def main() -> None:
    specs = [
        (SRC / "01-sravnenie-analogi.md", OUT / "registry-01-sravnenie-analogi.docx"),
        (SRC / "02-perechen-bibliotek-licenzii.md", OUT / "registry-02-perechen-bibliotek.docx"),
        (SRC / "03-razmeshchenie-iskhodnikov-RF.md", OUT / "registry-03-razmeshchenie-RF.docx"),
    ]
    for md, docx in specs:
        path = md_to_docx(md, docx, "ПК «ДелаЮ» · материалы реестра отечественного ПО · 07.09.2026")
        print(path)


if __name__ == "__main__":
    main()
