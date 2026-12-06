import io
import re
import zipfile

import pikepdf
import pymupdf
from PIL import Image

from .util import parse_pages, parse_groups, kb


def open_pdf(data, password=None):
    doc = pymupdf.open(stream=data, filetype="pdf")
    if doc.needs_pass:
        if password is None or not doc.authenticate(password):
            doc.close()
            raise ValueError("This PDF is password protected. Use 'Remove Password' first.")
    return doc


def _save(doc):
    try:
        return doc.tobytes(garbage=4, deflate=True, clean=True, use_objstms=1)
    except TypeError:
        return doc.tobytes(garbage=4, deflate=True, clean=True)


# ---------------------------------------------------------------- compress
# (jpeg quality, max effective dpi) ordered best quality -> smallest
LADDER = [(95, None), (92, 300), (88, 250), (85, 220), (80, 200),
          (75, 170), (70, 150), (60, 130), (50, 110), (40, 96)]
PRESETS = {"high": 1, "balanced": 4, "strong": 7}
RASTER = [(220, 88), (200, 85), (170, 80), (150, 75), (120, 70), (100, 65), (80, 60)]


class _Img:
    pass


def _collect_images(data):
    doc = open_pdf(data)
    found = {}
    for pno, page in enumerate(doc):
        for img in page.get_images(full=True):
            xref, smask, w, h, bpc = img[0], img[1], img[2], img[3], img[4]
            dpi = 0
            try:
                for r in page.get_image_rects(xref):
                    if r.width > 1:
                        dpi = max(dpi, w / (r.width / 72.0))
            except Exception:
                pass
            if xref in found:
                found[xref].dpi = max(found[xref].dpi, dpi)
                continue
            if smask or bpc == 1:
                continue
            try:
                info = doc.extract_image(xref)
                im = Image.open(io.BytesIO(info["image"]))
                im.load()
                if im.mode == "CMYK" or im.mode == "P":
                    im = im.convert("RGB")
                elif im.mode not in ("RGB", "L"):
                    continue
            except Exception:
                continue
            rec = _Img()
            rec.page, rec.im, rec.orig = pno, im, len(info["image"])
            rec.dpi = dpi
            found[xref] = rec
    doc.close()
    return {x: r for x, r in found.items() if r.orig > 4096}


def _trial(data, imgs, q, maxdpi):
    doc = open_pdf(data)
    for xref, r in imgs.items():
        im = r.im
        if maxdpi and r.dpi > maxdpi:
            s = maxdpi / r.dpi
            im = im.resize((max(1, int(im.width * s)), max(1, int(im.height * s))), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=q, optimize=True)
        if buf.tell() < r.orig * 0.95:
            try:
                doc[r.page].replace_image(xref, stream=buf.getvalue())
            except Exception:
                pass
    out = _save(doc)
    doc.close()
    return out


def _rasterize(data, dpi, q):
    src = open_pdf(data)
    out = pymupdf.open()
    for page in src:
        pix = page.get_pixmap(dpi=dpi, alpha=False)
        jpg = pix.tobytes("jpeg", jpg_quality=q)
        np_ = out.new_page(width=page.rect.width, height=page.rect.height)
        np_.insert_image(np_.rect, stream=jpg)
    res = _save(out)
    out.close()
    src.close()
    return res


def compress_pdf(data, target=None, preset="balanced", allow_raster=False):
    notes = []
    doc = open_pdf(data)
    if target:  # shrink embedded fonts + drop metadata (often the bulk of a text PDF)
        try:
            doc.subset_fonts()
        except Exception:
            pass
        try:
            doc.set_metadata({})
        except Exception:
            pass
    base = _save(doc)
    doc.close()
    best = base if len(base) < len(data) else data
    if target and len(best) <= target:
        notes.append("Lossless optimisation was already enough - no image quality was touched.")
        return best, notes
    if not target and preset == "lossless":
        return best, notes

    imgs = _collect_images(data)
    result = best
    if imgs:
        if target:
            lo, hi = 0, len(LADDER) - 1
            cache = {}

            def run(i):
                if i not in cache:
                    cache[i] = _trial(data, imgs, *LADDER[i])
                return cache[i]
            if len(run(hi)) <= target:
                while lo < hi:  # smallest index (best quality) that fits
                    mid = (lo + hi) // 2
                    if len(run(mid)) <= target:
                        hi = mid
                    else:
                        lo = mid + 1
                pick = hi
                q, d = LADDER[pick]
                notes.append(f"Highest quality that fits: JPEG quality {q}"
                             + (f", images capped at {d} dpi." if d else ", original resolution."))
            else:
                pick = len(LADDER) - 1
                notes.append("Target not reachable by image compression alone; used strongest setting.")
            result = run(pick)
        else:
            q, d = LADDER[PRESETS.get(preset, 4)]
            result = _trial(data, imgs, q, d)
            notes.append(f"Preset '{preset}': JPEG quality {q}" + (f", max {d} dpi." if d else "."))
        if len(result) < len(best):
            best = result
    else:
        notes.append("No compressible photo/scan images found (text/vector PDF) - only lossless optimisation was possible.")

    if target and len(best) > target and allow_raster:
        for dpi, q in RASTER:
            cand = _rasterize(data, dpi, q)
            best = cand if len(cand) < len(best) else best
            if len(cand) <= target:
                break
        notes.append("Pages were converted to images to reach the target (text is no longer selectable).")
    if target and len(best) > target:
        notes.append(f"WARNING: could not reach {kb(target)}; smallest achieved is {kb(len(best))}."
                     + ("" if allow_raster else " Tick 'Last resort: convert pages to images' to go smaller (text will no longer be selectable)."))
    return best, notes


