# -*- coding: utf-8 -*-
"""
portal.py —— 找到并打开校园网认证页面
========================================

★ 这个模块里没有任何登录逻辑 ★
    它只做两件事：
        1. 决定"认证页面到底在哪个地址"（纯函数，可以脱网测试）
        2. 调用系统默认浏览器把那个页面打开

    它不会填写表单、不会提交任何东西、不碰账号密码，
    也不会去复现学校门户的登录请求。登录始终由你自己在浏览器里完成。

为什么"打开哪个地址"要专门设计一下？
    学校的认证门户地址不是固定的常量：不同校区、不同楼栋、
    甚至不同时间都可能不一样。而且把它写死在代码里还会泄露学校的网络结构。
    所以这里按优先级**在运行时动态决定**：

        1. 本机可选覆盖配置（local/portal.json）—— 你手动指定的最准
        2. 上次检测真实捕获到的跳转地址          —— 最贴近当下情况
        3. 通用触发地址                          —— 网关会自动把你跳到登录页
        4. 默认网关                              —— 最后的兜底

    前两项都来自运行时，源码里没有任何学校相关的地址或参数。
"""

import ipaddress
import json
import os
import webbrowser
from urllib.parse import urlsplit

import config

# 数据根目录（core/portal.py 的上一级的上一级）。
# 打包成 exe 后会变成 exe 所在目录，而不是源码被解压出的临时目录 —— 见 config.base_dir()。
_PROJECT_ROOT = config.base_dir()

# 候选地址的来源说明。会显示在界面状态栏里，让用户知道程序是怎么找到它的。
# 这里刻意写得短一些：状态栏只有一行，太长会被窗口边缘裁掉。
SOURCE_OVERRIDE = "本地配置文件指定"
SOURCE_DETECTED = "检测捕获到的跳转地址"
SOURCE_TRIGGER = "通用触发地址"
SOURCE_GATEWAY = "默认网关"


def is_safe_url(url: str) -> bool:
    """
    基础安全检查：只有通过这一关的地址才会被交给浏览器。

    检查项：
        * 必须是 http / https（挡住 file:// 、javascript: 之类）
        * 必须有主机名
        * 地址里不能带用户名密码（形如 http://user:pass@host/ 的一律拒绝）
        * 不能含空白字符和控制字符
        * 长度不能离谱（超过 2048 字符直接拒绝）
        * 端口号必须合法
    """
    if not url or not isinstance(url, str):
        return False

    text = url.strip()
    if not text or len(text) > 2048:
        return False
    if any(ch in text for ch in ("\n", "\r", "\t", " ")):
        return False

    try:
        parts = urlsplit(text)
        _ = parts.port                       # 端口非法时这里会抛 ValueError
    except ValueError:
        return False

    if parts.scheme not in ("http", "https"):
        return False
    if not parts.netloc or not parts.hostname:
        return False
    if parts.username or parts.password:
        return False                         # 地址里嵌凭据，拒绝
    return True


def is_intranet_url(url: str) -> bool:
    """地址的主机是不是内网 / 本机 / 链路本地地址（校园网门户通常是这种）。"""
    try:
        host = urlsplit(url or "").hostname or ""
    except ValueError:
        return False
    if not host:
        return False
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return False                        # 是域名而不是 IP 字面量
    return addr.is_private or addr.is_loopback or addr.is_link_local


def is_allowed_target(url: str, allowed_hosts=()) -> bool:
    """
    "这个地址值不值得信任"的判定，用于**检测捕获到的跳转地址**。

    为什么需要它？
        跳转地址是外部设备给我们的，万一被污染，就可能把浏览器带到
        任意的外部网站。所以这里只放行两类：
            * 内网 / 本机地址（校园网门户的正常形态）
            * 你在 local/portal.json 的 allowed_hosts 里明确列出的主机

    注意：你自己在配置里写的地址、以及程序自带的触发地址，不算"外部输入"，
    只走基础安全检查，不受这条限制 —— 否则会把自己的功能也挡掉。
    """
    if is_intranet_url(url):
        return True
    try:
        host = (urlsplit(url or "").hostname or "").lower()
    except ValueError:
        return False
    if not host:
        return False
    allowed = {str(h).strip().lower() for h in allowed_hosts if str(h).strip()}
    return host in allowed


