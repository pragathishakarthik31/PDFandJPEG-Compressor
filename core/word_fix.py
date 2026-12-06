"""PDF -> Word helpers: font/script detection, font fix-up of the generated .docx,
and floating placement of small images (signatures, stamps)."""
import io
import re
import sys
import unicodedata

import pymupdf
from docx import Document
from docx.oxml.ns import qn
from docx.oxml import OxmlElement, parse_xml
from docx.shared import Emu

from .pdf_tools import open_pdf

# (name, first, last) code point ranges
RANGES = [
    ("Devanagari", 0x0900, 0x097F), ("Bengali", 0x0980, 0x09FF), ("Gurmukhi", 0x0A00, 0x0A7F),
    ("Gujarati", 0x0A80, 0x0AFF), ("Odia", 0x0B00, 0x0B7F), ("Tamil", 0x0B80, 0x0BFF),
    ("Telugu", 0x0C00, 0x0C7F), ("Kannada", 0x0C80, 0x0CFF), ("Malayalam", 0x0D00, 0x0D7F),
    ("Sinhala", 0x0D80, 0x0DFF), ("Thai", 0x0E00, 0x0E7F), ("Arabic", 0x0600, 0x06FF),
    ("Arabic", 0x0750, 0x077F), ("Arabic", 0xFB50, 0xFDFF), ("Arabic", 0xFE70, 0xFEFF),
    ("Hebrew", 0x0590, 0x05FF), ("Cyrillic", 0x0400, 0x04FF), ("Greek", 0x0370, 0x03FF),
    ("Chinese/Japanese", 0x3040, 0x30FF), ("Chinese/Japanese", 0x4E00, 0x9FFF),
    ("Chinese/Japanese", 0x3400, 0x4DBF), ("Korean", 0xAC00, 0xD7AF), ("Korean", 0x1100, 0x11FF),
]
INDIC = {"Devanagari", "Bengali", "Gurmukhi", "Gujarati", "Odia", "Tamil", "Telugu", "Kannada",
         "Malayalam", "Sinhala"}
COMPLEX = INDIC | {"Thai", "Arabic", "Hebrew"}
# Standard Windows/Office fonts that actually contain the script, best first
SCRIPT_FONTS = {
    "Devanagari": ["Nirmala UI", "Mangal", "Kokila", "Aparajita"],
    "Bengali": ["Nirmala UI", "Vrinda"], "Gurmukhi": ["Nirmala UI", "Raavi"],
    "Gujarati": ["Nirmala UI", "Shruti"], "Odia": ["Nirmala UI", "Kalinga"],
    "Tamil": ["Nirmala UI", "Latha", "Vijaya"], "Telugu": ["Nirmala UI", "Gautami", "Vani"],
    "Kannada": ["Nirmala UI", "Tunga", "Kartika"], "Malayalam": ["Nirmala UI", "Kartika"],
    "Sinhala": ["Nirmala UI", "Iskoola Pota"], "Thai": ["Leelawadee UI", "Tahoma", "Angsana New"],
    "Arabic": ["Arial", "Times New Roman", "Segoe UI"], "Hebrew": ["Arial", "Times New Roman"],
    "Cyrillic": ["Arial", "Times New Roman"], "Greek": ["Arial", "Times New Roman"],
    "Chinese/Japanese": ["Microsoft YaHei", "SimSun", "MS Gothic", "Yu Gothic"],
    "Korean": ["Malgun Gothic", "Batang"],
}
# Latin-only families - never right for the scripts above
LATIN_ONLY = ("arial", "helvetica", "times", "calibri", "cambria", "verdana", "tahoma", "georgia",
              "courier", "consolas", "segoeui", "cour", "symbol", "wingdings", "trebuchet", "garamond")
# Legacy (non-Unicode, glyph-mapped) Indian-language fonts: text shows as Latin gibberish
LEGACY = ("bamini", "tab_", "tam_", "tscii", "vanavil", "kruti", "devlys", "shree", "agra", "walkman",
          "chanakya", "akruti", "surekh", "apple-chancery-hindi", "tace", "indica", "lt-tm", "mylai",
          "sun-tm", "kavipriya", "ananda", "anjal")

_installed = None


def installed_fonts():
    """Font family names installed on this PC (Windows registry; empty elsewhere)."""
    global _installed
    if _installed is not None:
        return _installed
    names = set()
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts") as k:
                i = 0
                while True:
                    try:
                        n = winreg.EnumValue(k, i)[0]
                    except OSError:
                        break
                    i += 1
                    n = re.sub(r"\s*\((TrueType|OpenType|All res)\)\s*$", "", n)
                    for part in n.split(" & "):
                        part = re.sub(r"\s+(Bold|Italic|Regular|Light|Semilight|Semibold|Black|Medium|Thin)"
                                      r"(\s+(Bold|Italic))?$", "", part.strip())
                        if part:
                            names.add(part)
        except OSError:
            pass
    _installed = names
    return names