# ------------------------------------------------------------------- merge
def merge_pdfs(blobs):
    out = pymupdf.open()
    for i, b in enumerate(blobs, 1):
        try:
            d = open_pdf(b)
        except ValueError:
            raise ValueError(f"File #{i} is password protected - remove its password first.")
        out.insert_pdf(d)
        d.close()
    res = _save(out)
    out.close()
    return res


# ------------------------------------------------------------------- split
def extract_pdf(data, spec, mode="single"):
    """mode single -> (bytes,'pdf'); pages -> zip of 1 file/page; groups -> zip per comma group."""
    src = open_pdf(data)
    n = len(src)

    def build(pages):
        d = pymupdf.open()
        for p in pages:  # insert_pdf keeps each page's size / rotation / boxes
            d.insert_pdf(src, from_page=p, to_page=p)
        b = _save(d)
        d.close()
        return b
    try:
        if mode == "single":
            return build(parse_pages(spec, n)), "pdf"
        parts = ([[p] for p in parse_pages(spec, n)] if mode == "pages"
                 else parse_groups(spec, n))
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for i, pages in enumerate(parts, 1):
                label = (f"page_{pages[0]+1}" if mode == "pages"
                         else f"part{i}_pages_{pages[0]+1}-{pages[-1]+1}")
                z.writestr(f"{label}.pdf", build(pages))
        return buf.getvalue(), "zip"
    finally:
        src.close()


# -------------------------------------------------------------------- sign
def sign_pdf(data, sig_png, placements, use_fields=False):
    doc = open_pdf(data)
    n = len(doc)
    count = 0

    def put(page, rect):
        r = pymupdf.Rect(rect) * page.derotation_matrix
        r.normalize()
        page.insert_image(r, stream=sig_png, rotate=page.rotation, keep_proportion=False)

    if use_fields:
        for page in doc:
            for w in (page.widgets() or []):
                if w.field_type == pymupdf.PDF_WIDGET_TYPE_SIGNATURE:
                    fr = w.rect
                    iw, ih = Image.open(io.BytesIO(sig_png)).size
                    s = min(fr.width / iw, fr.height / ih)
                    cw, ch = iw * s, ih * s
                    cx, cy = (fr.x0 + fr.x1) / 2, (fr.y0 + fr.y1) / 2
                    r = pymupdf.Rect(cx - cw / 2, cy - ch / 2, cx + cw / 2, cy + ch / 2)
                    page.insert_image(r, stream=sig_png, rotate=page.rotation)
                    count += 1
    for pl in placements:
        pages = parse_pages(pl["pages"], n)
        for p in pages:
            x, y, w, h = pl["x"], pl["y"], pl["w"], pl["h"]
            put(doc[p], (x, y, x + w, y + h))
            count += 1
    if not count:
        doc.close()
        raise ValueError("Nothing to sign: place the signature on a page, or the PDF has no signature fields.")
    res = _save(doc)
    doc.close()
    return res, count


def signature_fields(data):
    doc = open_pdf(data)
    n = 0
    for page in doc:
        for w in (page.widgets() or []):
            if w.field_type == pymupdf.PDF_WIDGET_TYPE_SIGNATURE:
                n += 1
    doc.close()
    return n


# ---------------------------------------------------------------- security
def remove_password(data, password):
    try:
        pdf = pikepdf.open(io.BytesIO(data), password=password or "")
    except pikepdf.PasswordError:
        raise ValueError("Incorrect password.")
    buf = io.BytesIO()
    pdf.save(buf, encryption=False)
    pdf.close()
    return buf.getvalue()


