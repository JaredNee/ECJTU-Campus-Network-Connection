# -*- coding: utf-8 -*-
"""
activity.py —— 一份"只记流程、绝不记密码"的运行记录
======================================================

为什么需要它？
    真实校园网出问题时，光看界面那一行状态很难判断"到底卡在哪一步"：
    是没检测到需要认证？是凭据没读到？是提交被拒？还是提交了但复查没通过？
    把每一步落成文字，排查起来才有依据。

★ 安全铁律 ★
    写进日志的内容**永远不包含**：
        * 账号密码（连部分掩码都不写）
        * 登录表单的内容
        * Cookie / 令牌
    密码相关的字段一律只记"有 / 没有"，不记值。

日志文件放在 local/activity.log 里：
    * local/ 已被 .gitignore 排除，不会被提交
    * 超过一定大小会自动截断，不会无限长大
"""

import datetime
import os

import config

# 打包成 exe 后这里会变成 exe 所在目录（而不是源码临时目录）—— 见 config.base_dir()
_PROJECT_ROOT = config.base_dir()

# 日志文件（相对项目根目录）。放在 local/ 里，随 .gitignore 一起被排除。
LOG_RELATIVE_PATH = os.path.join("local", "activity.log")

# 超过这个大小就把旧日志丢掉一半，避免长期运行后无限膨胀
_MAX_BYTES = 512 * 1024


def log_path() -> str:
    return os.path.join(_PROJECT_ROOT, LOG_RELATIVE_PATH)


def log(message: str, path: str = None) -> None:
    """
    追加一行记录。**这个函数永远不会抛异常** —— 记日志失败不该影响主流程。
    """
    try:
        target = path or log_path()
        folder = os.path.dirname(target)
        if folder:
            os.makedirs(folder, exist_ok=True)

        if os.path.exists(target) and os.path.getsize(target) > _MAX_BYTES:
            _trim(target)

        stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(target, "a", encoding="utf-8", newline="\n") as handle:
            handle.write(f"[{stamp}] {message}\n")
    except Exception:                              # noqa: BLE001
        pass


def _trim(path: str) -> None:
    """文件太大时，丢掉前半部分，只保留后半部分。"""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            lines = handle.readlines()
        keep = lines[len(lines) // 2:]
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.writelines(keep)
    except Exception:                              # noqa: BLE001
        pass


def read_all(limit: int = 200) -> str:
    """读回日志的末尾若干行（给排查用）。"""
    try:
        with open(log_path(), "r", encoding="utf-8", errors="replace") as handle:
            lines = handle.readlines()
        return "".join(lines[-limit:])
    except Exception:                              # noqa: BLE001
        return ""
