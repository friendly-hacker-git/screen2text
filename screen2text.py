#!/usr/bin/env python3
# Made with Open Code (AI) for the world
"""
Screen2Text - the screen reader for AI agents.

Converts what a screen SHOWS into text that language models can READ.
Built for AI agents that have no vision: every output is plain text,
every element comes with click-ready coordinates.

Input (one of):
    screen2text image.png                 file (PNG/JPEG/BMP/PPM/TGA/...)
    screen2text --capture                 grab the current screen
    screen2text --qmp 127.0.0.1:7149       QEMU screendump via QMP
                                           (WinBoat / dockur / plain QEMU)

Output modes (--mode):
    layout    text in reading order + UI elements with coordinates (default)
    elements  only the UI elements (buttons, boxes, bars, panels)
    grid      ASCII raster image (see the structure at a glance)
    ocr       raw OCR text only (fast, minimal)
    describe  short plain-language summary
    json      everything as machine-readable JSON

Examples:
    screen2text screenshot.png
    screen2text dump.ppm --mode layout
    screen2text --capture --mode grid --width 110
    screen2text --qmp 127.0.0.1:7149 --dumpdir /tmp --mode elements
    screen2text --qmp 127.0.0.1:7149 --ppm /tmp/dump.ppm --mode json

Requirements:  Python 3.8+, Pillow (pip install pillow).
Optional:      tesseract-ocr (word-perfect text; without it Screen2Text
               still delivers grid, colors, elements and structure).

Exit codes:    0 success   1 usage error   2 input/capture error
               3 image could not be parsed
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

try:
    from PIL import Image, ImageOps
except ImportError:
    sys.stderr.write(
        "Screen2Text needs Pillow:  pip install pillow  (or apt install python3-pil)\n")
    sys.exit(2)

VERSION = "0.1.0"
BANNER = "Made with Open Code (AI) for the world"

# luminance ramp for the ASCII grid (dark -> bright)
RAMP = " .:-=+*#%@"


# ----------------------------------------------------------------------------
# input helpers
# ----------------------------------------------------------------------------

def load_image(path):
    """Load any Pillow-supported image (incl. PPM from QEMU screendump)."""
    try:
        im = Image.open(path)
        im.load()
    except Exception as e:
        sys.stderr.write(f"cannot open image: {e}\n")
        sys.exit(3)
    return im


def qmp_screendump(host, port, outdir, guest_path=None, read_path=None):
    """Ask a running QEMU (QMP) for a pixel-perfect screendump (PPM).
    guest_path: where QEMU should write (its own filesystem view, e.g.
                "/storage/dump.ppm" inside a dockur/WinBoat container)
    read_path:  the same file from OUR view (e.g. the host bind mount)"""
    import socket
    gpath = guest_path or os.path.join(outdir, "screen2text-dump.ppm")
    rpath = read_path or gpath
    try:
        s = socket.create_connection((host, port), timeout=10)
    except Exception as e:
        sys.stderr.write(f"cannot connect to QMP {host}:{port}: {e}\n")
        sys.exit(2)
    f = s.makefile("rw", encoding="utf-8", newline="\n")
    f.readline()  # greeting

    def cmd(obj):
        f.write(json.dumps(obj) + "\n")
        f.flush()
        while True:
            line = f.readline()
            if not line:
                return None
            d = json.loads(line)
            if "return" in d or "error" in d:
                return d

    cmd({"execute": "qmp_capabilities"})
    r = cmd({"execute": "screendump", "arguments": {"filename": gpath}})
    s.close()
    if not r or "error" in r:
        sys.stderr.write("QMP screendump failed: %s\n" % (r or "no answer"))
        sys.exit(2)
    # wait for the file to appear (QEMU writes asynchronously; a busy
    # machine can take a while - poll up to 30 s)
    for _ in range(150):
        if os.path.isfile(rpath) and os.path.getsize(rpath) > 100:
            return rpath
        time.sleep(0.2)
    sys.stderr.write("screendump file never appeared\n")
    sys.exit(2)


def capture_screen(tmpdir):
    """Grab the current screen with the platform's built-in helper."""
    candidates = []
    if sys.platform.startswith("win"):
        ps = (
            "Add-Type -AssemblyName System.Windows.Forms,System.Drawing;"
            "$b = [System.Windows.Forms.SystemInformation]::VirtualScreen;"
            "$bm = New-Object System.Drawing.Bitmap($b.Width, $b.Height);"
            "$g = [System.Drawing.Graphics]::FromImage($bm);"
            "$g.CopyFromScreen($b.X, $b.Y, 0, 0, $bm.Size);"
            "$bm.Save('%s');" % os.path.join(tmpdir, "capture.png")
        )
        candidates.append(["powershell", "-NoProfile", "-Command", ps])
    elif sys.platform == "darwin":
        candidates.append(["screencapture", "-x", os.path.join(tmpdir, "capture.png")])
    else:
        candidates.append(["grim", os.path.join(tmpdir, "capture.png")])          # wlroots
        candidates.append(["gnome-screenshot", "-f", os.path.join(tmpdir, "capture.png")])
        candidates.append(["spectacle", "-b", "-n", "-o",
                            os.path.join(tmpdir, "capture.png")])                  # KDE
        candidates.append(["scrot", "-z", os.path.join(tmpdir, "capture.png")])    # X11
        candidates.append(["import", "-window", "root",
                            os.path.join(tmpdir, "capture.png")])                  # X11 ImageMagick
    for c in candidates:
        try:
            subprocess.run(c, check=True, timeout=30,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            p = os.path.join(tmpdir, "capture.png")
            if os.path.isfile(p):
                return p
        except Exception:
            continue
    sys.stderr.write(
        "no screen capture helper found (tried: " +
        ", ".join(c[0] for c in candidates) + "). Feed me a file instead.\n")
    sys.exit(2)


# ----------------------------------------------------------------------------
# analysis core
# ----------------------------------------------------------------------------

def luminance_bytes(im):
    g = im.convert("L")
    return g.size, g.tobytes()


def detect_lines(size, data, threshold=28, min_len=16, gap=7):
    """Return (hsegs, vsegs): long horizontal/vertical edge runs.
    hseg: (y, x0, x1)  vseg: (x, y0, y1)  -- screen coordinates.
    `gap` tolerates rounded corners / antialiasing holes inside a run."""
    w, h = size
    step_y = 1 if h <= 900 else 2
    step_x = 1 if w <= 1600 else 2
    hsegs, vsegs = [], []

    def runs(indices, is_edge_fn, minlen, gaptol):
        out = []
        start = None
        last_edge = None
        for i in indices:
            if is_edge_fn(i):
                if start is None:
                    start = i
                last_edge = i
            elif start is not None:
                if i - last_edge > gaptol:
                    if last_edge - start >= minlen:
                        out.append((start, last_edge))
                    start = None
        if start is not None and last_edge - start >= minlen:
            out.append((start, last_edge))
        return out

    # horizontal edges: |L(x, y) - L(x, y-1)| >= threshold -> runs along x
    prev = data[:w]
    for y in range(step_y, h, step_y):
        row = data[y * w:(y + 1) * w]
        for x0, x1 in runs(range(0, w - step_x, step_x),
                            lambda x: abs(row[x] - prev[x]) >= threshold,
                            min_len, gap):
            hsegs.append((y, x0, x1))
        prev = row

    # vertical edges: |L(x, y) - L(x-1, y)| >= threshold -> runs along y
    for x in range(step_x, w, step_x):
        col = data[x::w]                       # column x (stride = width!)
        prevcol = data[x - step_x::w]
        for y0, y1 in runs(range(0, h - step_y, step_y),
                           lambda y: abs(col[y] - prevcol[y]) >= threshold,
                           min_len, gap):
            vsegs.append((x, y0, y1))
    return hsegs, vsegs


def _iou(a, b):
    ix0, iy0 = max(a[0], b[0]), max(a[1], b[1])
    ix1, iy1 = min(a[2], b[2]), min(a[3], b[3])
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    inter = (ix1 - ix0) * (iy1 - iy0)
    aa = (a[2] - a[0]) * (a[3] - a[1])
    bb = (b[2] - b[0]) * (b[3] - b[1])
    return inter / max(1, min(aa, bb))   # containment-oriented IoU


def _border_plausible(r, ldata, w):
    """Real UI rectangles have consistent borders: on Windows 11 they are
    two-toned (light top/left + darker bottom/right - a bevel), on flat
    designs all four sides match. Text glyph 'rectangles' have random
    border colors and fail both patterns."""
    x0, y0, x1, y1 = r
    def band_mean(xa, ya, xb, yb):
        s, n = 0, 0
        for y in range(max(0, ya), min(yb + 1, (len(ldata) // w))):
            base = y * w
            for x in range(max(0, xa), min(xb + 1, w)):
                s += ldata[base + x]; n += 1
        return s / max(1, n)
    top = band_mean(x0 + 3, y0, x1 - 3, y0 + 2)
    bot = band_mean(x0 + 3, y1 - 2, x1 - 3, y1)
    lef = band_mean(x0, y0 + 3, x0 + 2, y1 - 3)
    rig = band_mean(x1 - 2, y0 + 3, x1, y1 - 3)
    flat = (abs(top - bot) < 30 and abs(lef - rig) < 30 and
            abs((top + bot) / 2 - (lef + rig) / 2) < 30)
    bevel = (abs(top - lef) < 40 and abs(bot - rig) < 40 and
             abs(top - bot) < 110 and abs(lef - rig) < 110)
    if x1 - x0 <= 35 and y1 - y0 <= 35:
        # small controls (checkboxes, fields) have uniform borders; the
        # looser bevel pattern would let text glyph boxes slip through
        return flat
    return flat or bevel


def rects_from_lines(hsegs, vsegs, ldata=None, w=None, tol=5, cover=0.65):
    """Pair up line segments into axis-aligned rectangles."""
    rects = []
    vsegs_sorted = sorted(vsegs)
    for i, (x1, y1a, y1b) in enumerate(vsegs_sorted):
        for (x2, y2a, y2b) in vsegs_sorted[i + 1:i + 400]:
            if x2 - x1 < 10:
                continue
            if x2 - x1 > 700:
                break
            if abs(y1a - y2a) > tol or abs(y1b - y2b) > tol:
                continue
            top_y = min(y1a, y2a)
            bot_y = max(y1b, y2b)
            if bot_y - top_y < 6:
                continue
            span = x2 - x1
            need = span * cover
            top_ok = any(abs(hy - top_y) <= tol and
                         min(hx1, x2) - max(hx0, x1) >= need
                         for hy, hx0, hx1 in hsegs)
            bot_ok = any(abs(hy - bot_y) <= tol and
                         min(hx1, x2) - max(hx0, x1) >= need
                         for hy, hx0, hx1 in hsegs)
            if not (top_ok and bot_ok):
                continue
            # a real control has an EMPTY interior: no other vertical line
            # may cross it (kills "rects" that span two neighbouring buttons)
            interior_cut = False
            for (vx, vy0, vy1) in vsegs_sorted[i + 1:i + 400]:
                if vx <= x1 + 6 or vx >= x2 - 6:
                    continue
                if vx > x2:
                    break
                ov = min(vy1, bot_y) - max(vy0, top_y)
                if ov >= 0.6 * (bot_y - top_y):
                    interior_cut = True
                    break
            if interior_cut:
                continue
            rects.append((x1, top_y, x2, bot_y))
    # border-plausibility: text glyph pseudo-rects have non-uniform borders
    if ldata is not None and w:
        rects = [r for r in rects if _border_plausible(r, ldata, w)]
    # deduplicate: drop near-duplicates (IoU >= 0.4 AND similar area) -
    # small real buttons inside big panels survive (area ratio kills it).
    rects.sort(key=lambda r: (r[2] - r[0]) * (r[3] - r[1]), reverse=True)
    kept = []
    for r in rects:
        ra = (r[2] - r[0]) * (r[3] - r[1])
        dup = False
        for k in kept:
            ka = (k[2] - k[0]) * (k[3] - k[1])
            if min(ra, ka) / max(1, max(ra, ka)) < 0.5:
                continue                     # very different sizes: no dupes
            if _iou(r, k) >= 0.4:
                dup = True
                break
        if not dup:
            kept.append(r)
    return kept


def classify_rect(r, im_rgb):
    x0, y0, x1, y1 = r
    w, h = x1 - x0, y1 - y0
    if 8 <= w <= 26 and 8 <= h <= 26 and abs(w - h) <= 6:
        return "checkbox"
    if 14 <= h <= 90 and 24 <= w <= 420:
        return "button"
    if 14 <= h <= 34 and w >= 320:
        return "bar"
    if h > 90 and w > 140:
        return "panel"
    return "box"


def rect_features(r, im_rgb):
    """interior mean color + focus guess (accent-filled default button)."""
    x0, y0, x1, y1 = r
    px = im_rgb.load()
    n, rs, gs, bs = 0, 0, 0, 0
    accent = 0
    for y in range(y0 + 4, max(y0 + 5, y1 - 4), 3):
        for x in range(x0 + 4, max(x0 + 5, x1 - 4), 3):
            c = px[x, y]
            rs += c[0]; gs += c[1]; bs += c[2]; n += 1
            mx, mn = max(c), min(c)
            if mx - mn > 60 and mx > 140:
                accent += 1
    if not n:
        return (0, 0, 0), 0.0
    mean = (rs // n, gs // n, bs // n)
    return mean, accent / n


def detect_fill_blobs(size, ldata):
    """Filled control regions (buttons, checkboxes, fields) via flat color
    runs merged into blobs. Immune to rounded corners and to text lines."""
    w, h = size
    step = 2 if h > 800 else 1
    live = []      # [x0, y0, x1, y1, csum, n, last_y]
    done = []
    for y in range(0, h, step):
        row = y * w
        runs = []
        x = 0
        while x < w:
            c0 = ldata[row + x]
            x2 = x + 1
            while x2 < w and abs(ldata[row + x2] - c0) < 10:
                x2 += 1
            if 24 <= x2 - x <= 430:
                runs.append((x, x2, c0))
            x = x2
        nxt = []
        for rx0, rx1, c in runs:
            joined = False
            for b in live:
                if abs(b[4] // max(1, b[5]) - c) < 14 and \
                   min(b[2], rx1) - max(b[0], rx0) >= 0.55 * (rx1 - rx0):
                    b[0] = min(b[0], rx0)
                    b[2] = max(b[2], rx1)
                    b[3] = y
                    b[4] += c
                    b[5] += 1
                    b[6] = y
                    if b not in nxt:
                        nxt.append(b)
                    joined = True
                    break
            if not joined:
                nxt.append([rx0, y, rx1, y, c, 1, y])
        for b in live:
            if b not in nxt and y - b[6] > 2 * step:
                done.append(b)
            elif b not in nxt:
                nxt.append(b)
        live = nxt
    done.extend(live)
    return [(b[0], b[1], b[2], b[3]) for b in done
            if b[5] >= 4 and 14 <= b[3] - b[1] <= 90]


def control_rects(size, ldata, im_rgb):
    """detect_fill_blobs + ring sanity -> clean clickable rects."""
    w, h = size
    cands = detect_fill_blobs(size, ldata)
    out = []
    for (x0, y0, x1, y1) in cands:
        if not (24 <= x1 - x0 <= 420 and 14 <= y1 - y0 <= 90):
            continue
        if (y1 - y0) > 26 and (x1 - x0) < 55:
            continue
        ring = []
        for x in range(x0 + 2, min(x1 - 1, w - 1), 2):
            if y0 + 2 < h:
                ring.append(ldata[(y0 + 2) * w + x])
            if 0 <= y1 - 2 < h:
                ring.append(ldata[(y1 - 2) * w + x])
        for y in range(y0 + 2, min(y1 - 1, h - 1), 2):
            ring.append(ldata[y * w + x0 + 2])
            ring.append(ldata[y * w + min(x1 - 2, w - 1)])
        if len(ring) < 6:
            continue
        mean = sum(ring) / len(ring)
        if sum(1 for v in ring if abs(v - mean) > 22) > len(ring) * 0.2:
            continue
        out.append((x0, y0, x1, y1))
    out.sort(key=lambda r: (r[2] - r[0]) * (r[3] - r[1]), reverse=True)
    kept = []
    for r in out:
        if any(_iou(r, k) >= 0.5 for k in kept):
            continue
        kept.append(r)
    return kept


def ocr_lines(path, timeout=140):
    """tesseract -> [(bbox, text, conf)]. Empty list if tesseract is missing."""
    if not shutil.which("tesseract"):
        return None
    env = dict(os.environ, OMP_THREAD_LIMIT="1")  # be nice to busy machines
    words = []
    for psm in ("3", "11"):
        try:
            out = subprocess.run(
                ["tesseract", path, "stdout", "--psm", psm, "tsv"],
                capture_output=True, text=True, timeout=timeout, env=env)
        except subprocess.TimeoutExpired:
            continue
        if out.returncode != 0:
            continue
        for ln in out.stdout.splitlines()[1:]:
            f = ln.split("\t")
            if len(f) < 12:
                continue
            try:
                conf = float(f[10])
            except ValueError:
                continue
            txt = f[11].strip()
            if conf > 35 and txt:
                words.append((int(f[6]), int(f[7]), int(f[8]), int(f[9]), txt, conf))
        if words:
            break
    # group words into lines (same row band, horizontally near)
    words.sort(key=lambda w: (w[1] // 14, w[0]))
    lines = []
    for wx, wy, ww, wh, txt, conf in words:
        cy = wy + wh // 2
        for ln in lines:
            if abs(ln[1] - cy) <= max(8, wh // 2) and not (
                    wx + ww < ln[2] - 260 or wx > ln[4] + 260):
                ln[0].append((wx, txt))
                ln[1] = (ln[1] + cy) // 2
                ln[2] = min(ln[2], wx)
                ln[3] = min(ln[3], wy)
                ln[4] = max(ln[4], wx + ww)
                ln[5] = max(ln[5], wy + wh)
                ln[6] = max(ln[6], conf)
                break
        else:
            lines.append([[(wx, txt)], cy, wx, wy, wx + ww, wy + wh, conf])
    result = []
    for ln in sorted(lines, key=lambda l: (l[3], l[2])):
        text = " ".join(t for _, t in sorted(ln[0]))
        result.append({
            "bbox": [ln[2], ln[3], ln[4], ln[5]],
            "text": text,
            "conf": ln[6],
        })
    return result


def ocr_region(im, bbox, scale=3, timeout=90, psm="6"):
    """OCR a padded region crop, upscaled + autocontrast (small-dialog
    rescue pass). Returns lines with coordinates mapped back to the
    full image."""
    if not shutil.which("tesseract"):
        return []
    w, h = im.size
    x0 = max(0, bbox[0] - 14)
    y0 = max(0, bbox[1] - 14)
    x1 = min(w, bbox[2] + 14)
    y1 = min(h, bbox[3] + 14)
    if x1 - x0 < 20 or y1 - y0 < 12:
        return []
    crop = im.convert("L").crop((x0, y0, x1, y1))
    crop = crop.resize((crop.width * scale, crop.height * scale), Image.LANCZOS)
    crop = ImageOps.autocontrast(crop)
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "c.png")
        crop.save(p)
        env = dict(os.environ, OMP_THREAD_LIMIT="1")
        try:
            out = subprocess.run(
                ["tesseract", p, "stdout", "--psm", psm, "tsv"],
                capture_output=True, text=True, timeout=timeout, env=env)
        except subprocess.TimeoutExpired:
            return []
    words = []
    for ln in out.stdout.splitlines()[1:]:
        f = ln.split("\t")
        if len(f) < 12:
            continue
        try:
            conf = float(f[10])
        except ValueError:
            continue
        txt = f[11].strip()
        if conf > 40 and txt:
            # map back: /scale + origin
            words.append((int(f[6]) // scale + x0, int(f[7]) // scale + y0,
                          int(f[8]) // scale, int(f[9]) // scale, txt, conf))
    words.sort(key=lambda w: (w[1] // 12, w[0]))
    lines = []
    for wx, wy, ww, wh, txt, conf in words:
        cy = wy + wh // 2
        for ln in lines:
            if abs(ln[1] - cy) <= max(6, wh):
                ln[0].append((wx, txt))
                ln[1] = (ln[1] + cy) // 2
                ln[2] = min(ln[2], wx)
                ln[3] = min(ln[3], wy)
                ln[4] = max(ln[4], wx + ww)
                ln[5] = max(ln[5], wy + wh)
                ln[6] = max(ln[6], conf)
                break
        else:
            lines.append([[(wx, txt)], cy, wx, wy, wx + ww, wy + wh, conf])
    return [{
        "bbox": [ln[2], ln[3], ln[4], ln[5]],
        "text": " ".join(t for _, t in sorted(ln[0])),
        "conf": ln[6],
    } for ln in sorted(lines, key=lambda l: (l[3], l[2]))]


def dominant_colors(im, n=6):
    p = im.convert("RGB").resize((200, 120)).convert(
        "P", palette=Image.ADAPTIVE, colors=n)
    pal = p.getpalette()
    counts = sorted(p.getcolors(200 * 120) or [], reverse=True)
    total = 200 * 120
    out = []
    for cnt, idx in counts[:n]:
        r, g, b = pal[idx * 3: idx * 3 + 3]
        out.append({"hex": "#%02x%02x%02x" % (r, g, b), "share": round(cnt / total, 3)})
    return out


def ascii_grid(im, width=100, ruler=False):
    g = im.convert("L")
    W, H = g.size
    cw = max(1, W // width)
    ch = cw * 2                       # characters are ~1:2 (w:h)
    rows = []
    step = 255 / (len(RAMP) - 1)
    for gy in range(0, H, ch):
        row = []
        for gx in range(0, W, cw):
            box = g.crop((gx, gy, min(gx + cw, W), min(gy + ch, H)))
            raw = box.tobytes()
            m = sum(raw) / max(1, len(raw))
            row.append(RAMP[min(len(RAMP) - 1, int(m / step))])
        rows.append("".join(row).rstrip())
    if ruler:
        head = "".join("|" if (i % 10 == 0) else " " for i in range(width))
        rows.insert(0, head)
        rows = [f"y={gy * ch:5d} {r}" for gy, r in enumerate(rows)]
        rows[0] = "       " + head
    return "\n".join(rows)


def build_report(im, path, want_ocr=True, deep_ocr=True):
    rgb = im.convert("RGB")
    size = rgb.size
    lsize, ldata = luminance_bytes(rgb)
    hsegs, vsegs = detect_lines(lsize, ldata)
    # clickable controls: sharp line pairs (rounded corners tolerated via
    # the cover threshold, pseudo text-rects killed by border plausibility)
    # plus accent-filled blobs as a safety net for Win11 default buttons.
    line_rects = rects_from_lines(hsegs, vsegs, ldata=ldata, w=lsize[0])
    accent_blobs = []
    for r in control_rects(lsize, ldata, rgb):
        _, accent = rect_features(r, rgb)
        if accent > 0.25 and all(_iou(r, k) < 0.5 for k in line_rects):
            accent_blobs.append(r)
    rects = sorted(line_rects + accent_blobs, key=lambda r: (r[1], r[0]))
    lines = ocr_lines(path) if want_ocr else []
    if lines is None:
        lines = []

    # element text comes from OCR lines inside the bbox
    def attach(rect):
        return " ".join(
            l["text"] for l in lines
            if l["bbox"][0] >= rect[0] - 6 and l["bbox"][2] <= rect[2] + 6 and
               l["bbox"][1] >= rect[1] - 6 and l["bbox"][3] <= rect[3] + 6)

    # deep pass: small text inside detected regions often survives ONLY in
    # a padded, upscaled crop - exactly the case with small dialogs.
    region_lines = []
    if want_ocr and deep_ocr and shutil.which("tesseract"):
        seen_txt = set()
        scanned = []
        for r in sorted(rects, key=lambda r: (r[2] - r[0]) * (r[3] - r[1]),
                        reverse=True):
            if (r[2] - r[0]) * (r[3] - r[1]) < 30 * 14:
                continue
            if any(_iou(r, s) > 0.55 for s in scanned):
                continue  # overlap already scanned
            if attach(r):
                scanned.append(r)
                continue  # full-image OCR already read this region
            for l in ocr_region(rgb, list(r)):
                key = (l["text"].lower(), l["bbox"][1] // 16)
                if key in seen_txt:
                    continue
                seen_txt.add(key)
                region_lines.append(l)
            scanned.append(r)
        lines = sorted(lines + region_lines, key=lambda l: (l["bbox"][1], l["bbox"][0]))

    elements = []
    for idx, r in enumerate(rects):
        kind = classify_rect(r, rgb)
        mean, accent = rect_features(r, rgb)
        text = " ".join(
            l["text"] for l in lines
            if l["bbox"][0] >= r[0] - 6 and l["bbox"][2] <= r[2] + 6 and
               l["bbox"][1] >= r[1] - 6 and l["bbox"][3] <= r[3] + 6)
        if len(text) > 140:
            text = text[:137] + "..."
        elements.append({
            "id": "E%02d" % idx,
            "type": kind,
            "bbox": [r[0], r[1], r[2], r[3]],
            "center": [(r[0] + r[2]) // 2, (r[1] + r[3]) // 2],
            "text": text.strip(),
            "fill": "#%02x%02x%02x" % mean,
            "focused": accent > 0.25,
        })
    lum = sum(ldata) / max(1, len(ldata))
    return {
        "image": {
            "file": os.path.basename(path),
            "width": size[0],
            "height": size[1],
            "theme": "light" if lum > 128 else "dark",
            "colors": dominant_colors(rgb),
        },
        "lines": lines,
        "elements": elements,
        "ocr_available": shutil.which("tesseract") is not None,
        "version": VERSION,
    }


# ----------------------------------------------------------------------------
# output renderers
# ----------------------------------------------------------------------------

def fmt_layout(rep):
    out = []
    im = rep["image"]
    out.append(f"== Screen2Text v{VERSION}  {im['width']}x{im['height']}  "
               f"theme={im['theme']}  ocr={'yes' if rep['ocr_available'] else 'NO (install tesseract-ocr)'} ==")
    out.append("colors: " + ", ".join(
        f"{c['hex']} {int(c['share']*100)}%" for c in im["colors"]))
    if rep["lines"]:
        out.append("")
        out.append("-- text (reading order) --")
        for i, l in enumerate(rep["lines"]):
            b = l["bbox"]
            out.append(f"[T{i:03d}] y={b[1]:4d}..{b[3]:<4d} x={b[0]:4d}..{b[2]:<4d}  {l['text']}")
    if rep["elements"]:
        out.append("")
        out.append("-- UI elements (center = click coordinates) --")
        for e in rep["elements"]:
            b = e["bbox"]
            foc = " FOCUSED" if e["focused"] else ""
            txt = f' text="{e["text"]}"' if e["text"] else ""
            out.append(f"[{e['id']}] {e['type'].upper():8} "
                       f"click=({e['center'][0]},{e['center'][1]}) "
                       f"bbox=[x {b[0]}..{b[2]}  y {b[1]}..{b[3]}]{txt}{foc}")
    if not rep["lines"] and not rep["elements"]:
        out.append("(no text and no rectangular elements found)")
    return "\n".join(out)


def fmt_elements(rep):
    if not rep["elements"]:
        return "(no UI elements detected)"
    out = []
    for e in rep["elements"]:
        b = e["bbox"]
        txt = f' text="{e["text"]}"' if e["text"] else ""
        out.append(f"[{e['id']}] {e['type'].upper():8} "
                   f"click=({e['center'][0]},{e['center'][1]}) "
                   f"bbox=[x {b[0]}..{b[2]}  y {b[1]}..{b[3]}]{txt}")
    return "\n".join(out)


def fmt_describe(rep):
    im = rep["image"]
    n_buttons = sum(1 for e in rep["elements"] if e["type"] == "button")
    n_boxes = sum(1 for e in rep["elements"] if e["type"] == "panel")
    n_bars = sum(1 for e in rep["elements"] if e["type"] == "bar")
    head = rep["lines"][0]["text"] if rep["lines"] else "(no text found)"
    return (
        f"Screen {im['width']}x{im['height']}, {im['theme']} theme. "
        f"Dominant colors: " +
        ", ".join(f"{c['hex']} ({int(c['share']*100)}%)" for c in im["colors"][:3]) + ". " +
        f"Detected: {n_buttons} button-like, {n_bars} bar, {n_boxes} panel elements. " +
        f"Top text line: \"{head}\"")


def selftest():
    """Deterministic self-test (no tesseract needed)."""
    from PIL import ImageDraw
    im = Image.new("RGB", (400, 300), (240, 240, 240))
    d = ImageDraw.Draw(im)
    d.rectangle([50, 50, 200, 90], fill=(227, 227, 227), outline=(105, 105, 105), width=1)
    d.rectangle([220, 50, 370, 90], fill=(76, 194, 255), outline=(105, 105, 105), width=1)
    d.rectangle([50, 150, 370, 250], fill=(255, 255, 255), outline=(160, 160, 160), width=1)
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "selftest.png")
        im.save(p)
        rep = build_report(im, p, want_ocr=False)
        btns = [e for e in rep["elements"] if e["type"] == "button"]
        panel = [e for e in rep["elements"] if e["type"] == "panel"]
        ok = True
        if len(btns) < 2:
            print("FAIL: expected 2 buttons, found", len(btns)); ok = False
        else:
            if not btns[0]["focused"] and not btns[1]["focused"]:
                print("FAIL: no focused (accent) button detected"); ok = False
            c = btns[0]["center"]
            if not (50 <= c[0] <= 200 and 50 <= c[1] <= 90):
                print("FAIL: button center wrong:", c); ok = False
        if len(panel) < 1:
            print("FAIL: expected 1 panel, found", len(panel)); ok = False
        g = ascii_grid(im, width=60)
        if len(g.splitlines()) < 5 or "#" not in g:
            print("FAIL: ascii grid suspicious"); ok = False
        # PPM round-trip (QEMU screendump format)
        pp = os.path.join(td, "t.ppm")
        im.save(pp)
        im2 = load_image(pp)
        if im2.size != (400, 300):
            print("FAIL: PPM loading broken"); ok = False
        print("SELFTEST:", "PASS" if ok else "FAIL")
        print(fmt_elements(rep))
        print(fmt_describe(rep))
        return 0 if ok else 1


# ----------------------------------------------------------------------------
# main
# ----------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(
        prog="screen2text",
        description="Screen2Text - the screen reader for AI agents "
                    "(screens become text, elements come with click coordinates).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Docs for agents: AGENTS.md in the repo. "
               "QEMU/WinBoat: screen2text --qmp HOST:PORT --ppm /dir  "
               "(the QEMU screendump is written into /dir).")
    ap.add_argument("image", nargs="?", help="image file (PNG/JPEG/BMP/PPM/...)")
    ap.add_argument("--capture", action="store_true", help="grab the current screen")
    ap.add_argument("--qmp", metavar="HOST:PORT", help="QEMU QMP address for a screendump")
    ap.add_argument("--dumpdir", default="/tmp", help="where the QMP screendump lands (default /tmp)")
    ap.add_argument("--ppm", metavar="PATH",
                    help="local file to read the QMP screendump from (bind-mount view)")
    ap.add_argument("--ppm-guest", metavar="PATH",
                    help="path QEMU itself should write to (its own namespace, "
                         "e.g. /storage/dump.ppm in a dockur/WinBoat container)")
    ap.add_argument("--mode", default="layout",
                    choices=["layout", "elements", "grid", "ocr", "describe", "json"],
                    help="output mode (default: layout)")
    ap.add_argument("--width", type=int, default=100, help="grid width in characters (default 100)")
    ap.add_argument("--no-ocr", action="store_true", help="skip tesseract (structure/colors only)")
    ap.add_argument("--ruler", action="store_true", help="annotate the grid with coordinates")
    ap.add_argument("--selftest", action="store_true", help="run the deterministic self-test")
    ap.add_argument("--version", action="version", version="screen2text " + VERSION)
    args = ap.parse_args()

    if args.selftest:
        sys.exit(selftest())

    if args.capture:
        path = capture_screen(tempfile.gettempdir())
    elif args.qmp:
        m = re.match(r"^([\w.\-]+):(\d+)$", args.qmp)
        if not m:
            sys.stderr.write("--qmp expects HOST:PORT\n")
            sys.exit(1)
        path = qmp_screendump(m.group(1), int(m.group(2)), args.dumpdir,
                               guest_path=args.ppm_guest, read_path=args.ppm)
    elif args.image:
        path = args.image
    else:
        ap.print_help()
        sys.exit(1)

    im = load_image(path)

    if args.mode == "grid":
        print(ascii_grid(im, width=max(20, min(240, args.width)), ruler=args.ruler))
        return

    rep = build_report(im, path, want_ocr=not args.no_ocr)

    if args.mode == "json":
        print(json.dumps(rep, indent=1))
    elif args.mode == "layout":
        print(fmt_layout(rep))
    elif args.mode == "elements":
        print(fmt_elements(rep))
    elif args.mode == "describe":
        print(fmt_describe(rep))
    elif args.mode == "ocr":
        if rep["lines"]:
            print("\n".join(l["text"] for l in rep["lines"]))
        else:
            print("(no text found" +
                  ("" if rep["ocr_available"] else " - tesseract is not installed") + ")")


if __name__ == "__main__":
    main()
