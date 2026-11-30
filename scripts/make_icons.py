"""Generate neutral cloud brand icons (no Mail.ru trademark).

Run: venv/bin/python scripts/make_icons.py
Outputs: custom_components/mailru_cloud_backup/brand/icon.png (256x256)
         custom_components/mailru_cloud_backup/brand/icon@2x.png (512x512)
"""

from pathlib import Path

from PIL import Image, ImageDraw

BRAND = (
    Path(__file__).resolve().parents[1]
    / "custom_components"
    / "mailru_cloud_backup"
    / "brand"
)
COLOR = (74, 144, 217, 255)  # neutral blue


def cloud(size: int) -> Image.Image:
    """Draw a simple cloud silhouette on a transparent canvas."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    s = size / 256
    d.rounded_rectangle([40 * s, 130 * s, 216 * s, 185 * s], radius=28 * s, fill=COLOR)
    d.ellipse([55 * s, 105 * s, 125 * s, 175 * s], fill=COLOR)
    d.ellipse([95 * s, 70 * s, 185 * s, 160 * s], fill=COLOR)
    d.ellipse([150 * s, 105 * s, 210 * s, 165 * s], fill=COLOR)
    return img


def main() -> None:
    """Write both icon sizes."""
    BRAND.mkdir(parents=True, exist_ok=True)
    cloud(256).save(BRAND / "icon.png")
    cloud(512).save(BRAND / "icon@2x.png")
    print(f"icons written to {BRAND}")


if __name__ == "__main__":
    main()
