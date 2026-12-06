"""Document Toolkit - local PDF / image utilities. Everything runs on this PC."""
import base64
import io
import json
import os
import threading
import sys
import time
import uuid
from functools import wraps
from urllib.parse import quote

import pymupdf
from flask import Flask, jsonify, request, send_file, send_from_directory
from PIL import Image

from core import convert, crypto_msg, img_tools, pdf_tools, updater
from version import VERSION
from core.util import kb, parse_pages

BASE = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
STATIC = os.path.join(BASE, "static")
app = Flask(__name__, static_folder=STATIC, static_url_path="/static")
HEART = {"last": time.time(), "bye": 0}
QUIT = threading.Event()
app.config["MAX_CONTENT_LENGTH"] = 1024 * 1024 * 1024

SESS = {}
MIME = {"pdf": "application/pdf", "zip": "application/zip", "jpg": "image/jpeg", "png": "image/png",
        "tif": "image/tiff", "gif": "image/gif", "txt": "text/plain; charset=utf-8",
        "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation"}


def api(fn):
    @wraps(fn)
    def w(*a, **k):
        try:
            return fn(*a, **k)
        except (ValueError, KeyError) as e:
            return jsonify(error=str(e.args[0] if e.args else e)), 400
        except Exception as e:  # noqa
            app.logger.exception("failed")
            return jsonify(error=f"Unexpected error: {e}"), 500
    return w


def reply(data, ext, name, orig=None, notes=()):
    r = send_file(io.BytesIO(data), mimetype=MIME.get(ext, "application/octet-stream"),
                  as_attachment=True, download_name=f"{name}.{ext}")
    r.headers["X-Result-Size"] = str(len(data))
    if orig is not None:
        r.headers["X-Original-Size"] = str(orig)
    r.headers["X-Notes"] = quote(" ".join(n for n in notes if n))
    r.headers["X-Filename"] = quote(f"{name}.{ext}")
    return r


def stem(f, suffix=""):
    return os.path.splitext(os.path.basename(f.filename or "file"))[0] + suffix


def prune():
    now = time.time()
    for k in [k for k, v in SESS.items() if now - v["t"] > 7200]:
        SESS.pop(k, None)


def sess(sid):
    s = SESS.get(sid)
    if not s:
        raise ValueError("Session expired - please re-select the file.")
    s["t"] = time.time()
    return s


def pdf_in():
    """PDF bytes from a session id or an uploaded file."""
    sid = request.form.get("id")
    if sid:
        s = sess(sid)
        return s["data"], s["name"]
    f = request.files.get("file")
    if not f:
        raise ValueError("Choose a PDF first.")
    return f.read(), stem(f)


def kb_target():
    v = request.form.get("target_kb", "").strip()
    return int(float(v) * 1024) if v else None


@app.get("/")
def index():
    """Serve one self-contained page (CSS + JS inlined) so it renders the same on every PC,
    regardless of how Windows maps file types."""
    rd = lambda n: open(os.path.join(STATIC, n), encoding="utf-8").read()
    html = rd("index.html")
    html = html.replace('<link rel="stylesheet" href="/static/style.css">', "<style>" + rd("style.css") + "</style>")
    html = html.replace('<script src="/static/app.js"></script>', "<script>" + rd("app.js").replace("</script", "<\/script") + "</script>")
    r = app.response_class(html, mimetype="text/html")
    r.headers["Cache-Control"] = "no-store"
    return r


# ---------------------------------------------------------- sessions/preview
@app.post("/api/session")
@api
def new_session():
    prune()
    files = request.files.getlist("files")
    if not files:
        raise ValueError("No file received")
    kind = request.form.get("kind", "pdf")
    sid = uuid.uuid4().hex
    if kind == "pdf":
        data = files[0].read()
        doc = pdf_tools.open_pdf(data)
        info = dict(pages=len(doc), sizes=[[p.rect.width, p.rect.height] for p in doc],
                    sig_fields=pdf_tools.signature_fields(data))
        doc.close()
        SESS[sid] = dict(t=time.time(), kind="pdf", data=data, name=stem(files[0]))
    else:
        frames = []
        for f in files:
            frames += img_tools.load_frames(f.read())
        SESS[sid] = dict(t=time.time(), kind="img", frames=frames, name=stem(files[0]))
        info = dict(pages=len(frames))
    return jsonify(id=sid, **info)


