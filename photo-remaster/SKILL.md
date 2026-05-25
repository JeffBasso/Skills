---
name: photo-remaster
description: >-
  Batch-remaster, restore, enhance, and sequence folders of photographs. Use
  this skill whenever the user wants to improve, fix, clean up, or modernize
  photos in bulk - faded or scanned old prints, dull or badly-exposed shots,
  grainy/noisy pictures, soft images, whole photo albums - OR to reorder and
  rename a set of photos into a numbered sequence for a slideshow, album, or
  video. Triggers include "remaster my photos", "restore these old pictures",
  "fix the color and exposure on these", "enhance this folder of images",
  "clean up my scans", "make these photos look better", "put these photos in
  order", "rename these in sequence", "number these photos for a slideshow",
  or any request to color-correct, denoise, sharpen, upscale, reorder, or
  batch-rename many images at once. Use it even when the user only points at a
  folder of images and asks for an improvement or a reordering, and even when
  they name just one of those goals rather than all.
---

# Photo Remaster

Restores and enhances batches of photographs with an adaptive pipeline. It
measures each image first, then applies only the corrections that image needs,
so clean modern photos are barely touched while faded scans get a full
restoration. Originals are never modified - results go to a separate folder.
It can also reorder and renumber a set of photos into a clean sequence - handy
when the photos are headed for a slideshow, album, or video.

## What it does to each image

Seven stages, every one scaled to a per-image measurement:

1. **Auto colour + tone** - a blended per-channel percentile stretch that fixes
   exposure, contrast, and colour cast together (this is what removes the
   magenta/yellow fade on old prints).
2. **Exposure** - a damped gamma nudge, only for genuinely dark or bright shots.
3. **Local contrast** - a mild CLAHE pass for depth.
4. **Saturation** - a gentle boost, only for visibly faded colour.
5. **Denoise** - an edge-preserving pass, only for measurably grainy images.
6. **Upscale** - small images (under 1500px) are doubled with Lanczos.
7. **Sharpen** - an adaptive unsharp mask; soft images get more, crisp ones less.

It auto-orients from EXIF, preserves EXIF dates, and saves JPEGs at quality 95.

## Dependencies

The scripts need Python with `numpy`, `opencv-python` (cv2), `Pillow`, and
`piexif`. If a run fails on imports, install them:

```bash
pip install --break-system-packages numpy opencv-python-headless Pillow piexif
```

## Workflow

Follow these steps in order. They mirror a careful manual remaster: look
first, process, then verify.

### 1. Locate the photo folder

Identify the folder of images to work on. If you do not yet have file access,
request it. The pipeline reads common formats (`.jpg .jpeg .png .bmp .tif
.tiff .webp`) from the top level of the folder.

### 2. Survey a sample first

Before processing everything, look at 6-10 images spread across the set so you
understand what you are dealing with - faded prints, dark phone snapshots,
clean scans, and B&W portraits all need different amounts of work. Open them
directly with your image viewer.

Do not create thumbnail or scratch folders inside the user's photo folder - it
clutters their originals. If an image is genuinely too large for your viewer,
downscale a copy into the output folder (created in step 3), never the source.

This sets expectations and helps you judge the results afterwards.

### 3. Run the remaster pipeline

The engine is `scripts/remaster.py`. Basic run (processes everything, writes to
`<folder>/Remastered`):

```bash
python3 scripts/remaster.py "PHOTO_FOLDER"
```

**If your shell kills long-running commands** (for example a 45-second limit),
use `--budget` and loop. The script checkpoints progress and resumes, so call
it repeatedly until it prints `ALL DONE`:

```bash
python3 scripts/remaster.py "PHOTO_FOLDER" --budget 35
# repeat the SAME command until output starts with "ALL DONE"
```

Useful options:

- `--out DIR` - choose a different output folder.
- `--reset` - clear the resume checkpoint and reprocess from scratch (use this
  if you change the pipeline and want fresh output).
- `--files NAME ...` - process only specific filenames (good for quick tests
  or for re-doing a single photo).