def describe_host(url: str) -> str:
    """给状态栏用的一句话说明：这个地址是内网、本机，还是公网。"""
    try:
        host = urlsplit(url or "").hostname or ""
    except ValueError:
        return "地址无法解析"
    if not host:
        return "无主机名"
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return "域名地址"
    if addr.is_loopback:
        return "本机地址"
    if addr.is_private or addr.is_link_local:
        return "内网地址"
    return "公网地址"


def load_override_detail(path: str = None):
    """
    读取本机可选的门户地址覆盖配置，并**说明读取结果**。

    返回一个二元组 (地址, 提示)：
        ("", "")        —— 没有这个配置文件（正常情况）
        (url, "")       —— 读到了可用的地址
        ("", 提示文字)  —— 文件有问题，用不了

    为什么要把"提示"单独返回？
        配置读取失败如果被静默忽略，用户只会觉得程序"不听话"，
        却完全不知道原因，排查起来非常痛苦（比如文件名写成了 portal.json.txt）。
        所以这里把失败原因带出来，让界面可以明确告诉用户。
    """
    if path is None:
        path = os.path.join(_PROJECT_ROOT, config.PORTAL_OVERRIDE_FILE)

    name = config.PORTAL_OVERRIDE_FILE

    if not os.path.exists(path):
        return "", f"未找到 {name}"

    try:
        # 用 utf-8-sig 读取：它能自动吃掉记事本可能写进去的 BOM。
        # 如果用普通 utf-8，带 BOM 的 JSON 会解析失败，
        # 又会变成一个"说不清原因"的问题。
        with open(path, "r", encoding="utf-8-sig") as handle:
            data = json.load(handle)
    except ValueError:
        return "", f"{name} 不是合法的 JSON"
    except OSError:
        return "", f"{name} 读取失败"

    if not isinstance(data, dict):
        return "", f"{name} 的内容应该是一个 JSON 对象"

    url = str(data.get("portal_url", "")).strip()
    if not url:
        return "", f"{name} 里没有 portal_url 这一项"
    if not is_safe_url(url):
        return "", f"{name} 里的地址不是合法的 http/https 地址"

    return url, ""


def load_override(path: str = None) -> str:
    """只取地址，忽略提示信息（保持原有调用方式不变）。"""
    return load_override_detail(path)[0]


# local/portal.json 里**可选**的高级配置字段。
# 全部不写也能正常工作 —— 这就是"配置缺失时回退到原有逻辑"的实现方式。
_EXTRA_KEYS = (
    "portal_markers", "authenticated_markers", "allowed_hosts",
    # 可选的校园网位置指纹：只有本机配置里明确写了，后台模式才会把它们
    # 当作额外条件；空列表 / 没写绝不会被当成“肯定不是校园网”的依据。
    "campus_gateways", "campus_subnets",
)


def load_extra(path: str = None) -> dict:
    """
    读取 local/portal.json 里可选的高级配置。

        portal_markers         —— 出现这些文字就说明"这是登录页"
                                  （例如只有你们学校登录页才出现的独特文字）
        authenticated_markers  —— 出现这些文字就说明"已经登录了"
                                  （例如只有成功登录后的页面才出现的独特文字）
        allowed_hosts          —— 额外允许打开哪些门户主机名
        campus_gateways        —— 可选：可信校园网的默认网关地址列表
        campus_subnets         —— 可选：可信校园网的 CIDR 网段列表
        auto_open_portal       —— 检测到需要认证时，是否自动打开认证页面（默认 true）
        auto_login             —— 检测到需要认证时，是否用保存的凭据自动登录（默认 false）
        login                  —— 登录流程的参数（见 core/auth.py 的 LoginProfile）

    这些值**只来自你自己的本地配置**，源码里不带任何学校相关的字符串。

    读不到 / 格式不对 / 类型不对 —— 一律返回空结果，绝不抛异常。
    """
    empty = {key: [] for key in _EXTRA_KEYS}
    empty["auto_open_portal"] = True          # 默认：检测到需要认证就自动打开
    empty["auto_login"] = False               # 默认：不自动登录（要用户明确开启）
    empty["login"] = {}

    if path is None:
        path = os.path.join(_PROJECT_ROOT, config.PORTAL_OVERRIDE_FILE)
    if not os.path.exists(path):
        return empty

    try:
        with open(path, "r", encoding="utf-8-sig") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return empty

    if not isinstance(data, dict):
        return empty

    result = {}
    for key in _EXTRA_KEYS:
        value = data.get(key, [])
        if isinstance(value, str):
            value = [value]                      # 允许写成单个字符串
        if not isinstance(value, (list, tuple)):
            value = []                           # 类型不对就当没写
        result[key] = [str(item).strip() for item in value if str(item).strip()]

    # 布尔开关：类型不对就当没写（自动回退到默认值）
    flag = data.get("auto_open_portal", True)
    result["auto_open_portal"] = flag if isinstance(flag, bool) else True

    # auto_login 默认是 False —— 自动登录必须由用户明确开启，不能默认打开
    flag = data.get("auto_login", False)
    result["auto_login"] = flag if isinstance(flag, bool) else False

    # 登录参数（原样带出去，由 core/auth.py 解析成 LoginProfile）
    login = data.get("login", {})
    result["login"] = login if isinstance(login, dict) else {}

    return result


