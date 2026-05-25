#!/usr/bin/env python3
"""Adaptive batch photo remastering.

For every image in a folder this measures exposure, contrast, colour cast,
noise, sharpness and saturation, then applies corrections scaled to what each
image actually needs -- good photos are touched lightly, faded scans get more
work. It auto-corrects colour, recovers tonal range, denoises, sharpens and
upscales small images. Originals are never modified; results are written to a
separate output folder.

Usage
-----
    python3 remaster.py SRC_DIR [options]

Options
    --out DIR        Output folder (default: SRC_DIR/Remastered)
    --budget SECS    Stop after ~SECS seconds, then exit cleanly. Run again to
                     resume where it left off. Use this in shells that kill
                     long commands (e.g. a 45s limit -> --budget 35). Default
                     0 = process everything in one run.
    --reset          Start over (clears the resume checkpoint).
    --files A B ...  Process only these specific filenames (ignores resume).
    --quality Q      JPEG quality for output, 1-100 (default 95).

The script is resumable: progress is checkpointed, so re-running continues
from where it stopped. It prints "ALL DONE n/n" once every image is finished.
State (log, checkpoint, metrics) lives in OUT_DIR/.remaster_state/.
"""
import os
import sys
import time
import json
import argparse
import traceback
from multiprocessing import Pool, cpu_count

import numpy as np
import cv2
from PIL import Image, ImageOps
import piexif

EXTS = (".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp")
CFG = {}  # populated in main(); inherited by worker processes via fork


# ----------------------------- analysis ----------------------------------
def immerkaer_noise(gray):
    """Robust per-image noise sigma estimate (Immerkaer 1996)."""
    H, W = gray.shape
    if H < 5 or W < 5:
        return 0.0
    M = np.array([[1, -2, 1], [-2, 4, -2], [1, -2, 1]], dtype=np.float32)
    conv = cv2.filter2D(gray.astype(np.float32), -1, M)
    s = np.sum(np.abs(conv))
    return float(s * np.sqrt(0.5 * np.pi) / (6.0 * (W - 2) * (H - 2)))


def is_grayscale(bgr):
    """True when the colour channels are nearly identical (a B&W photo)."""
    b, g, r = cv2.split(bgr.astype(np.int16))
    d = np.abs(b - g) + np.abs(g - r)
    return float(np.mean(d)) < 6.0


def sharpness(gray):
    """Variance of the Laplacian -- higher means crisper."""
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


