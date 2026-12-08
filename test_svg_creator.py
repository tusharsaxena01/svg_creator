import re
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

import svg_creator

NS = "{http://www.w3.org/2000/svg}"


def sample(fg, bg, grid=None):
    """A ring + a square, optionally on a faint grid like a design canvas."""
    img = Image.new("RGB", (200, 120), bg)
    d = ImageDraw.Draw(img)
    if grid:
        for x in range(0, 200, 20):
            d.line([(x, 0), (x, 120)], fill=grid)
    d.ellipse([20, 20, 100, 100], outline=fg, width=12)
    d.rectangle([130, 40, 170, 80], fill=fg)
    return img


def paths(svg):
    p = ET.fromstring(svg).find(f"{NS}path")
    return p, len(re.findall("M", p.get("d")))


class TraceTest(unittest.TestCase):
    def test_dark_logo_on_grid(self):
        p, n = paths(svg_creator.trace(sample("#111111", "#ffffff", grid="#dddddd")))
        self.assertEqual(n, 3)  # ring outer + ring hole + square; grid ignored
        self.assertEqual(p.get("fill"), "#111111")

    def test_light_logo_on_dark_is_auto_detected(self):
        p, n = paths(svg_creator.trace(sample("#f0f0f0", "#101010")))
        self.assertEqual(n, 3)
        self.assertEqual(p.get("fill"), "#f0f0f0")

    def test_crop_shrinks_viewbox(self):
        svg = svg_creator.trace(sample("#000000", "#ffffff"))
        w, h = map(int, ET.fromstring(svg).get("viewBox").split()[2:])
        self.assertLess(w, 200)
        self.assertLessEqual(h, 120)

    def test_blank_image_rejected(self):
        with self.assertRaises(ValueError):
            svg_creator.trace(Image.new("RGB", (50, 50), "white"), threshold=10)

    def test_label_is_escaped(self):
        svg = svg_creator.trace(sample("#000000", "#ffffff"), label='a"><script>')
        self.assertEqual(ET.fromstring(svg).get("aria-label"), 'a"><script>')


def two_colour(bg="#ffffff", grid=None):
    img = Image.new("RGB", (200, 120), bg)
    d = ImageDraw.Draw(img)
    if grid:
        for x in range(0, 200, 20):
            d.line([(x, 0), (x, 120)], fill=grid)
    d.rectangle([20, 20, 110, 100], fill="#e01010")   # big red square
    d.ellipse([130, 40, 170, 80], fill="#1030e0")      # small blue circle
    d.ellipse([50, 45, 80, 75], fill="#1030e0")        # blue dot on top of red
    return img


def close(hex_a, hex_b, tol=40):
    a = [int(hex_a[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(hex_b[i:i + 2], 16) for i in (1, 3, 5)]
    return all(abs(x - y) <= tol for x, y in zip(a, b))


class MultiColourTest(unittest.TestCase):
    def fills(self, svg):
        return [p.get("fill") for p in ET.fromstring(svg).findall(f"{NS}path")]

    def test_two_colours_largest_layer_first(self):
        fills = self.fills(svg_creator.trace(two_colour(), colors=2))
        self.assertEqual(len(fills), 2)
        self.assertTrue(close(fills[0], "#e01010"), fills)
        self.assertTrue(close(fills[1], "#1030e0"), fills)

    def test_dark_background_and_grid_dropped(self):
        for img in (two_colour(bg="#101010"), two_colour(grid="#e4e4e4")):
            fills = self.fills(svg_creator.trace(img, colors=2))
            self.assertEqual(len(fills), 2, fills)
            self.assertFalse(any(close(f, "#101010") or close(f, "#ffffff") for f in fills), fills)

    def test_lower_layer_runs_under_seams_only(self):
        (_, red), (_, blue) = svg_creator.colour_layers(two_colour(), 2, seam=3)
        # Under the blue dot's rim (where it meets red) -> covered, so no gap at the seam.
        self.assertTrue(red[60, 51] and blue[60, 51])
        # Under the separate blue circle (touches only background) -> not covered,
        # otherwise a red fringe would peek out round its edge.
        self.assertFalse(red[40:81, 130:171].any())

    def test_edge_blends_do_not_snap_to_a_third_colour(self):
        # Orange-on-navy anti-aliased edges average to a colour nearest *red*;
        # they must join orange or navy, not form a red ring round the ellipse.
        big = Image.new("RGB", (1600, 1000), "#fafafa")
        d = ImageDraw.Draw(big)
        d.polygon([(100, 100), (500, 100), (300, 400)], fill="#d62828")
        d.rounded_rectangle([800, 300, 1400, 600], 60, fill="#1d3557")
        d.ellipse([1000, 380, 1200, 520], fill="#f4a300")
        small = big.resize((400, 250), Image.LANCZOS)
        up = small.resize((1600, 1000), Image.LANCZOS)
        layers = dict(svg_creator.colour_layers(up, 3, small, seam=0))
        red = next(m for c, m in layers.items() if close(c, "#d62828"))
        self.assertFalse(red[300:600, 800:1400].any())

    def test_dilate(self):
        m = np.zeros((7, 7), bool)
        m[3, 3] = True
        self.assertEqual(svg_creator.dilate(m, 2).sum(), 25)
        self.assertEqual(svg_creator.dilate(m, 0).sum(), 1)

    def test_single_colour_image_rejected(self):
        with self.assertRaises(ValueError):
            svg_creator.trace(Image.new("RGB", (40, 40), "white"), colors=3)

    def test_transparent_png_uses_white_background(self):
        img = Image.new("RGBA", (120, 80), (0, 0, 0, 0))  # transparent *black*
        ImageDraw.Draw(img).rectangle([30, 20, 90, 60], fill=(200, 20, 20, 255))
        for n in (1, 2):
            fills = self.fills(svg_creator.trace(img, colors=n))
            self.assertTrue(fills and all(close(f, "#c81414") for f in fills), (n, fills))


class CliTest(unittest.TestCase):
    def test_roundtrip_and_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp, "shot.png")
            sample("#000000", "#ffffff").save(src)
            self.assertEqual(svg_creator.main([str(src), "-c", "#ff0000"]), 0)
            self.assertEqual(paths(src.with_suffix(".svg").read_text())[0].get("fill"), "#ff0000")
            for bad in (["-c", "red"], ["-t", "300"], ["--scale", "0"], ["-n", "9"]):
                with self.assertRaises(SystemExit):
                    svg_creator.main([str(src), *bad])
            Path(tmp, "junk.png").write_bytes(b"not an image")
            self.assertEqual(svg_creator.main([str(Path(tmp, "junk.png"))]), 1)


if __name__ == "__main__":
    unittest.main()
