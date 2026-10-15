# -*- coding: utf-8 -*-
"""
autostart.py —— 开机自动启动（只动当前用户自己的"启动"文件夹）
=================================================================

它是怎么工作的？
    Windows 给每个用户都准备了一个"启动"文件夹，路径是：

        %APPDATA%\\Microsoft\\Windows\\Start Menu\\Programs\\Startup

    放进这个文件夹里的东西，会在**该用户登录后自动运行**。
    它是当前用户自己的目录，所以：

        ✔ 不需要管理员权限，不会弹 UAC
        ✔ 不写注册表、不建计划任务
        ✔ 用户随时可以自己去那个文件夹把文件删掉

    我们只在那里放**一个我们自己命名的文件**（见 config.AUTOSTART_FILE_NAME）：
    "开启自启" = 创建它，"关闭自启" = 删掉它。除此之外什么都不碰。

★ 安全约定 ★
    disable() 只会删除**我们自己那一个文件**，绝不会去动启动文件夹里的其他内容。
    所有函数都支持传入 directory 参数，方便测试时用临时目录代替真实启动文件夹。
"""

import locale
import os
import sys

import config


def pythonw_path() -> str:
    """
    找到 pythonw.exe（不带控制台窗口的 Python）。

    为什么要用它？
        开机自启如果用 python.exe，会在登录时弹出一个黑色控制台窗口。
        pythonw.exe 是同一个东西，只是不带控制台，界面更干净。

    找不到就退回 python.exe —— 能跑起来比好看重要。
    """
    exe = sys.executable or ""
    candidate = os.path.join(os.path.dirname(exe), "pythonw.exe")
    if exe and os.path.exists(candidate):
        return candidate
    return exe or "python.exe"


def startup_dir() -> str:
    """当前用户的"启动"文件夹路径。"""
    appdata = os.environ.get("APPDATA")
    if not appdata:
        # 极少数环境下没有 APPDATA，退回用户主目录下的等价位置
        appdata = os.path.join(os.path.expanduser("~"), "AppData", "Roaming")
    return os.path.join(appdata, "Microsoft", "Windows", "Start Menu", "Programs", "Startup")


def startup_file_path(directory: str = None) -> str:
    """我们在启动文件夹里用的那个文件的完整路径（正式名称）。"""
    return os.path.join(directory or startup_dir(), config.AUTOSTART_FILE_NAME)


def legacy_file_paths(directory: str = None) -> list:
    """
    更名前用过的启动脚本路径。

    ★ 只包含 config.LEGACY_AUTOSTART_FILE_NAMES 里写明的名字 ★
      也就是只去动"确实由本项目创建过"的文件，
      绝不会碰到启动文件夹里其它程序的启动项。
    """
    folder = directory or startup_dir()
    return [os.path.join(folder, name)
            for name in getattr(config, "LEGACY_AUTOSTART_FILE_NAMES", ())]


def launcher_content(project_root: str = None, pythonw: str = None) -> str:
    """
    生成启动脚本的内容。

    刻意保持**纯 ASCII 模板**（只有路径里可能带中文），原因和 run.bat 一样：
    cmd.exe 按系统代码页逐行读取 .bat/.cmd，文件里混入非 ASCII 字符再切代码页
    会导致解析错位。这里不动代码页，并把文件按系统 ANSI 编码写出去，
    这样带中文的路径也能正常工作。
    """
    if project_root is None:
        project_root = config.base_dir()
    if pythonw is None:
        pythonw = pythonw_path()

    # ★ 打包成 exe 之后，启动项要直接指向 exe 自己 ★
    #   这时候已经没有 pythonw.exe / main.py 了，
    #   再写 "pythonw main.py" 会启动失败。
    if config.is_frozen():
        launch = 'start "" "{exe}" --background'.format(
            exe=os.path.abspath(sys.executable))
    else:
        # 注意：这里必须真的把 pythonw 的路径填进去。
        # 曾经漏掉过 .format()，结果脚本里留下字面量 "{pythonw}"，
        # 启动时当然跑不起来 —— 所以测试里专门断言了"不能残留花括号"。
        launch = 'start "" "{pythonw}" "main.py" --background'.format(pythonw=pythonw)

    lines = [
        "@echo off",
        "rem ECJTU Campus Network Connection autostart entry",
        "rem This file is created by the program itself and is safe to delete.",
        "rem Deleting it turns the auto-start feature off.",
        'cd /d "{root}"'.format(root=project_root),
        "set PYTHONIOENCODING=utf-8",
        launch,
        "",
    ]
    return "\r\n".join(lines)


