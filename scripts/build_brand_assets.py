"""Render the BurMap logo from assets/branding/logo-source.png to all platform icons."""
import base64
import io
from pathlib import Path
import struct

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
BRAND = ROOT / "assets/branding"
SOURCE_LOGO = BRAND / "logo-source.png"
COMPONENTS = ("mobile", "desktop", "server")
ADAPTIVE_BACKGROUND = "#FFFFFF"


def fit_centered(logo: Image.Image, canvas_size: int, height_ratio: float) -> Image.Image:
    canvas = Image.new("RGBA", (canvas_size, canvas_size), (0, 0, 0, 0))
    target_h = max(1, int(round(canvas_size * height_ratio)))
    scale = target_h / logo.height
    target_w = max(1, int(round(logo.width * scale)))
    if target_w > int(round(canvas_size * height_ratio)):
        scale = (canvas_size * height_ratio) / logo.width
        target_w = max(1, int(round(logo.width * scale)))
        target_h = max(1, int(round(logo.height * scale)))
    resized = logo.resize((target_w, target_h), Image.Resampling.LANCZOS)
    x = (canvas_size - target_w) // 2
    y = (canvas_size - target_h) // 2
    canvas.alpha_composite(resized, (x, y))
    return canvas


def make_monochrome(logo: Image.Image) -> Image.Image:
    """Convert blue droplet into a white alpha silhouette with text and map knocked out."""
    mono = Image.new("RGBA", logo.size, (255, 255, 255, 0))
    src_px = logo.load()
    dst_px = mono.load()
    for y in range(logo.height):
        for x in range(logo.width):
            r, g, b, a = src_px[x, y]
            if a == 0:
                continue
            lum = 0.299 * r + 0.587 * g + 0.114 * b
            # Keep the dark/mid/light blue droplet; knock out the white text & white map interior.
            if lum >= 225 and (max(r, g, b) - min(r, g, b)) < 30:
                out_a = 0
            elif lum >= 190 and (max(r, g, b) - min(r, g, b)) < 35:
                out_a = int(round(a * (225.0 - lum) / 35.0))
            else:
                out_a = a
            dst_px[x, y] = (255, 255, 255, max(0, min(255, out_a)))
    return mono


def make_legacy_android(logo: Image.Image, size: int, is_round: bool) -> Image.Image:
    # Draw supersampled mask for crisp antialiasing
    ss = size * 4
    bg = Image.new("RGBA", (ss, ss), (0, 0, 0, 0))
    draw = ImageDraw.Draw(bg)
    margin = max(2, ss // 32)
    if is_round:
        draw.ellipse([margin, margin, ss - margin - 1, ss - margin - 1], fill=(255, 255, 255, 255))
    else:
        radius = int(round(ss * 0.22))
        draw.rounded_rectangle([margin, margin, ss - margin - 1, ss - margin - 1], radius=radius, fill=(255, 255, 255, 255))
    fg = fit_centered(logo, ss, 0.78 if is_round else 0.80)
    bg.alpha_composite(fg)
    return bg.resize((size, size), Image.Resampling.LANCZOS)


def png_bytes(image: Image.Image) -> bytes:
    buf = io.BytesIO()
    image.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def build_svg(component: str, embedded_png: bytes) -> str:
    b64 = base64.b64encode(embedded_png).decode("ascii")
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
        f'width="96" height="96" viewBox="0 0 120 120" role="img" aria-label="BurMap {component.title()}">\n'
        f'  <image width="120" height="120" href="data:image/png;base64,{b64}" '
        f'xlink:href="data:image/png;base64,{b64}"/>\n'
        f'</svg>\n'
    )


def build_ico(logo: Image.Image) -> bytes:
    sizes = [16, 24, 32, 48, 64, 128, 256]
    images = [png_bytes(fit_centered(logo, n, 0.94)) for n in sizes]
    offset = 6 + 16 * len(sizes)
    entries = []
    for size, data in zip(sizes, images):
        entries.append(struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(data), offset))
        offset += len(data)
    return struct.pack("<HHH", 0, 1, len(sizes)) + b"".join(entries) + b"".join(images)


