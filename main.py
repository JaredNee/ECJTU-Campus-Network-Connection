# -*- coding: utf-8 -*-
"""
main.py —— ECJTU Campus Network Connection 程序入口
======================================================

这个入口有两种截然不同的启动方式：

    * 手动：python main.py / run.bat
        → 正常显示完整的 Tkinter 主界面，保留所有按钮和设置。

    * 后台：pythonw main.py --background
        → 用于 Windows 开机自启动。不导入 Tkinter、不创建任何窗口，
          在后台检测；确认是校园网后才认证，其他网络安静退出。

        旧版启动脚本使用的 --autostart 仍然会被当作后台模式处理，
        这样已存在的启动项也不需要重新配置才能获得静默行为。
"""

import time

# ★ 越早记录越好：这一行在导入 tkinter / ui / core 之前执行，
# 这样日志里的"启动耗时"包含真正的模块导入时间，而不是只算界面构造。
PROCESS_STARTED = time.perf_counter()

import os
import sys

# 把"本文件所在的文件夹"加入 Python 的模块搜索路径。
# 这样无论你从哪个目录执行这个脚本，都能正确找到 core 和 ui 包。
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def resolve_launch_mode(argv=None) -> str:
    """只看参数，决定走 'background' 还是 'manual'；不碰任何系统资源。"""
    args = list(sys.argv[1:] if argv is None else argv)
    # --autostart 是旧版启动脚本用的参数：继续按后台模式处理，保证无缝升级。
    if "--background" in args or "--autostart" in args:
        return "background"
    return "manual"


def _run_gui(initial_report=None) -> int:
    """创建并运行完整 Tkinter 主界面；只有这里和手动启动才会导入 UI。"""
    import tkinter as tk

    from ui import theme
    from ui.app import NetworkConnectApp

    # 必须在创建 root 之前设置高 DPI 感知。
    theme.enable_dpi_awareness()

    root = tk.Tk()
    theme.init(root)
    app = NetworkConnectApp(
        root, process_started=PROCESS_STARTED, initial_report=initial_report)
    root.mainloop()

    # 显式引用一下 app，避免个别静态检查工具误判"变量没用到"
    del app
    return 0


def main() -> int:
    """程序主函数。返回值就是进程退出码，0 表示正常结束。"""
    if resolve_launch_mode() == "background":
        # 注意：预检阶段绝不导入 tkinter / ui。只有确认是校园网后，
        # 才在同一个进程里调用 _run_gui() 显示完整主界面并继续认证流程。
        from core.background_runner import (
            OUTCOME_LAUNCH_GUI,
            release_handoff_lock,
            run_background,
        )

        result = run_background(
            process_started=PROCESS_STARTED, keep_handoff_lock=True)
        try:
            if result.outcome == OUTCOME_LAUNCH_GUI and result.report is not None:
                return _run_gui(initial_report=result.report)
            return result.exit_code
        finally:
            release_handoff_lock()

    # 手动双击 run.bat / python main.py：不受后台校园网预检限制，始终显示完整界面。
    return _run_gui()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        # 在命令行里按了 Ctrl+C，安静退出就好，不用打印一大堆报错
        sys.exit(0)
