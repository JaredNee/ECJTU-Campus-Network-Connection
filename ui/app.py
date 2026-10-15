# -*- coding: utf-8 -*-
"""
app.py —— 主窗口
==================

这个文件负责四件事：
    1. 搭界面（布局）
    2. 响应用户点击（按钮事件）
    3. 把耗时的网络检测丢到后台线程去跑
    4. 把后台线程的结果安全地显示到界面上

★★★ 初学者必须理解的一个知识点：Tkinter 的"单线程铁律" ★★★

    Tkinter 不是线程安全的。也就是说：
        ✔ 只允许"主线程"去修改界面（改文字、改颜色、加控件）
        ✘ 绝对不能在子线程里直接写 label.configure(...)

    如果违反了会怎样？程序可能随机崩溃，或者界面卡住不动，
    而且报错信息往往莫名其妙，非常难查。

    那后台线程算出了结果，怎么告诉界面呢？用"队列"（queue.Queue）：

        子线程：把结果放进队列  ->  queue.put(结果)
        主线程：每隔几十毫秒看一眼队列，有东西就取出来显示
                 ->  root.after(80, 检查一次)

    这种"发消息"的方式叫"生产者-消费者模型"，是跨线程通信最常用的做法。
    本文件里的 _poll_queue() 就是那个"看一眼队列"的主线程函数。
"""

import gc
import queue
import threading
import time
import tkinter as tk
from tkinter import messagebox

import config
from core import (activity, auth, auth_worker, autostart, credentials, local_info,
                  network_checker, portal)
from core.models import (
    CONN_DNS,
    CONN_OFFLINE,
    CONN_ONLINE,
    CONN_PORTAL,
    CONN_UNKNOWN,
    STATUS_FAIL,
    STATUS_OK,
    STATUS_PENDING,
    STATUS_RUNNING,
    STATUS_SKIP,
    STATUS_TEXT,
    STATUS_UNKNOWN,
    STATUS_WARN,
    CheckReport,
    build_initial_steps,
)
from ui import mascot, theme
from ui.account_dialog import AccountDialog
from ui.help_dialog import HelpDialog
from ui.settings_dialog import SettingsDialog
from ui.mascot import AnimatedMascot, MascotLabel
from ui.widgets import FlatButton, InfoCell, StatusDot, StepRow


def _run_check_in_background(result_queue: queue.Queue, cancel_event: threading.Event,
                             initial_info=None, initial_info_seconds=None) -> None:
    """
    【运行在后台线程里】执行网络检测，并把消息放进队列。

    为什么写成"模块级函数 + 显式参数"，而不是 NetworkConnectApp 的方法？
        1. 方法会绑定 self，也就是线程会一直**持有整个界面对象的引用**。
           等线程结束、释放这个引用时，如果它恰好是最后一个引用，
           Tkinter 的 Tcl 解释器就会在"非创建它的线程"里被回收，
           Python 3.12+ 会因此打印 RuntimeWarning（Tcl interpreter is leaked）。
        2. 线程本来就不该碰界面，只把 queue 交给它，职责更干净。

    注意：这个函数里绝对不能碰任何界面控件，只能往队列里放东西。
    """
    try:
        report = network_checker.run_full_check(
            # 每完成一步，就塞一条消息进队列，主线程会立刻刷新对应的那一行
            progress=lambda step: result_queue.put(("step", step)),
            cancel_event=cancel_event,
            initial_info=initial_info,
            initial_info_seconds=initial_info_seconds,
        )
        result_queue.put(("done", report))
    except Exception as exc:                     # noqa: BLE001
        # 后台线程里抛异常如果不管，程序会"安静地"出问题。
        # 所以这里统一打包成消息，交给主线程弹窗告诉用户。
        result_queue.put(("error", f"{type(exc).__name__}: {exc}"))


def _migrate_autostart_in_background() -> None:
    """
    【运行在后台线程里】处理更名前遗留下来的启动脚本。

    这只是文件操作，不是联网；但放到后台线程里，可以让主窗口更早显示，
    也避免杀毒软件扫描启动文件夹时拖慢第一帧。
    这个函数不碰任何界面控件。
    """
    try:
        migrated, migrate_note = autostart.migrate()
        if migrate_note:
            # migrate_note 里可能带 Windows 用户目录；日志只记结果，不写个人路径。
            activity.log("开机自启：旧启动项迁移"
                         + ("完成" if migrated else "未完成（旧启动项仍可正常使用）"))
    except Exception as exc:                   # noqa: BLE001
        activity.log(f"开机自启：迁移旧启动项时出错（{type(exc).__name__}）")


def _login_in_background(result_queue: queue.Queue, profile, extras=None) -> None:
    """
    【运行在后台线程里】读取凭据并提交一次登录。

    ★ 这个函数里绝对不能打印密码，也不能把密码放进异常信息 ★
      任何一个异常都只把"异常类型名"送出去，因为异常文本里可能带表单内容。

    跨程序互斥（细节见 core/auth_gate.py）：
        桌面上的 CampusNetwork（PowerShell 版）也注册了开机启动，两个程序
        可能同时想提交登录。所以"复查 + 提交"这一段放进同一把命名互斥量，
        同一时刻只有一个程序能进来；后进来的那个先复查，通常就不用再提交了。
    """
    # 真正的登录安全闸门在 core/auth_worker.py；界面层只负责把结果放回主线程。
    result = auth_worker.login_with_saved_credentials(profile, extras)
    result_queue.put(("login", result))


def _submit_login_once(profile, username: str, password: str, extras: dict):
    """
    互斥锁保护的"复查 → 提交"。返回 auth.AuthResult。

    进锁之后先做两件事，任何一件成立就**不提交**：

        1. 复查门户 —— 网络已经认证了，说明另一个连接程序刚刚搞定了
        2. 读冷却标记 —— 刚刚（默认 60 秒内）已经有程序提交过登录。
           这时复查很可能还是登录页（门户同步登录状态需要一点时间），
           再提交一次同样的凭据没有意义，还可能触发账号保护

    只有两件事都不成立，才真正提交一次。
    """
    # 保留这个模块级入口，供原有测试 / 自检按原方式调用。
    return auth_worker.submit_login_once(profile, username, password, extras)


