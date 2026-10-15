# -*- coding: utf-8 -*-
"""
theme.py —— 统一的视觉风格
============================

一个界面"看起来现代"，主要靠三件事：
    1. 配色：主色调 + 大面积浅色背景 + 白色卡片（现在流行的"卡片式设计"）
    2. 留白：元素之间留足够间距，别挤在一起
    3. 一致的字体和字号层级

这个文件把这些统一定义好，其他界面文件只管用，不要自己写死颜色。
以后想换主题色，只改这一个文件。

另外这里还负责"高分屏适配"：
    现在很多笔记本是 150% 缩放的高分屏。如果不做处理，Tkinter 窗口会
    又小又模糊。这里的做法是：
        * 告诉 Windows"我这个程序自己能处理缩放"（SetProcessDpiAwareness）
        * 读取出系统的 DPI，算出缩放比例
        * 之后所有像素尺寸都用 sp() 换算，字体用 point 单位自动跟随缩放
    注意：这个操作只是"读取系统设置"，不会修改任何系统配置，也不需要管理员权限。
"""

import tkinter as tk

# ============================================================
# 一、配色表
# ============================================================
COLORS = {
    # Claude Desktop 风格的暖中性色：奶油底、白纸面、陶土橙强调
    "bg": "#F7F5F0",              # 窗口底色：温暖的米白
    "card": "#FFFFFF",            # 主要表面：纯白
    "surface": "#FFFFFF",
    "border": "#E9E6DF",          # 很轻的暖灰描边

    # 文字层级
    "text": "#292824",            # 主文字：偏暖的深炭色
    "text_muted": "#858078",      # 次级说明
    "text_faint": "#A39D93",      # 时间戳、占位、弱提示

    # 陶土橙强调色（只用于主要操作、运行态与少量强调）
    "primary": "#D97757",
    "primary_hover": "#C96748",
    "primary_disabled": "#E8C4B5",
    "on_primary": "#FFFFFF",
    "accent_soft": "#F5E7DE",

    # 次要按钮：像纸片一样轻，不抢主按钮的注意力
    "btn_bg": "#F2EEE7",
    "btn_hover": "#EAE4DA",
    "btn_text": "#3B3833",

    # 低饱和状态色（柔和绿 / 暖橙 / 砖红 / 灰）
    "ok": "#668B70",
    "warn": "#B27A4B",
    "fail": "#C26052",
    "idle": "#C8C1B6",
    "running": "#D97757",
    "unknown": "#969087",

    # 分隔线
    "divider": "#E9E6DF",
}

# 状态 -> (浅色底, 实色)。浅色用于大圆点的外圈光晕，实色用于内圈
STATUS_PALETTE = {
    "ok": ("#EAF1EB", COLORS["ok"]),
    "warn": ("#F5ECDF", COLORS["warn"]),
    "fail": ("#F7E8E4", COLORS["fail"]),
    "running": ("#F5E7DE", COLORS["running"]),
    "idle": ("#F0ECE5", COLORS["idle"]),
    "pending": ("#F0ECE5", COLORS["idle"]),
    "skip": ("#F0ECE5", COLORS["idle"]),      # 因超出总预算而未执行的步骤，用灰色
    "unknown": ("#EFEBE4", COLORS["unknown"]),  # 证据不足，无法确定
}

# ============================================================
# 二、模块内部状态（由 init() 设置，其他函数使用）
# ============================================================
_scale = 1.0                        # 屏幕缩放比例，1.0 表示 100%
FONT_FAMILY = "Microsoft YaHei UI"  # 中文字体，后续会被 init() 修正
_system_dpi = 96                    # 系统 DPI（96 = 100% 缩放）
_dpi_prepared = False               # 是否已经调用过 enable_dpi_awareness()


def status_color(status: str) -> str:
    """状态字符串 -> 颜色值。"""
    mapping = {
        "ok": COLORS["ok"],
        "warn": COLORS["warn"],
        "fail": COLORS["fail"],
        "running": COLORS["running"],
        "unknown": COLORS["unknown"],
    }
    return mapping.get(status, COLORS["idle"])


def status_ring(status: str) -> str:
    """状态字符串 -> 大圆点外圈的浅色。"""
    return STATUS_PALETTE.get(status, STATUS_PALETTE["idle"])[0]