@app.get("/api/session/<sid>/thumb/<int:n>")
@api
def thumb(sid, n):
    s = sess(sid)
    zoom = float(request.args.get("zoom", 0))
    b = io.BytesIO()
    if s["kind"] == "pdf":
        doc = pymupdf.open(stream=s["data"], filetype="pdf")
        page = doc[n]
        if zoom:
            pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
        else:
            pix = page.get_pixmap(matrix=pymupdf.Matrix(220 / page.rect.width, 220 / page.rect.width), alpha=False)
        data = pix.tobytes("jpeg", jpg_quality=80)
        doc.close()
        return send_file(io.BytesIO(data), mimetype="image/jpeg")
    im = img_tools.to_rgb(s["frames"][n])
    im.thumbnail((260, 260))
    im.save(b, "JPEG", quality=80)
    b.seek(0)
    return send_file(b, mimetype="image/jpeg")


# -------------------------------------------------------------------- PDF
@app.post("/api/pdf/compress")
@api
def pdf_compress():
    data, name = pdf_in()
    out, notes = pdf_tools.compress_pdf(data, kb_target(), request.form.get("preset", "balanced"),
                                        request.form.get("raster") == "1")
    notes.insert(0, f"{kb(len(data))} -> {kb(len(out))}.")
    return reply(out, "pdf", name + "_compressed", len(data), notes)


@app.post("/api/pdf/merge")
@api
def pdf_merge():
    blobs = [f.read() for f in request.files.getlist("files")]
    if len(blobs) < 2:
        raise ValueError("Add at least two PDFs.")
    out = pdf_tools.merge_pdfs(blobs)
    return reply(out, "pdf", "merged", sum(map(len, blobs)), [f"Merged {len(blobs)} files."])


@app.post("/api/pdf/split")
@api
def pdf_split():
    data, name = pdf_in()
    out, ext = pdf_tools.extract_pdf(data, request.form.get("spec", ""), request.form.get("mode", "single"))
    return reply(out, ext, name + "_extract", len(data))


@app.post("/api/pdf/sign")
@api
def pdf_sign():
    data, name = pdf_in()
    sig = request.files.get("signature")
    if sig:
        raw = sig.read()
    else:
        d = request.form.get("signature_data", "")
        if "," not in d:
            raise ValueError("Provide a signature image or draw one.")
        raw = base64.b64decode(d.split(",", 1)[1])
    im = Image.open(io.BytesIO(raw)).convert("RGBA")
    # white background -> transparent so the signature does not hide the page
    px = im.load()
    if px[0, 0][3] == 255:
        for y in range(im.height):
            for x in range(im.width):
                r, g, b, a = px[x, y]
                if r > 235 and g > 235 and b > 235:
                    px[x, y] = (r, g, b, 0)
    buf = io.BytesIO()
    im.save(buf, "PNG")
    out, n = pdf_tools.sign_pdf(data, buf.getvalue(), json.loads(request.form.get("placements", "[]")),
                                request.form.get("use_fields") == "1")
    return reply(out, "pdf", name + "_signed", len(data), [f"Signature placed {n} time(s)."])


@app.post("/api/pdf/to-word")
@api
def pdf_to_word():
    data, name = pdf_in()
    out, note = pdf_tools.pdf_to_word(data, request.form.get("spec") or None, request.form.get("ocr") == "1",
                                      request.form.get("font", ""))
    return reply(out, "docx", name, len(data), [note])


@app.post("/api/pdf/fonts")
@api
def pdf_fonts():
    from core import word_fix
    data, _ = pdf_in()
    return jsonify(word_fix.analyze_fonts(data))


@app.post("/api/pdf/to-text")
@api
def pdf_to_text():
    data, name = pdf_in()
    out = pdf_tools.pdf_to_text(data, request.form.get("spec") or None, request.form.get("ocr") == "1")
    return reply(out, "txt", name, len(data))


@app.post("/api/pdf/remove-password")
@api
def pdf_unlock():
    f = request.files.get("file")
    if not f:
        raise ValueError("Choose a PDF first.")
    data = f.read()
    out = pdf_tools.remove_password(data, request.form.get("password", ""))
    return reply(out, "pdf", stem(f, "_unlocked"), len(data), ["Password removed - opens without a password."])


