"""
生成 Doubao Prompt Enhancer 多分辨率 Windows 图标（assets/app.ico）
以及 Chrome / Edge 浏览器扩展图标（extension/icons/icon{16,32,48,128}.png）。
风格与系统托盘蓝白星光图标保持一致。
"""

import os
import sys
from PIL import Image, ImageDraw

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUTPUT_PATH = os.path.join(PROJECT_ROOT, "assets", "app.ico")
EXTENSION_ICONS_DIR = os.path.join(PROJECT_ROOT, "extension", "icons")


def render_icon(size: int = 256) -> Image.Image:
    """绘制高清蓝白圆角星光图标。"""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    pad = int(size * 0.06)
    radius = int(size * 0.24)
    # 主背景：豆包风清爽科技蓝（略微深一点的描边增加层次感）
    draw.rounded_rectangle(
        (pad, pad, size - pad, size - pad),
        radius=radius,
        fill=(37, 99, 235, 255),
        outline=(29, 78, 216, 255),
        width=max(1, size // 64),
    )

    # 中心四角星光
    cx = int(size * 0.47)
    cy = int(size * 0.53)
    outer = int(size * 0.26)
    inner = int(size * 0.08)
    star_points = [
        (cx, cy - outer),
        (cx + inner, cy - inner),
        (cx + outer, cy),
        (cx + inner, cy + inner),
        (cx, cy + outer),
        (cx - inner, cy + inner),
        (cx - outer, cy),
        (cx - inner, cy - inner),
    ]
    draw.polygon(star_points, fill=(255, 255, 255, 255))

    # 右上角副光点
    dx0, dy0 = int(size * 0.66), int(size * 0.20)
    dx1, dy1 = int(size * 0.79), int(size * 0.33)
    draw.ellipse((dx0, dy0, dx1, dy1), fill=(255, 255, 255, 255))

    return img


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    os.makedirs(os.path.dirname(OUTPUT_PATH), exist_ok=True)
    icon_img = render_icon(256)
    sizes = [(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    icon_img.save(OUTPUT_PATH, format="ICO", sizes=sizes)
    print(f"[图标] 已生成多分辨率图标：{OUTPUT_PATH}")

    os.makedirs(EXTENSION_ICONS_DIR, exist_ok=True)
    for px in (16, 32, 48, 128):
        resized = icon_img.resize((px, px), Image.Resampling.LANCZOS)
        png_path = os.path.join(EXTENSION_ICONS_DIR, f"icon{px}.png")
        resized.save(png_path, format="PNG")
    print(f"[图标] 已生成浏览器扩展 PNG 图标：{EXTENSION_ICONS_DIR}")


if __name__ == "__main__":
    main()
