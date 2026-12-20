"""Render the repository's vector identity to platform icons (uses existing PyQt5)."""
from pathlib import Path
import struct

from PyQt5.QtCore import QByteArray, QBuffer, QIODevice, QRectF, Qt
from PyQt5.QtGui import QImage, QPainter
from PyQt5.QtSvg import QSvgRenderer

ROOT = Path(__file__).resolve().parents[1]
BRAND = ROOT / "assets/branding"
BACKGROUND = "#102D37"
ACCENTS = {"mobile": "#41D6B0", "desktop": "#74A9FF", "server": "#B39BFF"}
MAP_PATH = "M25 42 46 34 71 42 95 34 95 87 73 95 48 87 25 95Z"
PIN_PATH = "M60 26C46 26 37 36 37 49c0 17 23 38 23 38s23-21 23-38c0-13-9-23-23-23Z"


def svg(component):
    accent = ACCENTS[component]
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="96" height="96" viewBox="0 0 120 120" role="img" aria-label="Intaract Map {component.title()}">
  <rect width="120" height="120" rx="28" fill="{BACKGROUND}"/>
  <path d="M8 77Q28 54 46 73T88 76T120 61M-3 94Q22 73 42 92T84 92T123 78" fill="none" stroke="{accent}" stroke-opacity=".12" stroke-width="2"/>
  <path d="{MAP_PATH}" fill="none" stroke="#E3F0F1" stroke-opacity=".42" stroke-width="2.5" stroke-linejoin="round"/>
  <path d="M48 87V43M73 94V42" fill="none" stroke="#E3F0F1" stroke-opacity=".3" stroke-width="2"/>
  <path d="{PIN_PATH}" fill="{accent}"/>
  <circle cx="60" cy="49" r="10" fill="{BACKGROUND}"/>
  <circle cx="60" cy="49" r="4" fill="#FFFFFF"/>
  <path d="M56 96h8" stroke="{accent}" stroke-width="3" stroke-linecap="round"/>
</svg>
'''


def render(source, size):
    image = QImage(size, size, QImage.Format_ARGB32)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing)
    QSvgRenderer(source.encode()).render(painter, QRectF(0, 0, size, size))
    painter.end()
    return image


def png_bytes(image):
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.WriteOnly)
    assert image.save(buffer, "PNG")
    return bytes(data)


def main():
    BRAND.mkdir(parents=True, exist_ok=True)
    for component in ACCENTS:
        source = svg(component)
        (BRAND / f"{component}.svg").write_text(source, encoding="utf-8")
        (BRAND / f"{component}.png").write_bytes(png_bytes(render(source, 512)))
    sizes = [16, 24, 32, 48, 64, 128, 256]
    images = [png_bytes(render(svg("desktop"), n)) for n in sizes]
    offset = 6 + 16 * len(sizes)
    entries = []
    for size, data in zip(sizes, images):
        entries.append(struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(data), offset))
        offset += len(data)
    icon = struct.pack("<HHH", 0, 1, len(sizes)) + b"".join(entries) + b"".join(images)
    (ROOT / "desktop/src/my_package/html_templates/assets/ico.ico").write_bytes(icon)
    mobile = ROOT / "mobile/android-app/app/src/main/res"
    for density, size in {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}.items():
        for suffix in ["", "_round"]:
            target = mobile / f"mipmap-{density}/ic_launcher{suffix}.webp"
            target.parent.mkdir(parents=True, exist_ok=True)
            source = svg("mobile").replace('rx="28"', 'rx="60"') if suffix else svg("mobile")
            assert render(source, size).save(str(target), "WEBP", 100), target
    vector = f'''<vector xmlns:android="http://schemas.android.com/apk/res/android" android:width="108dp" android:height="108dp" android:viewportWidth="120" android:viewportHeight="120">
  <group android:scaleX="0.7" android:scaleY="0.7" android:translateX="18" android:translateY="18">
    <path android:pathData="{MAP_PATH}" android:fillColor="#00000000" android:strokeColor="#B4CFD1" android:strokeWidth="2.5" android:strokeLineJoin="round"/>
    <path android:pathData="{PIN_PATH}" android:fillColor="{ACCENTS['mobile']}"/>
    <path android:pathData="M70,49a10,10 0,1 0,-20,0a10,10 0,1 0,20,0" android:fillColor="{BACKGROUND}"/>
    <path android:pathData="M64,49a4,4 0,1 0,-8,0a4,4 0,1 0,8,0" android:fillColor="#FFFFFF"/>
  </group>
</vector>
'''
    (mobile / "drawable/ic_launcher_foreground.xml").write_text(vector, encoding="utf-8")
    monochrome = f'''<vector xmlns:android="http://schemas.android.com/apk/res/android" android:width="108dp" android:height="108dp" android:viewportWidth="120" android:viewportHeight="120">
  <group android:scaleX="0.7" android:scaleY="0.7" android:translateX="18" android:translateY="18">
    <path android:pathData="{MAP_PATH}" android:fillColor="#00000000" android:strokeColor="#FFFFFF" android:strokeWidth="3"/>
    <path android:pathData="{PIN_PATH}M70,49a10,10 0,1 0,-20,0a10,10 0,1 0,20,0" android:fillColor="#FFFFFF" android:fillType="evenOdd"/>
  </group>
</vector>
'''
    (mobile / "drawable/ic_launcher_monochrome.xml").write_text(monochrome, encoding="utf-8")
    (mobile / "drawable/ic_launcher_background.xml").write_text(f'<shape xmlns:android="http://schemas.android.com/apk/res/android" android:shape="rectangle"><solid android:color="{BACKGROUND}"/></shape>\n', encoding="utf-8")
    for name in ["ic_launcher.xml", "ic_launcher_round.xml"]:
        target = mobile / "mipmap-anydpi-v26" / name
        target.write_text(target.read_text("utf-8").replace('<monochrome android:drawable="@drawable/ic_launcher_foreground"', '<monochrome android:drawable="@drawable/ic_launcher_monochrome"'), encoding="utf-8")
    for destination in [ROOT / "mobile/react-webview/public/icon.svg", ROOT / "server/icon.svg"]:
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(svg("server" if destination.parent.name == "server" else "mobile"), encoding="utf-8")
    print("Built vector, Windows, Android adaptive/monochrome/legacy and web icons")


if __name__ == "__main__":
    main()
