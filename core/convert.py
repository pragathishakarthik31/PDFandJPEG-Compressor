import io
import os
import re
import shutil
import subprocess
import tempfile

import pymupdf
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.util import Emu, Pt

from .pdf_tools import open_pdf

EMU = 12700  # 1 pt


def _font_name(raw):
    n = re.sub(r"^[A-Z]{6}\+", "", raw or "Calibri")
    base = re.split(r"[-,]", n)[0]
    base = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", base)
    low = base.lower().replace(" ", "")
    for k, v in {"arial": "Arial", "timesnewroman": "Times New Roman", "times": "Times New Roman",
                 "helvetica": "Arial", "calibri": "Calibri", "cambria": "Cambria",
                 "couriernew": "Courier New", "courier": "Courier New", "verdana": "Verdana",
                 "tahoma": "Tahoma", "georgia": "Georgia", "segoeui": "Segoe UI"}.items():
        if low.startswith(k):
            return v
    return base or "Calibri"


def pdf_to_pptx(data, mode="exact", dpi=200):
    """exact    : every slide is the page rendered as an image (looks identical).
       editable : background graphics rendered without text + real, movable text boxes."""
    doc = open_pdf(data)
    prs = Presentation()
    p0 = doc[0].rect
    prs.slide_width, prs.slide_height = Emu(int(p0.width * EMU)), Emu(int(p0.height * EMU))
    blank = prs.slide_layouts[6]
    SW, SH = p0.width, p0.height
    fallback = 0
    for page in doc:
        slide = prs.slides.add_slide(blank)
        pw, ph = page.rect.width, page.rect.height
        s = min(SW / pw, SH / ph)
        ox, oy = (SW - pw * s) / 2, (SH - ph * s) / 2
        editable = mode == "editable" and page.rotation == 0
        if mode == "editable" and not editable:
            fallback += 1
        if editable:
            spans = []
            for b in page.get_text("dict")["blocks"]:
                if b["type"] != 0:
                    continue
                for ln in b["lines"]:
                    sp = [x for x in ln["spans"] if x["text"].strip()]
                    if sp:
                        spans.append((ln, sp))
            tmp = pymupdf.open()
            tmp.insert_pdf(doc, from_page=page.number, to_page=page.number)
            tp = tmp[0]
            for ln, _ in spans:
                tp.add_redact_annot(pymupdf.Rect(ln["bbox"]), fill=False)
            tp.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE,
                                graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
            pix = tp.get_pixmap(dpi=dpi, alpha=False)
            tmp.close()
        else:
            spans = []
            pix = page.get_pixmap(dpi=dpi, alpha=False)
        slide.shapes.add_picture(io.BytesIO(pix.tobytes("jpeg", jpg_quality=92)),
                                 Emu(int(ox * EMU)), Emu(int(oy * EMU)),
                                 Emu(int(pw * s * EMU)), Emu(int(ph * s * EMU)))
        for ln, sp in spans:
            x0, y0, x1, y1 = ln["bbox"]
            size = max(4.0, sp[0]["size"] * s)
            lh = size * 1.2
            top = oy + y0 * s - max(0.0, (lh - (y1 - y0) * s) / 2)
            tb = slide.shapes.add_textbox(Emu(int((ox + x0 * s) * EMU)), Emu(int(top * EMU)),
                                          Emu(int(((x1 - x0) * s + size) * EMU)), Emu(int(lh * EMU)))
            tf = tb.text_frame
            tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
            tf.word_wrap = False
            para = tf.paragraphs[0]
            for x in sp:
                r = para.add_run()
                r.text = x["text"]
                f = r.font
                f.size = Pt(round(x["size"] * s, 1))
                f.name = _font_name(x["font"])
                f.bold = bool(x["flags"] & 16) or "bold" in x["font"].lower()
                f.italic = bool(x["flags"] & 2) or "italic" in x["font"].lower()
                c = x["color"]
                f.color.rgb = RGBColor((c >> 16) & 255, (c >> 8) & 255, c & 255)
    doc.close()
    out = io.BytesIO()
    prs.save(out)
    note = f"{fallback} rotated page(s) used exact-image mode." if fallback else ""
    return out.getvalue(), note


def _find_soffice():
    p = shutil.which("soffice") or shutil.which("soffice.exe")
    if p:
        return p
    for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
        if base:
            c = os.path.join(base, "LibreOffice", "program", "soffice.exe")
            if os.path.exists(c):
                return c
    return None


def pptx_to_pdf(data):
    with tempfile.TemporaryDirectory() as td:
        src, dst = os.path.join(td, "in.pptx"), os.path.join(td, "out.pdf")
        open(src, "wb").write(data)
        so = _find_soffice()
        if so:
            subprocess.run([so, "--headless", "--convert-to", "pdf", "--outdir", td, src],
                           check=True, capture_output=True, timeout=300)
            gen = os.path.join(td, "in.pdf")
            if os.path.exists(gen):
                return open(gen, "rb").read()
        ps = (f"$p=New-Object -ComObject PowerPoint.Application;"
              f"$d=$p.Presentations.Open('{src}',$true,$false,$false);"
              f"$d.SaveAs('{dst}',32);$d.Close();$p.Quit()")
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, timeout=300)
        if r.returncode == 0 and os.path.exists(dst):
            return open(dst, "rb").read()
    raise ValueError("PPTX to PDF needs Microsoft PowerPoint or LibreOffice installed on this PC "
                     "(none was found). Install LibreOffice (free) and try again.")
