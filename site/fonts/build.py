#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["fonttools==4.69.1", "brotli==1.2.1"]
# ///
"""Subset the upstream variable fonts from github.com/SUSE/suse-font.

build.py SUSE[wght].ttf SUSEMono[wght].ttf

SUSE Mono's 1 has a rounded hook and reads as l in /v1, so this gives it a diagonal
flag.
"""

import pathlib
import sys
from itertools import chain

from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.subset import Options, Subsetter
from fontTools.ttLib import TTFont

HERE = pathlib.Path(__file__).parent
TEXT = "U+0020-007E U+00A0 U+00A9 U+00B7 U+00D7 U+0131 U+2013 U+2018-2019 U+201C-201D U+2026 U+2190-2193"

Point = tuple[int, int]
# Stem and flag, then base, at wght 100 and 800.
THIN: list[list[Point]] = [
    [(300, 13), (300, 664), (140, 567), (124, 592), (302, 700), (330, 700), (330, 13)],
    [(93, 0), (93, 28), (537, 28), (537, 0)],
]
BOLD: list[list[Point]] = [
    [(241, 56), (241, 545), (138, 483), (72, 592), (250, 700), (396, 700), (396, 56)],
    [(88, 0), (88, 125), (545, 125), (545, 0)],
]


def straighten_one(font: TTFont) -> None:
    (heavy,) = font["gvar"].variations["one"]  # reads the old outline's point count
    pen = TTGlyphPen(None)
    for contour in THIN:
        pen.moveTo(contour[0])
        for point in contour[1:]:
            pen.lineTo(point)
        pen.closePath()
    font["glyf"]["one"] = pen.glyph()
    pairs = zip(chain(*THIN), chain(*BOLD), strict=True)
    phantom: list[Point] = [(0, 0)] * 4
    heavy.coordinates = [(b[0] - a[0], b[1] - a[1]) for a, b in pairs] + phantom


def build(source: str, target: str) -> None:
    font = TTFont(source)
    if target == "suse-mono.woff2":
        straighten_one(font)
    options = Options(layout_features=["*"], notdef_outline=True, drop_tables=["meta"])
    subsetter = Subsetter(options)
    ranges = (part[2:].split("-") for part in TEXT.split())
    subsetter.populate(unicodes=[c for r in ranges for c in range(int(r[0], 16), int(r[-1], 16) + 1)])
    subsetter.subset(font)
    font.flavor = "woff2"
    font.save(HERE / target)


if __name__ == "__main__":
    build(sys.argv[1], "suse.woff2")
    build(sys.argv[2], "suse-mono.woff2")
