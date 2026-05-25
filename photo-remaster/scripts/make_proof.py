#!/usr/bin/env python3
"""Build a multi-page before/after PROOF PDF for a remastered photo set.

Every original is placed next to its remastered version so the whole job can
be reviewed and signed off at a glance. Pages are Letter-sized and printable.

Usage
-----
    python3 make_proof.py SRC_DIR REMASTERED_DIR [options]

Options
    --out PATH        Output PDF (default: REMASTERED_DIR/_before_after_proof.pdf)
    --per-page N      Before/after pairs per page (default 3)
    --sample N        Only include N evenly-spaced pairs (default: every image)
    --title TEXT      Title shown on the cover strip of page 1

Originals are read but never modified.
"""
import os
import io
import sys
import time
import argparse

from PIL import Image, ImageOps, ImageDraw, ImageFont

EXTS = (".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp")

# Letter portrait at 150 dpi
PAGE_W, PAGE_H = 1275, 1650
MARGIN = 54
GAP = 26
INK = (33, 33, 33)
MUTED = (110, 110, 110)
BEFORE_C = (170, 30, 30)
AFTER_C = (20, 120, 45)
LINE = (210, 210, 210)


def font(size, bold=False):
    """A readable font, falling back gracefully across environments."""
    paths = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans%s.ttf" % ("-Bold" if bold else ""),
        "/usr/share/fonts/truetype/liberation/LiberationSans%s.ttf"
        % ("-Bold" if bold else "-Regular"),
    ]
    for p in paths:
        if os.path.exists(p):
            return ImageFont.truetype(p, size)
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def collect(src, rem):
    """Filenames present in both folders, excluding generated artifacts."""
    skip = {"_before_after_review.jpg", "_before_after_proof.pdf"}
    out = []
    for f in sorted(os.listdir(rem)):
        if f in skip or f.startswith("."):
            continue
        if not f.lower().endswith(EXTS):
            continue
        if os.path.isfile(os.path.join(src, f)) and \
           os.path.isfile(os.path.join(rem, f)):
            out.append(f)
    return out


def fit(im, box_w, box_h):
    """Resize to fit inside the box, preserving aspect ratio."""
    r = min(box_w / im.width, box_h / im.height)
    return im.resize((max(1, int(im.width * r)), max(1, int(im.height * r))))


def draw_pair(page, draw, name, src, rem, x, y, w, h):
    """Render one before/after row inside the rectangle (x, y, w, h)."""
    label_h = 30
    cap_h = 26
    half = (w - GAP) // 2
    img_h = h - label_h - cap_h
    fams = font(20, bold=True)
    fcap = font(18)

    draw.text((x, y), "BEFORE", font=fams, fill=BEFORE_C)
    draw.text((x + half + GAP, y), "AFTER", font=fams, fill=AFTER_C)

    for i, (folder, bx) in enumerate([(src, x), (rem, x + half + GAP)]):
        try:
            im = Image.open(os.path.join(folder, name))
            if folder == src:
                im = ImageOps.exif_transpose(im)
            im = im.convert("RGB")
        except Exception:
            continue
        thumb = fit(im, half, img_h)
        ox = bx + (half - thumb.width) // 2
        oy = y + label_h + (img_h - thumb.height) // 2
        page.paste(thumb, (ox, oy))
        draw.rectangle([ox, oy, ox + thumb.width, oy + thumb.height],
                       outline=LINE)

    cap = name if len(name) <= 64 else name[:61] + "..."
    draw.text((x, y + label_h + img_h + 4), cap, font=fcap, fill=MUTED)


def build_page(names, src, rem, per_page, idx, total_pages, title, n_photos):
    """Render a single proof page as an RGB image."""
    page = Image.new("RGB", (PAGE_W, PAGE_H), (255, 255, 255))
    d = ImageDraw.Draw(page)

    top = MARGIN
    if idx == 0:
        d.text((MARGIN, top), title, font=font(34, bold=True), fill=INK)
        top += 44
        sub = "%d photos  -  %d pages  -  generated %s" % (
            n_photos, total_pages, time.strftime("%B %d, %Y"))
        d.text((MARGIN, top), sub, font=font(18), fill=MUTED)
        top += 28
    else:
        d.text((MARGIN, top), "Before / After Proof",
                font=font(22, bold=True), fill=MUTED)
        top += 34
    d.line([MARGIN, top, PAGE_W - MARGIN, top], fill=LINE, width=2)
    top += 18

    foot_y = PAGE_H - MARGIN - 22
    d.line([MARGIN, foot_y - 8, PAGE_W - MARGIN, foot_y - 8],
           fill=LINE, width=1)
    d.text((MARGIN, foot_y), "Photo Remaster", font=font(16), fill=MUTED)
    pg = "Page %d of %d" % (idx + 1, total_pages)
    fp = font(16)
    w = d.textlength(pg, font=fp)
    d.text((PAGE_W - MARGIN - w, foot_y), pg, font=fp, fill=MUTED)

    area_h = (foot_y - 14) - top
    row_h = area_h // per_page
    for i, name in enumerate(names):
        draw_pair(page, d, name, src, rem,
                  MARGIN, top + i * row_h,
                  PAGE_W - 2 * MARGIN, row_h - GAP)
    return page


def main():
    ap = argparse.ArgumentParser(description="Before/after proof PDF")
    ap.add_argument("src")
    ap.add_argument("rem")
    ap.add_argument("--out", default=None)
    ap.add_argument("--per-page", type=int, default=3)
    ap.add_argument("--sample", type=int, default=0)
    ap.add_argument("--title", default="Photo Remaster - Before / After Proof")
    a = ap.parse_args()

    src, rem = os.path.abspath(a.src), os.path.abspath(a.rem)
    out = a.out or os.path.join(rem, "_before_after_proof.pdf")
    names = collect(src, rem)
    if not names:
        sys.exit("error: no before/after pairs found")
    if a.sample and a.sample < len(names):
        step = len(names) / a.sample
        names = [names[int(i * step)] for i in range(a.sample)]

    per_page = max(1, a.per_page)
    chunks = [names[i:i + per_page] for i in range(0, len(names), per_page)]
    total_pages = len(chunks)

    buffers = []          # keep JPEG buffers alive for the PDF writer
    pages = []
    for idx, chunk in enumerate(chunks):
        page = build_page(chunk, src, rem, per_page, idx, total_pages,
                          a.title, len(names))
        buf = io.BytesIO()
        page.save(buf, "JPEG", quality=82)
        buf.seek(0)
        buffers.append(buf)
        pages.append(Image.open(buf))

    pages[0].save(out, "PDF", save_all=True, append_images=pages[1:],
                  resolution=150.0)
    mb = os.path.getsize(out) / 1e6
    print("proof PDF: %s  (%d pairs, %d pages, %.1f MB)"
          % (out, len(names), total_pages, mb))


if __name__ == "__main__":
    main()
