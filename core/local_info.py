# -*- coding: utf-8 -*-
"""
local_info.py —— 读取本机网络信息
====================================

这里做两件事，都不需要管理员权限，也不修改任何系统设置：
    1. get_local_ip()      —— 拿到本机当前的 IP 地址
    2. read_ipconfig()     —— 调用 Windows 自带的 ipconfig 命令，拿到网关、网卡名等

为什么不直接用 netsh wlan 看无线名称？
    实测发现 `netsh wlan show interfaces` 在部分机器上会报
    "The requested operation requires elevation"（需要管理员权限）。
    你的要求是"不使用管理员权限"，所以这里只用免权限的方式拿信息。

重要兼容性说明：
    ipconfig 的输出会随系统语言变化。
    中文系统是"默认网关"，英文系统是"Default Gateway"。
    所以下面的解析代码中英文关键字都认。（开发这台机器实测输出的是英文。）
"""

import ipaddress
import locale
import re
import socket
import subprocess

import config
from core.models import LocalNetworkInfo

# 调 ipconfig 时不要弹出黑色命令行窗口（初学者最容易被这个吓一跳）
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# ipconfig 的"分隔符"：键和值之间用 " . . . . . : " 连接
_KV_SEPARATOR = " : "

# 关键字段的中英文写法对照表（全部转成小写后再比较）
_KEY_ALIASES = {
    "ipv4": ("ipv4 address", "ipv4 地址"),
    "gateway": ("default gateway", "默认网关"),
    "dns": ("dns servers", "dns 服务器"),
    "subnet": ("subnet mask", "子网掩码"),
}


# ============================================================
# 一、拿本机 IP：UDP "假连接"小技巧
# ============================================================
def get_local_ip() -> str:
    """
    获取本机当前的出口 IP 地址。

    原理（很巧妙，值得记一下）：
        创建一个 UDP socket，然后 connect() 到一个外网地址。
        注意！UDP 是"无连接"的，这个 connect 并不会真的发送数据包，
        它只是让操作系统去查一下路由表，然后帮我们选一张网卡，
        再用 getsockname() 就能读到系统选择的这张网卡的 IP。

    优点：毫秒级完成，不发任何数据包，断网了也能告诉你本机 IP 是多少。
    """
    # 准备几个地址做备选：就算第一个查不到路由，还能试下一个
    candidates = (
        ("223.5.5.5", 443),         # 阿里云公共 DNS
        ("114.114.114.114", 53),    # 114 DNS
        ("8.8.8.8", 53),            # 谷歌 DNS（仅用于查路由表，不发包）
    )

    for host, port in candidates:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.settimeout(0.5)
            sock.connect((host, port))
            ip = sock.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
        except OSError:
            # 连路由表都查不到，就换下一个候选地址继续试
            continue
        finally:
            # 无论成功失败都要关掉 socket，否则会泄漏系统资源。
            # finally 的意义就是"不管前面发生什么，这里一定会执行"。
            sock.close()

    return ""


# ============================================================
# 二、调用 ipconfig 并正确解码
# ============================================================
def _run_ipconfig_bytes(timeout: float) -> bytes:
    """
    运行 `ipconfig`，把**原始字节**读回来（先不解码）。

    为什么不在 subprocess 里直接解码？
        因为一旦交给 subprocess 解码，就只能用一个固定的编码。
        而 ipconfig 的输出编码是跟着系统走的（中文 Windows 是 GBK，
        英文 Windows 是 ASCII/UTF-8），猜错了就会得到一堆乱码，
        后面按中文关键字匹配网卡就会全部失败。
        所以这里先原样拿回字节，交给 _decode_ipconfig() 去"试探+验证"。
    """
    try:
        result = subprocess.run(
            ["ipconfig"],                              # 只读取，不带任何参数，绝不修改系统配置
            capture_output=True,                       # 把输出抓回程序里，不要直接打到屏幕上
            timeout=timeout,                           # 关键：给系统命令也加超时，防止卡住
            creationflags=_CREATE_NO_WINDOW,           # 不弹黑窗口
            check=False,                               # 不因为返回码非 0 就抛异常
        )
    except (OSError, subprocess.SubprocessError):
        # 命令不存在、被拒绝、超时……统一当作"读不到"处理，不让程序崩
        return b""

    return result.stdout or b""


