# photo-remaster

A skill that batch-remasters, restores, enhances, and **sequences** folders of
photographs with an adaptive image pipeline. Faded scanned prints, dull or
badly-exposed snapshots, grainy shots, and soft images are all handled - each
image is measured first, then corrected only as much as it actually needs.

## What it does

For every image, seven stages each scaled to a per-image measurement:

1. Auto colour + tone (removes magenta/yellow fade on old prints)
2. Exposure correction
3. Local contrast
4. Saturation recovery
5. Denoise
6. Upscale (small images)
7. Adaptive sharpening

Originals are never modified - results go to a separate `Remastered` folder.
A multi-page before/after **proof PDF** is produced for review. The skill also
bundles an interactive **drag-to-reorder + sequential-rename** tool for putting
photos in order for a slideshow, album, or video.

## Install

Download `photo-remaster.skill` and install it in Claude (Cowork or Claude
Code). Or copy the `photo-remaster/` folder into your skills directory.

## Use

Just ask: "remaster the photos in this folder", "restore these old scans",
"fix the colour and exposure on these", "put these photos in order". The skill
drives these pieces:

```bash
# remaster every image in a folder (resumable; --budget for time-limited shells)
python3 scripts/remaster.py "PATH/TO/PHOTOS"

# build the before/after proof PDF
python3 scripts/make_proof.py "PATH/TO/PHOTOS" "PATH/TO/PHOTOS/Remastered"
```

`assets/photo-reorder.html` opens in a browser: drop photos, drag to reorder,
and it generates a safe sequential-rename script.

Requires Python with `numpy`, `opencv-python`, `Pillow`, and `piexif`.

See `SKILL.md` for the full workflow, options, and tuning notes.
