# -*- coding: utf-8 -*-
"""
generate_mascot_motion.py —— 开发时生成 Claude 右下角帧动画
=============================================================

仅用于开发 / 重新生成图片素材，运行时完全不需要 Pillow，也不会执行本脚本。

素材来源：只用用户提供的 assets/mascot/claude-front.png 这一张简化正面图，
在它上面做少量原创像素编辑：
    * 眼睛：半闭、闭眼、专注、开心弧形；
    * 整张图的 1~4 像素上下位移；
    * 原创的小笔记本电脑与像素星光（只使用原图配色 / 暖墨色）。

没有复制 dsh-claude-style 的 Clawd 帧、没有访问网络，也没有绘制新的角色。
重新运行：  python tools/generate_mascot_motion.py
"""

import json
from pathlib import Path

from PIL import Image, ImageDraw


ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets" / "mascot"
OUT = ASSETS / "motion"

W, H = 88, 60
BASE = Image.open(ASSETS / "claude-front.png").convert("RGBA")
OFFSET_X, OFFSET_Y = 7, 8
EYES = [(19, 6, 24, 11), (49, 6, 54, 11)]

INK = (41, 36, 31, 255)        # 暖墨色，接近原图眼睛的颜色
INK_SOFT = (65, 53, 45, 255)
SCREEN = (247, 244, 236, 255)   # 米白屏幕
MAIN = (217, 119, 87, 255)     # 原图主橙色
SHADE = (185, 96, 63, 255)     # 原图侧影橙


def eye_variant(kind: str) -> Image.Image:
    """返回修改眼睛后的 74×49 原图副本；normal 直接返回原图。"""
    if kind == "normal":
        return BASE.copy()
    image = BASE.copy()
    pixels = image.load()
    for x0, y0, x1, y1 in EYES:
        for y in range(y0, y1 + 1):
            for x in range(x0, x1 + 1):
                # 用眼睛下方的原图橙色按列补齐，保留原图的轻微纹理。
                pixels[x, y] = pixels[x, 13]

        def dark(x, y):
            if x0 <= x <= x1 and y0 <= y <= y1:
                pixels[x, y] = (20, 20, 19, 255)

        if kind == "half":
            for y in range(y0 + 2, y1 + 1):
                for x in range(x0, x1 + 1):
                    dark(x, y)
        elif kind == "closed":
            for y in range(y0 + 4, y1 + 1):
                for x in range(x0, x1 + 1):
                    dark(x, y)
        elif kind == "droopy":
            for y in range(y0 + 3, y1 + 1):
                for x in range(x0, x1 + 1):
                    dark(x, y)
        elif kind == "happy":
            # 一只开心的弧形眼：6×5 区域内只保留三行弧线。
            for x in range(x0 + 1, x0 + 5):
                dark(x, y0 + 1)
            dark(x0, y0 + 2)
            dark(x0 + 5, y0 + 2)
            dark(x0, y0 + 3)
            dark(x0 + 5, y0 + 3)
        elif kind == "focus":
            # 专注时收窄眼睛，只留中间 4×4 深色块。
            for y in range(y0 + 2, y0 + 6):
                for x in range(x0 + 1, x1):
                    dark(x, y)
    return image


def frame(eyes="normal", up=0, down=0, laptop=False, cursor=True,
          sparkles=()):
    """合成一帧 88×60 的透明 PNG（固定画布，脚底基线稳定）。"""
    image = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    image.alpha_composite(eye_variant(eyes),
                          (OFFSET_X, OFFSET_Y - up + down))
    draw = ImageDraw.Draw(image)

    if laptop:
        # 原创最小笔记本：暖墨色外框 + 米白屏幕 + 两条橙色代码横线。
        # 放在下胸前，腿部被遮挡，但眼睛、脸和两侧手臂仍完整可见。
        draw.rectangle((28, 39, 59, 49), fill=INK)
        draw.rectangle((31, 41, 56, 47), fill=SCREEN)
        draw.rectangle((27, 50, 61, 52), fill=INK_SOFT)
        draw.line((29, 51, 59, 51), fill=INK, width=1)
        draw.line((33, 42, 43, 42), fill=MAIN, width=1)
        draw.line((33, 44, 38, 44), fill=SHADE, width=1)
        if cursor:
            draw.rectangle((47, 42, 49, 44), fill=MAIN)

    for cx, cy, size, color in sparkles:
        # 简单的原像素加号星光，没有光晕 / 渐变。
        for i in range(-size, size + 1):
            draw.point((cx + i, cy), fill=color)
            draw.point((cx, cy + i), fill=color)
    return image