def _decode_ipconfig(raw: bytes) -> str:
    """
    把 ipconfig 的原始字节解成文本，编码"挨个试、用解析结果验证"。

    为什么需要这么麻烦？
        locale.getpreferredencoding() 在绝大多数情况下是对的（中文 Windows 返回 GBK）。
        但它并不总是对的：如果程序运行在 **UTF-8 模式**下
        （环境变量 PYTHONUTF8=1，或者 Python 3.15+ 的默认行为），
        这个函数会返回 "utf-8"，而中文 ipconfig 的输出其实是 GBK 字节 ——
        解码后全是乱码，中文关键字一个都匹配不上，程序就会错误地报告"没检测到网卡"。

    这里的做法：
        按"系统首选编码 → UTF-8 → GBK → ..."的顺序逐个尝试，
        每解出一个结果就交给 parse_ipconfig() 试着解析：
        只要能解析出网卡，就说明编码猜对了，立刻采用。
    """
    if not raw:
        return ""

    candidates = []

    # 第一优先：系统自己声明的编码
    try:
        preferred = locale.getpreferredencoding(False)
        if preferred:
            candidates.append(preferred)
    except Exception:               # noqa: BLE001
        pass

    # 后面的候补：按可能性从高到低排
    candidates.extend(("utf-8", "gbk", "cp936", "big5", "latin-1"))

    fallback = ""
    seen = set()

    for encoding in candidates:
        key = encoding.lower()
        if key in seen:
            continue
        seen.add(key)

        try:
            text = raw.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue                # 这个编码解不通，换下一个

        if not fallback:
            fallback = text         # 记下第一个能解出来的结果，作为最后的保底

        # 关键判断：能解析出网卡，说明编码对了
        if parse_ipconfig(text):
            return text

    if fallback:
        return fallback

    # 所有编码都失败（几乎不可能）：用 replace 保证程序不崩，只是内容可能不完整
    return raw.decode("utf-8", "replace")


def read_ipconfig(timeout: float = None) -> str:
    """
    运行 `ipconfig` 命令，把输出文本读回来（自动处理中英文系统的编码差异）。

    这里只做一件事：调用系统自带的 ipconfig 命令读取网络配置。
    它不接受任何修改类参数，属于纯读取操作，不需要管理员权限。
    """
    if timeout is None:
        timeout = config.CMD_TIMEOUT

    return _decode_ipconfig(_run_ipconfig_bytes(timeout))


# ============================================================
# 三、解析 ipconfig 的输出
# ============================================================
def _is_adapter_header(line: str) -> bool:
    """
    判断这一行是不是"网卡标题行"，例如：
        以太网适配器 以太网:            (中文系统)
        Ethernet adapter Ethernet:      (英文系统)

    判断依据（缺一不可）：
        1. 行尾是冒号
        2. 行里没有 " . " 这种点填充 —— 因为真正的键值行长这样：
           Default Gateway . . . . . . . . . :      <- 注意它有 ". . ."
           这种"网关为空"的行也以冒号结尾，必须靠第 2 条把它排除掉
        3. 行里含 "adapter" 或 "适配器" 关键字
    """
    text = line.rstrip()
    if not text.endswith(":"):
        return False
    if " . " in text or "..." in text:
        return False
    body = text[:-1].strip()
    if not body:
        return False
    lowered = body.lower()
    return ("adapter" in lowered) or ("适配器" in body)


def _split_key_value(line: str):
    """
    把一行拆成 (键, 值)，拆不出来就返回 None。

    例：
        "   IPv4 Address. . . . . . . . . . . : 192.168.1.100"
        键 -> "ipv4 address"      值 -> "192.168.1.100"

    做法：先把点号全删掉（点只是排版用的填充），再去掉空格、转小写。
    """
    if _KV_SEPARATOR in line:
        key, value = line.split(_KV_SEPARATOR, 1)
    elif line.rstrip().endswith(":"):
        # 形如 "   Default Gateway . . . . . . . . . :" 的"空值"行
        key, value = line.rstrip()[:-1], ""
    else:
        return None

    key = key.replace(".", "").strip().lower()
    if not key:
        return None
    return key, value.strip()


def _match_alias(key: str, alias_name: str) -> bool:
    """判断某个键是不是我们关心的字段（中英文都认）。"""
    return any(alias in key for alias in _KEY_ALIASES[alias_name])


def _is_ipv4(text: str) -> bool:
    """用标准库 ipaddress 判断字符串是不是合法的 IPv4 地址。"""
    try:
        ipaddress.IPv4Address(text)
        return True
    except ValueError:
        return False


# 只由十六进制和冒号组成、并且至少有两组冒号 —— 用来认出 IPv6 地址行。
# （IPv6 地址里带冒号，所以必须在"按 键:值 拆分"之前先把它识别出来，
#   否则 "fe80::1%12" 会被误当成 "键 fe80 : 值 :1%12"。）
_IPV6_LIKE = re.compile(r"^[0-9A-Fa-f]{0,4}(?::[0-9A-Fa-f]{0,4}){2,}(?:%\d+)?$")


def _looks_like_bare_address(text: str) -> bool:
    """
    这一行是不是"只有一个地址、没有字段名"的续行？

    ipconfig 在同一个字段有多个值时，会把后面的值另起一行、且不带字段名。
    最常见的就是默认网关：

        Default Gateway . . . . . . . . . : fe80::887e:9bff:fe1c:3364%12
                                            172.20.10.1

    如果只认同一行里的值，上面这种"先列 IPv6、再列 IPv4"的写法
    就会让我们以为"这台机器没有默认网关"。
    """
    if not text or " " in text:
        return False
    return _is_ipv4(text) or bool(_IPV6_LIKE.match(text))