@app.post("/api/pdf/protect")
@api
def pdf_protect():
    f = request.files.get("file")
    if not f:
        raise ValueError("Choose a PDF first.")
    data = f.read()
    out = pdf_tools.protect_pdf(data, request.form.get("password", ""), request.form.get("owner") or None,
                                request.form.get("allow_print") == "1", request.form.get("allow_copy") == "1",
                                request.form.get("allow_edit") == "1")
    return reply(out, "pdf", stem(f, "_protected"), len(data), ["Encrypted with AES-256."])


@app.post("/api/pdf/ocr")
@api
def pdf_ocr():
    data, name = pdf_in()
    out, pages, words = pdf_tools.ocr_pdf(data, request.form.get("spec") or None,
                                          int(request.form.get("dpi", 200)), request.form.get("redo") != "1")
    note = (f"Text layer added to {pages} page(s), {words} words recognised." if pages
            else "Nothing to do - every page already has text.")
    return reply(out, "pdf", name + "_searchable", len(data), [note])


@app.post("/api/pdf/to-pptx")
@api
def pdf_to_pptx():
    data, name = pdf_in()
    out, note = convert.pdf_to_pptx(data, request.form.get("mode", "exact"), int(request.form.get("dpi", 200)))
    return reply(out, "pptx", name, len(data), [note])


@app.post("/api/pptx/to-pdf")
@api
def pptx_to_pdf():
    f = request.files.get("file")
    if not f:
        raise ValueError("Choose a PowerPoint file first.")
    data = f.read()
    return reply(convert.pptx_to_pdf(data), "pdf", stem(f), len(data))


# ------------------------------------------------------------------ images
@app.post("/api/image/compress")
@api
def image_compress():
    f = request.files.get("file")
    if not f:
        raise ValueError("Choose an image first.")
    data = f.read()
    w, h = request.form.get("width"), request.form.get("height")
    out, notes = img_tools.compress_image(
        data, kb_target(), int(request.form.get("quality", 85)),
        int(w) if w else None, int(h) if h else None, request.form.get("fit", "none"))
    notes.insert(0, f"{kb(len(data))} -> {kb(len(out))}.")
    return reply(out, "jpg", stem(f, "_compressed"), len(data), notes)


@app.post("/api/image/merge")
@api
def image_merge():
    blobs = [f.read() for f in request.files.getlist("files")]
    if len(blobs) < 2:
        raise ValueError("Add at least two images.")
    out, ext = img_tools.merge_images(blobs, request.form.get("output", "pdf"), request.form.get("page", "original"),
                                      request.form.get("direction", "vertical"), request.form.get("fmt", "jpeg"))
    return reply(out, ext, "merged", sum(map(len, blobs)), [f"Merged {len(blobs)} files."])


@app.post("/api/image/split")
@api
def image_split():
    s = sess(request.form.get("id"))
    picks = parse_pages(request.form.get("spec", ""), len(s["frames"]))
    out, ext = img_tools.split_images(s["frames"], picks, request.form.get("mode", "separate"),
                                      request.form.get("fmt", "jpeg"))
    return reply(out, ext, s["name"] + "_selected")


# ------------------------------------------------------------------ crypto
@app.post("/api/crypto/encode")
@api
def crypto_encode():
    j = request.get_json(force=True)
    return jsonify(word=crypto_msg.encode(j.get("password"), j.get("keyword")))


@app.post("/api/crypto/decode")
@api
def crypto_decode():
    j = request.get_json(force=True)
    return jsonify(password=crypto_msg.decode(j.get("word"), j.get("keyword")))


# ------------------------------------------------------- app lifecycle
@app.post("/api/ping")
def ping():
    HEART["last"], HEART["bye"] = time.time(), 0
    return "", 204


@app.post("/api/bye")
def bye():
    HEART["bye"] = time.time()
    return "", 204


@app.get("/api/version")
def version():
    return jsonify(version=VERSION)


@app.get("/api/update/check")
@api
def update_check():
    return jsonify(updater.check())


@app.post("/api/update/install")
@api
def update_install():
    v = updater.install()
    threading.Timer(1.5, QUIT.set).start()   # app closes, helper swaps the exe and restarts it
    return jsonify(ok=True, version=v)


if __name__ == "__main__":
    from launcher import main
    main()