# ----------------------------- pipeline ----------------------------------
def remaster(bgr):
    """Run the adaptive pipeline. Returns (remastered_bgr, info dict).

    Every stage scales its strength to a measurement, so a clean modern photo
    barely changes while a faded scan gets a full restoration.
    """
    info = {}
    info["w"], info["h"] = int(bgr.shape[1]), int(bgr.shape[0])
    gscale = is_grayscale(bgr)
    info["bw"] = gscale

    # --- 1. auto tone + colour: blended per-channel percentile stretch ----
    # Stretching each RGB channel to the same range fixes exposure, contrast
    # AND colour cast at once (a magenta-faded print has a weak green channel;
    # stretching green back up neutralises the cast). Blending 60% of that
    # per-channel correction with a neutral luminance stretch keeps the result
    # from going clinical on photos with an intentional tint.
    f = bgr.astype(np.float32)
    chans = cv2.split(f)
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)
    nlo = float(np.percentile(gray, 0.4))
    nhi = float(np.percentile(gray, 99.7))
    w = 0.0 if gscale else 0.6
    los, his, fixed = [], [], []
    for c in chans:
        lo_c = float(np.percentile(c, 0.4))
        hi_c = float(np.percentile(c, 99.7))
        los.append(round(lo_c, 1))
        his.append(round(hi_c, 1))
        elo = w * lo_c + (1 - w) * nlo
        ehi = w * hi_c + (1 - w) * nhi
        if ehi - elo < 1:
            ehi = elo + 1
        oc = (c - elo) * (252.0 / (ehi - elo)) + 3.0
        fixed.append(np.clip(oc, 0, 255))
    bgr = cv2.merge(fixed).astype(np.uint8)
    info["lo"], info["hi"] = los, his

    # --- 2. exposure / gamma toward a balanced midtone -------------------
    # Only nudge images that are genuinely too dark or too bright; a
    # high-key portrait at mean ~160 is left alone. Correction is damped to
    # 50% so it never fully flattens the scene's intended mood.
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    mean = float(np.mean(gray))
    info["mean"] = round(mean, 1)
    if mean < 106 or mean > 166:
        m = min(max(mean / 255.0, 0.06), 0.94)
        g = np.log(m) / np.log(128 / 255.0)          # >1 brightens
        g = float(np.clip(1 + (g - 1) * 0.5, 0.7, 1.5))
        lut = np.array([((i / 255.0) ** (1.0 / g)) * 255 for i in range(256)],
                       dtype=np.uint8)
        bgr = cv2.LUT(bgr, lut)
        info["gamma"] = round(g, 2)
    else:
        info["gamma"] = 1.0

    # --- 3. local contrast (mild CLAHE, partial blend) -------------------
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
    L, A, B = cv2.split(lab)
    L2 = cv2.createCLAHE(clipLimit=1.5, tileGridSize=(8, 8)).apply(L)
    L = cv2.addWeighted(L, 0.55, L2, 0.45, 0)
    bgr = cv2.cvtColor(cv2.merge([L, A, B]), cv2.COLOR_LAB2BGR)

    # --- 4. gentle saturation recovery for faded colour ------------------
    if not gscale:
        hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV).astype(np.float32)
        Hh, S, V = cv2.split(hsv)
        ms = float(np.mean(S))
        boost = 1.0
        if ms < 85:
            boost = 1.0 + min((85 - ms) / 85.0, 1.0) * 0.18
        S = np.clip(S * boost, 0, 255)
        bgr = cv2.cvtColor(cv2.merge([Hh, S, V]).astype(np.uint8),
                           cv2.COLOR_HSV2BGR)
        info["sat_boost"] = round(boost, 2)
    else:
        info["sat_boost"] = 1.0

    # --- 5. denoise (strength scaled to measured noise) ------------------
    # Most photos skip this entirely; only visibly grainy ones get an
    # edge-preserving bilateral pass.
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    sigma = immerkaer_noise(gray)
    info["noise"] = round(sigma, 2)
    if sigma > 2.2:
        strength = float(np.clip((sigma - 1.6) * 12.0, 12.0, 65.0))
        bgr = cv2.bilateralFilter(bgr, 7, strength, 6)
        info["denoise"] = round(strength, 1)
    else:
        info["denoise"] = 0.0

    # --- 6. upscale small images -----------------------------------------
    h0, w0 = bgr.shape[:2]
    if max(h0, w0) < 1500:
        bgr = cv2.resize(bgr, (w0 * 2, h0 * 2),
                         interpolation=cv2.INTER_LANCZOS4)
        info["upscaled"] = "2x"
    else:
        info["upscaled"] = "no"

    # --- 7. adaptive unsharp mask ----------------------------------------
    # Soft images get more sharpening; already-crisp ones get little.
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    shp = sharpness(gray)
    info["sharpness"] = round(shp, 0)
    amount = float(np.clip(1.25 - shp / 480.0, 0.30, 0.95))
    blur = cv2.GaussianBlur(bgr, (0, 0), 1.2)
    bgr = cv2.addWeighted(bgr, 1 + amount, blur, -amount, 0)
    info["sharpen"] = round(amount, 2)

    return bgr, info


# ----------------------------- io worker ---------------------------------
def process_one(name):
    """Load -> remaster -> save one file. Returns (name, status, secs, info)."""
    t0 = time.time()
    src = os.path.join(CFG["src"], name)
    dst = os.path.join(CFG["dst"], name)
    try:
        pil = ImageOps.exif_transpose(Image.open(src))   # bake in rotation
        rgb = np.array(pil.convert("RGB"))
        bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)

        out, info = remaster(bgr)
        out_pil = Image.fromarray(cv2.cvtColor(out, cv2.COLOR_BGR2RGB))

        ext = os.path.splitext(name)[1].lower()
        if ext == ".png":
            out_pil.save(dst, "PNG", compress_level=6)
        elif ext in (".jpg", ".jpeg"):
            exif_bytes = None
            try:
                ed = piexif.load(src)
                if piexif.ImageIFD.Orientation in ed.get("0th", {}):
                    ed["0th"][piexif.ImageIFD.Orientation] = 1
                ed["thumbnail"] = None                   # stale after resize
                exif_bytes = piexif.dump(ed)
            except Exception:
                exif_bytes = None
            kw = dict(quality=CFG["quality"], subsampling=0)
            if exif_bytes:
                kw["exif"] = exif_bytes
            out_pil.save(dst, "JPEG", **kw)
        else:
            out_pil.save(dst)                            # keep other formats
        return name, "OK", time.time() - t0, info
    except Exception as e:
        return name, "ERR: %s" % e, time.time() - t0, \
            {"tb": traceback.format_exc()}


