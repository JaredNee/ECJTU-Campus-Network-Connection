# -*- coding: utf-8 -*-
"""
credentials.py —— 用「Windows 凭据管理器」保存校园网账号密码
================================================================

为什么用它？
    凭据管理器是 Windows 自带的安全存储：
        * 密码由系统加密后保管，**不会以明文落在任何文件里**
        * 只有**当前 Windows 用户**能读取它
        * 你随时可以在「控制面板 → 凭据管理器 → Windows 凭据」里看到并删除它
        * 也可以在本程序里一键删除

    相比"自己写个加密文件"，它的好处是不用自己管密钥，
    也不会因为文件被误传到 GitHub 而泄露。

★ 这个模块只做三件事：保存、读取、删除 ★
    它不参与任何网络请求，也不打印密码。
    密码在内存里只以 Python 字符串的形式短暂存在，用完即弃。

实现方式：直接调用 Windows 的 advapi32.dll（CredWriteW / CredReadW / CredDeleteW），
用的是 Python 标准库 ctypes，**不需要安装任何第三方库**。
"""

import ctypes
import sys
from ctypes import wintypes

import config

# ---- Windows 常量 ----
CRED_TYPE_GENERIC = 1
CRED_PERSIST_LOCAL_MACHINE = 2
ERROR_NOT_FOUND = 1168


class CREDENTIAL_ATTRIBUTEW(ctypes.Structure):
    """凭据的附加属性。我们不用它，但结构体必须完整，否则内存布局会错。"""

    _fields_ = [
        ("Keyword", wintypes.LPWSTR),
        ("Flags", wintypes.DWORD),
        ("ValueSize", wintypes.DWORD),
        ("Value", ctypes.POINTER(ctypes.c_byte)),
    ]


class CREDENTIALW(ctypes.Structure):
    """对应 Windows 的 CREDENTIALW 结构体，字段顺序不能改。"""

    _fields_ = [
        ("Flags", wintypes.DWORD),
        ("Type", wintypes.DWORD),
        ("TargetName", wintypes.LPWSTR),
        ("Comment", wintypes.LPWSTR),
        ("LastWritten", wintypes.FILETIME),
        ("CredentialBlobSize", wintypes.DWORD),
        ("CredentialBlob", ctypes.POINTER(ctypes.c_byte)),
        ("Persist", wintypes.DWORD),
        ("AttributeCount", wintypes.DWORD),
        ("Attributes", ctypes.POINTER(CREDENTIAL_ATTRIBUTEW)),
        ("TargetAlias", wintypes.LPWSTR),
        ("UserName", wintypes.LPWSTR),
    ]


# 只在 Windows 上加载 advapi32；其它平台下 is_available() 会返回 False
_advapi32 = None
_load_error = ""
if sys.platform == "win32":
    try:
        _advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

        _advapi32.CredWriteW.argtypes = [ctypes.POINTER(CREDENTIALW), wintypes.DWORD]
        _advapi32.CredWriteW.restype = wintypes.BOOL

        _advapi32.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                        ctypes.POINTER(ctypes.POINTER(CREDENTIALW))]
        _advapi32.CredReadW.restype = wintypes.BOOL

        _advapi32.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
        _advapi32.CredDeleteW.restype = wintypes.BOOL

        _advapi32.CredFree.argtypes = [ctypes.c_void_p]
        _advapi32.CredFree.restype = None
    except Exception as exc:                      # noqa: BLE001
        _advapi32 = None
        _load_error = f"{type(exc).__name__}: {exc}"
else:
    _load_error = "当前系统不是 Windows"


def is_available() -> bool:
    """凭据管理器能不能用（非 Windows、或系统组件缺失时为 False）。"""
    return _advapi32 is not None


def unavailable_reason() -> str:
    return _load_error


def _target(target: str = None) -> str:
    return target or config.CREDENTIAL_TARGET