class NetworkConnectApp:
    """主窗口应用类。一个实例 = 一个运行中的程序界面。"""

    # 主线程每隔多少毫秒检查一次"后台消息队列"
    # 80 毫秒 = 每秒 12.5 次，人眼感觉是"实时刷新"，又不会浪费 CPU
    POLL_INTERVAL_MS = 80

    def __init__(self, root: tk.Tk, autostart_mode: bool = False,
                 auto_detect: bool = True, process_started: float = None,
                 initial_report: CheckReport = None):
        """
        参数：
            autostart_mode —— 本次是不是由"开机自启"拉起来的。
                              保留它用于界面快照和诊断；两种启动方式都会立即检测，
                              不再固定等待 10 秒。
            auto_detect    —— 要不要在启动后自动跑一次检测。
                              自动化测试里会关掉它，免得和测试自己的点击互相干扰。
            process_started —— main.py 在导入重模块前记下的 perf_counter 时间；
                               用于统计"从进程启动到窗口显示"的真实耗时。
            initial_report —— 可选：后台预检确认是校园网后交接过来的检测报告。
                               有它时界面直接显示这份报告，不再重复检测；
                               首帧显示后再继续原有的自动认证/验证流程。
        """
        self._process_started = (
            float(process_started) if process_started is not None else time.perf_counter())
        self._timings = {
            "startup_seconds": None,       # 进程开始 → 界面构建完成（进入主循环前）
            "window_shown_seconds": None,  # 进程开始 → 主循环第一次空闲（窗口已显示）
            "local_info_seconds": None,    # 后台读取本机 IP/网关/网卡
            "network_detect_seconds": None,  # 最近一轮完整网络检测
            "portal_detect_seconds": None,   # 其中直接询问认证页面的耗时
            "auth_request_seconds": None,    # 真正提交登录请求的耗时
            "login_verify_seconds": None,    # 登录提交后复查网络到最终结论
            "total_seconds": None,           # 进程开始 → 本次启动的最终结论
        }
        self._startup_info = None
        self._startup_info_seconds = None
        self.handoff_mode = initial_report is not None
        self._handoff_report = initial_report

        self.root = root
        self.autostart_mode = autostart_mode
        self.auto_detect = auto_detect

        # ---- 启动后自动检测的相关状态 ----
        self._auto_check_job = None        # 预约的自动检测任务编号
        self._auto_check_pending = False   # 正在跑的这轮是不是"自动检测"
        self._auto_attempts = 0            # 自动检测已经尝试了几次
        self._auto_retry_pending = False   # 当前预约的是"等待网络就绪后的重试"

        # ---- 自动登录的相关状态 ----
        self._auth_attempts = 0            # 本次运行已经提交过几次登录
        self._verify_after_login = False   # 正在跑的这一轮是不是"登录后的复查"
        self._verify_in_progress = False   # 从登录返回起，到给出成功/失败结论为止
        self._verify_attempts = 0
        self._verify_deadline = 0.0
        self._verify_started_at = None
        self._login_result = None          # 最近一次登录结果（供界面/自检查看）

        # ---- 线程通信用的小信箱 ----
        self.queue = queue.Queue()
        self.cancel_event = threading.Event()
        self.worker = None                       # 当前正在跑的检测线程
        self._closing = False

        # ---- 记录 root.after() 预约的任务编号 ----
        # 为什么要记？因为 after() 只是"预约 N 毫秒后调用某函数"，
        # 如果窗口在到期之前被关闭了，Tk 仍会尝试执行那个函数，
        # 就会在控制台抛 "invalid command name ..." 的错误。
        # 所以关闭时必须用 after_cancel() 把没执行的任务取消掉。
        self._poll_job = None
        self._local_info_job = None

        # ---- 界面状态 ----
        self.report = CheckReport(steps=build_initial_steps())
        self.step_rows = {}                      # {步骤key: StepRow控件}
        self.autostart_var = tk.IntVar(
            master=root, value=1 if autostart.is_enabled() else 0)
        self._settings_dialog = None
        self.diagnostics_expanded = False

        self._setup_window()
        # 摆放顺序很重要：先把"固定在顶部和底部"的区域放好，最后再放会伸缩的主体。
        # 因为 Tkinter 的 pack 是"先到先得"地分配空间的 —— 如果先把可伸缩的主体
        # 放进去，内容一多（比如结论文字变长、某一行换行）就会把底部的按钮挤出窗口，
        # 用户连"重新检测"都点不到。这个顺序能保证按钮永远可见。
        self._build_footer()
        self._build_header()
        self._build_body()
        self._reset_display()

        if initial_report is not None:
            # 后台预检已经完成了第一轮检测：直接展示结果，但仍等窗口显示后
            # 才由 _on_startup_idle() 继续认证，避免认证阻塞首帧。
            self._auto_attempts = 1
            self._apply_report(initial_report)

        # 旧启动项的迁移只是文件操作。把它放到窗口显示后的后台线程里，
        # 不占用主线程，也不会让"开机时新旧两个脚本同时启动"的问题回来。

        # 启动"消息队列轮询"，之后它自己会一直循环下去
        self._poll_job = self.root.after(self.POLL_INTERVAL_MS, self._poll_queue)

        # 先让主循环完成窗口映射和第一帧绘制；第一次空闲时才启动后台任务。
        # 这样网络/文件操作完全不会挡住主窗口出现。
        self._local_info_job = self.root.after_idle(self._on_startup_idle)

        self._timings["startup_seconds"] = round(
            time.perf_counter() - self._process_started, 3)
        activity.log(
            f"耗时统计：程序启动至界面构建完成="
            f"{self._timings['startup_seconds']:.3f}s")

    # ========================================================
    # 一、窗口本身
    # ========================================================
    def _setup_window(self) -> None:
        self.root.title(config.APP_TITLE)
        self.root.configure(bg=theme.COLORS["bg"])

        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()

        # 按屏幕缩放换算出窗口应有的像素尺寸。
        # 再和"屏幕的 92%"取一个较小值作兜底 —— 万一 DPI 信息不准，
        # 也不会出现窗口比屏幕还大、按钮跑到屏幕外面的情况。
        width = min(theme.sp(config.WINDOW_WIDTH), int(screen_w * 0.92))
        height = min(theme.sp(config.WINDOW_HEIGHT), int(screen_h * 0.92))

        # 让窗口在屏幕上居中。稍微往上抬一点，视觉上更舒服
        # （因为人眼会觉得"几何中心偏下"）。
        x = max(0, (screen_w - width) // 2)
        y = max(0, (screen_h - height) // 2 - theme.sp(20))
        self.root.geometry(f"{width}x{height}+{x}+{y}")

        self._base_min_width = min(theme.sp(config.WINDOW_MIN_WIDTH), width)
        self._base_min_height = min(theme.sp(config.WINDOW_MIN_HEIGHT), height)
        self.root.minsize(self._base_min_width, self._base_min_height)

        # 点右上角的 × 时，走我们自己的关闭流程（要通知后台线程停下）
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

        self._set_window_icon()

    def _set_window_icon(self) -> None:
        """
        程序在任务栏和标题栏左上角的图标。

        优先使用离线随包的 Claude 像素形象（原图像素，无平滑插值）。
        如果素材意外缺失，仍退回用代码画的陶土橙信号柱，不影响启动。
        """
        try:
            icon = mascot.load_source_photo(self.root, "front")
            if icon is not None:
                self.root.iconphoto(True, icon)
                # 必须留一个引用！PhotoImage 被垃圾回收后图标就会变成空白
                self._icon_ref = icon
                return
        except Exception:                        # noqa: BLE001
            pass

        try:
            size = 32
            icon = tk.PhotoImage(width=size, height=size)
            icon.put(theme.COLORS["primary"], to=(0, 0, size, size))
            white = "#FFFFFF"
            icon.put(white, to=(6, 20, 10, 26))
            icon.put(white, to=(13, 15, 17, 26))
            icon.put(white, to=(20, 10, 24, 26))
            self.root.iconphoto(True, icon)
            # 必须留一个引用！PhotoImage 被垃圾回收后图标就会变成空白
            self._icon_ref = icon
        except Exception:                        # noqa: BLE001
            pass                                 # 图标只是锦上添花，失败不影响使用

    # ========================================================
    # 二、搭界面
    # ========================================================
    def _build_header(self) -> None:
        """顶部：小标识 + 克制的应用名；设置入口放在右侧。"""
        header = tk.Frame(self.root, bg=theme.COLORS["bg"])
        header.pack(side="top", fill="x", padx=theme.sp(26),
                    pady=(theme.sp(16), theme.sp(6)))

        left = tk.Frame(header, bg=theme.COLORS["bg"])
        left.pack(side="left")
        # 用用户提供的 Claude 像素形象替换旧的橙色方形标识。
        self.brand_mascot = MascotLabel(
            left, placement="brand", poses=("front",), pose="front",
            bg=theme.COLORS["bg"])
        self.brand_mascot.pack(side="left", padx=(0, theme.sp(10)))
        self.app_name_label = tk.Label(
            left, text="ECJTU Campus Network",
            font=theme.font(11, bold=True),
            fg=theme.COLORS["text"], bg=theme.COLORS["bg"])
        self.app_name_label.pack(side="left")

        self.btn_settings = FlatButton(
            header, "设置", command=self.on_settings_clicked,
            kind="ghost", size=9)
        self.btn_settings.pack(side="right")

    def _build_body(self) -> None:
        """中间主体：一块白纸面，状态 / 信息 / 操作 / 可折叠诊断。"""
        outer = tk.Frame(self.root, bg=theme.COLORS["bg"])
        outer.pack(fill="both", expand=True, padx=theme.sp(24),
                   pady=(0, theme.sp(2)))

        self.surface = tk.Frame(
            outer, bg=theme.COLORS["card"],
            highlightbackground=theme.COLORS["divider"],
            highlightcolor=theme.COLORS["divider"],
            highlightthickness=1, bd=0)
        self.surface.pack(fill="both", expand=True)

        content = tk.Frame(self.surface, bg=theme.COLORS["card"])
        content.pack(fill="both", expand=True,
                     padx=theme.sp(28), pady=theme.sp(22))

        self._build_status_section(content)
        self._build_info_section(content)
        self._build_actions(content)
        self._build_diagnostics(content)

    def _section_divider(self, parent: tk.Frame,
                         top: int = 18, bottom: int = 16) -> None:
        tk.Frame(parent, bg=theme.COLORS["divider"], height=1).pack(
            fill="x", pady=(theme.sp(top), theme.sp(bottom)))

    # ---------- 核心连接状态 ----------
    def _build_status_section(self, parent: tk.Frame) -> None:
        row = tk.Frame(parent, bg=theme.COLORS["card"])
        row.pack(fill="x")
        row.columnconfigure(1, weight=1)

        # 只留一个小圆点；不需要旧版巨大的状态光环。
        self.big_dot = StatusDot(
            row, size=9, bg=theme.COLORS["card"], status="idle")
        self.big_dot.grid(row=0, column=0, padx=(0, theme.sp(9)),
                          pady=(theme.sp(6), 0), sticky="nw")

        self.headline_label = tk.Label(
            row, text="正在启动…",
            font=theme.font(18, bold=True),
            fg=theme.COLORS["text"], bg=theme.COLORS["card"],
            anchor="w", justify="left", wraplength=theme.sp(470),
        )
        self.headline_label.grid(row=0, column=1, sticky="w")

        self.advice_label = tk.Label(
            parent, text="正在准备网络检测…", font=theme.font(10),
            fg=theme.COLORS["text_muted"], bg=theme.COLORS["card"],
            anchor="w", justify="left", wraplength=theme.sp(500),
        )
        self.advice_label.pack(anchor="w", fill="x", pady=(theme.sp(7), 0))

        self._section_divider(parent)

    # ---------- 网络信息：同一条浅色分隔线里的三列 ----------
    def _build_info_section(self, parent: tk.Frame) -> None:
        tk.Label(parent, text="网络信息", font=theme.font(8),
                 fg=theme.COLORS["text_faint"], bg=theme.COLORS["card"],
                 anchor="w").pack(anchor="w", pady=(0, theme.sp(8)))

        row = tk.Frame(parent, bg=theme.COLORS["card"])
        row.pack(fill="x")
        for column in (0, 2, 4):
            row.columnconfigure(column, weight=1, uniform="info")

        self.cell_ip = InfoCell(row, "本机 IP", bg=theme.COLORS["card"])
        self.cell_ip.grid(row=0, column=0, sticky="w")

        sep1 = tk.Frame(row, bg=theme.COLORS["divider"], width=1)
        sep1.grid(row=0, column=1, sticky="ns",
                  padx=theme.sp(14), pady=theme.sp(2))

        self.cell_gateway = InfoCell(row, "默认网关", bg=theme.COLORS["card"])
        self.cell_gateway.grid(row=0, column=2, sticky="w")

        sep2 = tk.Frame(row, bg=theme.COLORS["divider"], width=1)
        sep2.grid(row=0, column=3, sticky="ns",
                  padx=theme.sp(14), pady=theme.sp(2))

        self.cell_adapter = InfoCell(row, "网络类型", bg=theme.COLORS["card"])
        self.cell_adapter.grid(row=0, column=4, sticky="w")

        self._section_divider(parent)

    # ---------- 三个主操作 ----------
    def _build_actions(self, parent: tk.Frame) -> None:
        actions = tk.Frame(parent, bg=theme.COLORS["card"])
        actions.pack(fill="x")

        self.btn_check = FlatButton(
            actions, "检测网络", command=self.on_check_clicked,
            kind="primary", size=10)
        self.btn_check.pack(side="left")

        self.btn_portal = FlatButton(
            actions, "打开认证页面", command=self.on_portal_clicked,
            kind="secondary", size=10)
        self.btn_portal.pack(side="left", padx=(theme.sp(8), 0))

        self.btn_account = FlatButton(
            actions, "账号设置", command=self.on_account_clicked,
            kind="secondary", size=10)
        self.btn_account.pack(side="left", padx=(theme.sp(8), 0))

    # ---------- 可折叠网络诊断 ----------
    def _build_diagnostics(self, parent: tk.Frame) -> None:
        self._section_divider(parent, top=20, bottom=4)

        header = tk.Frame(parent, bg=theme.COLORS["card"])
        header.pack(fill="x")
        tk.Label(header, text="网络诊断", font=theme.font(10, bold=True),
                 fg=theme.COLORS["text"], bg=theme.COLORS["card"],
                 anchor="w").pack(side="left")
        self.diagnostics_summary = tk.Label(
            header, text="5 项检查", font=theme.font(8),
            fg=theme.COLORS["text_faint"], bg=theme.COLORS["card"])
        self.diagnostics_summary.pack(side="left", padx=(theme.sp(9), 0))

        self.btn_diagnostics = FlatButton(
            header, "展开", command=self._toggle_diagnostics,
            kind="ghost", size=9)
        self.btn_diagnostics.pack(side="right")

        self.diagnostics_body = tk.Frame(
            parent, bg=theme.COLORS["card"])
        # 默认折叠：只展示标题和摘要，不占版面。
        self._diagnostics_rows = tk.Frame(
            self.diagnostics_body, bg=theme.COLORS["card"])
        self._diagnostics_rows.pack(fill="x", pady=(theme.sp(10), 0))
        for step in build_initial_steps():
            row = StepRow(self._diagnostics_rows, step.title)
            row.pack(fill="x", pady=theme.sp(4))
            self.step_rows[step.key] = row

        # 主内容右下角唯一的小 Claude：始终在场，动画只在这一个控件里切换。
        # 它单独占一行（位于诊断内容和窗口底部之上），不会覆盖诊断行或按钮；
        # 展开诊断时窗口自动增高，它仍停在右下角的安静位置。
        self.dynamic_mascot_row = tk.Frame(parent, bg=theme.COLORS["card"])
        self.dynamic_mascot_row.pack(side="bottom", fill="x",
                                     pady=(theme.sp(8), 0))
        self.dynamic_mascot = AnimatedMascot(
            self.dynamic_mascot_row, bg=theme.COLORS["card"])
        self.dynamic_mascot.pack(side="right", padx=(0, theme.sp(2)))

    def _toggle_diagnostics(self) -> None:
        """展开 / 收起网络诊断。展开时窗口按内容增高，不挤掉主操作。"""
        if self.diagnostics_expanded:
            self.diagnostics_expanded = False
            self.diagnostics_body.pack_forget()
            self.btn_diagnostics.set_text("展开")
            self._fit_window_to_content()
            saved = getattr(self, "_collapsed_height", None)
            if saved:
                try:
                    self.root.geometry(f"{self.root.winfo_width()}x{saved}")
                except tk.TclError:
                    pass
            return

        self._collapsed_height = max(self.root.winfo_height(), 1)
        self.diagnostics_expanded = True
        self.diagnostics_body.pack(fill="x", before=self.dynamic_mascot_row)
        self.btn_diagnostics.set_text("收起")
        self._fit_window_to_content()

    # ---------- 底部：安静的状态栏与小型退出入口 ----------
    def _build_footer(self) -> None:
        footer = tk.Frame(self.root, bg=theme.COLORS["bg"])
        footer.pack(side="bottom", fill="x", padx=theme.sp(26),
                    pady=(theme.sp(8), theme.sp(10)))

        self.status_bar = tk.Label(
            footer, text="", font=theme.font(8),
            fg=theme.COLORS["text_faint"], bg=theme.COLORS["bg"], anchor="w",
        )
        self.status_bar.pack(side="left", fill="x", expand=True)

        # 退出不抢主操作的位置：只是一个安静的文字按钮。
        self.btn_exit = FlatButton(
            footer, "退出", command=self.on_close, kind="ghost", size=9)
        self.btn_exit.pack(side="right")

    # ========================================================
    # 三、界面刷新的几个状态
    # ========================================================
    def _fit_window_to_content(self) -> None:
        """
        内容变高时自动把窗口调高（只增不减，且不超过屏幕高度的 92%）。

        为什么需要它？
            "需要登录认证"这类结论比普通结论多好几行文字（还带"判定依据"），
            底部「检测明细」就会被挤掉最后一行 —— 而那一行恰恰是最重要的
            "网页访问状态"。所以内容变高时，让窗口跟着长高，而不是把内容裁掉。

        注意两个安全措施：
            * 只增不减 —— 不覆盖用户自己手动调整过的高度；
            * 不超过屏幕 92% —— 万一内容特别长，也不会让窗口超出屏幕。
              这种情况下按钮仍然可见，因为它们是"先分配空间"的（见 _build_footer）。
        """
        try:
            self.root.update_idletasks()
            needed = self.root.winfo_reqheight()
            current = self.root.winfo_height()
            limit = int(self.root.winfo_screenheight() * 0.92)
            # 展开诊断后不允许把窗口缩到把内容裁掉的尺寸；
            # 收起诊断时再把最小高度还原，让用户可以自由缩小窗口。
            self.root.minsize(
                self._base_min_width,
                max(self._base_min_height, min(needed, limit)))
            if needed > current:
                self.root.geometry(f"{self.root.winfo_width()}x{min(needed, limit)}")
        except tk.TclError:
            pass

    def _refresh_diagnostics_summary(self) -> None:
        """折叠区的短摘要：不展开也能知道诊断大致是否正常。"""
        statuses = [row.snapshot()["status"] for row in self.step_rows.values()]
        if not statuses:
            return
        if all(status == STATUS_PENDING for status in statuses):
            text = f"{len(statuses)} 项检查"
        elif any(status == STATUS_RUNNING for status in statuses):
            text = "检测中…"
        elif any(status == STATUS_FAIL for status in statuses):
            text = "有异常"
        elif any(status == STATUS_WARN for status in statuses):
            text = "需要留意"
        elif all(status == STATUS_OK for status in statuses):
            text = "全部正常"
        elif all(status == STATUS_SKIP for status in statuses):
            text = "已跳过"
        else:
            text = "有待确认项"
        try:
            self.diagnostics_summary.configure(text=text)
        except tk.TclError:
            pass

    def _set_connection_status(self, status: str) -> None:
        """同步状态小圆点的颜色（Claude 动画状态由 _set_mascot_state 管理）。"""
        self.big_dot.set_status(status)

    def _set_mascot_state(self, state: str) -> None:
        """切换主内容右下角动态 Claude 的动画状态。"""
        player = getattr(self, "dynamic_mascot", None)
        if player is not None:
            player.set_state(state)

    def set_reduced_motion(self, enabled: bool) -> None:
        """供设置 / 辅助功能入口调用的静态帧降级开关。"""
        player = getattr(self, "dynamic_mascot", None)
        if player is not None:
            player.set_reduced_motion(bool(enabled))

    def _reset_display(self) -> None:
        """把界面恢复成"还没检测"的样子。"""
        self._set_connection_status("idle")
        self._set_mascot_state("idle")
        self.headline_label.configure(text="正在启动…", fg=theme.COLORS["text"])
        self.advice_label.configure(
            text="正在准备网络检测…")

        for step in build_initial_steps():
            self.step_rows[step.key].set_state(
                STATUS_PENDING, "", 0.0, STATUS_TEXT[STATUS_PENDING])

        self.status_bar.configure(text=f"正在启动…　·　版本 {config.APP_VERSION}")
        self._refresh_diagnostics_summary()
        self._fit_window_to_content()

    def _enter_running_state(self) -> None:
        """进入"检测中"的样子。"""
        # 禁用按钮，防止用户连点导致同时跑好几轮检测
        self.btn_check.set_enabled(False)
        self.btn_check.set_text("检测中…")

        self._set_connection_status("running")
        self._set_mascot_state(
            "connecting" if self._verify_after_login else "detecting")
        self.headline_label.configure(text="正在检测网络…", fg=theme.COLORS["primary"])
        self.advice_label.configure(
            text="正在检查本机网络、网页访问与校园网认证状态。")

        for row in self.step_rows.values():
            row.set_state(STATUS_RUNNING, "", 0.0, STATUS_TEXT[STATUS_RUNNING])

        self._refresh_diagnostics_summary()
        self.status_bar.configure(text="正在检测网络…")

    def _apply_report(self, report: CheckReport) -> None:
        """把最终报告显示到界面上。"""
        self.report = report
        self._timings["network_detect_seconds"] = round(report.duration, 3)
        stage_timings = getattr(report, "timings", None) or {}
        if self._timings["local_info_seconds"] is None:
            local_cost = stage_timings.get("local_info")
            if local_cost is not None:
                self._timings["local_info_seconds"] = round(
                    float(local_cost), 3)
        self._timings["portal_detect_seconds"] = round(
            float(stage_timings.get("portal_page", 0.0)), 3)

        # 四态判定可能给出 "unknown"（灰色，表示"信息不足"而不是"出错了"），
        # 所以要把这个等级也放进允许列表，否则会被当成 idle 处理。
        level = report.level if report.level in (
            STATUS_OK, STATUS_WARN, STATUS_FAIL, STATUS_UNKNOWN) else "idle"
        self._set_connection_status(level)
        self._set_mascot_state(
            "success" if report.state == CONN_ONLINE else "waiting")
        self.headline_label.configure(text=report.headline, fg=theme.status_color(level))
        self.advice_label.configure(text=report.advice)

        # 如果第 1 步"读本机信息"被跳过（根本没读过），信息卡片应该显示"—"。
        # 否则会出现红色的"未获取到"，让用户误以为断网了 —— 而实际上只是没检测。
        local_step = report.find_step("local_ip")
        step1_skipped = local_step is not None and local_step.status == STATUS_SKIP
        self._apply_local_info(report.info, skipped=step1_skipped)

        for step in report.steps:
            row = self.step_rows.get(step.key)
            if row is not None:
                row.set_state(step.status, step.detail, step.cost,
                              STATUS_TEXT.get(step.status, ""))

        # 恢复按钮
        self.btn_check.set_enabled(True)
        self.btn_check.set_text("检测网络")

        self.status_bar.configure(
            text=f"检测完成　·　用时 {report.duration:.2f} 秒")

        self._refresh_diagnostics_summary()

        # 结论文字可能比上一次长很多，让窗口跟着长高，避免明细被裁掉
        self._fit_window_to_content()

        # 如果这一轮是"启动后自动检测"，按结果决定要不要自动打开认证页面
        if self._auto_check_pending:
            self._auto_check_pending = False
            self._after_auto_check(report)

        # 如果这一轮是"登录之后的复查"，按结果给出成功 / 失败结论
        if self._verify_after_login:
            self._verify_after_login = False
            self._after_login_verify(report)

    def _apply_local_info(self, info, skipped: bool = False) -> None:
        """把本机信息填到中间那张卡片里。"""
        if skipped:
            # 这一步压根没执行，显示占位符而不是"未获取到"
            for cell in (self.cell_ip, self.cell_gateway, self.cell_adapter):
                cell.set_value("—", theme.COLORS["text_faint"])
            return

        # IP 正常时用普通深色文字（信息就该朴素地展示）；
        # 只有在"没拿到 IP"或"拿到 169.254 自动地址"这种异常情况下才用颜色提醒，
        # 这样颜色的含义才明确：有颜色 = 有问题。
        if info.ip_state == STATUS_OK:
            ip_color = theme.COLORS["text"]
        else:
            ip_color = theme.status_color(info.ip_state)

        self.cell_ip.set_value(info.ip_display, ip_color)
        self.cell_gateway.set_value(
            info.gateway_display,
            theme.COLORS["text"] if info.gateway else theme.COLORS["text_faint"])
        self.cell_adapter.set_value(info.adapter_display)

    # ========================================================
    # 四、启动时先读一次本机信息
    # ========================================================
    def _on_startup_idle(self) -> None:
        """
        【主线程】窗口已经完成首次映射、事件循环空闲后，才启动后台工作。

        这样即使 ipconfig 或旧启动项迁移被磁盘/杀毒软件拖慢，
        用户也已经看到了可拖动的窗口，而不是一块白屏。
        """
        self._local_info_job = None
        if self._closing:
            return

        self._timings["window_shown_seconds"] = round(
            time.perf_counter() - self._process_started, 3)
        activity.log(
            f"耗时统计：主窗口显示="
            f"{self._timings['window_shown_seconds']:.3f}s（自进程启动）")

        # 迁移旧启动项和读取本机信息互不依赖；都是后台任务，不挡主线程。
        threading.Thread(target=_migrate_autostart_in_background,
                         name="autostart-migrate", daemon=True).start()

        if self._handoff_report is not None:
            report = self._handoff_report
            self._handoff_report = None
            # 后台只做了环境预检；真正的认证继续走界面原有的自动登录/验证流程。
            self._after_auto_check(report)
            return

        self._start_local_info_load()

    def _start_local_info_load(self) -> None:
        """
        在后台线程里读本机网络信息。

        读 ipconfig 大约要 100~300 毫秒，虽然不算慢，但仍然放在后台线程，
        保证"点开窗口立刻就能拖动"。
        """
        def work():
            started = time.perf_counter()
            try:
                info = local_info.get_network_info()
            except Exception as exc:             # noqa: BLE001
                self.queue.put(("local_info_failed",
                                f"读取本机网络信息失败：{exc}"))
                return
            self.queue.put(("local_info", (info, time.perf_counter() - started)))

        threading.Thread(target=work, daemon=True).start()

    # ========================================================
    # 五、按钮事件
    # ========================================================
    def on_check_clicked(self, initial_info=None, initial_info_seconds=None) -> None:
        """点击「检测网络」；自动检测会额外传入刚读取的本机信息以复用。"""
        # 如果上一轮还在跑，就忽略这次点击（按钮本来也已经被禁用了，这里是双保险）
        if self.worker is not None and self.worker.is_alive():
            return

        # 用户主动点检测时，取消还在倒计时的"自动重试"，避免稍后多跑一轮。
        # 但登录后的复查不能被用户点击打断：先让它正常完成。
        if self._auto_check_job is not None and not self._verify_in_progress:
            try:
                self.root.after_cancel(self._auto_check_job)
            except tk.TclError:
                pass
            self._auto_check_job = None
            self._auto_retry_pending = False

        self.cancel_event = threading.Event()     # 新一轮检测，取消标志重新归零
        self._enter_running_state()

        # daemon=True 表示"守护线程"：主程序退出时它会被自动结束，
        # 不会出现"窗口关了但进程还在后台赖着不走"的情况。
        #
        # 这里只把 queue 和 cancel_event 交给线程，**不传 self** ——
        # 这样线程从头到尾都不会持有界面对象，关闭窗口时不会出现
        # "Tcl 解释器在别的线程里被回收"的警告（详见上面那个函数的说明）。
        self.worker = threading.Thread(
            target=_run_check_in_background,
            args=(self.queue, self.cancel_event,
                  initial_info, initial_info_seconds),
            name="network-check",
            daemon=True,
        )
        self.worker.start()

    def on_portal_clicked(self) -> None:
        """
        点击「打开认证页面」。

        只做一件事：用系统默认浏览器把认证页面打开，剩下的交给用户自己。
        本程序不填表单、不提交、不读取任何账号密码。

        地址是按优先级动态决定的（见 core/portal.py），源码里没有任何
        学校相关的固定地址，也不会把临时参数写死。
        """
        # 读取本机配置文件（local/portal.json）。
        # 注意这里同时拿到一个"提示"：文件没找到、JSON 写错、地址不合法……
        # 都会被带出来显示给用户，而不是悄悄忽略掉。
        override_url, override_note = portal.load_override_detail()
        # 可选的高级配置（门户特征、允许的主机）；没配置就是空列表
        extras = portal.load_extra()

        url, source = portal.resolve_portal_url(
            portal_hint=self.report.portal_hint,
            gateway=self.report.info.gateway,
            override=override_url,
            allowed_hosts=extras["allowed_hosts"],
        )

        if not url:
            detail = override_note or source
            self.status_bar.configure(text=f"无法打开认证页面：{detail}")
            messagebox.showinfo(
                "打开认证页面",
                f"{detail}。\n\n"
                "可以自己用浏览器随便打开一个网页：如果弹出了登录页面，"
                "把那个地址填进项目目录下的 local/portal.json 就能固定下来，"
                "不需要改任何代码。",
                parent=self.root,
            )
            return

        opened = portal.open_in_browser(url)
        # 状态栏一行放不下太长的地址，截断显示（只是显示，不影响实际打开的地址）
        shown = url if len(url) <= 46 else url[:43] + "..."
        # 顺带说明这个地址是什么性质：内网地址 / 本机地址 / 公网地址
        where = portal.describe_host(url)

        if override_note:
            # 配置文件有问题时必须说出来 —— 否则用户只会觉得
            # "我明明配置了，程序却不听话"，完全不知道问题出在哪。
            self.status_bar.configure(text=f"{override_note}　已改用：{shown}（{where}）")
        elif opened:
            self.status_bar.configure(
                text=f"已用浏览器打开：{shown}　（来源：{source}，{where}）")
        else:
            self.status_bar.configure(
                text=f"没能自动打开浏览器，请手动访问：{shown}")

    def on_help_clicked(self) -> None:
        """点击「使用说明」。"""
        HelpDialog(self.root)

    def on_settings_clicked(self) -> None:
        """打开设置窗口；已有的设置窗口只前置，不重复创建。"""
        dialog = self._settings_dialog
        if dialog is not None:
            try:
                if dialog.winfo_exists():
                    dialog.deiconify()
                    dialog.lift()
                    dialog.focus_set()
                    return
            except tk.TclError:
                pass
        self._settings_dialog = SettingsDialog(self.root, self)

    def _refresh_settings_dialog(self) -> None:
        dialog = self._settings_dialog
        if dialog is None:
            return
        try:
            dialog.refresh_from_disk()
        except tk.TclError:
            self._settings_dialog = None

    # ========================================================
    # 六、开机自启
    # ========================================================
    def on_autostart_toggled(self, parent=None) -> None:
        """
        用户勾选 / 取消「开机自动启动」。

        这是一个会**改动系统里的文件**的操作，所以必须先问一次再动手 ——
        未经确认就去改用户的东西是不可接受的。弹窗里会写清楚：
        要创建（或删除）哪个文件、放在什么位置。
        """
        want = bool(self.autostart_var.get())
        if want == autostart.is_enabled():
            return                       # 状态没变，什么都不用做

        target = autostart.startup_file_path()
        if want:
            action = "开启"
            detail = (f"将在下面这个位置创建一个启动脚本：\n\n{target}\n\n"
                      "它会在你登录 Windows 之后自动运行本程序。\n"
                      "不需要管理员权限，也不会修改注册表或任何系统设置。")
        else:
            action = "关闭"
            detail = (f"将删除下面这个文件：\n\n{target}\n\n"
                      "删除之后就不会再自动启动了。\n"
                      "这个文件是本程序自己创建的，删掉它不会影响别的东西。")

        dialog_parent = parent or self.root
        if not messagebox.askyesno(f"{action}开机自启",
                                   f"确定要{action}开机自启吗？\n\n{detail}",
                                   parent=dialog_parent):
            # 用户取消 → 把勾选恢复原样，不能让界面显示的和实际情况不一致
            self.autostart_var.set(0 if want else 1)
            return

        ok, message = autostart.enable() if want else autostart.disable()

        # 以磁盘上的真实状态为准刷新勾选框
        self.autostart_var.set(1 if autostart.is_enabled() else 0)
        self.status_bar.configure(text=message)
        if not ok:
            messagebox.showerror("开机自启", message, parent=dialog_parent)

    # ========================================================
    # 七、启动后自动检测（以及"需要认证时自动打开认证页面"）
    # ========================================================
    def _mark_total(self, label: str) -> None:
        """记录从进程启动到当前阶段的真实墙钟耗时（只写时长，不含任何个人信息）。"""
        elapsed = round(time.perf_counter() - self._process_started, 3)
        self._timings["total_seconds"] = elapsed
        activity.log(f"耗时统计：{label}总耗时={elapsed:.3f}s（自进程启动）")

    def _schedule_auto_check(self) -> None:
        """
        安排"启动后第一次自动检测"。

        不再固定等待 10 秒：窗口显示、本机信息一就绪就立即检测。
        网络真没准备好时会在 _after_auto_check 里用短间隔 after() 重试，
        这期间主线程仍然完全空闲、界面可以正常操作。
        """
        if not self.auto_detect or self._closing or self._auto_check_job is not None:
            return
        if self._auto_attempts >= config.AUTOSTART_MAX_ATTEMPTS:
            return
        if self.worker is not None and self.worker.is_alive():
            # 用户已经抢在主窗口加载完本机信息之前手动点了检测：
            # 让那一次手动检测完成即可，不再自动叠加一轮。
            return

        delay = max(0.0, float(
            config.AUTOSTART_DETECT_DELAY if self.autostart_mode
            else config.MANUAL_DETECT_DELAY))
        if delay > 0:
            self.status_bar.configure(text=f"将在 {delay:g} 秒后自动检测网络…")
        else:
            self.status_bar.configure(text="正在启动自动检测…")
        self._auto_retry_pending = True
        self._auto_check_job = self.root.after(
            int(delay * 1000), self._run_auto_check)

    def _run_auto_check(self) -> None:
        """开始一次启动后自动检测（在主线程里被 after 调用）。"""
        self._auto_check_job = None
        self._auto_retry_pending = False
        if self._closing:
            return
        if self.worker is not None and self.worker.is_alive():
            # 极少数情况下上一轮还没结束（例如登录复查正在跑）：稍后再来，
            # 不能把这个预约丢掉，否则自动恢复流程会静默停止。
            self._auto_retry_pending = True
            self._auto_check_job = self.root.after(100, self._run_auto_check)
            return

        self._auto_attempts += 1
        self._auto_check_pending = True
        initial_info = self._startup_info
        initial_seconds = self._startup_info_seconds
        # 预读信息只给第一次自动检测复用；以后每轮重新读取，避免长期使用旧状态。
        self._startup_info = None
        self._startup_info_seconds = None
        self.on_check_clicked(initial_info=initial_info,
                              initial_info_seconds=initial_seconds)

    def _schedule_auto_retry(self, report: CheckReport) -> None:
        """网络未就绪时，预约下一次检测；使用退避序列，不在线程里 sleep。"""
        self._set_mascot_state("waiting")
        delays = tuple(getattr(config, "AUTOSTART_RETRY_DELAYS", ()))
        limit = int(getattr(config, "AUTOSTART_MAX_ATTEMPTS", len(delays) + 1))
        index = self._auto_attempts - 1

        if self._auto_attempts >= limit or index >= len(delays):
            self._mark_total("自动重试结束")
            self._set_connection_status(STATUS_FAIL)
            self.headline_label.configure(
                text="网络连接异常", fg=theme.status_color(STATUS_FAIL))
            self.advice_label.configure(
                text="仍未获取到可用网络连接。请检查 Wi-Fi 或稍后重新检测。")
            self.status_bar.configure(
                text=f"等待网络就绪超时：已自动检测 {self._auto_attempts} 次，"
                     "仍未获取到可用网络；可稍后点「检测网络」重试")
            return

        delay = max(0.05, float(delays[index]))
        self._auto_retry_pending = True
        # 一次失败不等于"校园网不可用"：用"等待"而不是最终失败的口吻，
        # 同时保留状态栏里的本轮诊断结论，界面仍可正常操作。
        self._set_connection_status(STATUS_WARN)
        self.headline_label.configure(
            text="等待网络就绪…", fg=theme.status_color(STATUS_WARN))
        self.advice_label.configure(
            text="本轮检测网络尚未就绪，程序会在后台自动重试，不会阻塞界面；"
                 "你不需要重复点击「检测网络」。")
        self._fit_window_to_content()
        self.status_bar.configure(
            text=f"等待网络就绪：{report.headline}，{delay:g} 秒后自动重试"
                 f"（已尝试 {self._auto_attempts}/{limit} 次）…")
        self._auto_check_job = self.root.after(
            int(delay * 1000), self._run_auto_check)

    def _after_auto_check(self, report: CheckReport) -> None:
        """
        自动检测出结果之后要做的事：

            * 需要登录认证 → 自动登录（已配置时）或打开认证页面
            * 网络还没就绪 → 用短间隔退避自动重试，不阻塞主线程
            * 网络正常 → 记录总耗时，安静待着，不会再多做认证探测

        这里**只打开页面**或调用已经存在的自动登录流程，不会绕过任何闸门。
        """
        if report.state == CONN_PORTAL:
            self._mark_total("启动至发现需认证")
            extras = portal.load_extra()
            if extras["auto_login"]:
                self._start_auto_login(extras)
                return

            if extras["auto_open_portal"]:
                self.status_bar.configure(text="检测到需要登录认证，正在打开认证页面…")
                self.on_portal_clicked()
            else:
                self.status_bar.configure(
                    text="检测到需要登录认证（已按配置关闭自动打开，"
                         "可点「打开认证页面」手动打开）")
            return

        if report.state == CONN_ONLINE:
            self._mark_total("启动至确认已联网")
            return

        if report.state in (CONN_OFFLINE, CONN_UNKNOWN, CONN_DNS):
            self._schedule_auto_retry(report)

    # ========================================================
    # 八、自动登录（用 Windows 凭据管理器里保存的账号密码）
    # ========================================================
    def on_account_clicked(self) -> None:
        """
        打开「账号设置」窗口。

        这里包一层 try：万一对话框在构造过程中出错，Tk 只会把半成品窗口显示出来
        （前面已经摆好的控件看得见、后面的控件凭空消失），而错误信息只打到控制台 ——
        用 pythonw 启动时根本看不到。所以出错时必须主动弹窗说出来，
        否则使用者只会看到"按钮不见了"这种莫名其妙的现象。
        """
        try:
            AccountDialog(self.root, on_changed=self._on_account_changed)
        except Exception as exc:                   # noqa: BLE001
            messagebox.showerror(
                "账号设置打不开",
                f"打开「账号设置」窗口时出错：{type(exc).__name__}: {exc}\n\n"
                "这通常说明程序有 bug，请把这句话反馈给开发者。",
                parent=self.root)
            self.status_bar.configure(
                text=f"「账号设置」窗口打开失败（{type(exc).__name__}）")

    def _on_account_changed(self) -> None:
        """账号设置发生变化后，顺手刷新一下状态栏。"""
        self._refresh_settings_dialog()
        info = credentials.status()
        extras = portal.load_extra()
        if not info["available"]:
            self.status_bar.configure(
                text=f"凭据管理器不可用（{info['reason']}），自动登录无法使用")
            return
        if not info["saved"]:
            self.status_bar.configure(text="账号设置已更新：当前没有保存任何凭据")
            return
        state = "已开启" if extras["auto_login"] else "已关闭"
        self.status_bar.configure(
            text=f"账号设置已更新：已保存凭据（账号 {info['username']}），自动登录{state}")

    def _start_auto_login(self, extras: dict) -> None:
        """
        开始一次自动登录。

        三道闸门，任何一道没过都不会发请求：
            1. 本次运行的提交次数没超上限（默认 1 次，避免反复用错密码触发账号保护）
            2. 系统凭据管理器可用
            3. 登录参数配置完整
        """
        if self._auth_attempts >= config.AUTH_MAX_ATTEMPTS:
            activity.log(f"自动登录：跳过（本次运行已提交 {self._auth_attempts} 次，"
                         f"上限 {config.AUTH_MAX_ATTEMPTS}）")
            self.status_bar.configure(
                text=f"本次运行已经尝试过 {self._auth_attempts} 次登录，不再自动重试"
                     "（可点「账号设置」检查，或点「打开认证页面」手动登录）")
            return

        if not credentials.is_available():
            activity.log(f"自动登录：跳过（凭据管理器不可用：{credentials.unavailable_reason()}）")
            self.status_bar.configure(
                text=f"无法使用 Windows 凭据管理器（{credentials.unavailable_reason()}）"
                     "，请手动登录")
            self.on_portal_clicked()
            return

        if not credentials.exists():
            activity.log("自动登录：跳过（检测到需要认证，但没有保存凭据）")
            self.status_bar.configure(
                text="检测到需要认证，但还没有保存凭据 —— 请点「账号设置」保存，"
                     "或点「打开认证页面」手动登录")
            return

        profile = auth.profile_from_config(extras.get("login") or {})
        if not profile.configured:
            activity.log("自动登录：跳过（local/portal.json 里没有配置 login 段）")
            self.status_bar.configure(
                text="检测到需要认证，但 local/portal.json 里还没有配置登录参数，"
                     "请手动登录")
            return

        self._auth_attempts += 1
        activity.log(f"自动登录：开始第 {self._auth_attempts} 次提交（上限 "
                     f"{config.AUTH_MAX_ATTEMPTS}）")
        self.btn_check.set_enabled(False)
        self._set_connection_status(STATUS_RUNNING)
        self._set_mascot_state("connecting")
        self.headline_label.configure(
            text="正在连接校园网…", fg=theme.status_color(STATUS_RUNNING))
        self.advice_label.configure(
            text="正在提交登录请求；成功后还会验证网络是否真正连通。")
        self.status_bar.configure(
            text=f"正在连接校园网：已提交登录请求，等待门户响应…（第 "
                 f"{self._auth_attempts} 次，最多 {config.AUTH_MAX_ATTEMPTS} 次）")

        # 网络请求放在后台线程里，界面不会卡
        threading.Thread(target=_login_in_background,
                         args=(self.queue, profile, extras),
                         name="campus-login", daemon=True).start()

    def _on_login_result(self, result) -> None:
        """处理后台线程送回来的登录结果。"""
        self._login_result = result
        self.btn_check.set_enabled(True)
        if isinstance(getattr(result, "timings", None), dict):
            request_cost = result.timings.get("auth_request")
            if request_cost is not None:
                self._timings["auth_request_seconds"] = round(
                    float(request_cost), 3)
        activity.log(f"自动登录：提交返回 status={result.status} "
                     f"http={result.http_status} msg={result.message}")

        if result.status == auth.AUTH_SUCCESS:
            # 提交出去了，但**还不能算成功** —— 必须再检测一次网络来确认。
            self._begin_login_verification("登录请求已提交，正在验证登录结果…")
            return

        if result.status == auth.AUTH_SKIPPED:
            # 本次一个字节都没提交，但网络很可能已经通了（另一个连接程序刚搞定，
            # 或者本来就处于已认证状态）。同样安排一次复查：通了就报成功，
            # 没通也只是如实说"未成功"，不会有任何副作用。
            self._begin_login_verification(
                "另一个校园网连接程序已处理认证，正在验证网络状态…")
            return

        # 明确失败 / 没凭据 / 没配置 / 被拦截
        self._verify_in_progress = False
        self._mark_total("登录请求未成功")
        self._set_connection_status(STATUS_FAIL)
        self._set_mascot_state("waiting")
        self.headline_label.configure(
            text="认证未完成", fg=theme.status_color(STATUS_FAIL))
        self.advice_label.configure(
            text="自动登录没有完成。可展开网络诊断查看详情，或手动打开认证页面。")
        self.status_bar.configure(text=f"自动登录未完成：{result.message}")

    def _begin_login_verification(self, status_text: str) -> None:
        """
        启动"登录结果验证"序列。

        旧流程固定干等 3 秒再测一次；现在先很快测一次：
            * 已经联网 → 立刻确认成功；
            * 门户还没同步 → 在 AUTH_VERIFY_WAIT 时间窗口内最多再测几次。
        只有真正检测到 CONN_ONLINE 才报成功，没有跳过任何验证。
        """
        self._verify_in_progress = True
        self._verify_attempts = 0
        self._verify_started_at = time.perf_counter()
        self._verify_deadline = (
            self._verify_started_at + max(0.0, float(config.AUTH_VERIFY_WAIT)))

        if self._auto_check_job is not None:
            try:
                self.root.after_cancel(self._auto_check_job)
            except tk.TclError:
                pass
            self._auto_check_job = None
        self._set_connection_status(STATUS_RUNNING)
        self._set_mascot_state("connecting")
        self.headline_label.configure(
            text="正在验证登录状态…", fg=theme.status_color(STATUS_RUNNING))
        self.advice_label.configure(text="正在确认认证后是否已经真正联网。")
        self.status_bar.configure(text=status_text)
        delay = max(0.0, float(getattr(
            config, "AUTH_VERIFY_INITIAL_DELAY", 0.15)))
        self._auto_check_job = self.root.after(
            int(delay * 1000), self._run_verify_check)

    def _run_verify_check(self) -> None:
        """登录提交之后的复查：再跑一次完整检测，看是不是真的通了。"""
        self._auto_check_job = None
        if self._closing or not self._verify_in_progress:
            return
        if self.worker is not None and self.worker.is_alive():
            # 不丢掉验证：上一轮（例如用户刚点了手动检测）结束后再做。
            self._auto_check_job = self.root.after(100, self._run_verify_check)
            return
        self._verify_attempts += 1
        self._verify_after_login = True
        self.on_check_clicked()
        if self._verify_after_login:
            self.status_bar.configure(
                text=f"正在验证登录状态（第 {self._verify_attempts}/"
                     f"{int(config.AUTH_VERIFY_MAX_ATTEMPTS)} 次）…")

    def _after_login_verify(self, report: CheckReport) -> None:
        """复查结果出来之后的结论：成功就报成功，失败就把"哪一步失败"说清楚。"""
        verify_cost = round(
            time.perf_counter() - (self._verify_started_at or time.perf_counter()), 3)
        self._timings["login_verify_seconds"] = verify_cost

        if report.state == CONN_ONLINE:
            self._verify_in_progress = False
            activity.log("自动登录：复查通过，网络已连通 -> 成功")
            self._mark_total("登录验证成功")
            self._set_connection_status(STATUS_OK)
            self._set_mascot_state("success")
            self.headline_label.configure(
                text="网络连接正常", fg=theme.status_color(STATUS_OK))
            self.advice_label.configure(
                text="认证成功，当前网络访问正常。")
            self.status_bar.configure(
                text="认证成功：校园网自动登录成功，网络已连通")
            return

        attempts = self._verify_attempts
        min_attempts = max(1, int(getattr(config, "AUTH_VERIFY_MIN_ATTEMPTS", 2)))
        max_attempts = max(min_attempts, int(
            getattr(config, "AUTH_VERIFY_MAX_ATTEMPTS", 3)))
        now = time.perf_counter()
        if attempts < max_attempts and (attempts < min_attempts
                                        or now < self._verify_deadline):
            delay = max(0.05, float(getattr(
                config, "AUTH_VERIFY_RETRY_DELAY", 0.8)))
            remaining = self._verify_deadline - now
            if attempts >= min_attempts and remaining > 0:
                delay = min(delay, remaining)
            activity.log(
                f"自动登录：第 {attempts} 次复查尚未确认登录成功，"
                f"{delay:.2f}s 后再验证")
            self.status_bar.configure(
                text="登录响应已收到，正在等待网络确认…"
                     f"（第 {attempts} 次复查尚未通过）")
            self._auto_check_job = self.root.after(
                int(delay * 1000), self._run_verify_check)
            return

        self._verify_in_progress = False
        detail = self._auth_failure_detail(report)
        activity.log(f"自动登录：复查未通过（{report.headline}）{detail}")
        self._mark_total("登录验证未通过")
        self._set_connection_status(STATUS_FAIL)
        self._set_mascot_state("waiting")
        self.headline_label.configure(
            text="网络连接异常", fg=theme.status_color(STATUS_FAIL))
        self.advice_label.configure(
            text="登录后复查未确认联网。可展开网络诊断查看具体步骤。")
        self.status_bar.configure(
            text=f"自动登录未成功：{detail}。本次不再自动重试，"
                 "可点「打开认证页面」手动登录")

    def _auth_failure_detail(self, report: CheckReport) -> str:
        """
        把"到底哪一步失败了"整理成一句话。

        ★ 这里拼出来的内容永远不会包含密码 ★
          只包含 HTTP 状态码、能否连通、以及门户返回特征这类信息。
        """
        parts = []

        if self._login_result is not None and self._login_result.message:
            # 跳过的情形压根没提交，别写成"提交结果"，否则会误导排查方向
            label = ("登录结果" if self._login_result.status == auth.AUTH_SKIPPED
                     else "提交结果")
            parts.append(f"{label}：{self._login_result.message}")

        page = getattr(report.evidence, "portal_page", None)
        if page is not None:
            if page.connected:
                parts.append(f"认证页面复查：HTTP {page.status}，返回的仍是登录页")
            else:
                reason = page.error or page.error_kind or "无法连接"
                parts.append(f"认证页面复查：无法访问（{reason}）")
        else:
            parts.append("认证页面复查：本次没有探测到认证页面")

        parts.append(f"当前判定：{report.headline}")
        return "；".join(parts)

    def on_close(self) -> None:
        """点击「退出」或窗口右上角的 ×。"""
        self._closing = True
        # 先停掉帧动画自己的单一 after 定时器；窗口销毁后不能再有任何帧回调。
        try:
            self.dynamic_mascot.stop()
        except Exception:                        # noqa: BLE001
            pass
        # 通知后台线程"别再跑了"，让它尽快结束（它每一步之间都会检查这个标志）
        self.cancel_event.set()

        # 取消还没执行的"预约任务"，否则窗口销毁后 Tk 还会去执行它们并报错
        for job in (self._poll_job, self._local_info_job, self._auto_check_job):
            if job is not None:
                try:
                    self.root.after_cancel(job)
                except tk.TclError:
                    pass
        self._poll_job = None
        self._local_info_job = None
        self._auto_check_job = None

        try:
            self.root.destroy()
        except tk.TclError:
            pass

        # 主动断开引用环，并立刻在**主线程**里回收一次。
        #
        # 为什么要这么做？
        #     Tkinter 的控件、回调、本对象和根窗口之间会互相引用，形成引用环，
        #     只能等垃圾回收器来收。如果恰好是后台线程触发了那一次回收，
        #     Python 会打印警告：
        #         "Tcl interpreter is leaked because it was deallocated in a
        #          thread other than the one it was created in"
        #     这在功能上无害，但会污染控制台输出、也会干扰自动化测试的判断。
        #     在主线程里主动收一次，就把这件事变成确定的了。
        self.step_rows.clear()
        self.worker = None
        gc.collect()

    # ========================================================
    # 六、队列轮询：主线程与后台线程之间的"传话筒"
    # ========================================================
    def _poll_queue(self) -> None:
        """
        【运行在主线程里】定时检查队列，把后台的消息变成界面更新。

        这个方法会被 root.after() 反复调度，形成"每 80 毫秒看一次"的循环。
        """
        self._poll_job = None       # 本任务已经被执行，编号作废

        if self._closing:
            return                  # 窗口正在关闭，不用再管队列了

        try:
            while True:
                # get_nowait：队列空的时候立刻抛 Empty 异常，而不是傻等
                kind, payload = self.queue.get_nowait()
                self._handle_message(kind, payload)
        except queue.Empty:
            pass

        # 再预约 80 毫秒后的下一次检查，并把编号记下来（关闭时要用它取消）
        self._poll_job = self.root.after(self.POLL_INTERVAL_MS, self._poll_queue)

    def _handle_message(self, kind: str, payload) -> None:
        """根据消息类型更新界面。"""
        if kind == "local_info":
            # 新消息带上了"读取用了多久"；兼容旧格式，测试或调用方仍可直接传 info。
            if isinstance(payload, tuple) and len(payload) == 2:
                info, cost = payload
                self._timings["local_info_seconds"] = round(float(cost), 3)
            else:
                info, cost = payload, None
            self._startup_info = info
            self._startup_info_seconds = cost
            self._apply_local_info(info)
            if cost is not None:
                activity.log(f"耗时统计：读取本机网络信息={float(cost):.3f}s")
            if self.report.level == STATUS_PENDING:
                self.status_bar.configure(
                    text=f"已读取本机网络信息　·　版本 {config.APP_VERSION}")
            # 本机信息到手之后，再安排"启动后自动检测"
            self._schedule_auto_check()
        elif kind == "local_info_failed":
            self.status_bar.configure(text=str(payload))
            # 本机信息读失败了也要继续走检测；完整检测会再尝试读，而不是永远停住。
            self._schedule_auto_check()
        elif kind == "step":
            row = self.step_rows.get(payload.key)
            if row is not None:
                row.set_state(payload.status, payload.detail, payload.cost,
                              STATUS_TEXT.get(payload.status, ""))
                self._refresh_diagnostics_summary()
        elif kind == "done":
            self._apply_report(payload)
        elif kind == "login":
            self._on_login_result(payload)
        elif kind == "error":
            self._on_worker_error(str(payload))
        elif kind == "warn":
            self.status_bar.configure(text=str(payload))

    def _on_worker_error(self, message: str) -> None:
        """后台线程出错时的兜底处理：恢复界面；手动检测弹窗，自动检测只提示。"""
        was_auto = self._auto_check_pending
        was_verify = self._verify_after_login
        self._auto_check_pending = False
        self._auto_retry_pending = False
        self._verify_after_login = False
        if was_verify:
            self._verify_in_progress = False

        self._set_connection_status(STATUS_FAIL)
        self._set_mascot_state("waiting")
        self.headline_label.configure(
            text="网络连接异常", fg=theme.status_color(STATUS_FAIL))
        self.advice_label.configure(
            text="检测时发生了程序内部错误，请把下面的信息记下来。\n"
                 "常见原因：网络驱动异常或系统调用被拦截。可以稍后重试。")
        self.btn_check.set_enabled(True)
        self.btn_check.set_text("检测网络")
        self.status_bar.configure(text="检测失败")

        if was_auto or was_verify:
            # 自动重试期间不能每次异常都弹窗骚扰用户；也不自动继续循环，
            # 避免程序内部错误被退避重试放大。状态栏已明确告知，手动检测仍可重试。
            activity.log("自动检测线程异常结束（未记录异常详情）")
            self._mark_total("自动检测异常结束")
            self.status_bar.configure(
                text="自动检测或验证时出现内部错误，已停止自动重试；可点「检测网络」手动重试")
            return

        messagebox.showerror(
            "ECJTU Campus Network Connection 检测出错",
            f"检测过程中出现了异常：\n\n{message}\n\n"
            "这不影响你的系统设置，可以稍后重试。",
            parent=self.root,
        )

    # ========================================================
    # 七、给自动自检脚本用的"界面快照"
    # ========================================================
    def snapshot(self) -> dict:
        """
        把界面上当前显示的关键内容导出来，方便 tests/self_test.py 检查
        "界面是不是真的按预期更新了"。正常使用时用不到这个方法。
        """
        return {
            "title": self.root.title(),
            "headline": str(self.headline_label.cget("text")),
            "advice": str(self.advice_label.cget("text")),
            "ip": self.cell_ip.value_text(),
            "gateway": self.cell_gateway.value_text(),
            "adapter": self.cell_adapter.value_text(),
            "status_bar": str(self.status_bar.cget("text")),
            "check_button": str(self.btn_check.cget("text")),
            "check_button_state": str(self.btn_check.cget("state")),
            "steps": {key: row.snapshot() for key, row in self.step_rows.items()},
            # 开机自启与自动检测的状态（供自检脚本检查）
            "autostart_checked": bool(self.autostart_var.get()),
            "autostart_enabled": autostart.is_enabled(),
            "autostart_path": autostart.startup_file_path(),
            "autostart_mode": self.autostart_mode,
            "handoff_mode": bool(self.handoff_mode),
            "auto_attempts": self._auto_attempts,
            "diagnostics_expanded": bool(self.diagnostics_expanded),
            "diagnostics_summary": str(self.diagnostics_summary.cget("text")),
            "mascots_loaded": bool(
                self.brand_mascot.loaded and self.dynamic_mascot.loaded),
            "mascot_state": self.dynamic_mascot.state,
            "mascot_playing": self.dynamic_mascot.is_playing,
            "mascot_reduced_motion": self.dynamic_mascot.reduced_motion,
            "mascot_paused": self.dynamic_mascot.paused,
            # 只包含阶段名与耗时（秒）；不含任何地址、账号、密码或令牌。
            "timings": dict(self._timings),
            # 自动登录的状态（注意：这里只暴露"有没有保存凭据"，永远不涉及密码）
            "auth_attempts": self._auth_attempts,
            "login_status": getattr(self._login_result, "status", ""),
            "login_message": getattr(self._login_result, "message", ""),
            "credentials_available": credentials.is_available(),
            "credentials_saved": credentials.exists(),
            "auto_login": bool(portal.load_extra().get("auto_login")),
        }
