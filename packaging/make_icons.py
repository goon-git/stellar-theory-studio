"""
Build the app icons (macOS .icns and Windows .ico) from the Stellar Theory logo.

The logo is tall, so it is centred on a square tile in the Studio's background
colour. Run from anywhere; icons are written to packaging/build/.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
LOGO = ROOT / "logo" / "exports" / "stellar_theory_logo_white_transparent.png"
OUT_DIR = Path(__file__).resolve().parent / "build"
BACKGROUND = (30, 32, 37, 255)  # #1E2025, the Studio window colour
SIZE = 1024


def make_tile() -> Image.Image:
    tile = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    # macOS icons sit inside a rounded square with some margin; Windows uses the same art.
    margin = SIZE // 10
    ImageDraw.Draw(tile).rounded_rectangle(
        (margin, margin, SIZE - margin, SIZE - margin), radius=SIZE // 5, fill=BACKGROUND
    )
    logo = Image.open(LOGO).convert("RGBA")
    logo.thumbnail((int(SIZE * 0.62), int(SIZE * 0.62)), Image.LANCZOS)
    tile.alpha_composite(logo, ((SIZE - logo.width) // 2, (SIZE - logo.height) // 2))
    return tile


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    tile = make_tile()
    tile.save(OUT_DIR / "StellarTheoryStudio.icns", format="ICNS")
    tile.save(
        OUT_DIR / "StellarTheoryStudio.ico",
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    tile.save(OUT_DIR / "icon_preview.png")
    print(f"Icons written to {OUT_DIR}")


if __name__ == "__main__":
    main()