def save(username: str, password: str, target: str = None) -> tuple:
    """
    把账号密码保存到 Windows 凭据管理器。

    返回 (是否成功, 给用户看的说明)。不会抛异常，**也不会打印密码**。
    """
    if not is_available():
        return False, f"系统不支持凭据管理器（{_load_error}）"
    if not username:
        return False, "账号不能为空"

    target_name = _target(target)
    try:
        # 密码按 UTF-16LE 编码成字节，这是 CredentialBlob 要求的格式
        blob = password.encode("utf-16-le")
        buffer = ctypes.create_string_buffer(blob, max(len(blob), 1))

        credential = CREDENTIALW()
        credential.Flags = 0
        credential.Type = CRED_TYPE_GENERIC
        credential.TargetName = target_name
        credential.Comment = "ECJTU Campus Network Connection 校园网账号"
        credential.LastWritten = wintypes.FILETIME()
        credential.CredentialBlobSize = len(blob)
        credential.CredentialBlob = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_byte))
        credential.Persist = CRED_PERSIST_LOCAL_MACHINE
        credential.AttributeCount = 0
        credential.Attributes = None
        credential.TargetAlias = None
        credential.UserName = username

        if not _advapi32.CredWriteW(ctypes.byref(credential), 0):
            return False, f"保存失败（Windows 错误码 {ctypes.get_last_error()}）"
    except Exception as exc:                      # noqa: BLE001
        return False, f"保存失败（{type(exc).__name__}）"
    finally:
        # 尽早把明文从内存里抹掉（做不到 100% 彻底，但比什么都不做好）
        try:
            del blob
        except UnboundLocalError:
            pass

    return True, "已保存到 Windows 凭据管理器（只有当前 Windows 用户能读取）"


def load(target: str = None) -> tuple:
    """
    从 Windows 凭据管理器读取账号密码。

    返回 (账号, 密码)。读不到就返回 ("", "")。
    **调用方有责任不要把密码写进日志。**
    """
    if not is_available():
        return "", ""

    pointer = ctypes.POINTER(CREDENTIALW)()
    if not _advapi32.CredReadW(_target(target), CRED_TYPE_GENERIC, 0, ctypes.byref(pointer)):
        return "", ""

    try:
        credential = pointer.contents
        username = credential.UserName or ""
        size = int(credential.CredentialBlobSize)
        if size <= 0:
            return username, ""
        raw = ctypes.string_at(credential.CredentialBlob, size)
        password = raw.decode("utf-16-le", "replace")
        return username, password
    except Exception:                             # noqa: BLE001
        return "", ""
    finally:
        # 无论成功失败都要释放系统分配的内存，否则会泄漏
        try:
            _advapi32.CredFree(pointer)
        except Exception:                         # noqa: BLE001
            pass


def exists(target: str = None) -> bool:
    """是否已经保存过凭据（只读取账号名，不取出密码）。"""
    if not is_available():
        return False
    pointer = ctypes.POINTER(CREDENTIALW)()
    if not _advapi32.CredReadW(_target(target), CRED_TYPE_GENERIC, 0, ctypes.byref(pointer)):
        return False
    try:
        return True
    finally:
        try:
            _advapi32.CredFree(pointer)
        except Exception:                         # noqa: BLE001
            pass


def saved_username(target: str = None) -> str:
    """只取已保存的账号名（用于界面回显），不碰密码。"""
    if not is_available():
        return ""
    pointer = ctypes.POINTER(CREDENTIALW)()
    if not _advapi32.CredReadW(_target(target), CRED_TYPE_GENERIC, 0, ctypes.byref(pointer)):
        return ""
    try:
        return pointer.contents.UserName or ""
    finally:
        try:
            _advapi32.CredFree(pointer)
        except Exception:                         # noqa: BLE001
            pass


def delete(target: str = None) -> tuple:
    """
    删除保存的凭据。

    返回 (是否成功, 说明)。本来就没保存过也算成功。
    """
    if not is_available():
        return False, f"系统不支持凭据管理器（{_load_error}）"

    if not _advapi32.CredDeleteW(_target(target), CRED_TYPE_GENERIC, 0):
        error = ctypes.get_last_error()
        if error == ERROR_NOT_FOUND:
            return True, "本来就没有保存过凭据"
        return False, f"删除失败（Windows 错误码 {error}）"
    return True, "已删除保存的账号密码"


def status(target: str = None) -> dict:
    """把凭据的当前状态打包，方便界面显示和自动化测试（**不含密码**）。"""
    return {
        "available": is_available(),
        "reason": _load_error,
        "target": _target(target),
        "saved": exists(target),
        "username": saved_username(target),
    }