def protect_pdf(data, user_pw, owner_pw=None, allow_print=True, allow_copy=True, allow_edit=False):
    if not user_pw:
        raise ValueError("Enter a password to protect the PDF with.")
    try:
        pdf = pikepdf.open(io.BytesIO(data))
    except pikepdf.PasswordError:
        raise ValueError("This PDF already has a password. Remove it first.")
    perms = pikepdf.Permissions(print_lowres=allow_print, print_highres=allow_print,
                                extract=allow_copy, modify_other=allow_edit,
                                modify_annotation=allow_edit, modify_form=allow_edit,
                                modify_assembly=allow_edit, accessibility=True)
    buf = io.BytesIO()
    pdf.save(buf, encryption=pikepdf.Encryption(user=user_pw, owner=owner_pw or user_pw + "#owner", R=6, allow=perms))
    pdf.close()
    return buf.getvalue()


# ----------------------------------------------------------------- convert
def pdf_to_text(data, spec=None, ocr=False):
    if ocr and not has_text_layer(data):
        data = ocr_pdf(data, spec)[0]
    doc = open_pdf(data)
    pages = parse_pages(spec, len(doc)) if spec else range(len(doc))
    out = []
    for p in pages:
        out.append(f"===== Page {p+1} =====\n" + doc[p].get_text("text", sort=True).rstrip() + "\n")
    doc.close()
    text = "\n".join(out)
    if len(re.sub(r"=+ Page \d+ =+|\s", "", text)) < 5:
        text += "\n[No text layer found - this looks like a scanned PDF; OCR would be needed.]\n"
    return text.encode("utf-8")


def pdf_to_word(data, spec=None, ocr=False, font=""):
    """Returns (docx_bytes, note)."""
    import os
    import tempfile
    from pdf2docx import Converter
    from . import word_fix
    if ocr and not has_text_layer(data):
        data = ocr_pdf(data, spec)[0]
    doc = open_pdf(data)
    n = len(doc)
    pages = parse_pages(spec, n) if spec else None
    doc.close()
    order = list(pages) if pages is not None else list(range(n))

    def convert(pdf_bytes):
        with tempfile.TemporaryDirectory() as td:
            src, dst = os.path.join(td, "in.pdf"), os.path.join(td, "out.docx")
            open(src, "wb").write(pdf_bytes)
            cv = Converter(src)
            try:
                cv.convert(dst, pages=pages)
            finally:
                cv.close()
            return open(dst, "rb").read()

    notes = []
    out = None
    try:  # signatures/stamps become floating pictures at their exact spot instead of flowing into text
        lifted_pdf, lifted = word_fix.lift_small_images(data, pages)
        if lifted:
            res = word_fix.float_images(convert(lifted_pdf), lifted, order)
            if res:
                out = res[0]
                notes.append(f"{res[1]} signature/stamp image(s) placed at their original position.")
    except Exception:
        out = None
    if out is None:
        out = convert(data)
    try:
        out, fnote = word_fix.fix_fonts(out, font)
        if fnote:
            notes.append(fnote)
    except Exception:
        pass
    return out, " ".join(notes)


# --------------------------------------------------------------------- OCR
_ocr_engine = None


def _engine():
    global _ocr_engine
    if _ocr_engine is None:
        try:
            from rapidocr_onnxruntime import RapidOCR
        except ImportError:
            raise ValueError("OCR engine missing. Run: pip install rapidocr-onnxruntime")
        _ocr_engine = RapidOCR()
    return _ocr_engine


def has_text_layer(data):
    doc = open_pdf(data)
    n = sum(len(p.get_text().strip()) for p in doc)
    doc.close()
    return n > 20


def ocr_pdf(data, spec=None, dpi=200, skip_text_pages=True):
    """Adds an invisible, selectable/searchable text layer over scanned pages
    (page appearance is untouched). Returns (pdf_bytes, pages_done, words)."""
    import numpy as np
    eng = _engine()
    doc = open_pdf(data)
    pages = parse_pages(spec, len(doc)) if spec else range(len(doc))
    done = words = 0
    for pno in pages:
        page = doc[pno]
        if skip_text_pages and len(page.get_text().strip()) > 20:
            continue
        rot = page.rotation
        if rot:
            page.set_rotation(0)
        pix = page.get_pixmap(dpi=dpi, alpha=False)
        arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, 3)
        res, _ = eng(arr[:, :, ::-1].copy())
        k = 72.0 / dpi
        for box, text, score in (res or []):
            text = text.strip()
            if not text:
                continue
            xs, ys = [p[0] for p in box], [p[1] for p in box]
            x0, x1, y1 = min(xs) * k, max(xs) * k, max(ys) * k
            tl = pymupdf.get_text_length(text, fontname="helv", fontsize=1)
            if tl <= 0 or x1 - x0 < 1:
                continue
            fs = max(1.0, min((x1 - x0) / tl, 200))
            try:
                page.insert_text((x0, y1 - (max(ys) - min(ys)) * k * 0.2), text, fontname="helv",
                                 fontsize=fs, render_mode=3)
                words += len(text.split())
            except Exception:
                pass
        if rot:
            page.set_rotation(rot)
        done += 1
    out = _save(doc)
    doc.close()
    return out, done, words