def is_installed(name):
    low = name.lower()
    return any(n.lower() == low for n in installed_fonts())


def best_for(script):
    """First font in the script's preference list that is installed (else the first)."""
    opts = SCRIPT_FONTS.get(script, [])
    for o in opts:
        if is_installed(o):
            return o
    return opts[0] if opts else None


def script_of(ch):
    o = ord(ch)
    if o < 0x250:
        return None
    for name, a, b in RANGES:
        if a <= o <= b:
            return name
    return None


def dominant_script(text):
    cnt = {}
    for ch in text:
        s = script_of(ch)
        if s:
            cnt[s] = cnt.get(s, 0) + 1
    return max(cnt, key=cnt.get) if cnt else None


def clean_name(raw):
    n = re.sub(r"^[A-Z]{6}\+", "", raw or "")
    n = re.sub(r"[-,](Bold|Italic|Regular|BoldItalic|Oblique|Roman).*$", "", n, flags=re.I)
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", n).strip()


def analyze_fonts(data):
    """Which fonts does the PDF use, which scripts does its text contain, what fits best."""
    doc = open_pdf(data)
    fonts, scripts = {}, {}
    for page in doc:
        for b in page.get_text("dict")["blocks"]:
            if b["type"] != 0:
                continue
            for ln in b["lines"]:
                for sp in ln["spans"]:
                    t = sp["text"].strip()
                    if not t:
                        continue
                    f = fonts.setdefault(sp["font"], {"raw": sp["font"], "chars": 0, "scripts": {}, "sample": ""})
                    f["chars"] += len(t)
                    s = dominant_script(t)
                    if s:
                        f["scripts"][s] = f["scripts"].get(s, 0) + len(t)
                        scripts[s] = scripts.get(s, 0) + len(t)
                    if len(f["sample"]) < 24:
                        f["sample"] = (f["sample"] + " " + t)[:24].strip()
    doc.close()
    out = []
    for f in sorted(fonts.values(), key=lambda x: -x["chars"]):
        name = clean_name(f["raw"])
        low = name.lower().replace(" ", "")
        out.append({
            "name": name or f["raw"], "scripts": sorted(f["scripts"], key=f["scripts"].get, reverse=True),
            "sample": f["sample"], "installed": is_installed(name) if name else False,
            "legacy": any(k in low for k in LEGACY),
        })
    sugg = {s: best_for(s) for s in sorted(scripts, key=scripts.get, reverse=True)}
    recs = []
    for s in sugg:
        for o in SCRIPT_FONTS.get(s, []):
            if o not in recs and is_installed(o):
                recs.append(o)
    rest = sorted(n for n in installed_fonts() if n not in recs and not n.startswith("@"))
    return {"fonts": out, "scripts": list(sugg), "suggested": sugg, "recommended": recs, "installed": rest}


# ------------------------------------------------------------ docx font fix
def _set_fonts(rpr, name, east=False):
    rf = rpr.find(qn("w:rFonts"))
    if rf is None:
        rf = OxmlElement("w:rFonts")
        rpr.insert(0, rf)
    for a in ("w:ascii", "w:hAnsi", "w:cs") + (("w:eastAsia",) if east else ()):
        rf.set(qn(a), name)
    for a in ("w:asciiTheme", "w:hAnsiTheme", "w:cstheme", "w:eastAsiaTheme"):
        if rf.get(qn(a)) is not None:
            del rf.attrib[qn(a)]


def _complex_props(rpr):
    """Word uses the *Cs* size/bold/italic for complex scripts - mirror the normal ones."""
    for src, dst in (("w:sz", "w:szCs"), ("w:b", "w:bCs"), ("w:i", "w:iCs")):
        s = rpr.find(qn(src))
        if s is not None and rpr.find(qn(dst)) is None:
            d = OxmlElement(dst)
            for k, v in s.attrib.items():
                d.set(k, v)
            s.addnext(d)


def fix_fonts(docx_bytes, choice=""):
    """choice: ''/'auto' -> keep the PDF's font when it can show the script, else the best installed
    match; 'keep' -> leave fonts alone (only add complex-script slots); any other text -> that font
    for all non-English text. Returns (docx_bytes, note)."""
    d = Document(io.BytesIO(docx_bytes))
    used = {}
    parts = [d.element.body]
    for s in d.sections:
        for hf in (s.header, s.footer):
            try:
                parts.append(hf._element)
            except Exception:
                pass
    for root in parts:
        for r in root.iter(qn("w:r")):
            text = "".join(t.text or "" for t in r.iter(qn("w:t")))
            sc = dominant_script(text)
            if not sc:
                continue
            rpr = r.find(qn("w:rPr"))
            if rpr is None:
                rpr = OxmlElement("w:rPr")
                r.insert(0, rpr)
            rf = rpr.find(qn("w:rFonts"))
            cur = (rf.get(qn("w:ascii")) if rf is not None else "") or ""
            low = cur.lower().replace(" ", "")
            if choice and choice not in ("auto", "keep"):
                new = choice
            elif choice == "keep":
                new = cur or best_for(sc)
            elif cur and not any(k in low for k in LATIN_ONLY) and (is_installed(cur) or any(k in low for k in LEGACY)):
                new = cur
            else:
                new = best_for(sc) or cur
            if not new:
                continue
            _set_fonts(rpr, new, east=sc in ("Chinese/Japanese", "Korean"))
            if sc in COMPLEX:
                _complex_props(rpr)
            used[sc] = new
    out = io.BytesIO()
    d.save(out)
    note = ("Fonts set for " + ", ".join(f"{s}: {f}" for s, f in used.items()) + ".") if used else ""
    return out.getvalue(), note


