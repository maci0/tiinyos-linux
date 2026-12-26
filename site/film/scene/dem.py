# /// script
# requires-python = ">=3.12"
# dependencies = ["rasterio", "numpy", "scipy"]
# ///
"""Fetch the terrain behind the monument: dem.py OUT_DIR

Reads two windows of the Reference Elevation Model of Antarctica (REMA v2 mosaics, Polar Geospatial
Center, CC BY 4.0) around 71.87 S 6.9 E, and turns them so rows run into the cirque and
columns run to its north side. Writes land.npy (2 m cells) and far.npy (10 m cells).
"""

import os
import sys
from pathlib import Path

os.environ.update(
    GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
    CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif",
    GDAL_NUM_THREADS="8",
    GDAL_HTTP_MERGE_CONSECUTIVE_RANGES="YES",
    GDAL_HTTP_USERAGENT="film-assets/1.0",
)

import numpy as np
import rasterio
from numpy.typing import NDArray
from rasterio.windows import from_bounds
from scipy.ndimage import distance_transform_edt, median_filter

SOURCE = "/vsicurl/https://pgc-opendata-dems.s3.us-west-2.amazonaws.com/rema/mosaics/v2.0"
FOOT = (239122.0, 1971404.0)
VOID = -9000


def window(url: str, cell: int, back: int, ahead: int, side: int) -> NDArray[np.float32]:
    """Metres behind, ahead of and to each side of the monument, which faces grid west."""
    x, y = FOOT
    with rasterio.open(url) as data:
        area = from_bounds(x - ahead, y - side, x + back, y + side, data.transform)
        shape = (2 * side // cell, (back + ahead) // cell)
        cut = data.read(1, window=area, boundless=True, fill_value=-9999, out_shape=shape)
    void = cut < VOID
    print(url.rsplit("/", 1)[1], cut.shape, f"void {void.mean():.5f}, {cut[~void].min():.0f} to {cut.max():.0f} m")
    if void.any():
        cut = cut[tuple(distance_transform_edt(void, return_distances=False, return_indices=True))]
    smooth = median_filter(cut, 5)
    cut = np.where(np.abs(cut - smooth) > 3 * cell, smooth, cut)
    return cut[::-1, ::-1].T.astype(np.float32)


if __name__ == "__main__":
    out = Path(sys.argv[1])
    np.save(out / "land.npy", window(f"{SOURCE}/2m/50_33/50_33_2_1_2m_v2.0_dem.tif", 2, 1400, 8000, 4400))
    np.save(out / "far.npy", window(f"{SOURCE}/10m/50_33/50_33_10m_v2.0_dem.tif", 10, 12000, 20000, 16000))