def main():
    ap = argparse.ArgumentParser(description="Adaptive batch photo remastering")
    ap.add_argument("src", help="folder of images to remaster")
    ap.add_argument("--out", default=None, help="output folder")
    ap.add_argument("--budget", type=float, default=0.0,
                    help="seconds per run before stopping (0 = no limit)")
    ap.add_argument("--reset", action="store_true",
                    help="clear the resume checkpoint and start over")
    ap.add_argument("--files", nargs="+", default=None,
                    help="process only these filenames")
    ap.add_argument("--quality", type=int, default=95,
                    help="JPEG output quality 1-100")
    a = ap.parse_args()

    src = os.path.abspath(a.src)
    if not os.path.isdir(src):
        sys.exit("error: source folder not found: " + src)
    dst = os.path.abspath(a.out) if a.out else os.path.join(src, "Remastered")
    state = os.path.join(dst, ".remaster_state")
    os.makedirs(state, exist_ok=True)
    CFG["src"], CFG["dst"], CFG["quality"] = src, dst, max(1, min(100, a.quality))

    LOG = os.path.join(state, "progress.log")
    DONE = os.path.join(state, "done.txt")
    RJ = os.path.join(state, "results.json")

    allfiles = sorted(f for f in os.listdir(src)
                      if f.lower().endswith(EXTS)
                      and os.path.isfile(os.path.join(src, f)))
    total = len(allfiles)
    if total == 0:
        sys.exit("error: no images found in " + src)

    if a.files is not None:
        todo, use_ckpt = list(a.files), False
    else:
        use_ckpt = True
        if a.reset:
            open(DONE, "w").close()
            json.dump([], open(RJ, "w"))
        done = set()
        if os.path.exists(DONE):
            done = set(l.strip() for l in open(DONE) if l.strip())
        todo = [f for f in allfiles if f not in done]

    t0 = time.time()
    with open(LOG, "a") as lf:
        lf.write("RUN %s  todo=%d/%d budget=%.0fs%s\n" % (
            time.strftime("%H:%M:%S"), len(todo), total, a.budget,
            "  [RESET]" if a.reset else ""))
    if not todo:
        with open(LOG, "a") as lf:
            lf.write("ALL DONE %d/%d\n" % (total, total))
        print("ALL DONE %d/%d" % (total, total))
        return

    results = []
    if os.path.exists(RJ):
        try:
            results = json.load(open(RJ))
        except Exception:
            results = []

    processed = 0
    workers = max(1, min(cpu_count(), 4))
    with Pool(workers) as pool:
        for name, status, dt, info in pool.imap_unordered(process_one, todo):
            processed += 1
            results.append((name, status, dt, info))
            if use_ckpt:
                with open(DONE, "a") as df:
                    df.write(name + "\n")
            with open(LOG, "a") as lf:
                lf.write("  %-9s %5.1fs %s | %s\n" % (
                    status[:9], dt, name,
                    json.dumps(info) if status == "OK"
                    else str(info.get("tb", ""))[-260:]))
            if a.files is None and a.budget and time.time() - t0 > a.budget:
                break
        pool.terminate()

    json.dump(results, open(RJ, "w"), indent=1)
    ndone = total
    if use_ckpt and os.path.exists(DONE):
        ndone = len(set(l.strip() for l in open(DONE) if l.strip()))
    errs = sum(1 for r in results if r[1] != "OK")
    with open(LOG, "a") as lf:
        lf.write("  batch end: +%d this run, %d/%d done, %d errors\n" % (
            processed, ndone, total, errs))
    if not use_ckpt:
        print("processed %d file(s)  (errors: %d)" % (processed, errs))
    elif ndone >= total:
        print("ALL DONE %d/%d  (errors: %d)" % (ndone, total, errs))
    else:
        print("processed %d this run, %d/%d done  (errors: %d)" % (
            processed, ndone, total, errs))


if __name__ == "__main__":
    main()