- `--quality Q` - JPEG output quality, 1-100 (default 95).

Each run prints how many images were processed and how many errors occurred.
A per-image log and metrics live in `<output>/.remaster_state/`.

### 4. Build the before/after proof pages

Always check the results before declaring done - and produce a proof document
the user can review and sign off on. `scripts/make_proof.py` builds a
multi-page PDF that places every original next to its remastered version:

```bash
python3 scripts/make_proof.py "PHOTO_FOLDER" "PHOTO_FOLDER/Remastered"
```

This writes `Remastered/_before_after_proof.pdf` - the full set, three pairs
per printable page, with a title strip up front. Options:

- `--sample N` - include only N evenly-spaced pairs. Use this for a quick
  visual check on a large set before committing to the full proof.
- `--per-page N` - before/after pairs per page (default 3).
- `--out PATH` - choose a different PDF path.
- `--title TEXT` - the title shown on page 1.

Open the PDF (start with `--sample 8` if the set is large) and check there are
no blown highlights, wrong colour casts, or plastic-looking over-smoothing. If
the remaster run reported errors, check `.remaster_state/progress.log`.

### 5. Report back

Tell the user how many photos were remastered, where they are, and flag any
files that errored. Share the proof PDF so they can see every before/after.

### 6. Reorder and rename for a sequence (optional)

When the photos need to end up in a deliberate order with sequential filenames
- for a slideshow, a ceremony video, or a printed album - the skill bundles an
interactive tool: `assets/photo-reorder.html`.

Copy `assets/photo-reorder.html` somewhere the user can open it (their working
folder is ideal) and tell them to open it in a web browser. They drop the
photos in, drag the tiles into the order they want, set the numbering (start
number, zero-padding, optional prefix and separator, whether to keep the
original name), and the tool generates a rename script - PowerShell, Batch, or
Bash - to download and run inside the photo folder. It previews HEIC and TIFF
files too, and uses a two-pass rename (every file to a temporary name first,
then temp to final) so new numbered names never collide with existing files.
The tool loads its drag-and-drop and image-decoding libraries from a CDN, so
it needs an internet connection the first time it is opened.

This pairs naturally with remastering: remaster the folder first (steps 1-5),
then feed the contents of the `Remastered` folder into the reorder tool.

If the desired order is purely mechanical - alphabetical, or by date taken -
you do not need the tool. Sort the files yourself and rename them directly,
but still use a two-pass rename so sequential names cannot overwrite an
existing file.

## Tuning

The pipeline is deliberately conservative, but it is easy to adjust inside
`scripts/remaster.py` (the `remaster()` function) - every stage is commented:

- **Too strong / too punchy overall** - lower the per-channel colour strength
  `w` (stage 1, default `0.6`) toward `0.4`, and the CLAHE blend weight
  (stage 3) toward `0.3`.
- **Not enough pop** - raise those, or widen stage 1 percentiles.
- **Skin looks oversaturated** - lower the stage 4 boost cap (`0.18`).
- **Over-sharpened halos** - lower the stage 7 `amount` cap (`0.95`).
- **A single photo came out wrong** - re-tune, then re-run just that file with
  `--files "that photo.jpg"` (no `--reset` needed; `--files` always overwrites).

After any change, re-run with `--reset` and rebuild the proof pages.

## Bundled files

- `scripts/remaster.py` - the remastering engine (step 3).
- `scripts/make_proof.py` - the before/after proof PDF builder (step 4).
- `assets/photo-reorder.html` - interactive drag-to-reorder and sequential
  rename tool (step 6).

## Notes

- Originals are never written to. Safe to re-run.
- The output folder name defaults to `Remastered`; the resume state is in a
  hidden `.remaster_state` subfolder there.
- Only top-level images are processed (not subfolders).
- B&W photos are detected automatically and skip the colour stages.
- The proof PDF and the `.remaster_state` folder are skipped automatically, so
  re-running the proof builder never includes its own output.
