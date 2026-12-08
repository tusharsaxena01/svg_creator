#!/usr/bin/env python3
"""Turn a screenshot of a flat logo/icon into an SVG (one colour or several).

Usage: python svg_creator.py screenshot.png [-o logo.svg] [options]

Pipeline: grayscale -> upscale (smoother curves from low-res screenshots)
-> threshold (Otsu unless given) -> decide which side is the logo (the
side NOT touching the image border) -> crop -> potrace -> SVG path.
With --colors N>1 the threshold step is replaced by quantizing to N colours
plus background; each colour is traced as its own stacked layer.
"""
import argparse
import re
import sys
from pathlib import Path

import numpy as np
import potrace
from PIL import Image

MAX_WORK_PIXELS = 40_000_000  # bounds memory/time of the pure-Python tracer
HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")


def otsu(gray: np.ndarray) -> int:
    hist = np.bincount(gray.ravel(), minlength=256).astype(float)
    total, levels = hist.sum(), np.arange(256)
    w0 = np.cumsum(hist)
    m0 = np.cumsum(hist * levels)
    w1 = total - w0
    with np.errstate(divide="ignore", invalid="ignore"):
        between = (m0[-1] * w0 / total - m0) ** 2 / (w0 * w1)
    return int(np.nanargmax(between))


def foreground_mask(gray: np.ndarray, threshold: int | None,
                    invert: bool | None) -> tuple[np.ndarray, int]:
    t = otsu(gray) if threshold is None else threshold
    dark = gray < t
    if invert is None:
        border = np.concatenate([dark[0], dark[-1], dark[:, 0], dark[:, -1]])
        invert = border.mean() > 0.5  # border mostly dark -> logo is the light part
    return (~dark if invert else dark), t


def hex_color(rgb) -> str:
    return "#%02x%02x%02x" % tuple(int(v) for v in rgb)


def flatten(img: Image.Image) -> Image.Image:
    """RGB with any transparency composited onto white (hidden pixels are often black)."""
    if img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info):
        bg = Image.new("RGBA", img.size, "white")
        return Image.alpha_composite(bg, img.convert("RGBA")).convert("RGB")
    return img.convert("RGB")


def single_layer(rgb, threshold, invert, color):
    gray = np.asarray(rgb.convert("L"))
    mask, t = foreground_mask(gray, threshold, invert)
    if not mask.any():
        raise ValueError("no foreground found; try --threshold or --invert")
    if color is None:
        # Median of the solid interior: skip anti-aliased edge pixels near the threshold.
        dist = np.abs(gray[mask].astype(int) - t)
        color = hex_color(np.median(np.asarray(rgb)[mask][dist >= np.median(dist)], axis=0))
    return [(color, mask)]


def solid_pixels(rgb: Image.Image, tol: int = 12) -> np.ndarray:
    """Pixels matching all 8 neighbours: drops anti-aliased edges and 1-2 px lines (grids)."""
    a = np.asarray(rgb).astype(np.int16)
    p = np.pad(a, ((1, 1), (1, 1), (0, 0)), mode="edge")
    h, w = a.shape[:2]
    ok = np.ones((h, w), bool)
    for dy in (0, 1, 2):
        for dx in (0, 1, 2):
            ok &= (np.abs(p[dy:dy + h, dx:dx + w] - a) <= tol).all(axis=2)
    return a[ok].astype(np.uint8) if ok.any() else a.reshape(-1, 3).astype(np.uint8)


def dominant_colours(px: np.ndarray, k: int, min_dist: int = 48) -> list[int]:
    """Up to k most frequent colours, each at least min_dist (RGB max-diff) from the others.

    Frequency-ranked rather than median-cut: in flat logos the background
    dwarfs everything, and median-cut would spend palette slots on
    background shades instead of the small logo colours.
    """
    b = px.astype(np.int32) >> 3
    key = (b[:, 0] << 10) | (b[:, 1] << 5) | b[:, 2]  # 5-bit-per-channel bins
    counts = np.bincount(key, minlength=1 << 15)
    with np.errstate(invalid="ignore"):
        means = np.stack([np.bincount(key, px[:, c], 1 << 15) for c in range(3)], 1) / counts[:, None]
    chosen = []
    for i in np.argsort(-counts)[:np.count_nonzero(counts)]:
        if all(np.abs(means[i] - c).max() >= min_dist for c in chosen):
            chosen.append(means[i])
            if len(chosen) == k:
                break
    return [int(round(v)) for c in chosen for v in c]