def make_states():
    """返回 {state: [(filename, image, ms), ...]} 与清单元信息。"""
    return {
        "idle": {
            "label": "空闲",
            "description": "大部分时间安静站立，约每五秒轻轻眨一次眼。",
            "loop": True,
            "still": 0,
            "frames": [
                ("idle_0.png", frame(), 2400),
                ("idle_1.png", frame("half"), 80),
                ("idle_2.png", frame("closed"), 130),
                ("idle_3.png", frame(up=1), 220),
                ("idle_4.png", frame(), 2600),
            ],
        },
        "detecting": {
            "label": "正在检测",
            "description": "小幅左右打量的忙碌小跳步。",
            "loop": True,
            "still": 0,
            "frames": [
                ("detecting_0.png", frame(), 240),
                ("detecting_1.png", frame(up=2), 180),
                ("detecting_2.png", frame(), 240),
                ("detecting_3.png", frame(up=1), 180),
            ],
        },
        "connecting": {
            "label": "正在连接",
            "description": "专注地看着小笔记本工作，屏幕光标缓慢闪烁。",
            "loop": True,
            "still": 0,
            "frames": [
                ("connecting_0.png", frame("focus", laptop=True, cursor=True), 560),
                ("connecting_1.png", frame("focus", laptop=True, cursor=False), 260),
                ("connecting_2.png", frame("focus", laptop=True, cursor=True), 420),
                ("connecting_3.png", frame("focus", laptop=True, cursor=False), 240),
            ],
        },
        "success": {
            "label": "连接成功",
            "description": "一次性的小庆祝：开心弯眼、轻轻跳起、两颗像素星光。",
            "loop": False,
            "still": 0,
            "frames": [
                ("success_0.png", frame(
                    "happy", sparkles=[(3, 26, 2, MAIN)]), 160),
                ("success_1.png", frame(
                    "happy", up=2,
                    sparkles=[(3, 23, 2, MAIN), (82, 28, 2, MAIN)]), 180),
                ("success_2.png", frame(
                    "happy", up=4,
                    sparkles=[(3, 20, 2, MAIN), (82, 25, 2, MAIN)]), 260),
                ("success_3.png", frame(
                    "happy", up=2,
                    sparkles=[(4, 23, 2, MAIN), (82, 28, 2, MAIN)]), 180),
                ("success_4.png", frame(
                    "happy", sparkles=[(4, 27, 1, MAIN)]), 260),
            ],
        },
        "waiting": {
            "label": "等待网络",
            "description": "低垂眼睛，以一秒多的节奏慢慢沉一口气，不急不躁。",
            "loop": True,
            "still": 0,
            "frames": [
                ("waiting_0.png", frame("droopy"), 1300),
                ("waiting_1.png", frame("droopy", down=1), 1300),
            ],
        },
    }


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    states = make_states()
    manifest = {
        "schemaVersion": 1,
        "frameSize": [W, H],
        "source": "claude-front.png",
        "generator": "tools/generate_mascot_motion.py",
        "description": "User-provided simplified Claude pixels, edited into original local frames.",
        "states": {},
    }
    for state, spec in states.items():
        entries = []
        for filename, image, ms in spec["frames"]:
            image.save(OUT / filename, "PNG", optimize=True)
            entries.append({"file": "motion/" + filename, "ms": int(ms)})
        manifest["states"][state] = {
            "label": spec["label"],
            "description": spec["description"],
            "loop": bool(spec["loop"]),
            "still": int(spec["still"]),
            "frames": entries,
        }
    (ASSETS / "motion.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    print(f"wrote {sum(len(s['frames']) for s in states.values())} frames "
          f"and {ASSETS / 'motion.json'}")


if __name__ == "__main__":
    main()
