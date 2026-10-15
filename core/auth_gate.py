# -*- coding: utf-8 -*-
"""
auth_gate.py —— 跨程序互斥与"刚提交过"冷却标记
================================================

为什么需要这个模块？
    这台电脑上有两个校园网自动连接程序：本项目（Python 版）和桌面上的
    CampusNetwork（PowerShell 版）。两者都注册了开机启动。如果不互相协调，
    它们会在开机时同时向门户提交登录 —— 既浪费请求，也可能因为短时间内
    连续用错密码而触发学校的账号保护策略。

两道协调机制（与 PowerShell 版的 Lock.ps1 一一对应）：

    1. 命名互斥量 Local\\ECJTU-CampusNetwork-Auth
       「复查 + 提交」这段临界区里，同一时刻只允许一个程序进入。
       后到的程序**等待**而不是直接放弃 —— 等前一个做完再复查，
       通常就会发现网络已经通了，于是它什么都不用提交。

    2. 冷却标记文件 %LOCALAPPDATA%\\ECJTU-CampusNetwork\\last-submit
       记录"上一次提交登录的时刻"。提交前若发现刚刚（默认 60 秒内）
       已经有程序提交过，就跳过本次提交 —— 因为门户把登录状态同步过来
       需要一点时间，后一个程序此刻复查很可能还是看到登录页。

★ 本模块里的锁名与标记路径必须与 PowerShell 版的 Lock.ps1 完全一致 ★
  任何一边改了名字，互斥就会**静默失效**（两边各拿各的锁，等于没加锁），
  所以改这里时务必同步改另一边。

设计上的两个坚持：
    * 只用标准库（ctypes 调用 kernel32），本项目"不需要 pip install"的承诺不变。
    * 任何一步失败都**降级为"无锁但不阻断"**：互斥是锦上添花，
      绝不能让"锁不可用"变成"连不上网"。
"""

import ctypes
import os
import time
from ctypes import wintypes

import config
from core import activity

# ---- 必须与 PowerShell 版 Lock.ps1 保持一致 ----
MUTEX_NAME = r"Local\ECJTU-CampusNetwork-Auth"
MARKER_FOLDER = "ECJTU-CampusNetwork"
MARKER_FILE = "last-submit"

# WaitForSingleObject 的返回码
_WAIT_OBJECT_0 = 0x00000000
_WAIT_ABANDONED = 0x00000080

_kernel32 = None


def _api():
    """
    惰性加载 kernel32 并声明函数签名。

    为什么要惰性？因为 import 本模块时不应该去碰系统 API —— 万一失败，
    整个程序都起不来了。等到真的要加锁时再加载，失败也只影响加锁这一步。
    """
    global _kernel32
    if _kernel32 is None:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel32.WaitForSingleObject.restype = wintypes.DWORD
        kernel32.ReleaseMutex.argtypes = [wintypes.HANDLE]
        kernel32.ReleaseMutex.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        _kernel32 = kernel32
    return _kernel32


def lock_wait_seconds() -> float:
    """等锁最多等多久。配置缺失时退回一个安全默认值。"""
    return float(getattr(config, "AUTH_LOCK_WAIT_SECONDS", 120.0))


def cooldown_seconds() -> float:
    """提交登录的冷却窗口。配置缺失时退回一个安全默认值。"""
    return float(getattr(config, "AUTH_SUBMIT_COOLDOWN_SECONDS", 60.0))


class AuthGate:
    """
    「复查 + 提交」临界区的上下文管理器。

    用法：

        with AuthGate() as gate:
            if not gate.acquired:
                ...        # 等不到锁，本次不要再提交了
            ...

    语义：
        acquired 为 True  → 已持有互斥量（或降级为无锁），可以安全地复查和提交
        acquired 为 False → 等待超时，另一个程序长时间占着锁，本次放弃提交
    """

    def __init__(self, timeout: float = None):
        self.timeout = lock_wait_seconds() if timeout is None else float(timeout)
        self.acquired = False
        self.degraded = False          # 互斥量创建失败，降级为无锁
        self._handle = None

    def __enter__(self):
        try:
            handle = _api().CreateMutexW(None, False, MUTEX_NAME)
        except OSError:
            handle = None

        if not handle:
            # 拿不到互斥量对象：降级为"无锁"，但仍然放行。
            # 冷却标记这时还在兜底 —— 不能让"锁不可用"变成"联网功能不可用"。
            self.acquired = True
            self.degraded = True
            activity.log("互斥锁：无法创建命名互斥量，已降级为无锁（冷却标记仍然生效）")
            return self

        self._handle = handle
        result = _api().WaitForSingleObject(handle, int(self.timeout * 1000))
        self.acquired = result in (_WAIT_OBJECT_0, _WAIT_ABANDONED)
        return self

    def __exit__(self, exc_type, exc, tb):
        if self._handle:
            if self.acquired:
                try:
                    _api().ReleaseMutex(self._handle)
                except OSError:
                    pass
            try:
                _api().CloseHandle(self._handle)
            except OSError:
                pass
            self._handle = None
        return False                   # 不吞异常


def marker_path() -> str:
    """冷却标记文件的位置（与 PowerShell 版 Lock.ps1 算出的是同一个文件）。"""
    base = os.environ.get("LOCALAPPDATA")
    if not base:
        base = os.path.join(os.path.expanduser("~"), "AppData", "Local")
    return os.path.join(base, MARKER_FOLDER, MARKER_FILE)


def seconds_since_submit() -> float:
    """
    距上一次提交登录过了多少秒。

    读不到标记（从没提交过 / 文件损坏）时返回 float("inf")，
    也就是"当作从没提交过" —— 绝不能因为读不到就误判成"刚刚提交过"而拦住登录。
    """
    try:
        with open(marker_path(), "r", encoding="ascii") as handle:
            stamp = float(handle.read().strip())
    except (OSError, ValueError):
        return float("inf")
    return max(0.0, time.time() - stamp)


def mark_submitted() -> None:
    """记下"这一次提交发生在什么时候"。写失败不影响主流程。"""
    path = marker_path()
    try:
        folder = os.path.dirname(path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        with open(path, "w", encoding="ascii") as handle:
            handle.write(str(int(time.time())))
    except OSError:
        pass


def recently_submitted() -> bool:
    """刚刚（冷却窗口内）是不是已经有程序提交过登录。"""
    return seconds_since_submit() < cooldown_seconds()


def clear_marker() -> None:
    """删除冷却标记。仅供自检使用，正常流程不会调用。"""
    try:
        os.remove(marker_path())
    except OSError:
        pass
