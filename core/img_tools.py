import io
import zipfile

import pymupdf
from PIL import Image, ImageOps, ImageSequence

from .util import kb


def to_rgb(im):
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        im = im.convert("RGBA")
        bg = Image.new("RGB", im.size, "white")
        bg.paste(im, mask=im.split()[3])
        return bg
    return im.convert("RGB")


def load_frames(data):
    im = Image.open(io.BytesIO(data))
    frames = []
    for f in ImageSequence.Iterator(im):
        fr = ImageOps.exif_transpose(f.copy())
        fr.info["dpi"] = im.info.get("dpi", (150, 150))
        frames.append(fr)
    return frames


def _jpeg(im, q):
    b = io.BytesIO()
    im.save(b, "JPEG", quality=q, optimize=True)
    return b.getvalue()


def compress_image(data, target=None, quality=85, width=None, height=None, fit="none", min_q=60):
    notes = []
    orig = Image.open(io.BytesIO(data))
    was_jpeg = orig.format == "JPEG"
    im = to_rgb(ImageOps.exif_transpose(orig))
    resized = False
    if width or height:
        if fit == "exact" and width and height:
            im = ImageOps.fit(im, (width, height), Image.LANCZOS)
        else:
            w, h = width or 10**6, height or 10**6
            im.thumbnail((w, h), Image.LANCZOS)
        resized = True
        notes.append(f"Resized to {im.width}x{im.height}px.")
    if not target:
        return _jpeg(im, quality), notes
    if was_jpeg and not resized and len(data) <= target:
        return data, ["File is already under the target size - kept untouched."]

    def best_q(img, lo, hi):
        res = None
        while lo <= hi:
            mid = (lo + hi) // 2
            b = _jpeg(img, mid)
            if len(b) <= target:
                res, lo = (b, mid), mid + 1
            else:
                hi = mid - 1
        return res
    scale = 1.0
    for _ in range(14):
        img = im if scale == 1.0 else im.resize(
            (max(1, int(im.width * scale)), max(1, int(im.height * scale))), Image.LANCZOS)
        r = best_q(img, min_q, 95)
        if r:
            b, q = r
            notes.append(f"JPEG quality {q}" + ("" if scale == 1 else f", scaled to {img.width}x{img.height}px to fit")
                         + f" -> {kb(len(b))}.")
            return b, notes
        scale *= 0.92
    img = im.resize((max(1, int(im.width * scale)), max(1, int(im.height * scale))), Image.LANCZOS)
    r = best_q(img, 20, 95)
    b = r[0] if r else _jpeg(img, 20)
    notes.append("WARNING: needed very strong compression to approach the target.")
    return b, notes


def _page_dims(im, mode):
    if mode == "a4":
        return (595.0, 842.0) if im.height >= im.width else (842.0, 595.0)
    dpi = im.info.get("dpi", (150, 150))[0] or 150
    dpi = dpi if 50 <= dpi <= 600 else 150
    return im.width * 72.0 / dpi, im.height * 72.0 / dpi


def frames_to_pdf(frames, page_mode="original", jpeg_q=92):
    doc = pymupdf.open()
    for im in frames:
        rgb = to_rgb(im)
        w, h = _page_dims(rgb, page_mode)
        page = doc.new_page(width=w, height=h)
        if page_mode == "a4":
            s = min((w - 36) / rgb.width, (h - 36) / rgb.height)
            iw, ih = rgb.width * s, rgb.height * s
            r = pymupdf.Rect((w - iw) / 2, (h - ih) / 2, (w + iw) / 2, (h + ih) / 2)
        else:
            r = page.rect
        page.insert_image(r, stream=_jpeg(rgb, jpeg_q))
    out = doc.tobytes(garbage=3, deflate=True)
    doc.close()
    return out


def stitch(frames, direction="vertical", fmt="jpeg", quality=92):
    ims = [to_rgb(f) for f in frames]
    if direction == "vertical":
        w = max(i.width for i in ims)
        ims = [i if i.width == w else i.resize((w, int(i.height * w / i.width)), Image.LANCZOS) for i in ims]
        canvas = Image.new("RGB", (w, sum(i.height for i in ims)), "white")
        y = 0
        for i in ims:
            canvas.paste(i, (0, y))
            y += i.height
    else:
        h = max(i.height for i in ims)
        ims = [i if i.height == h else i.resize((int(i.width * h / i.height), h), Image.LANCZOS) for i in ims]
        canvas = Image.new("RGB", (sum(i.width for i in ims), h), "white")
        x = 0
        for i in ims:
            canvas.paste(i, (x, 0))
            x += i.width
    return encode_one(canvas, fmt, quality)


def encode_one(im, fmt, quality=92):
    b = io.BytesIO()
    fmt = fmt.lower()
    if fmt in ("jpeg", "jpg"):
        to_rgb(im).save(b, "JPEG", quality=quality, optimize=True)
    elif fmt == "png":
        im.save(b, "PNG", optimize=True)
    elif fmt == "gif":
        im.convert("P", palette=Image.ADAPTIVE).save(b, "GIF")
    elif fmt in ("tif", "tiff"):
        im.save(b, "TIFF", compression="tiff_lzw")
    else:
        raise ValueError("Unknown format")
    return b.getvalue()


def multi_save(frames, fmt):
    b = io.BytesIO()
    ims = [f.convert("RGB") if fmt == "tiff" else f.convert("P", palette=Image.ADAPTIVE) for f in frames]
    if fmt == "tiff":
        ims[0].save(b, "TIFF", save_all=True, append_images=ims[1:], compression="tiff_lzw")
    else:
        ims[0].save(b, "GIF", save_all=True, append_images=ims[1:], duration=700, loop=0)
    return b.getvalue()


def merge_images(blobs, output="pdf", page_mode="original", direction="vertical", fmt="jpeg"):
    frames = []
    for b in blobs:
        frames += load_frames(b)
    if not frames:
        raise ValueError("No images")
    if output == "pdf":
        return frames_to_pdf(frames, page_mode), "pdf"
    if output == "stitch":
        return stitch(frames, direction, fmt), ("jpg" if fmt == "jpeg" else fmt)
    if output in ("tiff", "gif"):
        return multi_save(frames, output), ("tif" if output == "tiff" else "gif")
    raise ValueError("Unknown output")


def split_images(frames, picks, mode="separate", fmt="jpeg", quality=92):
    chosen = [frames[i] for i in picks]
    if mode == "pdf":
        return frames_to_pdf(chosen), "pdf"
    if mode in ("tiff", "gif"):
        return multi_save(chosen, mode), ("tif" if mode == "tiff" else "gif")
    ext = "jpg" if fmt == "jpeg" else ("tif" if fmt == "tiff" else fmt)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for n, i in zip(picks, range(len(chosen))):
            z.writestr(f"image_{n+1}.{ext}", encode_one(chosen[i], fmt, quality))
    return buf.getvalue(), "zip"
