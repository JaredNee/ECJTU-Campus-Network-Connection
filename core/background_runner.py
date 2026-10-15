# -*- coding: utf-8 -*-
"""
background_runner.py —— 开机自启动 / --background 的校园网预检
====================================================================

这条路径**不导入也不创建 Tkinter 窗口**，只负责回答一个问题：
「现在是不是应该打开校园网主界面？」

    Windows 开机
      → 后台检测（按既有退避机制重试）
      → 判断是否为配置的校园网
      → 是：把检测报告交回入口，由入口立即显示完整主界面
      → 否：静默退出，不弹窗、不认证

为什么不再在这里直接认证？
    学校开机时用户需要看到主界面，并且希望在认证过程中实时看到结果。
    因此后台现在只做“预检 + 校园网身份确认”，随后在同一个进程里延迟
    导入 Tkinter 并显示主界面；认证继续交给界面原有的安全流程。
    这样后台进程与 GUI 进程是同一个，不会重复提交登录。

    已经联网的校园网也会显示主界面，但界面看到 CONN_ONLINE 后不会认证。

退出方式：
    * 非校园网 / 证据不足 / 达到重试上限 / 已有后台实例 → outcome.exit_code == 0
    * 未捕获的意外异常 → outcome == error，exit_code == 1（仍不弹窗）
"""

import ctypes
import os
import time
from ctypes import wintypes
from dataclasses import dataclass

import config
from core import activity, campus_guard, network_checker, portal
from core.models import CONN_ONLINE, CONN_PORTAL


# 后台实例互斥量：只用于“同一时间只允许一个后台预检进程”，与跨程序认证锁分开。
# 它不能妨碍用户手动双击打开完整的界面（手动路径不申请这把锁）。
INSTANCE_MUTEX_NAME = r"Local\ECJTU-CampusNetwork-Background"
_ERROR_ALREADY_EXISTS = 183


# ---- 供测试/日志使用的结果名称 ----
OUTCOME_LAUNCH_GUI = "launch_gui"
OUTCOME_NON_CAMPUS = "non_campus"
OUTCOME_INSUFFICIENT = "insufficient_evidence"
OUTCOME_RETRY_EXHAUSTED = "retry_exhausted"
OUTCOME_ALREADY_RUNNING = "already_running"
OUTCOME_ERROR = "error"


@dataclass
class BackgroundResult:
    """
    一次后台预检的结论。

    report 仅当 outcome == launch_gui 时作为“交接报告”交给
    NetworkConnectApp(initial_report=...)；不包含账号、密码或令牌。
    """

    outcome: str
    attempts: int = 0
    report: object = None
    detail: str = ""

    @property
    def exit_code(self) -> int:
        return 1 if self.outcome == OUTCOME_ERROR else 0


_kernel32 = None
_handoff_lock = None


def _api():
    """惰性加载 kernel32（避免 import 本模块时碰系统 API）。"""
    global _kernel32
    if _kernel32 is None:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL,
                                          wintypes.LPCWSTR]
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        _kernel32 = kernel32
    return _kernel32


class BackgroundInstanceLock:
    """
    非阻塞的 Windows 命名互斥量。

    多个后台进程（包括旧启动脚本的 --autostart 与新脚本的 --background）
    会拿到同一个名字；后到者立刻返回 False，不会做检测、不会打开界面。
    """

    def __init__(self, name: str = INSTANCE_MUTEX_NAME):
        self.name = name
        self.acquired = False
        self.error = 0
        self._handle = None

    def acquire(self) -> bool:
        if os.name != "nt":
            # 本项目只支持 Windows。非 Windows 环境下不假装有跨进程锁。
            self.error = -1
            return False
        try:
            kernel32 = _api()
            ctypes.set_last_error(0)
            handle = kernel32.CreateMutexW(None, False, self.name)
            if not handle:
                self.error = ctypes.get_last_error()
                return False
            if ctypes.get_last_error() == _ERROR_ALREADY_EXISTS:
                kernel32.CloseHandle(handle)
                self.error = _ERROR_ALREADY_EXISTS
                return False
            self._handle = handle
            self.acquired = True
            return True
        except Exception:                          # noqa: BLE001
            self.error = -2
            return False

    def release(self) -> None:
        if self._handle is not None:
            try:
                _api().CloseHandle(self._handle)
            except Exception:                      # noqa: BLE001
                pass
            self._handle = None
        self.acquired = False

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.release()
        return False