def update_config(updates: dict, path: str = None) -> tuple:
    """
    把若干键写回 local/portal.json，**保留文件里已有的其它内容**。

    用途：界面上开关"自动登录"时，只改 auto_login 这一个键，
    不会把你手写的 portal_url / login 参数冲掉。

    返回 (是否成功, 说明)。
    """
    if path is None:
        path = os.path.join(_PROJECT_ROOT, config.PORTAL_OVERRIDE_FILE)

    data = {}
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8-sig") as handle:
                loaded = json.load(handle)
            if isinstance(loaded, dict):
                data = loaded
        except (OSError, ValueError):
            data = {}            # 原来那份坏了，就用新的重写一份，至少能用

    data.update(updates or {})

    try:
        folder = os.path.dirname(path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        # 以 UTF-8 无 BOM 写出，并且固定用 \n —— 避免在不同编辑器里反复变动
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
    except OSError as exc:
        return False, f"写入配置失败（{exc}）"
    return True, "配置已更新"


def resolve_portal_url(portal_hint: str = "", gateway: str = "",
                       override: str = "", triggers=None, allowed_hosts=()):
    """
    【纯函数】决定"打开认证页面"应该访问哪个地址。

    所有输入都由调用方传进来（而不是自己去读全局状态），所以可以脱网做单元测试。

    优先级（从高到低）：
        1. 你在 local/portal.json 里指定的地址   —— 你自己定的，信任
        2. 检测真实捕获到的跳转地址              —— 外部输入，必须过"目标可信"校验
        3. 程序自带的通用触发地址                —— 自己配置的，信任
        4. 默认网关                              —— 兜底

    返回：(url, 来源说明)
        * 找到时：url 是可用的 http(s) 地址，第二个值说明它是怎么被选中的
        * 找不到时：url 是空字符串，第二个值是给用户看的"为什么找不到"
    """
    if triggers is None:
        triggers = config.PORTAL_TRIGGER_URLS

    # 1) 本地配置：你自己写的地址，只做基础安全检查
    if override and is_safe_url(override):
        return override.strip(), SOURCE_OVERRIDE

    # 2) 检测捕获到的跳转地址：属于外部输入，必须额外确认目标可信，
    #    免得被跳到任意的外部网站
    if portal_hint and is_safe_url(portal_hint) and is_allowed_target(portal_hint, allowed_hosts):
        return portal_hint.strip(), SOURCE_DETECTED

    # 3) 程序自带的触发地址
    for url in triggers:
        if is_safe_url(url):
            return url.strip(), SOURCE_TRIGGER

    # 4) 默认网关
    if gateway:
        url = f"http://{gateway}/"
        if is_safe_url(url):
            return url, SOURCE_GATEWAY

    return "", "没有可用的认证页面地址"


def open_in_browser(url: str) -> bool:
    """
    用系统默认浏览器打开这个地址。

    这是本模块**唯一**有副作用的函数，而且它只做"打开页面"这一件事：
    不填表单、不提交、不读取任何凭据。
    """
    if not is_safe_url(url):
        return False
    try:
        return bool(webbrowser.open(url))
    except Exception:                            # noqa: BLE001 —— 打不开浏览器不该让程序崩
        return False
