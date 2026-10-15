# -*- coding: utf-8 -*-
"""
render_mascot_preview.py —— 把本地帧清单渲染成文档预览（开发时使用）

生成：
    docs/animation-storyboard.png   每个状态的全部帧、序号与实际停留毫秒
    docs/animation-preview.gif      按真实帧时长播放的一轮状态展示

只读 assets/mascot/motion.json 与其中的本地 PNG；不访问网络。
运行需要 Pillow，但程序运行时不需要它。
"""

import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets" / "mascot"
DOCS = ROOT / "docs"
MANIFEST = json.loads((ASSETS / "motion.json").read_text(encoding="utf-8"))
STATES = MANIFEST["states"]
ORDER = ["idle", "detecting", "connecting", "success", "waiting"]

WARM = (247, 245, 240)
CARD = (255, 255, 255)
LINE = (233, 230, 223)
TEXT = (41, 40, 36)
MUTED = (133, 128, 120)
ORANGE = (217, 119, 87)


def _font(size: int, bold: bool = False):
    names = ("msyhbd.ttc" if bold else "msyh.ttc", "msyh.ttc",
             "simhei.ttf", "DejaVuSans.ttf")
    for name in names:
        try:
            return ImageFont.truetype(str(Path("C:/Windows/Fonts") / name), size)
        except OSError:
            continue
    return ImageFont.load_default()


def _frame(state: str, index: int) -> Image.Image:
    item = STATES[state]["frames"][index]
    path = ASSETS / item["file"]
    return Image.open(path).convert("RGBA")


def _thumb(state: str, index: int, scale: int = 2):
    image = _frame(state, index)
    return image.resize((image.width * scale, image.height * scale),
                        Image.Resampling.NEAREST)


def _cycle_ms(state: str) -> int:
    return sum(int(item["ms"]) for item in STATES[state]["frames"])


def storyboard():
    scale = 2
    tw, th = 88 * scale, 60 * scale
    margin, gap = 40, 10
    width = margin * 2 + 5 * tw + 4 * gap
    top = 72
    row_h = 30 + 24 + th + 24 + 16
    canvas = Image.new("RGB", (width, top + len(ORDER) * row_h + margin), WARM)
    draw = ImageDraw.Draw(canvas)
    draw.text((margin, 20), "Claude 本地帧动画 · 状态帧序",
              font=_font(24, True), fill=TEXT)
    draw.text((margin, 48),
              "最近邻 2× 预览 · 每帧下方为清单中的实际停留时间",
              font=_font(12), fill=MUTED)
    y = top
    for state in ORDER:
        spec = STATES[state]
        draw.text((margin, y), f"{spec['label']}  ·  {state}",
                  font=_font(17, True), fill=ORANGE)
        mode = "loop · 循环" if spec["loop"] else "once · 一次性 → idle"
        meta = f"{len(spec['frames'])} 帧 / {_cycle_ms(state)} ms · {mode} · still #{spec['still']}"
        draw.text((margin + 255, y + 4), meta, font=_font(12), fill=MUTED)
        y += 30
        desc = spec["description"]
        draw.text((margin, y), desc, font=_font(12), fill=MUTED)
        y += 24
        for index, item in enumerate(spec["frames"]):
            x = margin + index * (tw + gap)
            panel = Image.new("RGB", (tw, th), CARD)
            panel.paste(_thumb(state, index, scale), (0, 0), _thumb(state, index, scale))
            draw.rounded_rectangle((x - 1, y - 1, x + tw, y + th),
                                   radius=6, outline=LINE, fill=None, width=1)
            canvas.paste(panel, (x, y))
            label = f"#{index}   {int(item['ms'])} ms"
            draw.text((x + 2, y + th + 4), label, font=_font(11), fill=MUTED)
        y += th + 24 + 16
    path = DOCS / "animation-storyboard.png"
    canvas.save(path, optimize=True)
    return path


def animated_preview():
    """按真实时长展示一轮；起始从 detecting 便于一打开预览就看到变化。"""
    preview_order = ["detecting", "connecting", "success", "waiting", "idle"]
    panel_w, panel_h = 420, 238
    tw, th = 176, 120
    title_font = _font(22, True)
    small = _font(13)
    frames, durations = [], []

    for state in preview_order:
        spec = STATES[state]
        mode = "loop · 循环" if spec["loop"] else "once · 播完回 idle"
        subtitle = f"{_cycle_ms(state)} ms  ·  {mode}"
        for index, item in enumerate(spec["frames"]):
            im = Image.new("RGB", (panel_w, panel_h), WARM)
            d = ImageDraw.Draw(im)
            d.text((24, 16), f"{spec['label']}  ·  {state}",
                   font=title_font, fill=TEXT)
            d.text((24, 47), subtitle, font=small, fill=MUTED)
            panel = Image.new("RGB", (tw, th), CARD)
            thumb = _thumb(state, index, 2)
            panel.paste(thumb, (0, 0), thumb)
            x = (panel_w - tw) // 2
            d.rounded_rectangle((x - 2, 78, x + tw + 1, 78 + th + 2),
                                radius=8, outline=LINE, width=1, fill=CARD)
            im.paste(panel, (x, 80))
            # 简单状态进度点：不是动画的一部分，只用于说明预览正在播放哪一帧。
            count = len(spec["frames"])
            px = (panel_w - (count * 12 - 5)) // 2
            for dot in range(count):
                color = ORANGE if dot == index else LINE
                d.ellipse((px + dot * 12, 215, px + dot * 12 + 5, 220), fill=color)
            frames.append(im)
            durations.append(max(10, int(round(int(item["ms"]) / 10.0) * 10)))

    # 统一调色板，避免 GIF 各帧自适应调色导致色块闪动。
    mosaic = Image.new("RGB", (panel_w, panel_h * len(frames)), WARM)
    for i, im in enumerate(frames):
        mosaic.paste(im, (0, i * panel_h))
    palette = mosaic.quantize(colors=128, method=Image.Quantize.MEDIANCUT,
                              dither=Image.Dither.NONE)
    gif_frames = [im.quantize(palette=palette, dither=Image.Dither.NONE)
                  for im in frames]
    path = DOCS / "animation-preview.gif"
    gif_frames[0].save(path, save_all=True, append_images=gif_frames[1:],
                       duration=durations, loop=0, disposal=2, optimize=False)
    return path


if __name__ == "__main__":
    print(storyboard())
    print(animated_preview())