def _write_text(path: str, text: str) -> None:
    """按系统 ANSI 编码写出 .cmd（cmd.exe 默认就是这个编码）。"""
    try:
        encoding = locale.getpreferredencoding(False) or "utf-8"
    except Exception:                       # noqa: BLE001
        encoding = "utf-8"
    # newline="" 是因为内容里已经带了 \r\n，不要再被转换一次
    with open(path, "w", encoding=encoding, errors="replace", newline="") as handle:
        handle.write(text)


def is_enabled(directory: str = None) -> bool:
    """
    开机自启当前是不是开启的。

    正式名称或**更名前的旧名称**存在，都算"开启" ——
    老用户升级上来时启动项还叫旧名字，不能因为更名就显示成"未开启"。
    """
    if os.path.exists(startup_file_path(directory)):
        return True
    return any(os.path.exists(path) for path in legacy_file_paths(directory))


def _remove_legacy(directory: str = None) -> list:
    """
    删掉旧名字的启动脚本，返回实际删掉的文件名列表。

    ★ 只会删 config.LEGACY_AUTOSTART_FILE_NAMES 里列出的名字 ★
      也就是只动"确实由本项目创建过"的文件，绝不碰别人家的启动项。
    """
    removed = []
    for path in legacy_file_paths(directory):
        if os.path.exists(path):
            try:
                os.remove(path)
                removed.append(os.path.basename(path))
            except OSError:
                pass          # 删不掉不影响主流程，下次开启/关闭时还会再试
    return removed


def enable(directory: str = None) -> tuple:
    """
    开启开机自启：创建正式名称的启动脚本，并清理更名前的旧脚本。

    为什么要顺手清理旧的？
        更名之后旧脚本若还在，开机时新旧两个都会被执行，
        程序会被启动两次 —— 这是必须避免的。

    返回 (是否成功, 给用户看的说明)。不会抛异常。
    """
    target = startup_file_path(directory)
    try:
        os.makedirs(os.path.dirname(target), exist_ok=True)
        _write_text(target, launcher_content())
    except OSError as exc:
        return False, f"开启失败：写入启动脚本时出错（{exc}）"

    removed = _remove_legacy(directory)
    if removed:
        return True, (f"已开启开机自启，下次登录 Windows 会自动运行（{target}）；"
                      f"并已清理更名前的旧启动项：{'、'.join(removed)}")
    return True, f"已开启开机自启，下次登录 Windows 会自动运行（{target}）"


def disable(directory: str = None) -> tuple:
    """
    关闭开机自启：删除正式名称的脚本，**同时**清理更名前的旧脚本。

    只会删除本项目创建过的那些文件，启动文件夹里其它内容一概不动。

    返回 (是否成功, 给用户看的说明)。不会抛异常。
    """
    target = startup_file_path(directory)
    removed = []

    if os.path.exists(target):
        try:
            os.remove(target)
            removed.append(os.path.basename(target))
        except OSError as exc:
            return False, f"关闭失败：删除启动脚本时出错（{exc}）"

    removed.extend(_remove_legacy(directory))

    if not removed:
        return True, "开机自启本来就是关闭状态"
    return True, f"已关闭开机自启，并清理了启动项：{'、'.join(removed)}"


def migrate(directory: str = None) -> tuple:
    """
    把更名前留下的旧启动项换成正式名称。

    什么时候用？
        用户升级到新版本后，启动文件夹里还躺着旧名字的脚本。
        程序启动时调用一次就能换掉它 —— 这样即使用户没点过"开启自启"，
        也不会出现"新旧两个脚本同时存在、开机启动两次"的情况。

    返回 (是否做了改动, 说明)。
    """
    if os.path.exists(startup_file_path(directory)):
        removed = _remove_legacy(directory)
        if removed:
            return True, f"已清理更名前的旧启动项：{'、'.join(removed)}"
        return False, ""

    if not any(os.path.exists(path) for path in legacy_file_paths(directory)):
        return False, ""          # 本来就没开过自启，什么都不用做

    ok, message = enable(directory)
    if not ok:
        return False, message
    return True, f"已把更名前留下的开机自启项迁移为正式名称（{message}）"


def status(directory: str = None) -> dict:
    """把开机自启的当前状态打包，方便界面显示和自动化测试。"""
    target = startup_file_path(directory)
    legacy = [path for path in legacy_file_paths(directory) if os.path.exists(path)]
    return {
        "enabled": os.path.exists(target) or bool(legacy),
        "path": target,
        "directory": directory or startup_dir(),
        "pythonw": pythonw_path(),
        "file_name": config.AUTOSTART_FILE_NAME,
        "legacy_present": [os.path.basename(path) for path in legacy],
    }