def _probe_configured_portal(extras: dict):
    """
    直接问一次“本机配置的校园网认证页面”。

    run_full_check 为了快，在网页探测已识别成 portal 时会跳过这一步。
    同时，已联网（CONN_ONLINE）时旧逻辑根本不会访问认证页面。后台预检要
    判断“已经联网的是不是校园网”，需要这份实际响应，所以这里补问一次。
    这不是认证提交，只是一次 GET；任何情况下都不会带账号密码。
    """
    target = network_checker._portal_probe_target(extras)
    if not target:
        return None
    page = network_checker._probe_portal_page(
        target,
        extra_portal=extras.get("portal_markers"),
        extra_auth=extras.get("authenticated_markers"),
        timeout=config.HTTP_TIMEOUT,
    )
    activity.log(
        "后台模式：已询问配置的认证页面 -> "
        f"connected={page.connected} status={page.status} "
        f"登录页特征={page.has_custom_portal_marker or page.has_portal_marker} "
        f"已登录特征={page.has_auth_marker}")
    return page


def _assess_campus(report, extras: dict):
    """
    补足配置门户的实际响应，再做校园网身份判断。

    对已联网和已判定 portal 的报告，如果现有证据还不够，就补问一次
    配置的校园门户；已有响应不重复请求。
    """
    page = getattr(report.evidence, "portal_page", None)
    assessment = campus_guard.assess_campus(report, extras, page=page)

    if assessment.state != campus_guard.CAMPUS_CONFIRMED and page is None:
        page = _probe_configured_portal(extras)
        if page is not None:
            report.evidence.portal_page = page
        assessment = campus_guard.assess_campus(report, extras, page=page)
    return assessment


def _assessment_for_report(report, extras: dict):
    """
    根据当前检测结论选择校园网判断方式。

    * ONLINE / PORTAL：可能已经联网，也可能网页先嗅到了门户特征，
      旧 run_full_check 没有问过认证页面。此时补问配置校园门户。
    * OFFLINE / DNS / UNKNOWN：只使用本轮已经拿到的可靠证据，不额外探测。
      证据不足就继续等网络/退避重试，不拿“没网”当“非校园网”。
    """
    if report.state in (CONN_ONLINE, CONN_PORTAL):
        return _assess_campus(report, extras)
    return campus_guard.assess_campus(report, extras)