def main():
    if not SOURCE_LOGO.is_file():
        raise SystemExit(f"Missing source logo: {SOURCE_LOGO}")
    BRAND.mkdir(parents=True, exist_ok=True)
    logo = Image.open(SOURCE_LOGO).convert("RGBA")
    mono_logo = make_monochrome(logo)

    square_512 = fit_centered(logo, 512, 0.92)
    square_512_bytes = png_bytes(square_512)
    square_256_bytes = png_bytes(fit_centered(logo, 256, 0.92))

    for component in COMPONENTS:
        svg_text = build_svg(component, square_256_bytes)
        (BRAND / f"{component}.svg").write_text(svg_text, encoding="utf-8")
        (BRAND / f"{component}.png").write_bytes(square_512_bytes)

    # Desktop Windows ICO (also used by Qt window & workspace header)
    (ROOT / "desktop/src/my_package/html_templates/assets/ico.ico").write_bytes(build_ico(logo))

    # Android launcher icons (legacy + adaptive foreground/monochrome + background + in-app brand logo)
    mobile_res = ROOT / "mobile/android-app/app/src/main/res"
    legacy_sizes = {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}
    adaptive_sizes = {"mdpi": 108, "hdpi": 162, "xhdpi": 216, "xxhdpi": 324, "xxxhdpi": 432}

    for density, size in legacy_sizes.items():
        mipmap_dir = mobile_res / f"mipmap-{density}"
        mipmap_dir.mkdir(parents=True, exist_ok=True)
        make_legacy_android(logo, size, is_round=False).save(
            mipmap_dir / "ic_launcher.webp", "WEBP", quality=100, lossless=True
        )
        make_legacy_android(logo, size, is_round=True).save(
            mipmap_dir / "ic_launcher_round.webp", "WEBP", quality=100, lossless=True
        )

    for density, size in adaptive_sizes.items():
        mipmap_dir = mobile_res / f"mipmap-{density}"
        mipmap_dir.mkdir(parents=True, exist_ok=True)
        fit_centered(logo, size, 0.62).save(
            mipmap_dir / "ic_launcher_foreground.webp", "WEBP", quality=100, lossless=True
        )
        fit_centered(mono_logo, size, 0.62).save(
            mipmap_dir / "ic_launcher_monochrome.webp", "WEBP", quality=100, lossless=True
        )

    # Remove old vector foreground/monochrome XMLs that are now replaced by density-bucketed mipmap webps
    for old_xml in ["drawable/ic_launcher_foreground.xml", "drawable/ic_launcher_monochrome.xml"]:
        old_path = mobile_res / old_xml
        if old_path.exists():
            old_path.unlink()

    (mobile_res / "drawable/ic_launcher_background.xml").write_text(
        f'<shape xmlns:android="http://schemas.android.com/apk/res/android" android:shape="rectangle">'
        f'<solid android:color="{ADAPTIVE_BACKGROUND}"/></shape>\n',
        encoding="utf-8",
    )

    adaptive_xml = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<adaptive-icon xmlns:android="http://schemas.android.com/apk/res/android">\n'
        '    <background android:drawable="@drawable/ic_launcher_background" />\n'
        '    <foreground android:drawable="@mipmap/ic_launcher_foreground" />\n'
        '    <monochrome android:drawable="@mipmap/ic_launcher_monochrome" />\n'
        '</adaptive-icon>\n'
    )
    for name in ["ic_launcher.xml", "ic_launcher_round.xml"]:
        target = mobile_res / "mipmap-anydpi-v26" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(adaptive_xml, encoding="utf-8")

    # In-app Android brand logo
    nodpi = mobile_res / "drawable-nodpi"
    nodpi.mkdir(parents=True, exist_ok=True)
    fit_centered(logo, 256, 0.94).save(nodpi / "ic_brand_logo.webp", "WEBP", quality=100, lossless=True)

    # Web client and server icons
    for destination, comp in [
        (ROOT / "mobile/react-webview/public/icon.svg", "mobile"),
        (ROOT / "server/icon.svg", "server"),
    ]:
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(build_svg(comp, square_256_bytes), encoding="utf-8")

    print("Built BurMap brand PNG/SVG, Windows ICO, Android adaptive/monochrome/legacy and web icons")


if __name__ == "__main__":
    main()
