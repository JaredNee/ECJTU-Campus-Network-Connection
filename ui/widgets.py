# -*- coding: utf-8 -*-
"""
widgets.py —— Claude Desktop 风格的轻量控件
================================================

Tkinter 自带控件比较像传统管理后台。这里只做少量、克制的外观封装：

    FlatButton     圆角胶囊按钮（主操作 / 次操作 / 轻量文字按钮）
    StatusDot      很小的状态圆点
    BrandMark      旧版 Canvas 标识（保留兼容；新界面使用 assets/mascot 的 Claude）
    ToggleSwitch   设置里的现代开关
    StepRow        网络诊断里的一行
    InfoCell       网络信息的一格
    Card / BigStatusDot  保留兼容（旧代码可能仍会导入）

所有颜色来自 ui/theme.py；不引入第三方 GUI 框架。
"""

import tkinter as tk
from tkinter import font as tkfont

from ui import theme


def _rounded_box(canvas: tk.Canvas, x1, y1, x2, y2, radius, fill: str,
                 outline: str = "", width: int = 0, tags=()):
    """在 Canvas 上画出圆角矩形（不依赖第三方库）。"""
    x1, y1, x2, y2 = int(x1), int(y1), int(x2), int(y2)
    if x2 <= x1 or y2 <= y1:
        return
    if outline and width:
        _rounded_box(canvas, x1, y1, x2, y2, radius, outline,
                     outline="", width=0, tags=tags)
        inset = max(1, int(width))
        _rounded_box(canvas, x1 + inset, y1 + inset, x2 - inset, y2 - inset,
                     max(0, radius - inset), fill, outline="", width=0, tags=tags)
        return

    radius = max(0, min(int(radius), (x2 - x1) // 2, (y2 - y1) // 2))
    if radius <= 0:
        canvas.create_rectangle(x1, y1, x2, y2, fill=fill, outline="", tags=tags)
        return

    canvas.create_rectangle(x1 + radius, y1, x2 - radius, y2,
                            fill=fill, outline="", tags=tags)
    canvas.create_rectangle(x1, y1 + radius, x2, y2 - radius,
                            fill=fill, outline="", tags=tags)
    canvas.create_oval(x1, y1, x1 + 2 * radius, y1 + 2 * radius,
                       fill=fill, outline="", tags=tags)
    canvas.create_oval(x2 - 2 * radius, y1, x2, y1 + 2 * radius,
                       fill=fill, outline="", tags=tags)
    canvas.create_oval(x1, y2 - 2 * radius, x1 + 2 * radius, y2,
                       fill=fill, outline="", tags=tags)
    canvas.create_oval(x2 - 2 * radius, y2 - 2 * radius, x2, y2,
                       fill=fill, outline="", tags=tags)


def _widget_bg(widget, fallback: str = None) -> str:
    try:
        return str(widget.cget("bg"))
    except Exception:                             # noqa: BLE001
        return fallback or theme.COLORS["bg"]


# ============================================================
# 卡片（保留兼容；新主界面只用一块很淡的白色表面）
# ============================================================
class Card(tk.Frame):
    def __init__(self, master, pad_x: int = 18, pad_y: int = 16, **kwargs):
        super().__init__(
            master,
            bg=theme.COLORS["card"],
            highlightbackground=theme.COLORS["border"],
            highlightcolor=theme.COLORS["border"],
            highlightthickness=1,
            bd=0,
            takefocus=0,
            **kwargs,
        )
        self.body = tk.Frame(self, bg=theme.COLORS["card"])
        self.body.pack(fill="both", expand=True,
                       padx=theme.sp(pad_x), pady=theme.sp(pad_y))


# ============================================================
# 按钮：圆角、轻量、保留旧按钮的常用接口
# ============================================================
class FlatButton(tk.Canvas):
    """
    圆角按钮，兼容原来的常用调用方式：

        invoke()      模拟点击（测试里大量使用）
        set_enabled() / set_text()
        cget("text") / cget("state")

    kind:
        primary   —— 陶土橙实心，页面唯一主操作
        secondary —— 暖灰白底，轻量次操作
        ghost     —— 无底色文字按钮（设置、收起等安静操作）
    """

    def __init__(self, master, text: str, command=None, kind: str = "secondary",
                 size: int = 10, **kwargs):
        self._text = str(text)
        self._command = command
        self._kind = kind if kind in ("primary", "secondary", "ghost") else "secondary"
        self._font_size = size
        self._enabled = True
        self._state = "normal"
        self._hover = False
        self._parent_bg = _widget_bg(master)

        pad_x = theme.sp(18 if self._kind != "ghost" else 12)
        pad_y = theme.sp(9 if self._kind != "ghost" else 6)
        font_obj = tkfont.Font(font=theme.font(
            self._font_size, bold=(self._kind == "primary")))
        self._text_w = int(font_obj.measure(self._text))
        self._text_h = int(font_obj.metrics("linespace"))
        # 不能叫 _w / _h：那是 tkinter.Misc 内部保存控件路径名的属性。
        self._box_w = self._text_w + pad_x * 2
        self._box_h = self._text_h + pad_y * 2
        self._pad_x = pad_x
        self._pad_y = pad_y
        self._font_tuple = theme.font(
            self._font_size, bold=(self._kind == "primary"))

        super().__init__(
            master, width=self._box_w, height=self._box_h,
            bg=self._parent_bg, highlightthickness=0, bd=0,
            takefocus=0, cursor="hand2", **kwargs,
        )
        self.bind("<Button-1>", self._on_click)
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Configure>", self._on_configure)
        self._draw()

    def _palette(self):
        if self._kind == "primary":
            return (theme.COLORS["primary"], theme.COLORS["primary_hover"],
                    theme.COLORS["primary_disabled"], theme.COLORS["on_primary"],
                    "#F9EEE8")
        if self._kind == "ghost":
            return (self._parent_bg, theme.COLORS["accent_soft"],
                    self._parent_bg, theme.COLORS["text_muted"],
                    theme.COLORS["text_faint"])
        return (theme.COLORS["btn_bg"], theme.COLORS["btn_hover"],
                theme.COLORS["btn_bg"], theme.COLORS["btn_text"],
                theme.COLORS["text_faint"])

    def _draw(self):
        normal, hover, disabled, fg, disabled_fg = self._palette()
        if not self._enabled or self._state == "disabled":
            fill = disabled
            text_color = disabled_fg
        elif self._hover:
            fill = hover
            text_color = fg
        else:
            fill = normal
            text_color = fg

        self.delete("all")
        if fill != self._parent_bg or self._kind != "ghost":
            if self._kind == "secondary":
                _rounded_box(self, 0, 0, self._box_w, self._box_h,
                             theme.sp(9), fill, outline=theme.COLORS["border"],
                             width=1)
            else:
                _rounded_box(self, 0, 0, self._box_w, self._box_h,
                             theme.sp(9), fill)
        self.create_text(self._box_w // 2, self._box_h // 2, text=self._text,
                         fill=text_color, font=self._font_tuple, anchor="center")

    def _on_configure(self, event):
        if event.width > 1 and event.height > 1:
            self._box_w, self._box_h = int(event.width), int(event.height)
            self._draw()

    def _on_click(self, _event=None):
        self.invoke()

    def _on_enter(self, _event=None):
        if self._enabled:
            self._hover = True
            self._draw()

    def _on_leave(self, _event=None):
        self._hover = False
        self._draw()

    def invoke(self):
        if self._enabled and callable(self._command):
            return self._command()
        return None

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        self._state = "normal" if self._enabled else "disabled"
        self.configure(cursor="hand2" if self._enabled else "arrow")
        self._draw()

    def set_text(self, text: str) -> None:
        self._text = str(text)
        font_obj = tkfont.Font(font=self._font_tuple)
        self._text_w = int(font_obj.measure(self._text))
        self._box_w = self._text_w + self._pad_x * 2
        self._box_h = self._text_h + self._pad_y * 2
        self.configure(width=self._box_w, height=self._box_h)
        self._draw()

    def cget(self, key):
        if key == "text":
            return self._text
        if key == "state":
            return self._state
        return super().cget(key)


# ============================================================
# 状态
# ============================================================
class StatusDot(tk.Canvas):
    """很小的状态圆点：颜色单独表达状态，不使用文字或 emoji 代替图标。"""

    def __init__(self, master, size: int = 9, bg: str = None, status: str = "pending"):
        diameter = max(1, theme.sp(size))
        super().__init__(master, width=diameter, height=diameter,
                         bg=bg or _widget_bg(master, theme.COLORS["card"]),
                         highlightthickness=0, bd=0, takefocus=0)
        self._oval = self.create_oval(0, 0, diameter - 1, diameter - 1,
                                      fill=theme.status_color(status), outline="")

    def set_status(self, status: str) -> None:
        self.itemconfig(self._oval, fill=theme.status_color(status))


class BigStatusDot(tk.Canvas):
    """旧版大圆点，保留兼容；新版主界面不再使用夸张的大光环。"""

    def __init__(self, master, size: int = 64, bg: str = None, status: str = "idle"):
        diameter = theme.sp(size)
        super().__init__(master, width=diameter, height=diameter,
                         bg=bg or _widget_bg(master, theme.COLORS["card"]),
                         highlightthickness=0, bd=0, takefocus=0)
        ring_pad = theme.sp(2)
        self._ring = self.create_oval(ring_pad, ring_pad,
                                      diameter - ring_pad, diameter - ring_pad,
                                      fill=theme.status_ring(status), outline="")
        core_pad = diameter * 0.32
        self._core = self.create_oval(core_pad, core_pad,
                                      diameter - core_pad, diameter - core_pad,
                                      fill=theme.status_color(status), outline="")

    def set_status(self, status: str) -> None:
        self.itemconfig(self._ring, fill=theme.status_ring(status))
        self.itemconfig(self._core, fill=theme.status_color(status))


class BrandMark(tk.Canvas):
    """旧版小标识（保留兼容）：陶土橙圆角方块 + 白色信号柱。"""

    def __init__(self, master, size: int = 24, bg: str = None):
        diameter = theme.sp(size)
        super().__init__(master, width=diameter, height=diameter,
                         bg=bg or _widget_bg(master), highlightthickness=0,
                         bd=0, takefocus=0)
        _rounded_box(self, 0, 0, diameter, diameter,
                     theme.sp(7), theme.COLORS["primary"])
        bar_w = max(2, int(diameter * 0.11))
        gap = int(diameter * 0.09)
        start_x = int(diameter * 0.25)
        bottom = int(diameter * 0.76)
        for index, height in enumerate((0.23, 0.36, 0.50)):
            x1 = start_x + index * (bar_w + gap)
            y1 = bottom - int(diameter * height)
            _rounded_box(self, x1, y1, x1 + bar_w, bottom,
                         bar_w // 2, "#FFFFFF")


# ============================================================
# 设置里的开关
# ============================================================
class ToggleSwitch(tk.Canvas):
    """
    现代开关：点击切换一个 IntVar/BooleanVar，并调用 command。

    外面如果因为用户取消而把变量改回去，轨迹上的 write 回调会自动重绘。
    """

    def __init__(self, master, variable=None, command=None, bg: str = None):
        self._variable = variable
        self._command = command
        self._on = False
        self._trace_id = None
        self._box_w = theme.sp(44)
        self._box_h = theme.sp(24)
        super().__init__(master, width=self._box_w, height=self._box_h,
                         bg=bg or _widget_bg(master), highlightthickness=0,
                         bd=0, takefocus=0, cursor="hand2")
        if variable is not None:
            try:
                self._trace_id = variable.trace_add("write", self._on_var_changed)
            except Exception:                      # noqa: BLE001
                self._trace_id = None
        self.bind("<Button-1>", lambda _e: self.toggle())
        self._draw()

    def _is_on(self) -> bool:
        if self._variable is not None:
            try:
                return bool(self._variable.get())
            except Exception:                      # noqa: BLE001
                return False
        return self._on

    def _draw(self):
        self.delete("all")
        on = self._is_on()
        track = theme.COLORS["primary"] if on else "#D8D1C4"
        _rounded_box(self, 0, 0, self._box_w, self._box_h,
                     self._box_h // 2, track)
        knob = self._box_h - theme.sp(4)
        x1 = self._box_w - knob - theme.sp(2) if on else theme.sp(2)
        self.create_oval(x1, theme.sp(2), x1 + knob, self._box_h - theme.sp(2),
                         fill="#FFFFFF", outline="")

    def _on_var_changed(self, *_args):
        self._draw()

    def toggle(self):
        new = not self._is_on()
        if self._variable is not None:
            try:
                self._variable.set(1 if new else 0)
            except Exception:                      # noqa: BLE001
                return
        else:
            self._on = new
            self._draw()
        if callable(self._command):
            self._command()

    def invoke(self):
        self.toggle()

    def get(self) -> bool:
        return self._is_on()

    def set(self, value: bool) -> None:
        if self._variable is not None:
            self._variable.set(1 if value else 0)
        else:
            self._on = bool(value)
            self._draw()

    def destroy(self):
        if self._variable is not None and self._trace_id is not None:
            try:
                self._variable.trace_remove("write", self._trace_id)
            except Exception:                      # noqa: BLE001
                pass
        super().destroy()


# ============================================================
# 网络诊断行
# ============================================================
class StepRow(tk.Frame):
    """
    折叠的「网络诊断」里的一行：
        项目   结果 / 说明   状态   耗时
    默认不占主界面空间，展开后才显示。
    """

    def __init__(self, master, title: str, bg: str = None):
        background = bg or theme.COLORS["card"]
        super().__init__(master, bg=background)
        self._status = "pending"

        self.columnconfigure(2, weight=1)
        self.columnconfigure(1, minsize=theme.sp(104))

        self._dot = StatusDot(self, size=7, bg=background)
        self._dot.grid(row=0, column=0, padx=(0, theme.sp(8)), sticky="w")

        self._title = tk.Label(
            self, text=title, font=theme.font(9),
            fg=theme.COLORS["text"], bg=background, anchor="w")
        self._title.grid(row=0, column=1, sticky="w")

        self._detail = tk.Label(
            self, text="—", font=theme.font(9),
            fg=theme.COLORS["text_faint"], bg=background,
            anchor="w", justify="left", wraplength=theme.sp(250))
        self._detail.grid(row=0, column=2, sticky="w",
                          padx=(theme.sp(8), theme.sp(6)))

        self._status_label = tk.Label(
            self, text="等待中", font=theme.font(9),
            fg=theme.COLORS["text_faint"], bg=background, anchor="e",
            width=5)
        self._status_label.grid(row=0, column=3, sticky="e",
                                padx=(0, theme.sp(8)))

        self._cost = tk.Label(
            self, text="", font=theme.font(9),
            fg=theme.COLORS["text_faint"], bg=background,
            anchor="e", width=6)
        self._cost.grid(row=0, column=4, sticky="e")

    def set_state(self, status: str, detail: str = "", cost: float = 0.0,
                  status_text: str = "") -> None:
        self._status = status
        self._dot.set_status(status)
        self._detail.configure(text=detail or "—")
        text = status_text or {
            "pending": "等待", "running": "检测中", "ok": "正常",
            "warn": "注意", "fail": "失败", "skip": "跳过",
            "unknown": "不确定",
        }.get(status, "")
        self._status_label.configure(text=text,
                                     fg=theme.status_color(status))
        self._cost.configure(text=(f"{cost:.2f}s" if cost else ""))

    def snapshot(self) -> dict:
        return {
            "status": getattr(self, "_status", "pending"),
            "detail": str(self._detail.cget("text")),
            "status_text": str(self._status_label.cget("text")),
            "cost": str(self._cost.cget("text")),
        }


# ============================================================
# 网络信息格
# ============================================================
class InfoCell(tk.Frame):
    """一行网络信息里的一格：小号标签 + 稍强的值。"""

    def __init__(self, master, title: str, value: str = "—", bg: str = None):
        background = bg or theme.COLORS["card"]
        super().__init__(master, bg=background)

        tk.Label(self, text=title, font=theme.font(8),
                 fg=theme.COLORS["text_faint"], bg=background,
                 anchor="w").pack(anchor="w")

        self._value = tk.Label(self, text=value, font=theme.font(10),
                               fg=theme.COLORS["text"], bg=background,
                               anchor="w", justify="left",
                               wraplength=theme.sp(150))
        self._value.pack(anchor="w", pady=(theme.sp(3), 0))

    def set_value(self, text: str, color: str = None) -> None:
        self._value.configure(text=text, fg=color or theme.COLORS["text"])

    def value_text(self) -> str:
        return str(self._value.cget("text"))
