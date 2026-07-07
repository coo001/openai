#!/usr/bin/env python3
"""포스터 상단에 '필로우맨' 로고 타이포를 얹는다 (정확한 한글 보장).

사용: python add_logo.py <input.png> <output.png> [title=필로우맨] [subtitle=THE PILLOWMAN]
      subtitle에 '-' 주면 부제 생략.
"""
import sys
from PIL import Image, ImageDraw, ImageFont, ImageFilter

inp = sys.argv[1]
out = sys.argv[2]
title = sys.argv[3] if len(sys.argv) > 3 else "필로우맨"
subtitle = sys.argv[4] if len(sys.argv) > 4 else "THE PILLOWMAN"

FONT = "C:/Windows/Fonts/malgunbd.ttf"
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
