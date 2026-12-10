#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""logo.jpg 하나로 안드로이드 앱 아이콘·스플래시 이미지를 만듭니다.

    pip install pillow
    python3 tools/make_icons.py

결과는 mobile/android-res/ 에 안드로이드 res 폴더 구조 그대로 저장되고,
.github/workflows/build-apk.yml 이 이 폴더를 Capacitor 가 만든 android/ 위에 덮어씁니다.
"""

import os

from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "logo.jpg")
OUT = os.path.join(ROOT, "mobile", "android-res")
WHITE = (255, 255, 255, 255)
CREAM = (250, 247, 242, 255)
DENSITIES = {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}


def trimmed_logo():
    """흰 여백을 잘라낸 로고(정사각형, 투명 여백 없음)."""
    im = Image.open(SRC).convert("RGB")
    # 흰색(245 이상)을 배경으로 보고 내용 영역만 남깁니다.
    mask = Image.eval(im.convert("L"), lambda v: 255 if v < 245 else 0)
    box = mask.getbbox()
    im = im.crop(box)
    side = max(im.size)
    square = Image.new("RGB", (side, side), (255, 255, 255))
    square.paste(im, ((side - im.width) // 2, (side - im.height) // 2))
    return square


def round_icon(img, size):
    icon = img.resize((size, size), Image.LANCZOS).convert("RGBA")
    mask = Image.new("L", (size * 4, size * 4), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size * 4 - 1, size * 4 - 1), fill=255)
    mask = mask.resize((size, size), Image.LANCZOS)
    icon.putalpha(mask)
    return icon


def main():
    logo = trimmed_logo()

    for name, size in DENSITIES.items():
        folder = os.path.join(OUT, "mipmap-" + name)
        os.makedirs(folder, exist_ok=True)

        # 일반 아이콘: 흰 바탕에 로고를 94% 크기로
        inner = max(1, int(size * 0.94))
        base = Image.new("RGBA", (size, size), WHITE)
        base.paste(logo.resize((inner, inner), Image.LANCZOS), ((size - inner) // 2, (size - inner) // 2))
        base.convert("RGB").save(os.path.join(folder, "ic_launcher.png"))
        round_icon(logo, size).save(os.path.join(folder, "ic_launcher_round.png"))

        # 어댑티브 아이콘 앞면: 안전 영역(66%) 안에 로고
        inner = max(1, int(size * 0.66))
        fg = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        layer = Image.new("RGBA", (inner, inner), WHITE)
        layer.paste(logo.resize((inner, inner), Image.LANCZOS), (0, 0))
        fg.paste(layer, ((size - inner) // 2, (size - inner) // 2))
        fg.save(os.path.join(folder, "ic_launcher_foreground.png"))

    # 어댑티브 아이콘 배경색
    values = os.path.join(OUT, "values")
    os.makedirs(values, exist_ok=True)
    with open(os.path.join(values, "ic_launcher_background.xml"), "w", encoding="utf-8") as f:
        f.write(
            '<?xml version="1.0" encoding="utf-8"?>\n'
            "<resources>\n"
            '    <color name="ic_launcher_background">#FFFFFF</color>\n'
            "</resources>\n"
        )

    # 실행 화면(스플래시): 크림색 바탕 가운데 로고 (1080x1920)
    drawable = os.path.join(OUT, "drawable")
    os.makedirs(drawable, exist_ok=True)
    w, h = 1080, 1920
    splash = Image.new("RGB", (w, h), CREAM[:3])
    lw = int(w * 0.34)
    splash.paste(logo.resize((lw, lw), Image.LANCZOS), ((w - lw) // 2, (h - lw) // 2))
    splash.save(os.path.join(drawable, "splash.png"), optimize=True)

    print("아이콘·스플래시를 만들었습니다 ->", OUT)


if __name__ == "__main__":
    main()