def nearest_index(a: np.ndarray, palette: np.ndarray, allowed: np.ndarray | None = None,
                  chunk: int = 1 << 20) -> tuple[np.ndarray, np.ndarray]:
    """Exact nearest palette entry per pixel, plus its squared distance.

    `allowed` (optional, same shape, uint16 bitmask of palette indices)
    restricts each pixel's choice. Pillow's palette mapping is approximate,
    hence numpy; chunked to bound memory.
    """
    flat = a.reshape(-1, 3).astype(np.int32)
    allow = None if allowed is None else allowed.reshape(-1)
    bits = np.arange(len(palette), dtype=np.uint16)
    idx = np.empty(len(flat), np.uint8)
    dist = np.empty(len(flat), np.int32)
    for i in range(0, len(flat), chunk):
        d = ((flat[i:i + chunk, None, :] - palette[None]) ** 2).sum(axis=2)
        if allow is not None:
            d[((allow[i:i + chunk, None] >> bits) & 1) == 0] = np.iinfo(np.int32).max
        idx[i:i + chunk] = d.argmin(axis=1)
        dist[i:i + chunk] = d.min(axis=1)
    return idx.reshape(a.shape[:-1]), dist.reshape(a.shape[:-1])


def labels_nearby(idx: np.ndarray) -> np.ndarray:
    """uint16 bitmask of the labels present in each pixel's 3x3 neighbourhood."""
    bits = (np.uint16(1) << idx.astype(np.uint16))
    p = np.pad(bits, 1, mode="edge")
    h, w = idx.shape
    out = np.zeros_like(bits)
    for dy in (0, 1, 2):
        for dx in (0, 1, 2):
            out |= p[dy:dy + h, dx:dx + w]
    return out


def box_sum(m: np.ndarray, r: int) -> np.ndarray:
    """Count of True pixels in the (2r+1)^2 window around each pixel (integral image)."""
    c = np.pad(m.astype(np.int32).cumsum(0).cumsum(1), ((1, 0), (1, 0)))
    h, w = m.shape
    y0, y1 = np.clip(np.arange(h) - r, 0, h), np.clip(np.arange(h) + r + 1, 0, h)
    x0, x1 = np.clip(np.arange(w) - r, 0, w), np.clip(np.arange(w) + r + 1, 0, w)
    return c[y1][:, x1] - c[y0][:, x1] - c[y1][:, x0] + c[y0][:, x0]


BLEND_DIST = 48 ** 2  # squared RGB distance beyond which a pixel counts as an edge blend


def resolve_blends(idx, dist, k, r, max_dist=BLEND_DIST):
    """Relabel blend pixels (far from every palette colour) with the most common
    confident label within r px. A blend of two colours can be nearest to an
    unrelated third one (orange+navy ~ red); without this it forms a ring.
    Confident thin details keep their label."""
    confident = dist <= max_dist
    best_n = np.zeros(idx.shape, np.int32)
    best = idx.copy()
    for i in range(k):
        n = box_sum(confident & (idx == i), r)
        win = n > best_n
        best[win], best_n[win] = i, n[win]
    return np.where(confident | (best_n == 0), idx, best).astype(np.uint8)


def dilate(mask: np.ndarray, r: int) -> np.ndarray:
    """Square binary dilation by r pixels (separable shifts; no scipy needed)."""
    out = mask.copy()
    for axis in (0, 1):
        base = out.copy()
        for k in range(1, r + 1):
            out[(slice(k, None),) if axis == 0 else (slice(None), slice(k, None))] |= \
                base[(slice(None, -k),) if axis == 0 else (slice(None), slice(None, -k))]
            out[(slice(None, -k),) if axis == 0 else (slice(None), slice(None, -k))] |= \
                base[(slice(k, None),) if axis == 0 else (slice(None), slice(k, None))]
    return out


def colour_layers(rgb, n, source=None, seam=2):
    """Quantize to n logo colours + background; return stacked (colour, mask) layers.

    The palette is the dominant solid colours of `source` (the un-upscaled image),
    then every pixel of `rgb` is snapped to its nearest palette colour, so
    edge blends split between their neighbours instead of forming a layer.
    The background is the entry most common on the border. Layers are ordered
    largest-first and each mask also extends `seam` px under the layers
    painted after it, so neighbouring colours overlap instead of leaving
    hairline gaps, without peeking out round those layers' outer edges.
    """
    colours = dominant_colours(solid_pixels(source or rgb), n + 1)
    k = len(colours) // 3
    palette = np.array(colours, np.int32).reshape(k, 3)
    # Blends are resolved at source resolution (16x cheaper than upscaled).
    # Each upscaled pixel then picks its nearest colour among those found
    # around it at source resolution: smooth sub-pixel edges, no stray colours.
    src = source or rgb
    idx, dist = nearest_index(np.asarray(src), palette)
    idx = resolve_blends(idx, dist, k, r=2)
    if src is not rgb:
        f = rgb.width // src.width
        up = lambda m: np.repeat(np.repeat(m, f, 0), f, 1)
        near = labels_nearby(idx)
        edge = up((near & (near - 1)) != 0)  # >1 colour nearby; elsewhere the label is settled
        idx = up(idx)
        idx[edge], _ = nearest_index(np.asarray(rgb)[edge], palette, up(near)[edge])

    border = np.concatenate([idx[0], idx[-1], idx[:, 0], idx[:, -1]])
    bg = np.bincount(border, minlength=k).argmax()
    counts = np.bincount(idx.ravel(), minlength=k)
    ids = sorted((i for i in range(k) if i != bg and counts[i]), key=lambda i: -counts[i])
    if not ids:
        raise ValueError("no foreground found; the image looks like a single colour")
    layers = []
    for j, i in enumerate(ids):
        own = idx == i
        above = np.isin(idx, ids[j + 1:])
        layers.append((hex_color(colours[3 * i:3 * i + 3]), own | (dilate(own, seam) & above)))
    return layers