# ============================================================
# 三、缩放与字体
# ============================================================
def sp(pixels: int) -> int:
    """
    把"设计稿上的像素值"换算成"当前屏幕应该用的像素值"。

    例：设计稿写 sp(20)，在 150% 缩放的屏幕上会变成 30 像素，
        这样在两种屏幕上的视觉大小才一致。
    """
    return max(1, int(round(pixels * _scale)))


def scale() -> float:
    """返回当前缩放比例（1.0 = 100%，1.5 = 150%）。"""
    return _scale


def font(size: int, bold: bool = False) -> tuple:
    """
    生成字体描述元组，直接传给 Tkinter 控件的 font 参数。

    这里用 point（磅）作单位而不是像素，Tk 会结合 tk scaling 自动缩放，
    所以我们不用手动乘 _scale。
    """
    if bold:
        return (FONT_FAMILY, size, "bold")
    return (FONT_FAMILY, size)


def _pick_font_family(root: tk.Misc) -> str:
    """
    从系统已安装的字体里挑一个合适的中文字体。

    为什么要挑？因为不同 Windows 版本装的字体不完全一样，
    如果写死一个不存在的字体名，Tk 会悄悄退回默认字体，界面上就会很丑。
    """
    candidates = (
        "Microsoft YaHei UI",   # Win10/11 首选：可读性最好
        "Microsoft YaHei",      # 微软雅黑
        "微软雅黑",
        "SimHei",               # 黑体
        "SimSun",               # 宋体（最后的备选）
    )
    try:
        installed = set(root.tk.call("font", "families"))
    except Exception:               # noqa: BLE001
        installed = set()

    for name in candidates:
        if name in installed:
            return name
    return "TkDefaultFont"


def enable_dpi_awareness() -> None:
    """
    【必须在 tk.Tk() 之前调用】

    告诉 Windows："这个程序自己能处理高 DPI 缩放，不要帮我拉伸画面。"

    为什么强调"必须在建窗口之前"？
        因为 DPI 感知是"进程级"的设置。一旦 Tk 已经创建了窗口，
        Windows 就会拒绝这个请求（返回"访问被拒绝"），
        于是整个程序还是被系统拉伸，字就发虚 —— 这是 Tkinter 程序
        在高分屏上"糊"的最常见原因。

    这一步只影响本程序自己的显示，不修改任何系统配置，也不需要管理员权限。
    """
    global _system_dpi, _dpi_prepared

    try:
        import ctypes

        try:
            # shcore 是 Win8.1+ 提供的接口；参数 1 = PROCESS_SYSTEM_DPI_AWARE
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:               # noqa: BLE001
            try:
                # 更老的系统用这个备用方案（Vista+ 可用）
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:           # noqa: BLE001
                pass                    # 实在不行就算了，程序照样能跑

        hdc = ctypes.windll.user32.GetDC(0)
        if hdc:
            # 88 = LOGPIXELSX，即水平方向每英寸的像素数
            value = int(ctypes.windll.gdi32.GetDeviceCaps(hdc, 88))
            ctypes.windll.user32.ReleaseDC(0, hdc)
            if value > 0:
                _system_dpi = value
    except Exception:                   # noqa: BLE001
        _system_dpi = 96                # 拿不到就按 100% 缩放处理

    _dpi_prepared = True


def _read_dpi() -> int:
    """现场读取显示器 DPI；拿不到就返回 96（即 100% 缩放）。"""
    try:
        import ctypes

        hdc = ctypes.windll.user32.GetDC(0)
        if not hdc:
            return 96
        value = int(ctypes.windll.gdi32.GetDeviceCaps(hdc, 88))
        ctypes.windll.user32.ReleaseDC(0, hdc)
        return value if value > 0 else 96
    except Exception:                   # noqa: BLE001
        return 96


def init(root: tk.Misc) -> float:
    """
    初始化主题。必须在创建主窗口之后、创建其他控件之前调用一次。

    返回：缩放比例（供 app.py 计算窗口大小）
    """
    global _scale, FONT_FAMILY

    dpi = _system_dpi if _dpi_prepared else _read_dpi()
    _scale = dpi / 96.0

    # 让 Tk 的 point（磅）单位跟着 DPI 走：1 point = dpi/72 像素。
    # 这样我们用 font(11) 写的字号，在 100% 和 150% 的屏幕上视觉大小才一致。
    try:
        root.tk.call("tk", "scaling", dpi / 72.0)
    except Exception:                   # noqa: BLE001
        pass

    FONT_FAMILY = _pick_font_family(root)
    return _scale
