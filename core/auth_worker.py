# -*- coding: utf-8 -*-
"""
auth_worker.py —— 自动认证的后台工作逻辑（不依赖界面）
======================================================

把「读取凭据 → 互斥锁内复查 → 提交一次登录」从 ui/app.py 里独立出来。
这样无界面的后台启动可以直接复用同一套安全闸门，而不用导入 Tkinter。

安全约定不变：
    * 密码绝不出现在日志、异常信息或返回值里；
    * 同一个进程里由调用方保证最多调用一次；
    * 跨程序的互斥量、冷却标记、门户复查仍由 auth_gate 和 network_checker 完成。
"""

from core import activity, auth, auth_gate, credentials, network_checker, portal


def submit_login_once(profile, username: str, password: str, extras: dict):
    """
    互斥锁保护的「复查 → 提交」。返回 auth.AuthResult。

    进锁之后先做两件事，任何一件成立就**不提交**：
        1. 复查门户：网络已经认证了（可能是另一个连接程序刚做完）；
        2. 冷却窗口：刚刚已经有程序提交过登录。
    """
    with auth_gate.AuthGate() as gate:
        if not gate.acquired:
            activity.log("自动登录：跳过（等待另一个校园网连接器超时）")
            return auth.AuthResult(
                auth.AUTH_SKIPPED,
                "另一个校园网连接程序正在处理认证，本次不再重复提交")

        if network_checker.portal_authenticated_now(extras):
            activity.log("自动登录：跳过（互斥锁内复查发现网络已认证）")
            return auth.AuthResult(auth.AUTH_SKIPPED, "检测到网络已认证，本次未提交")

        gap = auth_gate.seconds_since_submit()
        if gap < auth_gate.cooldown_seconds():
            activity.log(f"自动登录：跳过（{gap:.0f} 秒前已有程序提交过登录）")
            return auth.AuthResult(
                auth.AUTH_SKIPPED,
                f"{gap:.0f} 秒前刚提交过一次登录，本次不重复提交")

        # 先写标记再提交：万一请求中途断掉，也不能让另一个程序立刻再提交一次
        auth_gate.mark_submitted()
        return auth.login(profile, username, password)


def login_with_saved_credentials(profile, extras: dict = None):
    """
    读取 Windows 凭据管理器里的账号密码，并调用 submit_login_once()。

    函数永远返回 auth.AuthResult；异常只保留类型名，绝不把可能带表单内容的
    异常文本传出去。调用方负责把 password 引用尽快释放（这里也会尽力清空）。
    """
    try:
        username, password = credentials.load()
    except Exception as exc:                      # noqa: BLE001
        return auth.AuthResult(
            auth.AUTH_ERROR, f"读取凭据失败（{type(exc).__name__}）")

    if not username or not password:
        activity.log("凭据读取：没有找到已保存的账号密码")
        return auth.AuthResult(auth.AUTH_NO_CREDENTIALS, "没有找到已保存的凭据")

    # 只记录"读到了"，绝不记录读到了什么
    activity.log(f"凭据读取：成功（账号名长度 {len(username)}，密码已读取）")

    if extras is None:
        extras = portal.load_extra()

    try:
        return submit_login_once(profile, username, password, extras)
    except Exception as exc:                      # noqa: BLE001
        return auth.AuthResult(
            auth.AUTH_ERROR, f"登录过程出错（{type(exc).__name__}）")
    finally:
        password = ""                             # 尽早把明文丢掉（尽力而为）
