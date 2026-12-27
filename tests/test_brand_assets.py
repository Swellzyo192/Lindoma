"""Lindoma branding must work at standard Windows icon sizes."""

import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "src" / "lindoma" / "assets"


def test_icon_contains_all_windows_sizes():
    data = (ASSETS / "lindoma.ico").read_bytes()
    reserved, kind, count = struct.unpack_from("<HHH", data)
    assert (reserved, kind, count) == (0, 1, 7)
    dimensions = set()
    for i in range(count):
        width, height, _, _, _, _, length, offset = struct.unpack_from(
            "<BBBBHHII", data, 6 + 16 * i
        )
        dimensions.add((width or 256, height or 256))
        assert length > 0 and 6 + 16 * count <= offset <= len(data) - length
    assert dimensions == {(n, n) for n in (16, 24, 32, 48, 64, 128, 256)}


def test_brand_is_present_in_raster_and_gui():
    assert (ASSETS / "lindoma.png").read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    gui = (ROOT / "src/lindoma/ui/app.py").read_text(encoding="utf-8")
    assert '"lindoma.ico"' in gui
    assert "setWindowIcon(icon)" in gui
