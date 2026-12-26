# /// script
# requires-python = ">=3.12"
# dependencies = ["pillow"]
# ///
"""Draw the terminal the laptop shows: screens.py OUT_DIR FONT_DIR

The text is the recorded output of `tiinyos status` with a box connected (site/src/page/terminal.json).
"""

import json
import re
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

REPO = Path(__file__).resolve().parents[3]
OUT, FONTS = Path(sys.argv[1]), Path(sys.argv[2])
SIZE = (2560, 1720)
DEEP, SNOW, HAZE, INK = (6, 26, 36), (238, 244, 247), (157, 188, 203), (11, 42, 56)
EM = 66


def fact(path: str, pattern: str) -> str:
    found = re.search(pattern, (REPO / path).read_text())
    if found is None:
        raise SystemExit(f"{path} no longer matches {pattern}")
    return found[1]


FACTS = {
    "desktop": fact("fetch/main.go", r'version: "([\d.]+)",\s+url:\s+"https://files\.tiinycdn\.com'),
    "launcher": fact("repackage/cli.go", r'const version = "([^"]+)"'),
    "electron": fact("fetch/runtimecheck/runtime.go", r'const Version = "([^"]+)"'),
}


def terminal(typed: int | None) -> Image.Image:
    """The window with `typed` characters of the command, or with its answer."""
    image = Image.new("RGB", SIZE, DEEP)
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, SIZE[0], 92), fill=INK)
    small = ImageFont.truetype(str(FONTS / "mono.ttf"), 38)
    draw.text((SIZE[0] / 2, 46), "~", font=small, fill=HAZE, anchor="mm")
    plain, bold = (ImageFont.truetype(str(FONTS / f"{name}.ttf"), EM) for name in ("mono", "mono-bold"))
    step, line = plain.getlength("M"), round(EM * 1.5)
    x0, y = 110, 190
    command = "tiinyos status"
    draw.text((x0, y), "$", font=plain, fill=HAZE)
    shown = command if typed is None else command[:typed]
    draw.text((x0 + 2 * step, y), shown, font=plain, fill=SNOW)
    if typed is not None:
        x = x0 + (2 + len(shown)) * step
        draw.rectangle((x, y + 4, x + step, y + EM + 10), fill=SNOW)
        return image
    y += round(line * 1.6)
    text = json.loads((REPO / "site/src/page/terminal.json").read_text())["status, connected"]["wide"].format(**FACTS)
    for row in text.split("\n"):
        x, font, fill = x0, plain, SNOW
        for piece in re.split(r"(\x1b\[[\d;]*m)", row):
            if piece.startswith("\x1b"):
                codes = piece[2:-1].split(";")
                font, fill = (bold if codes[0] == "1" else plain), (HAZE if codes[0] == "2" else SNOW)
                if codes[0] == "38":
                    fill = tuple(int(c) for c in codes[2:5])
                continue
            for char in piece:
                if char in "▀█":
                    draw.rectangle((x, y - 8, x + step, y - 8 + (line if char == "█" else line / 2)), fill=fill)
                elif char != " ":
                    draw.text((x, y), char, font=font, fill=fill)
                x += step
        y += line
    draw.text((x0, y + line // 2), "$", font=plain, fill=HAZE)
    draw.rectangle((x0 + 2 * step, y + line // 2 + 4, x0 + 3 * step, y + line // 2 + EM + 10), fill=SNOW)
    return image


OUT.mkdir(parents=True, exist_ok=True)
for count in range(len("tiinyos status") + 1):
    terminal(count).save(OUT / f"typed{count:02d}.png")
terminal(None).save(OUT / "answer.png")