def parse_ipconfig(text: str) -> list:
    """
    把 ipconfig 的整段输出解析成一个列表：
        [{"name": 网卡名, "ipv4": [...], "gateway": [...], "dns": [...], "subnet": [...]}, ...]

    为什么要费这个劲？
        一台电脑可能同时有有线、无线、虚拟网卡（虚拟机、VPN 都会装）。
        我们要找出"当前真正在用的那一张"，就必须先按网卡把输出切成块，再逐块分析。
    """
    blocks = []
    current = None
    last_key = ""       # 记住上一个键，用来处理"多行值"（比如多个 DNS 服务器）

    for raw_line in text.splitlines():
        # 空行：结束当前块
        if not raw_line.strip():
            continue

        # 1) 网卡标题行 -> 开一个新的块
        if _is_adapter_header(raw_line):
            current = {"name": raw_line.strip().rstrip(":").strip(),
                       "ipv4": [], "gateway": [], "dns": [], "subnet": []}
            blocks.append(current)
            last_key = ""
            continue

        if current is None:
            continue        # 还没遇到任何网卡标题，忽略（比如输出开头的空行）

        stripped = raw_line.strip()

        # 2) ★ 先判断"续行" ★
        #    没有字段名、只有一个地址的行，是上一个字段的第二个及以后的值。
        #    必须在"按 键:值 拆分"**之前**判断 —— 因为 IPv6 地址里带冒号，
        #    否则 "fe80::887e:9bff:fe1c:3364%12" 会被误拆成 "键 fe80 / 值 :887e..."。
        if last_key and _looks_like_bare_address(stripped):
            if _is_ipv4(stripped):
                current[last_key].append(stripped)
            # IPv6 的续行直接跳过（我们只关心 IPv4）
            continue

        # 3) 尝试按"键 : 值"解析
        pair = _split_key_value(raw_line)
        if pair is not None:
            key, value = pair
            if _match_alias(key, "ipv4"):
                last_key = "ipv4"
                if _is_ipv4(value):
                    current["ipv4"].append(value)
            elif _match_alias(key, "gateway"):
                last_key = "gateway"
                if _is_ipv4(value):
                    # 同一行是 IPv6 网关时会被 _is_ipv4 过滤掉，
                    # 真正的 IPv4 网关会在下一行的续行里被收下（见上面的第 2 步）
                    current["gateway"].append(value)
            elif _match_alias(key, "dns"):
                last_key = "dns"
                if _is_ipv4(value):
                    current["dns"].append(value)
            elif _match_alias(key, "subnet"):
                last_key = "subnet"
                if _is_ipv4(value):
                    current["subnet"].append(value)
            else:
                last_key = ""       # 是别的字段，我们不关心
            continue

        # 4) 其它既没有字段名、也不像地址的行：忽略
    return blocks


def pick_active_block(blocks: list, local_ip: str):
    """
    从多张网卡里挑出"当前在用的那一张"。

    挑选策略（按优先级）：
        1. 谁的 IPv4 地址和我们探测到的本机 IP 一样，就是它 —— 最可靠
        2. 其次：选第一个有默认网关的（有网关说明连上了网络）
        3. 再次：选第一个有 IPv4 地址的
        4. 都没有就返回 None
    """
    if not blocks:
        return None

    if local_ip:
        for block in blocks:
            if local_ip in block["ipv4"]:
                return block

    for block in blocks:
        if block["gateway"]:
            return block

    for block in blocks:
        if block["ipv4"]:
            return block

    return None


# ============================================================
# 四、对外的总入口
# ============================================================
def get_network_info() -> LocalNetworkInfo:
    """
    读取本机网络信息，返回一个 LocalNetworkInfo 对象。

    这个过程不访问互联网，只是问本机"你现在什么情况"，通常几十毫秒就能完成。
    """
    info = LocalNetworkInfo()

    # 第一步：拿 IP（几毫秒）
    info.ip = get_local_ip()

    # 第二步：拿网关、网卡名（要启动一个子进程，稍慢，约 100~300 毫秒）
    text = read_ipconfig()
    if text:
        blocks = parse_ipconfig(text)
        active = pick_active_block(blocks, info.ip)
        if active:
            info.adapter = active["name"]
            info.gateway = active["gateway"][0] if active["gateway"] else ""
            info.dns_servers = list(active["dns"])
            # 子网掩码：用来做"网关是否和本机在同一子网"的合理性校验。
            # 它其实一直都被解析出来了，只是之前没有保存下来。
            info.subnet_mask = active["subnet"][0] if active["subnet"] else ""
            info.source = "ipconfig"
        else:
            info.source = "ipconfig(未匹配到网卡)"
    else:
        info.source = "ipconfig 调用失败"

    return info