# ---------------------------------------------- floating signatures / stamps
def lift_small_images(data, pages, max_frac=0.2):
    """Cut small images (signatures, stamps, logos) out of the PDF so the converter doesn't drop
    them into the text flow. Returns (pdf_bytes, {pdf_page_no: [(png, x, y, w, h)]})."""
    doc = open_pdf(data)
    lifted = {}
    for pno in (pages if pages is not None else range(len(doc))):
        page = doc[pno]
        area = page.rect.width * page.rect.height
        infos = [i for i in page.get_image_info(xrefs=True) if i.get("xref")]
        got = []
        for i in infos:
            r = pymupdf.Rect(i["bbox"])
            if r.is_empty or r.width * r.height > max_frac * area:
                continue
            try:
                pix = pymupdf.Pixmap(doc, i["xref"])
                if pix.alpha == 0 and pix.colorspace is not None and pix.colorspace.n > 3:
                    pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
                sm = doc.extract_image(i["xref"]).get("smask")
                if sm:
                    pix = pymupdf.Pixmap(pix, pymupdf.Pixmap(doc, sm))
                got.append((pix.tobytes("png"), r))
            except Exception:
                continue
        for _, r in got:
            page.add_redact_annot(r, fill=False)
        if got:
            page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_REMOVE,
                                  graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                                  text=pymupdf.PDF_REDACT_TEXT_NONE)
            lifted[pno] = [(png, r.x0, r.y0, r.width, r.height) for png, r in got]
    out = doc.tobytes()
    doc.close()
    return out, lifted


def _starts_page(sp):
    t = sp.find(qn("w:type"))
    return t is None or t.get(qn("w:val")) == "nextPage"


def page_paragraphs(d):
    """List index = output page, value = first paragraph on that page."""
    body = d.element.body
    pages, cur = [], []
    secs = []
    for el in list(body):
        if el.tag == qn("w:p"):
            cur.append(el)
            sp = el.find(".//" + qn("w:sectPr"))
            if sp is not None:
                secs.append((sp, cur))
                cur = []
        elif el.tag == qn("w:sectPr"):
            secs.append((el, cur))
            cur = []
    for sp, paras in secs:
        if _starts_page(sp) or not pages:
            pages.append(paras[0] if paras else None)
        elif pages[-1] is None and paras:
            pages[-1] = paras[0]
    return pages


def float_images(docx_bytes, lifted, page_order):
    """Re-insert lifted images as floating pictures at their exact page position."""
    d = Document(io.BytesIO(docx_bytes))
    paras = page_paragraphs(d)
    if len(paras) != len(page_order):
        return None
    n = 0
    for idx, pno in enumerate(page_order):
        if pno not in lifted or paras[idx] is None:
            continue
        from docx.text.paragraph import Paragraph
        par = Paragraph(paras[idx], d.part)
        for png, x, y, w, h in lifted[pno]:
            run = par.add_run()
            run.add_picture(io.BytesIO(png), width=Emu(int(w * 12700)), height=Emu(int(h * 12700)))
            inline = run._r.find(".//" + qn("wp:inline"))
            graphic = inline.find(qn("a:graphic"))
            docpr = inline.find(qn("wp:docPr"))
            anchor = parse_xml(
                '<wp:anchor xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
                'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" distT="0" distB="0" distL="0" '
                'distR="0" simplePos="0" relativeHeight="251659264" behindDoc="0" locked="0" layoutInCell="1" '
                'allowOverlap="1"><wp:simplePos x="0" y="0"/>'
                f'<wp:positionH relativeFrom="page"><wp:posOffset>{int(x * 12700)}</wp:posOffset></wp:positionH>'
                f'<wp:positionV relativeFrom="page"><wp:posOffset>{int(y * 12700)}</wp:posOffset></wp:positionV>'
                f'<wp:extent cx="{int(w * 12700)}" cy="{int(h * 12700)}"/><wp:effectExtent l="0" t="0" r="0" b="0"/>'
                '<wp:wrapNone/>'
                f'<wp:docPr id="{docpr.get("id")}" name="{docpr.get("name")}"/><wp:cNvGraphicFramePr/></wp:anchor>')
            anchor.append(graphic)
            inline.getparent().replace(inline, anchor)
            n += 1
    out = io.BytesIO()
    d.save(out)
    return out.getvalue(), n
