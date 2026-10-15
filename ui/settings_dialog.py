# -*- coding: utf-8 -*-
"""
settings_dialog.py —— 设置窗口
==============================

主界面只保留核心连接状态与三个主要操作；开机自启、自动连接开关、
账号管理、使用说明和版本信息统一收进这里。

视觉上沿用 Claude Desktop 风格：暖米白底、白色面板、细暖灰分隔线、
克制的陶土橙强调色。开关用 ToggleSwitch，不再使用老式复选框。
"""

import tkinter as tk
from tkinter import messagebox

import config
from core import autostart, credentials, portal
from ui import theme
from ui.widgets import FlatButton, ToggleSwitch


class SettingsDialog(tk.Toplevel):
    """非模态设置窗口；打开期间仍可操作主窗口。"""

    def __init__(self, master: tk.Misc, app):
        super().__init__(master)
        self.app = app

        self.title("设置 - ECJTU Campus Network")
        self.configure(bg=theme.COLORS["bg"])
        self.transient(master)
        self.resizable(False, False)

        extras = portal.load_extra()
        self.auto_login_var = tk.IntVar(
            master=self, value=1 if extras.get("auto_login") else 0)
        self.auto_open_var = tk.IntVar(
            master=self, value=1 if extras.get("auto_open_portal") else 0)
        self._auto_login_var = self.auto_login_var
        self._auto_open_var = self.auto_open_var

        self._build_widgets()
        self._center_on_parent(master)

        self.bind("<Escape>", lambda _event: self._close())
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.focus_set()

    # ========================================================
    # 界面
    # ========================================================
    def _build_widgets(self) -> None:
        outer = tk.Frame(self, bg=theme.COLORS["bg"])
        outer.pack(fill="both", expand=True, padx=theme.sp(24),
                   pady=(theme.sp(20), theme.sp(16)))

        tk.Label(
            outer, text="设置", font=theme.font(17, bold=True),
            fg=theme.COLORS["text"], bg=theme.COLORS["bg"], anchor="w",
        ).pack(anchor="w")
        tk.Label(
            outer, text="ECJTU Campus Network", font=theme.font(9),
            fg=theme.COLORS["text_muted"], bg=theme.COLORS["bg"], anchor="w",
        ).pack(anchor="w", pady=(theme.sp(2), 0))

        self._section_label(outer, "启动与连接")
        connection = self._panel(outer)
        self.switch_autostart = self._toggle_row(
            connection, "开机自动启动",
            "学校开机时显示窗口并自动连接；其他网络保持静默。",
            self.app.autostart_var, self._on_autostart_switch)
        self._row_divider(connection)
        self.switch_auto_login = self._toggle_row(
            connection, "自动登录",
            "检测到校园网需要认证时，使用安全保存的凭据自动登录。",
            self.auto_login_var, self._on_auto_login_switch)
        self._row_divider(connection)
        self.switch_auto_open = self._toggle_row(
            connection, "自动打开认证页面",
            "需要认证但未自动登录时，用浏览器打开认证页面。",
            self.auto_open_var, self._on_auto_open_switch)

        self._section_label(outer, "账号与帮助")
        links = self._panel(outer)
        self.btn_account = self._action_row(
            links, "账号设置", "管理保存的账号密码和凭据。",
            "管理", self._open_account)
        self._row_divider(links)
        self.btn_help = self._action_row(
            links, "使用说明", "查看检测、认证和安全说明。",
            "查看", self._open_help)
        self._row_divider(links)
        self._version_row(links)

        bottom = tk.Frame(outer, bg=theme.COLORS["bg"])
        bottom.pack(fill="x", pady=(theme.sp(16), 0))
        self.btn_exit = FlatButton(
            bottom, "退出应用", command=self._exit_app, kind="ghost", size=9)
        self.btn_exit.pack(side="left")
        self.btn_close = FlatButton(
            bottom, "完成", command=self._close, kind="primary", size=10)
        self.btn_close.pack(side="right")

    def _section_label(self, parent, text: str) -> None:
        tk.Label(
            parent, text=text, font=theme.font(9, bold=True),
            fg=theme.COLORS["text_muted"], bg=theme.COLORS["bg"], anchor="w",
        ).pack(anchor="w", pady=(theme.sp(16), theme.sp(6)))

    def _panel(self, parent) -> tk.Frame:
        panel = tk.Frame(
            parent, bg=theme.COLORS["card"],
            highlightbackground=theme.COLORS["divider"],
            highlightcolor=theme.COLORS["divider"],
            highlightthickness=1, bd=0)
        panel.pack(fill="x")
        return panel

    def _row_divider(self, parent) -> None:
        tk.Frame(parent, bg=theme.COLORS["divider"], height=1).pack(
            fill="x", padx=theme.sp(16))

    def _row_text(self, parent, title: str, description: str) -> None:
        text = tk.Frame(parent, bg=theme.COLORS["card"])
        text.pack(side="left", fill="x", expand=True)
        tk.Label(text, text=title, font=theme.font(10),
                 fg=theme.COLORS["text"], bg=theme.COLORS["card"],
                 anchor="w").pack(anchor="w")
        tk.Label(text, text=description, font=theme.font(9),
                 fg=theme.COLORS["text_muted"], bg=theme.COLORS["card"],
                 anchor="w", justify="left",
                 wraplength=theme.sp(345)).pack(anchor="w",
                                                pady=(theme.sp(3), 0))

    def _toggle_row(self, parent, title: str, description: str,
                    variable, command) -> ToggleSwitch:
        row = tk.Frame(parent, bg=theme.COLORS["card"])
        row.pack(fill="x", padx=theme.sp(16), pady=theme.sp(12))
        self._row_text(row, title, description)
        switch = ToggleSwitch(row, variable=variable, command=command,
                              bg=theme.COLORS["card"])
        switch.pack(side="right", padx=(theme.sp(14), 0))
        return switch

    def _action_row(self, parent, title: str, description: str,
                    action_text: str, command) -> FlatButton:
        row = tk.Frame(parent, bg=theme.COLORS["card"])
        row.pack(fill="x", padx=theme.sp(16), pady=theme.sp(12))
        self._row_text(row, title, description)
        button = FlatButton(row, action_text, command=command,
                            kind="ghost", size=9)
        button.pack(side="right", padx=(theme.sp(12), 0))
        return button

    def _version_row(self, parent) -> None:
        row = tk.Frame(parent, bg=theme.COLORS["card"])
        row.pack(fill="x", padx=theme.sp(16), pady=theme.sp(12))
        self._row_text(
            row, "版本信息",
            f"ECJTU Campus Network Connection  ·  {config.APP_VERSION}  ·  "
            f"{config.APP_STAGE}")

    # ========================================================
    # 设置动作
    # ========================================================
    def _on_autostart_switch(self) -> None:
        self.app.on_autostart_toggled(parent=self)
        # 用户取消时 app 会把变量改回原值，这里让开关同步重绘。
        self.switch_autostart.set(bool(self.app.autostart_var.get()))

    def _on_auto_login_switch(self) -> None:
        want = bool(self.auto_login_var.get())
        if want and not credentials.exists():
            if not messagebox.askyesno(
                    "开启自动登录",
                    "你还没有保存任何凭据，开启自动登录后程序无法真正登录。\n\n"
                    "仍然要开启吗？（可以稍后再保存凭据）",
                    parent=self):
                self.auto_login_var.set(0)
                return

        ok, message = portal.update_config({"auto_login": want})
        if not ok:
            messagebox.showerror("配置写入失败", message, parent=self)
            self.refresh_from_disk()
            return
        activity_note = ("已开启自动登录" if want else "已关闭自动登录")
        self.app._on_account_changed()
        self.app.status_bar.configure(text=activity_note)

    def _on_auto_open_switch(self) -> None:
        want = bool(self.auto_open_var.get())
        ok, message = portal.update_config({"auto_open_portal": want})
        if not ok:
            messagebox.showerror("配置写入失败", message, parent=self)
        self.refresh_from_disk()

    def refresh_from_disk(self) -> None:
        """从 local/portal.json 重新读取自动连接开关。"""
        extras = portal.load_extra()
        self.auto_login_var.set(1 if extras.get("auto_login") else 0)
        self.auto_open_var.set(1 if extras.get("auto_open_portal") else 0)
        self.app.autostart_var.set(1 if autostart.is_enabled() else 0)

    def _open_account(self) -> None:
        self.app.on_account_clicked()
        self.refresh_from_disk()

    def _open_help(self) -> None:
        self.app.on_help_clicked()

    def _exit_app(self) -> None:
        self._close()
        self.app.on_close()

    def _center_on_parent(self, master: tk.Misc) -> None:
        self.update_idletasks()
        width = min(theme.sp(540), int(self.winfo_screenwidth() * 0.9))
        height = min(self.winfo_reqheight(),
                     int(self.winfo_screenheight() * 0.9))
        try:
            parent_x, parent_y = master.winfo_rootx(), master.winfo_rooty()
            parent_w, parent_h = master.winfo_width(), master.winfo_height()
        except tk.TclError:
            parent_x = parent_y = parent_w = parent_h = 0
        x = max(0, min(parent_x + (parent_w - width) // 2,
                       self.winfo_screenwidth() - width))
        y = max(0, min(parent_y + (parent_h - height) // 2,
                       self.winfo_screenheight() - height))
        self.geometry(f"{width}x{height}+{x}+{y}")

    def _close(self) -> None:
        if getattr(self.app, "_settings_dialog", None) is self:
            self.app._settings_dialog = None
        try:
            self.destroy()
        except tk.TclError:
            pass


__all__ = ["SettingsDialog"]
