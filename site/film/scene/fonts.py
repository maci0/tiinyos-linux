# /// script
# requires-python = ">=3.12"
# dependencies = ["fonttools==4.69.1", "brotli==1.2.1"]
# ///
"""Cut fixed weights from the site's web fonts, for Blender and Pillow: fonts.py OUT_DIR"""

import sys
from pathlib import Path

from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont

SOURCE = Path(__file__).resolve().parents[2] / "fonts"
WEIGHTS = {"suse": ("suse", 400), "suse-medium": ("suse", 560), "suse-bold": ("suse", 700), "mono": ("suse-mono", 400), "mono-bold": ("suse-mono", 700)}

out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
for name, (source, weight) in WEIGHTS.items():
    font = TTFont(SOURCE / f"{source}.woff2")
    font.flavor = None
    instantiateVariableFont(font, {"wght": weight}, inplace=True)
    font.save(out / f"{name}.ttf")