def to_path_data(mask: np.ndarray, s: int, speckle: int) -> str:
    # potracer traces False pixels as ink, hence the inversion.
    curves = potrace.Bitmap(~mask).trace(turdsize=speckle * s, alphamax=1.0,
                                         opticurve=True, opttolerance=0.2)
    pt = lambda p: f"{p.x / s:.2f} {p.y / s:.2f}"
    d = []
    for c in curves:
        d.append("M" + pt(c.start_point))
        for seg in c.segments:
            d.append(f"L{pt(seg.c)} L{pt(seg.end_point)}" if seg.is_corner
                     else f"C{pt(seg.c1)} {pt(seg.c2)} {pt(seg.end_point)}")
        d.append("Z")
    return "".join(d)


def trace(img: Image.Image, *, threshold=None, invert=None, color=None, colors=1,
          scale=4, speckle=20, crop=True, label="Logo") -> str:
    """colors=1: threshold/invert/color apply. colors>1: n-colour layered trace."""
    rgb = src = flatten(img)
    s = max(1, min(scale, int((MAX_WORK_PIXELS / (rgb.width * rgb.height)) ** 0.5)))
    rgb = rgb.resize((rgb.width * s, rgb.height * s), Image.LANCZOS)
    layers = single_layer(rgb, threshold, invert, color) if colors == 1 else colour_layers(rgb, colors, src, seam=2 * s)

    if crop:
        ys, xs = np.nonzero(layers[0][1] if colors == 1 else np.logical_or.reduce([m for _, m in layers]))
        pad = 8 * s
        box = (slice(max(ys.min() - pad, 0), ys.max() + pad + 1),
               slice(max(xs.min() - pad, 0), xs.max() + pad + 1))
        layers = [(c, m[box]) for c, m in layers]

    h, w = (round(v / s) for v in layers[0][1].shape)
    paths = "".join(f'<path fill="{c}" fill-rule="evenodd" d="{d}"/>'
                    for c, m in layers if (d := to_path_data(m, s, speckle)))
    label = label.replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;")
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" '
            f'height="{h}" role="img" aria-label="{label}">{paths}</svg>\n')


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("input", type=Path)
    ap.add_argument("-o", "--output", type=Path, help="default: <input>.svg")
    ap.add_argument("-t", "--threshold", type=int, help="0-255 cut-off (default: automatic)")
    pol = ap.add_mutually_exclusive_group()
    pol.add_argument("--invert", dest="invert", action="store_true", default=None,
                     help="logo is lighter than the background")
    pol.add_argument("--no-invert", dest="invert", action="store_false",
                     help="logo is darker than the background")
    ap.add_argument("-c", "--color", help="fill as #rrggbb (default: sampled from logo)")
    ap.add_argument("-n", "--colors", type=int, default=1,
                    help="logo colours to keep, 1-8 (default 1; >1 ignores -t/-c/--invert)")
    ap.add_argument("--scale", type=int, default=4, help="upscale factor, 1-8 (default 4)")
    ap.add_argument("--speckle", type=int, default=20, help="drop blobs under N px (default 20)")
    ap.add_argument("--no-crop", dest="crop", action="store_false", help="keep full canvas")
    ap.add_argument("--label", default="Logo", help="accessible name (aria-label)")
    a = ap.parse_args(argv)

    if a.threshold is not None and not 0 <= a.threshold <= 255:
        ap.error("--threshold must be 0-255")
    if a.color is not None and not HEX_COLOR.match(a.color):
        ap.error("--color must look like #1a2b3c")
    if not 1 <= a.colors <= 8:
        ap.error("--colors must be 1-8")
    if not 1 <= a.scale <= 8:
        ap.error("--scale must be 1-8")
    if a.speckle < 0:
        ap.error("--speckle must be >= 0")

    try:
        with Image.open(a.input) as img:
            svg = trace(img, threshold=a.threshold, invert=a.invert, color=a.color, colors=a.colors,
                        scale=a.scale, speckle=a.speckle, crop=a.crop, label=a.label)
    except (OSError, ValueError, Image.DecompressionBombError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    out = a.output or a.input.with_suffix(".svg")
    out.write_text(svg)
    print(f"wrote {out} ({len(svg) // 1024} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
