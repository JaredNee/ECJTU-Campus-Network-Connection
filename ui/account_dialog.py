# -*- coding: utf-8 -*-
"""
account_dialog.py —— 账号设置窗口
====================================

这里集中处理所有"和账号密码有关"的事情：

    * 输入学号和密码
    * **明确告知并征得同意之后**，保存到 Windows 凭据管理器
    * 删除已保存的凭据
    * 开关"检测到需要认证时自动登录"

★ 三条铁律 ★
    1. 密码只在内存里传递，不写进任何文件（凭据管理器除外，那是系统加密存储）
    2. 界面上永远不回显已保存的密码，只显示账号名和"已保存"提示
    3. 保存之前必须弹窗说明"存到哪里、怎么删"并等你点确认
"""

import tkinter as tk
from tkinter import messagebox

import config
from core import auth, credentials, portal
from ui import theme
from ui.widgets import FlatButton


class AccountDialog(tk.Toplevel):
    """账号设置窗口（模态）。"""

    def __init__(self, master: tk.Misc, on_changed=None):
        super().__init__(master)

        self._on_changed = on_changed          # 设置变化后通知主窗口刷新

        self.title("账号设置 - ECJTU Campus Network Connection")
        self.configure(bg=theme.COLORS["bg"])
        self.transient(master)
        # 宽度锁定、高度允许调整：万一将来内容变多、或屏幕特别小，
        # 使用者还能自己把窗口拉高，不会出现"底部按钮永远点不到"的情况。
        self.resizable(False, True)

        self._username_var = tk.StringVar()
        self._password_var = tk.StringVar()
        self._save_var = tk.IntVar(value=0)     # "安全保存凭据" —— 默认不勾
        self._auto_login_var = tk.IntVar(value=0)

        self._build_widgets()
        self._reload_state()
        self._center_on_parent(master)

        self.grab_set()
        self.focus_set()
        self.bind("<Escape>", lambda _event: self._close())
        self.protocol("WM_DELETE_WINDOW", self._close)

    # ========================================================
    # 界面
    # ========================================================
    def _build_widgets(self) -> None:
        outer = tk.Frame(self, bg=theme.COLORS["bg"])
        outer.pack(fill="both", expand=True, padx=theme.sp(18), pady=theme.sp(16))

        # ---------- 说明 ----------
        tk.Label(
            outer, text="校园网账号", font=theme.font(13, bold=True),
            fg=theme.COLORS["text"], bg=theme.COLORS["bg"], anchor="w",
        ).pack(anchor="w")

        tk.Label(
            outer,
            text=("账号密码保存在「Windows 凭据管理器」里 —— 由系统加密保管，"
                  "不会写进本项目的任何文件，也不会被提交到 GitHub。\n"
                  "只有当前 Windows 用户能读取，随时可以在这里或系统凭据管理器里删除。"),
            font=theme.font(9), fg=theme.COLORS["text_muted"], bg=theme.COLORS["bg"],
            anchor="w", justify="left", wraplength=theme.sp(480),
        ).pack(anchor="w", pady=(theme.sp(6), theme.sp(14)))

        # ---------- 输入区 ----------
        form = tk.Frame(outer, bg=theme.COLORS["card"],
                        highlightbackground=theme.COLORS["border"],
                        highlightcolor=theme.COLORS["border"],
                        highlightthickness=1, bd=0)
        form.pack(fill="x")

        inner = tk.Frame(form, bg=theme.COLORS["card"])
        inner.pack(fill="x", padx=theme.sp(16), pady=theme.sp(14))

        tk.Label(inner, text="学号 / 账号", font=theme.font(9),
                 fg=theme.COLORS["text_muted"], bg=theme.COLORS["card"],
                 anchor="w").grid(row=0, column=0, sticky="w", pady=(0, theme.sp(4)))
        self.entry_user = tk.Entry(
            inner, textvariable=self._username_var, font=theme.font(11),
            width=28, relief="flat", bd=0, highlightthickness=1,
            highlightbackground=theme.COLORS["border"],
            highlightcolor=theme.COLORS["primary"],
            bg=theme.COLORS["bg"], fg=theme.COLORS["text"],
        )
        self.entry_user.grid(row=1, column=0, sticky="we", ipady=theme.sp(4),
                             pady=(0, theme.sp(10)))

        tk.Label(inner, text="密码", font=theme.font(9),
                 fg=theme.COLORS["text_muted"], bg=theme.COLORS["card"],
                 anchor="w").grid(row=2, column=0, sticky="w", pady=(0, theme.sp(4)))
        self.entry_pass = tk.Entry(
            inner, textvariable=self._password_var, font=theme.font(11),
            width=28, show="•", relief="flat", bd=0, highlightthickness=1,
            highlightbackground=theme.COLORS["border"],
            highlightcolor=theme.COLORS["primary"],
            bg=theme.COLORS["bg"], fg=theme.COLORS["text"],
        )
        self.entry_pass.grid(row=3, column=0, sticky="we", ipady=theme.sp(4))
        inner.columnconfigure(0, weight=1)

        # 这一行只在"已经保存过凭据"时显示 —— 界面上永远不回显密码
        self._saved_hint = tk.Label(
            inner, text="", font=theme.font(9),
            fg=theme.COLORS["ok"], bg=theme.COLORS["card"], anchor="w",
        )
        self._saved_hint.grid(row=4, column=0, sticky="w", pady=(theme.sp(8), 0))

        # ---------- 保存确认勾选 ----------
        self.chk_save = tk.Checkbutton(
            outer, text="我同意把账号密码安全保存到 Windows 凭据管理器",
            variable=self._save_var, font=theme.font(9),
            fg=theme.COLORS["text"], bg=theme.COLORS["bg"],
            activebackground=theme.COLORS["bg"], activeforeground=theme.COLORS["text"],
            selectcolor=theme.COLORS["card"],
            relief="flat", bd=0, highlightthickness=0, cursor="hand2",
            anchor="w", takefocus=0,
        )
        self.chk_save.pack(anchor="w", pady=(theme.sp(12), 0))

        # ---------- 自动登录开关 ----------
        self.chk_auto = tk.Checkbutton(
            outer, text="检测到需要认证时，自动用保存的凭据登录",
            variable=self._auto_login_var, command=self.on_auto_login_toggled,
            font=theme.font(9),
            fg=theme.COLORS["text"], bg=theme.COLORS["bg"],
            activebackground=theme.COLORS["bg"], activeforeground=theme.COLORS["text"],
            selectcolor=theme.COLORS["card"],
            relief="flat", bd=0, highlightthickness=0, cursor="hand2",
            anchor="w", takefocus=0,
        )
        self.chk_auto.pack(anchor="w", pady=(theme.sp(6), 0))

        # ---------- 按钮 ----------
        buttons = tk.Frame(outer, bg=theme.COLORS["bg"])
        buttons.pack(fill="x", pady=(theme.sp(16), 0))

        self.btn_save = FlatButton(buttons, "保存凭据", command=self.on_save_clicked,
                                   kind="primary")
        self.btn_save.pack(side="left")

        self.btn_delete = FlatButton(buttons, "删除已保存的凭据",
                                     command=self.on_delete_clicked)
        self.btn_delete.pack(side="left", padx=theme.sp(10))

        FlatButton(buttons, "关闭", command=self._close).pack(side="right")

        # ---------- 状态行 ----------
        self.status = tk.Label(
            outer, text="", font=theme.font(9),
            fg=theme.COLORS["text_muted"], bg=theme.COLORS["bg"],
            anchor="w", justify="left", wraplength=theme.sp(480),
        )
        self.status.pack(anchor="w", pady=(theme.sp(12), 0))

    # ========================================================
    # 状态
    # ========================================================
    def _reload_state(self) -> None:
        """把磁盘上的真实状态读出来刷新界面。"""
        info = credentials.status()
        extras = portal.load_extra()
        self._auto_login_var.set(1 if extras["auto_login"] else 0)

        if not info["available"]:
            self._saved_hint.configure(
                text=f"⚠ 本机无法使用凭据管理器（{info['reason']}）",
                fg=theme.COLORS["fail"])
            self.btn_save.set_enabled(False)
            self.btn_delete.set_enabled(False)
            self._set_status("自动登录在这种环境下不可用，你仍然可以手动在浏览器里登录。")
            return

        if info["saved"]:
            shown = info["username"] or "(账号名未记录)"
            self._saved_hint.configure(
                text=f"✔ 已保存凭据（账号：{shown}　密码已加密保存，界面不回显）",
                fg=theme.COLORS["ok"])
            self._username_var.set(info["username"])
            self.btn_delete.set_enabled(True)
        else:
            self._saved_hint.configure(text="尚未保存任何凭据", fg=theme.COLORS["text_faint"])
            self.btn_delete.set_enabled(False)

        profile = auth.profile_from_config(extras["login"])
        if not profile.configured:
            self._set_status("提示：local/portal.json 里还没有配置登录参数（login 段），"
                             "即使保存了凭据也无法自动登录。")
        else:
            self._set_status(f"登录接口：{profile.url}")

    def _set_status(self, text: str) -> None:
        self.status.configure(text=text)

    # ========================================================
    # 事件
    # ========================================================
    def on_save_clicked(self) -> None:
        """保存凭据 —— 必须先勾选同意，再弹窗确认。"""
        username = self._username_var.get().strip()
        password = self._password_var.get()

        if not username:
            messagebox.showwarning("账号设置", "请先填写学号 / 账号。", parent=self)
            return
        if not password:
            messagebox.showwarning("账号设置", "请先填写密码。", parent=self)
            return
        if not self._save_var.get():
            messagebox.showwarning(
                "账号设置",
                "请先勾选下面的「我同意把账号密码安全保存到 Windows 凭据管理器」。\n\n"
                "不勾选的话，程序不会保存任何凭据。",
                parent=self)
            return

        # ★ 明确告知 + 征得同意 ★
        target = credentials.status()["target"]
        agreed = messagebox.askyesno(
            "确认保存凭据",
            "即将把你的校园网账号和密码保存到 Windows 凭据管理器。\n\n"
            f"保存位置（系统加密存储，不是普通文件）：\n{target}\n\n"
            "· 不会写进项目目录、config.py、portal.json 或日志\n"
            "· 只有当前 Windows 用户能读取\n"
            "· 随时可以在本窗口点「删除已保存的凭据」删掉\n\n"
            "确定要保存吗？",
            parent=self)
        if not agreed:
            self._set_status("已取消保存。")
            return

        ok, message = credentials.save(username, password)
        # 无论成功与否，都立刻把密码从输入框里清掉
        self._password_var.set("")
        self._save_var.set(0)

        self._set_status(message)
        if ok:
            self._reload_state()
            self._notify_changed()
        else:
            messagebox.showerror("保存失败", message, parent=self)

    def on_delete_clicked(self) -> None:
        """删除已保存的凭据。"""
        if not messagebox.askyesno(
                "删除已保存的凭据",
                "确定要删除 Windows 凭据管理器里保存的校园网账号密码吗？\n\n"
                "删除后程序就不会再自动登录，需要重新保存才能恢复。",
                parent=self):
            return

        ok, message = credentials.delete()
        self._set_status(message)
        if ok:
            self._reload_state()
            self._notify_changed()
        else:
            messagebox.showerror("删除失败", message, parent=self)

    def on_auto_login_toggled(self) -> None:
        """开关自动登录：写回 local/portal.json。"""
        want = bool(self._auto_login_var.get())

        if want and not credentials.exists():
            if not messagebox.askyesno(
                    "开启自动登录",
                    "你还没有保存任何凭据，开启自动登录后程序无法真正登录。\n\n"
                    "仍然要开启吗？（可以稍后再保存凭据）",
                    parent=self):
                self._auto_login_var.set(0)
                return

        ok, message = portal.update_config({"auto_login": want})
        self._set_status(message if ok else message)
        if not ok:
            messagebox.showerror("配置写入失败", message, parent=self)
            self._auto_login_var.set(0 if want else 1)
            return

        self._set_status("已开启自动登录：检测到需要认证时会自动提交一次登录请求。"
                         if want else
                         "已关闭自动登录：检测到需要认证时只会打开认证页面。")
        self._notify_changed()

    def _notify_changed(self) -> None:
        if callable(self._on_changed):
            try:
                self._on_changed()
            except Exception:                      # noqa: BLE001
                pass

    # ========================================================
    def _center_on_parent(self, master: tk.Misc) -> None:
        self.update_idletasks()
        width = theme.sp(560)
        height = min(self.winfo_reqheight(), int(self.winfo_screenheight() * 0.85))
        width = min(width, int(self.winfo_screenwidth() * 0.9))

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
        try:
            self.grab_release()
        except tk.TclError:
            pass
        self.destroy()
