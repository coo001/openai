#!/usr/bin/env python3
"""포스터 상단에 '필로우맨' 로고 타이포를 얹는다 (정확한 한글 보장).

사용: python add_logo.py <input.png> <output.png> [title=필로우맨] [subtitle=THE PILLOWMAN]
      subtitle에 '-' 주면 부제 생략.
"""
import os
import sys
from PIL import Image, ImageDraw, ImageFont, ImageFilter

inp = sys.argv[1]
out = sys.argv[2]
title = sys.argv[3] if len(sys.argv) > 3 else "필로우맨"
subtitle = sys.argv[4] if len(sys.argv) > 4 else "THE PILLOWMAN"


def _resolve_font():
    """한글 굵은 폰트를 OS별로 찾는다. PILLOW_LOGO_FONT로 강제 지정 가능."""
    candidates = [
        os.environ.get("PILLOW_LOGO_FONT"),
        # macOS
        "/System/Library/Fonts/AppleSDGothicNeo.ttc",
        "/System/Library/Fonts/Supplemental/AppleGothic.ttf",
        # Windows (맑은 고딕 Bold)
        "C:/Windows/Fonts/malgunbd.ttf",
        # Linux (나눔고딕)
        "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf",
    ]
    for path in candidates:
        if path and os.path.exists(path):
            return path
    raise SystemExit(
        "한글 폰트를 찾지 못했습니다. PILLOW_LOGO_FONT 환경변수로 .ttf/.ttc 경로를 지정하세요."
    )


FONT = _resolve_font()
CHALK = (242, 239, 233, 255)       # 분필 화이트
CHALK_SUB = (208, 202, 196, 235)

img = Image.open(inp).convert("RGBA")
W, H = img.size


def fit_font(text, maxw, start, track_ratio=0.08):
    size = start
    while size > 10:
        f = ImageFont.truetype(FONT, size)
        tr = size * track_ratio
        w = sum(f.getlength(c) + tr for c in text) - tr
        if w <= maxw:
            return f, tr
        size -= 2
    return ImageFont.truetype(FONT, 10), 0.0


def draw_tracked(d, text, cx, y, font, tr, fill):
    widths = [font.getlength(c) for c in text]
    total = sum(widths) + tr * (len(text) - 1)
    x = cx - total / 2
    for c, w in zip(text, widths):
        d.text((x, y), c, font=font, fill=fill)
        x += w + tr


margin = int(W * 0.12)
maxw = W - 2 * margin

layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
d = ImageDraw.Draw(layer)

tfont, ttr = fit_font(title, maxw, int(W * 0.17))
title_y = int(H * 0.055)
draw_tracked(d, title, W // 2, title_y, tfont, ttr, CHALK)

if subtitle and subtitle != "-":
    sfont, str_ = fit_font(subtitle, int(maxw * 0.85), int(W * 0.05))
    sub_y = title_y + int(tfont.size * 1.18)
    draw_tracked(d, subtitle, W // 2, sub_y, sfont, str_, CHALK_SUB)

# 분필 글로우: 흐린 복사본을 뒤에 깔아 부드럽게
glow = layer.filter(ImageFilter.GaussianBlur(5))
img = Image.alpha_composite(img, glow)
img = Image.alpha_composite(img, layer)
img.convert("RGB").save(out, quality=95)
print("saved", out)