def run_background_session(process_started: float = None, sleep_fn=None) -> BackgroundResult:
    """
    执行一次后台预检（不申请单实例锁；run_background 负责加锁）。

    sleep_fn 可注入，仅用于让测试立即调用退避逻辑而不真的等待。
    """
    sleep_fn = sleep_fn or time.sleep
    activity.log("后台模式：启动校园网预检（不创建 Tk 窗口）")

    extras = portal.load_extra()
    delays = tuple(getattr(config, "AUTOSTART_RETRY_DELAYS", ()))
    max_attempts = max(1, int(getattr(config, "AUTOSTART_MAX_ATTEMPTS", 1)))

    for attempt in range(1, max_attempts + 1):
        activity.log(f"后台模式：第 {attempt}/{max_attempts} 次检测")
        report = None
        try:
            report = network_checker.run_full_check()
        except Exception as exc:                   # noqa: BLE001
            activity.log(f"后台模式：检测异常（{type(exc).__name__}），本轮视为未就绪")

        if report is not None:
            assessment = _assessment_for_report(report, extras)
            activity.log(
                f"后台模式：校园网判定 -> {assessment.state}：{assessment.reason}")

            if assessment.state == campus_guard.CAMPUS_CONFIRMED:
                # 不在后台提交认证。把报告带回入口，让 GUI 启动并继续现有安全流程。
                activity.log("后台模式：已确认是配置的校园网，准备显示主界面")
                return BackgroundResult(
                    OUTCOME_LAUNCH_GUI, attempts=attempt, report=report)

            if report.state in (CONN_ONLINE, CONN_PORTAL):
                # 已经能上网 / 已看到门户，但明确不是本配置校园网：
                # 不重试，不打开界面，不认证。家里、酒店、手机热点走这里。
                outcome = (OUTCOME_NON_CAMPUS
                           if assessment.state == campus_guard.NOT_CAMPUS
                           else OUTCOME_INSUFFICIENT)
                activity.log("后台模式：未确认是配置的校园网，静默退出")
                return BackgroundResult(
                    outcome, attempts=attempt, detail=assessment.reason)

            if assessment.state == campus_guard.NOT_CAMPUS:
                # 非 ONLINE/PORTAL 状态下若已看到“别的门户”证据，同样属于
                # 明确的非本校园网环境；如果没有明确门户证据则只算未就绪。
                activity.log("后台模式：检测到其他登录门户，静默退出")
                return BackgroundResult(
                    OUTCOME_NON_CAMPUS, attempts=attempt,
                    detail=assessment.reason)

            # OFFLINE / DNS / UNKNOWN 且没有可靠的校园网身份证据：
            # 不能把“还没就绪”当成“非校园网”，进入下面的退避重试。

        if attempt >= max_attempts or (attempt - 1) >= len(delays):
            activity.log(f"后台模式：达到重试上限（{attempt} 次），静默结束")
            return BackgroundResult(OUTCOME_RETRY_EXHAUSTED, attempts=attempt)

        delay = max(0.05, float(delays[attempt - 1]))
        activity.log(
            f"后台模式：网络尚未就绪，{delay:g} 秒后进行第 {attempt + 1} 次检测")
        sleep_fn(delay)

    return BackgroundResult(OUTCOME_RETRY_EXHAUSTED, attempts=max_attempts)


def release_handoff_lock() -> None:
    """GUI 退出后释放跨后台→GUI 接续期间保留的单实例锁。"""
    global _handoff_lock
    if _handoff_lock is not None:
        try:
            _handoff_lock.release()
        except Exception:                          # noqa: BLE001
            pass
        _handoff_lock = None


def run_background(process_started: float = None, sleep_fn=None,
                   lock_name: str = None, keep_handoff_lock: bool = False) -> BackgroundResult:
    """
    后台进程入口：先拿单实例锁，再执行校园网预检。

    如果预检确认是校园网且 keep_handoff_lock=True，这把锁会一直保留到
    main.py 启动的 GUI 退出（release_handoff_lock），防止同一时间出现
    第二个后台实例 / 第二个自动弹窗。

    返回 BackgroundResult；调用方使用 result.exit_code 作为进程退出码。
    """
    global _handoff_lock
    lock = BackgroundInstanceLock(lock_name or INSTANCE_MUTEX_NAME)
    if not lock.acquire():
        activity.log("后台模式：已有后台实例在运行，或无法取得单实例锁；本次静默退出")
        return BackgroundResult(OUTCOME_ALREADY_RUNNING)

    retained = False
    try:
        result = run_background_session(process_started=process_started,
                                        sleep_fn=sleep_fn)
        if result.outcome == OUTCOME_LAUNCH_GUI and keep_handoff_lock:
            _handoff_lock = lock
            retained = True
        if process_started is not None:
            elapsed = time.perf_counter() - process_started
            label = ("后台校园网预检耗时（即将显示主界面）"
                     if result.outcome == OUTCOME_LAUNCH_GUI
                     else "后台预检进程启动至结束")
            activity.log(f"耗时统计：{label}={elapsed:.3f}s")
            activity.log(f"后台模式：结果 outcome={result.outcome} "
                         f"attempts={result.attempts}")
        return result
    except Exception as exc:                       # noqa: BLE001
        activity.log(f"后台模式：未捕获异常，静默退出（{type(exc).__name__}）")
        return BackgroundResult(OUTCOME_ERROR, detail=type(exc).__name__)
    finally:
        if not retained:
            lock.release()
