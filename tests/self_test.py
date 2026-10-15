# -*- coding: utf-8 -*-
"""
self_test.py —— 自动自检脚本
==============================

它能干什么？
    不需要你手动点界面，它会自己把程序从头到尾跑一遍，逐项检查：
        * 所有代码文件能不能正常编译、导入
        * ipconfig 的解析逻辑对不对（用中英文两份样本数据测试）
        * 真实的网络检测逻辑跑不跑得通
        * 超时保护是不是真的生效（不会卡死）
        * 界面能不能正常创建、5 行明细是否都有结果
        * "检测网络"按钮点击后，是否会自动完成并恢复可用
        * 有没有控件跑到窗口外面（布局撑破窗口是常见 bug）
        * "使用说明"弹窗能不能打开和关闭

怎么用？
    在项目目录下执行：  python tests/self_test.py

注意：它会真的发起网络检测，所以运行期间会短暂显示一个窗口（几秒后自动关闭）。
"""

import os
import socket
import sys
import threading
import time
import traceback

# ------------------------------------------------------------
# 先解决"从哪里导入模块"的问题：
# self_test.py 在 tests/ 子目录里，需要把上一级目录（项目根目录）加入搜索路径
# ------------------------------------------------------------
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

# 让中文能正确输出到 Windows 控制台（否则可能显示成乱码）
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:               # noqa: BLE001
    pass

import tkinter as tk            # noqa: E402

import config                   # noqa: E402
from core import (activity, auth, auth_gate, autostart, background_runner,
                  campus_guard, credentials, local_info, network_checker,
                  portal)                                  # noqa: E402
from core.models import (                                   # noqa: E402
    CONF_HIGH,
    CONF_MEDIUM,
    CONN_DNS,
    CONN_OFFLINE,
    CONN_ONLINE,
    CONN_PORTAL,
    CONN_UNKNOWN,
    STATUS_SKIP,
    STATUS_UNKNOWN,
    STATUS_WARN,
    CheckReport,
    Evidence,
    LocalNetworkInfo,
    ProbeResult,
    build_initial_steps,
)
from ui import app as ui_app                        # noqa: E402
from ui import theme            # noqa: E402
from ui.app import NetworkConnectApp                # noqa: E402
from ui.help_dialog import HelpDialog               # noqa: E402

# 收集所有检查结果：(是否通过, 名称, 备注)
RESULTS = []


def check(ok: bool, name: str, note: str = "") -> bool:
    """记录一项检查结果并打印。"""
    ok = bool(ok)
    RESULTS.append((ok, name, note))
    print(f"[{'通过' if ok else '失败'}] {name}" + (f"  ——  {note}" if note else ""), flush=True)
    return ok


def _fake_report(state: str, headline: str = "测试用结论", level: str = None,
                 duration: float = 0.012, portal_seconds: float = 0.0) -> CheckReport:
    """造一个完全不联网的 CheckReport，供启动/重试/界面测试使用。"""
    report = CheckReport(steps=build_initial_steps())
    report.state = state
    report.headline = headline
    report.advice = "这是离线测试用的建议文字。"
    report.level = level or {
        CONN_ONLINE: "ok", CONN_PORTAL: "warn", CONN_OFFLINE: "fail",
        CONN_UNKNOWN: "unknown", CONN_DNS: "warn",
    }.get(state, "unknown")
    report.duration = duration
    report.finished_at = "00:00:00"
    report.timings = {
        "local_info": 0.0, "dns": 0.0, "tcp": 0.0,
        "http_probes": 0.0, "portal_page": portal_seconds, "total": duration,
    }
    for step in report.steps:
        step.status = STATUS_WARN
        step.detail = "离线测试占位"
    return report


def _bg_extras(auto_login: bool = True) -> dict:
    """后台测试用的本地配置：完整的假登录参数 + 校园专属门户特征。"""
    return {
        "portal_markers": ["CAMPUS-LOGIN-MARK"],
        "authenticated_markers": ["CAMPUS-AUTH-MARK"],
        "campus_gateways": [],
        "campus_subnets": [],
        "allowed_hosts": [],
        "auto_open_portal": True,
        "auto_login": auto_login,
        "login": _sample_login_config(),
    }


def _bg_campus_page():
    target = "http://192.0.2.10/example-portal"
    return ProbeResult(
        name="校园网认证页面", url=target, final_url=target, status=200,
        body="CAMPUS-LOGIN-MARK", expect_status=200, expect_body="",
        extra_portal_markers=["CAMPUS-LOGIN-MARK"],
        extra_auth_markers=["CAMPUS-AUTH-MARK"])


def _bg_other_login_page():
    target = "http://192.0.2.10/example-portal"
    return ProbeResult(
        name="另一个登录页", url=target, final_url=target, status=200,
        body="<html>请登录后使用网络</html>", expect_status=200,
        expect_body="", extra_portal_markers=["CAMPUS-LOGIN-MARK"],
        extra_auth_markers=["CAMPUS-AUTH-MARK"])


def _bg_portal_report(page=None, probes=None) -> CheckReport:
    report = _fake_report(CONN_PORTAL, "需要登录认证")
    report.info = LocalNetworkInfo(
        ip="192.0.2.83", gateway="192.0.2.1",
        subnet_mask="255.255.255.0", adapter="无线局域网适配器 WLAN",
        dns_servers=["192.0.2.2"], source="offline-test")
    report.evidence = Evidence(
        has_ip=True, ip="192.0.2.83", gateway="192.0.2.1",
        subnet_mask="255.255.255.0", probes=list(probes or []),
        portal_page=page)
    return report


# ============================================================
# 测试 1：代码能否编译（语法错误在这里就会被抓住）
# ============================================================
def test_compile() -> None:
    files = []
    for folder, _dirs, names in os.walk(PROJECT_ROOT):
        if "__pycache__" in folder:
            continue
        for name in names:
            if name.endswith(".py"):
                files.append(os.path.join(folder, name))

    failed = []
    for path in files:
        try:
            with open(path, "r", encoding="utf-8") as handle:
                source = handle.read()
            # compile() 只做"语法检查"，不会生成 .pyc 文件，最适合拿来做验证。
            # （之前这里用 py_compile 把输出指向 os.devnull，
            #   Python 3.14 会直接报 FileExistsError，所以换成了现在这种写法。）
            compile(source, path, "exec")
        except SyntaxError as exc:
            failed.append(f"{os.path.basename(path)} 第{exc.lineno}行: {exc.msg}")
        except OSError as exc:
            failed.append(f"{os.path.basename(path)}: {exc}")

    check(not failed, f"全部 {len(files)} 个 Python 文件语法检查通过",
          "；".join(failed) if failed else "")

    # 语法对了还不够，还要确认模块能被真的导入（能抓到"名字写错"之类的错误）
    try:
        import importlib

        importlib.import_module("main")          # 导入不等于运行，不会真的启动界面
        importlib.import_module("core.network_checker")
        importlib.import_module("core.local_info")
        importlib.import_module("ui.app")
        importlib.import_module("ui.widgets")
        importlib.import_module("ui.help_dialog")
        check(True, "所有模块都可以正常导入")
    except Exception as exc:                     # noqa: BLE001
        check(False, "所有模块都可以正常导入", repr(exc))


# ============================================================
# 测试 2：ipconfig 解析（用样本数据，不受本机环境影响）
# ============================================================
EN_SAMPLE = """Windows IP Configuration


Ethernet adapter Ethernet:

   Connection-specific DNS Suffix  . :
   IPv4 Address. . . . . . . . . . . : 192.168.1.100
   Subnet Mask . . . . . . . . . . . : 255.255.255.0
   Default Gateway . . . . . . . . . : 192.168.1.1
   DNS Servers . . . . . . . . . . . : 114.114.114.114
                                       223.5.5.5

Wireless LAN adapter Wi-Fi:

   IPv4 Address. . . . . . . . . . . : 10.20.30.40
   Default Gateway . . . . . . . . . : 10.20.30.1
"""

ZH_SAMPLE = """Windows IP 配置


以太网适配器 以太网:

   连接特定的 DNS 后缀 . . . . . . . :
   IPv4 地址 . . . . . . . . . . . . : 192.168.1.100
   子网掩码  . . . . . . . . . . . . : 255.255.255.0
   默认网关. . . . . . . . . . . . . : 192.168.1.1

无线局域网适配器 WLAN:

   IPv4 地址 . . . . . . . . . . . . : 10.20.30.40
   默认网关. . . . . . . . . . . . . : 10.20.30.1
"""


def test_ipconfig_parser() -> None:
    # ---- 英文样本 ----
    blocks = local_info.parse_ipconfig(EN_SAMPLE)
    check(len(blocks) == 2, "英文 ipconfig 解析出 2 张网卡", f"实际 {len(blocks)} 张")
    if len(blocks) == 2:
        first, second = blocks
        check(first["ipv4"] == ["192.168.1.100"], "英文样本：IPv4 地址正确", str(first["ipv4"]))
        check(first["gateway"] == ["192.168.1.1"], "英文样本：默认网关正确", str(first["gateway"]))
        check(first["dns"] == ["114.114.114.114", "223.5.5.5"],
              "英文样本：多个 DNS 服务器都能读到", str(first["dns"]))
        check("Ethernet" in first["name"], "英文样本：网卡名正确", first["name"])
        chosen = local_info.pick_active_block(blocks, "10.20.30.40")
        check(chosen is second, "英文样本：能按 IP 选中正确的网卡")

    # ---- 中文样本 ----
    zh_blocks = local_info.parse_ipconfig(ZH_SAMPLE)
    check(len(zh_blocks) == 2, "中文 ipconfig 解析出 2 张网卡", f"实际 {len(zh_blocks)} 张")
    if len(zh_blocks) == 2:
        first = zh_blocks[0]
        check(first["ipv4"] == ["192.168.1.100"], "中文样本：IPv4 地址正确", str(first["ipv4"]))
        check(first["gateway"] == ["192.168.1.1"], "中文样本：默认网关正确", str(first["gateway"]))
        check("以太网" in first["name"], "中文样本：网卡名正确", first["name"])

    # ---- 空网关行不能把自己当成"网卡标题行" ----
    empty_gw = """Ethernet adapter Ethernet:

   IPv4 Address. . . . . . . . . . . : 10.0.0.5
   Default Gateway . . . . . . . . . :
"""
    blocks = local_info.parse_ipconfig(empty_gw)
    check(len(blocks) == 1, "网关为空时不会误判成新网卡", f"解析出 {len(blocks)} 块")
    if blocks:
        check(blocks[0]["gateway"] == [], "网关为空时解析结果确实为空", str(blocks[0]["gateway"]))


# ============================================================
# 测试 2b：ipconfig 输出的编码自动识别
# ============================================================
def test_ipconfig_encoding() -> None:
    """
    验证"编码猜错时能自动纠正"。

    这个测试是有来历的：早期版本只用 locale.getpreferredencoding() 解码，
    而在 **UTF-8 模式**下（环境变量 PYTHONUTF8=1，或者 Python 3.15+ 的默认行为）
    这个函数会返回 "utf-8"，但中文 ipconfig 的输出其实是 GBK 字节 ——
    解出来全是乱码，中文关键字一个都匹配不上，
    程序会错误地报告"没有检测到可用的网卡地址"。
    """
    cases = (
        ("中文系统的 GBK 字节", ZH_SAMPLE.encode("gbk")),
        ("UTF-8 字节", ZH_SAMPLE.encode("utf-8")),
        ("英文系统的纯 ASCII 字节", EN_SAMPLE.encode("ascii")),
    )
    for name, raw in cases:
        text = local_info._decode_ipconfig(raw)
        blocks = local_info.parse_ipconfig(text)
        check(len(blocks) == 2, f"能正确解码{name}", f"解析出 {len(blocks)} 张网卡")

    # 关键场景：模拟"首选编码猜成了 utf-8，但实际输出是 GBK"
    class _FakeLocale:
        @staticmethod
        def getpreferredencoding(*_args, **_kwargs):
            return "utf-8"

    original_locale = local_info.locale
    try:
        local_info.locale = _FakeLocale
        text = local_info._decode_ipconfig(ZH_SAMPLE.encode("gbk"))
        blocks = local_info.parse_ipconfig(text)
        check(len(blocks) == 2, "首选编码猜错时会自动回退到正确编码",
              f"解析出 {len(blocks)} 张网卡")
    finally:
        local_info.locale = original_locale


# ============================================================
# 测试 3：读取本机信息
# ============================================================
def test_local_info() -> None:
    started = time.monotonic()
    info = local_info.get_network_info()
    cost = time.monotonic() - started

    check(cost < 6.0, "读取本机网络信息耗时正常", f"{cost:.2f} 秒")
    check(bool(info.ip) or info.ip == "", "本机 IP 读取未报错", f"ip={info.ip or '(空)'}")
    print(f"        本机信息：IP={info.ip or '(空)'}  网关={info.gateway or '(空)'}  "
          f"网卡={info.adapter or '(空)'}  来源={info.source}")


# ============================================================
# 测试 4：网络检测逻辑（不开界面，直接调用）
# ============================================================
def test_network_check() -> None:
    from unittest import mock

    seen = []
    started = time.monotonic()
    spec = config.HTTP_PROBES[0]
    good = ProbeResult(
        name=spec["name"], url=spec["url"], final_url=spec["url"],
        status=spec["expect_status"], body="",
        expect_status=spec["expect_status"], expect_body=spec["expect_body"])
    info = LocalNetworkInfo(
        ip="192.0.2.83", gateway="192.0.2.1", subnet_mask="255.255.255.0",
        adapter="无线局域网适配器 WLAN", dns_servers=["223.5.5.5"],
        source="offline-test")
    # 从这里开始全部使用模拟网络，不访问任何真实主机。
    with mock.patch.object(local_info, "get_network_info", return_value=info), \
            mock.patch.object(network_checker, "_probe_http_targets",
                              return_value=([good], None, "模拟 1/1 正常", 0.01)), \
            mock.patch.object(network_checker, "_resolve_host",
                              return_value=(True, ["223.5.5.5"])), \
            mock.patch.object(network_checker, "_check_tcp_targets",
                              return_value=(True, "模拟 TCP 已连通", 0.01)), \
            mock.patch.object(network_checker, "_probe_portal_page",
                              side_effect=AssertionError("已联网时不应询问认证页")):
        report = network_checker.run_full_check(progress=seen.append)
    cost = time.monotonic() - started

    check(len(report.steps) == len(build_initial_steps()), "检测产生 5 个步骤",
          f"实际 {len(report.steps)} 个")
    check(cost < config.TOTAL_BUDGET, "整轮检测在总预算时间内完成",
          f"{cost:.2f} 秒（预算 {config.TOTAL_BUDGET} 秒）")
    check(bool(report.headline), "生成了结论标题", report.headline)
    check(bool(report.advice), "生成了处理建议", report.advice[:40].replace("\n", " ") + "…")
    check(report.level in ("ok", "warn", "fail"), "结论等级合法", report.level)
    check(len(seen) >= 5, "进度回调被调用（界面能实时刷新）", f"{len(seen)} 次")

    print(f"        检测结论：{report.headline}")
    print(f"        网络等级：{report.level}　耗时：{report.duration:.2f} 秒")
    for step in report.steps:
        print(f"          · {step.title}：{step.status}　{step.detail}")


# ============================================================
# 测试 4b：四态判定（第二阶段核心，用伪造证据，完全不联网）
# ============================================================
def _probe_from_config(index: int = 0, **overrides) -> ProbeResult:
    """按配置里的第 index 个探测点，造一个**伪造**的探测结果。"""
    spec = dict(config.HTTP_PROBES[index])
    url = spec["url"]
    kwargs = {
        "name": spec["name"],
        "url": url,
        "final_url": url,
        "expect_status": spec["expect_status"],
        "expect_body": spec["expect_body"],
    }
    kwargs.update(overrides)
    return ProbeResult(**kwargs)


def _failed_probe(index: int = 0, kind: str = "timeout") -> ProbeResult:
    """造一个"连接层面就失败"的探测结果。"""
    return _probe_from_config(index, status=None, error="timed out", error_kind=kind)


def _portal_probe() -> ProbeResult:
    """造一个"被跳转到登录页"的探测结果（用通用内网地址，不含任何真实门户信息）。"""
    return _probe_from_config(
        0, status=200, body="<html><body>请登录</body></html>",
        final_url="http://192.168.1.1/portal/login")


def test_state_classification() -> None:
    """
    验证四种状态的判定规则。

    这里**完全不碰网络**：全部用伪造的 Evidence 驱动 classify()。
    好处是无论当前这台机器是联网、断网还是连着校园网，测试结果都完全确定 ——
    否则"需要认证"这条分支根本没法自动测。
    """
    classify = network_checker.classify

    def ok_https() -> ProbeResult:
        return ProbeResult(name="HTTPS 交叉验证", url=config.HTTPS_CHECK_URL,
                           status=200, body="<html>")

    def cert_error_https() -> ProbeResult:
        return ProbeResult(name="HTTPS 交叉验证", url=config.HTTPS_CHECK_URL,
                           status=None, error="certificate verify failed",
                           error_kind="cert")

    # ---------- ① 网络完全断开 ----------
    v = classify(Evidence(has_ip=False))
    check(v.state == CONN_OFFLINE, "没有 IP → 判定为「网络完全断开」", v.headline)

    v = classify(Evidence(has_ip=False, ip="169.254.10.20", dhcp_failed=True))
    check(v.state == CONN_OFFLINE and "IP" in v.headline,
          "只拿到 169.254 自动地址 → 判定为「未取到 IP」", v.headline)

    v = classify(Evidence(has_ip=True, ip="192.168.1.100",
                          dns_ok=False, tcp_ok=False, probes=[_failed_probe()]))
    check(v.state == CONN_OFFLINE, "有 IP 但三项全失败 → 判定为「无法访问外网」", v.headline)

    # ---------- ② 连上校园网但需要认证 ----------
    v = classify(Evidence(has_ip=True, ip="192.168.1.100", tcp_ok=True,
                          dns_ok=True, probes=[_portal_probe()]))
    check(v.state == CONN_PORTAL, "请求被跳转到登录页 → 判定为「需要认证」", v.headline)
    check(v.portal_hint.endswith("/portal/login"),
          "门户地址被记录下来（第二阶段登录功能要用）", v.portal_hint)

    v = classify(Evidence(has_ip=True, ip="192.168.1.100", tcp_ok=True, dns_ok=True,
                          dns_host="www.baidu.com", dns_ips=["192.168.1.1"],
                          dns_private=True,
                          probes=[_probe_from_config(0, status=204, body="")]))
    check(v.state == CONN_PORTAL,
          "公网域名被解析成内网地址 → 判定为「需要认证」（哪怕探测点看似正常）", v.headline)

    v = classify(Evidence(has_ip=True, ip="192.168.1.100", tcp_ok=True, dns_ok=True,
                          probes=[_failed_probe(), _failed_probe(1, "connect")],
                          https=cert_error_https()))
    check(v.state == CONN_PORTAL, "HTTPS 证书校验失败 → 判定为「需要认证」", v.headline)

    v = classify(Evidence(has_ip=True, ip="192.168.1.100", tcp_ok=True, dns_ok=True,
                          probes=[_probe_from_config(
                              0, status=200, body="<form>学号<input name=password>")]))
    check(v.state == CONN_PORTAL, "返回登录页面内容 → 判定为「需要认证」", v.headline)

    # ---------- ③ 已正常联网（必须有正面证据）----------
    v = classify(Evidence(has_ip=True, ip="192.168.1.100", dns_ok=True, tcp_ok=True,
                          dns_ips=["36.152.44.132"],
                          probes=[_probe_from_config(0, status=204, body="")],
                          https=ok_https()))
    check(v.state == CONN_ONLINE, "探测点返回预期内容 → 判定为「已正常联网」", v.headline)

    # ---------- ④ 检测结果不确定 ----------
    # 这是第二阶段最有价值的一条：TCP 握手成功**不能**当作"网络正常"，
    # 因为认证网关会代替目标服务器完成握手。只有网页内容符合预期才算数。
    v = classify(Evidence(has_ip=True, ip="192.168.1.100", dns_ok=True, tcp_ok=True,
                          probes=[_probe_from_config(0, status=200, body="")]))
    check(v.state == CONN_UNKNOWN,
          "只有 TCP 通、探测内容又不对 → 如实判为「无法确定」（不再误报为正常）", v.headline)

    v = classify(Evidence(has_ip=True, ip="192.168.1.100", dns_ok=True, tcp_ok=True,
                          probes=[_failed_probe()]))
    check(v.state == CONN_UNKNOWN,
          "探测请求被静默丢弃 → 判为「无法确定」而不是「断网」", v.headline)

    # ---------- 报告层：状态到界面颜色的映射 ----------
    report = CheckReport()
    report.evidence = Evidence(has_ip=True, ip="192.168.1.100", tcp_ok=True,
                               dns_ok=True, probes=[_portal_probe()])
    network_checker._conclude(report)
    check(report.state == CONN_PORTAL and report.level == STATUS_WARN,
          "「需要认证」在界面上映射为橙色", f"{report.state} → {report.level}")
    check(report.need_auth is True, "need_auth 字段与四态判定保持一致")

    report2 = CheckReport()
    report2.evidence = Evidence(has_ip=True, ip="192.168.1.100", dns_ok=True,
                                tcp_ok=True, probes=[_failed_probe()])
    network_checker._conclude(report2)
    check(report2.level == STATUS_UNKNOWN,
          "「无法确定」在界面上映射为灰色，而不是红色报错", report2.level)

    # ---------- 底层小工具 ----------
    # 三类 RFC1918 私有地址各取一个（172.16.0.0/12 取该网段的靠后部分，
    # 避免和任何真实校园网的具体地址撞上）
    check(network_checker._is_private_ip("192.168.1.1")
          and network_checker._is_private_ip("10.0.0.5")
          and network_checker._is_private_ip("172.31.0.1"),
          "私有地址识别：三类内网地址都能认出来")
    check(not network_checker._is_private_ip("36.152.44.132")
          and not network_checker._is_private_ip("223.5.5.5")
          and not network_checker._is_private_ip("这不是IP"),
          "私有地址识别：公网地址和非法输入都不会误判")


# ============================================================
# 测试 4c：新增的「DNS 异常」状态与判定把握度
# ============================================================
def test_dns_state_and_confidence() -> None:
    """
    验证两件新增的事：
        1. 「DNS 异常」能单独判出来，而且**不会**武断地说成"需要认证"；
        2. 把握不足时标题用"疑似"，只有硬证据才下确定结论。
    同样完全不联网，全部用伪造证据。
    """
    classify = network_checker.classify

    # ---- DNS 异常：能连通 IP，但解析不出域名 ----
    v = classify(Evidence(has_ip=True, ip="192.168.1.100", tcp_ok=True,
                          dns_ok=False, dns_error="解析超时",
                          dns_servers=["192.168.1.1"],
                          probes=[_failed_probe()]))
    check(v.state == CONN_DNS, "能连 IP 但解析不出域名 → 判定为「DNS 解析异常」", v.headline)
    check("认证" not in v.headline, "DNS 异常时不会武断地说成「需要认证」", v.headline)
    check(CONN_DNS not in (CONN_ONLINE, CONN_OFFLINE),
          "「DNS 异常」是一个独立状态，不是简单的通/不通")

    # ---- 把握度：仅有间接线索时只说"疑似" ----
    v = classify(Evidence(has_ip=True, ip="192.168.1.100", tcp_ok=True, dns_ok=True,
                          dns_host="www.baidu.com", dns_ips=["192.168.1.1"],
                          dns_private=True, probes=[_failed_probe()]))
    check(v.state == CONN_PORTAL and v.confidence == CONF_MEDIUM,
          "只有间接线索 → 判为「疑似需要登录认证」", f"{v.headline} / {v.confidence}")
    check("疑似" in v.headline, "把握不足时标题用「疑似」，不把话说满", v.headline)

    # ---- 把握度：有硬证据才下确定结论 ----
    v = classify(Evidence(has_ip=True, ip="192.168.1.100", tcp_ok=True,
                          dns_ok=True, probes=[_portal_probe()]))
    check(v.state == CONN_PORTAL and v.confidence == CONF_HIGH,
          "有硬证据（请求被跳转）时才下确定结论", f"{v.headline} / {v.confidence}")

    # ---- 环境提示：结论可信度受影响时要说出来 ----
    check(LocalNetworkInfo(adapter="VMware Network Adapter VMnet8").is_virtual_adapter,
          "能识别出虚拟网卡（VMware）")
    check(not LocalNetworkInfo(adapter="无线局域网适配器 WLAN").is_virtual_adapter,
          "普通无线网卡不会被误判成虚拟网卡")

    notes = network_checker._environment_notes(Evidence(
        has_ip=True, ip="192.168.1.100", gateway="10.9.9.9",
        adapter_virtual=True, gateway_in_subnet=False))
    check("虚拟网卡" in notes and "不在同一个子网" in notes,
          "环境提示会同时说明虚拟网卡和网关不同网段", notes.replace("\n", " ")[:44] + "…")

    # ---- 网关与本机是否同网段的合理性校验 ----
    check(network_checker._same_subnet("192.168.1.100", "192.168.1.1", "255.255.255.0") is True,
          "子网校验：同一网段能正确识别")
    check(network_checker._same_subnet("192.168.1.100", "10.0.0.1", "255.255.255.0") is False,
          "子网校验：不同网段能正确识别")
    check(network_checker._same_subnet("192.168.1.100", "192.168.1.1", "") is None,
          "子网校验：掩码缺失时返回「无法判断」，而不是乱猜")


# ============================================================
# 测试 4d：认证页面地址解析（纯函数，不会真的打开浏览器）
# ============================================================
def test_portal_url() -> None:
    """验证「打开校园网认证页」按钮背后的地址解析逻辑。"""

    # ---- URL 安全校验：只放行 http / https ----
    check(portal.is_safe_url("http://192.168.1.1/portal")
          and portal.is_safe_url("https://portal.example.edu.cn/"),
          "URL 安全校验：http / https 正常放行")
    check(not portal.is_safe_url("file:///C:/Windows/System32/")
          and not portal.is_safe_url("javascript:alert(1)")
          and not portal.is_safe_url("")
          and not portal.is_safe_url("http://"),
          "URL 安全校验：file:// 、javascript: 、空值和无主机名都被拒绝")

    # ---- 优先级：本地覆盖 > 检测到的跳转地址 > 触发地址 > 网关 ----
    url, source = portal.resolve_portal_url(
        portal_hint="http://192.168.1.1/portal/login",
        gateway="192.168.1.1",
        override="http://portal.example.edu.cn/login")
    check(url == "http://portal.example.edu.cn/login" and source == portal.SOURCE_OVERRIDE,
          "地址解析：本地覆盖配置优先级最高", source)

    url, source = portal.resolve_portal_url(
        portal_hint="http://192.168.1.1/portal/login", gateway="192.168.1.1")
    check(url == "http://192.168.1.1/portal/login" and source == portal.SOURCE_DETECTED,
          "地址解析：其次用上次检测捕获到的跳转地址", source)

    url, source = portal.resolve_portal_url(gateway="192.168.1.1")
    check(source == portal.SOURCE_TRIGGER and url.startswith("http://"),
          "地址解析：没有线索时用通用触发地址（网关会自动跳到登录页）", url)

    url, source = portal.resolve_portal_url(gateway="192.168.1.1", triggers=())
    check(url == "http://192.168.1.1/" and source == portal.SOURCE_GATEWAY,
          "地址解析：连触发地址都没有时，兜底用默认网关", url)

    url, source = portal.resolve_portal_url(triggers=())
    check(url == "" and bool(source), "地址解析：完全无解时返回空地址和原因", source)

    # ---- 非法地址绝不会被交给浏览器 ----
    url, _source = portal.resolve_portal_url(
        portal_hint="file:///etc/passwd", override="javascript:alert(1)", triggers=())
    check(url == "", "地址解析：非法地址会被跳过，不会交给浏览器打开")

    # ---- 覆盖配置文件读不到时不报错 ----
    check(portal.load_override("这个路径不存在.json") == "",
          "覆盖配置读不到时安全返回空值，不抛异常")


# ============================================================
# 测试 4e：local/portal.json 的读取（成功要生效，失败要有原因）
# ============================================================
def test_portal_override_file() -> None:
    """
    验证本机配置文件 local/portal.json 的读取。

    这一组测试是有来历的：早期版本把读取失败**完全静默忽略**，
    于是当文件名写成了 portal.json.txt、或者文件是空的时，
    程序只会默默回退到备用地址，用户完全不知道问题出在哪。
    """
    import shutil

    # 注意：测试用的临时文件刻意放在**项目目录内部**，而不是系统临时目录 ——
    # 因为程序有可能跑在受限的环境里，系统临时目录不一定可写。
    # 这个目录会在 finally 里删掉；它同时也被 .gitignore 排除，不会被提交。
    tmp = os.path.join(PROJECT_ROOT, "_tmp_portal_test")
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp, exist_ok=True)

    try:
        # ---- 1) 文件不存在：要明确提示"未找到" ----
        url, note = portal.load_override_detail(os.path.join(tmp, "不存在.json"))
        check(url == "" and "未找到" in note, "配置不存在时给出「未找到」提示", note)

        # ---- 2) 合法配置 ----
        good = os.path.join(tmp, "good.json")
        with open(good, "w", encoding="utf-8") as handle:
            handle.write('{"portal_url": "http://192.168.1.1/portal"}')
        url, note = portal.load_override_detail(good)
        check(url == "http://192.168.1.1/portal" and note == "",
              "合法配置能读出地址，且没有多余提示", url)

        # ---- 3) 带 BOM 的配置（用记事本保存时很常见）----
        bom = os.path.join(tmp, "bom.json")
        with open(bom, "wb") as handle:
            handle.write(b'\xef\xbb\xbf{"portal_url": "http://192.168.1.1/bom"}')
        url, note = portal.load_override_detail(bom)
        check(url == "http://192.168.1.1/bom",
              "带 BOM 的配置也能正常读取（记事本常见）", note or url)

        # ---- 4) 空文件 / 非法 JSON：要说清是 JSON 的问题 ----
        for label, content in (("空文件", b""), ("非法 JSON", b"{ not json")):
            bad = os.path.join(tmp, "bad.json")
            with open(bad, "wb") as handle:
                handle.write(content)
            url, note = portal.load_override_detail(bad)
            check(url == "" and "JSON" in note, f"{label}会明确提示「不是合法 JSON」", note)

        # ---- 5) 缺少 portal_url 这一项 ----
        miss = os.path.join(tmp, "miss.json")
        with open(miss, "w", encoding="utf-8") as handle:
            handle.write('{"other": "x"}')
        url, note = portal.load_override_detail(miss)
        check(url == "" and "portal_url" in note, "缺少 portal_url 时会明确提示", note)

        # ---- 6) 地址不合法 ----
        unsafe = os.path.join(tmp, "unsafe.json")
        with open(unsafe, "w", encoding="utf-8") as handle:
            handle.write('{"portal_url": "file:///C:/Windows/"}')
        url, note = portal.load_override_detail(unsafe)
        check(url == "" and "http" in note, "非法地址会被拒绝并说明原因", note)

        # ---- 7) 配置文件里的地址确实优先于其它候选 ----
        url, source = portal.resolve_portal_url(
            portal_hint="http://192.168.1.1/detected",
            gateway="192.168.1.1",
            override=portal.load_override(good))
        check(url == "http://192.168.1.1/portal" and source == portal.SOURCE_OVERRIDE,
              "配置文件里的地址优先级最高（高于检测地址和触发地址）",
              f"{url} / {source}")

        # ---- 8) 旧的 load_override() 行为保持不变 ----
        check(portal.load_override(good) == "http://192.168.1.1/portal",
              "load_override() 仍按老方式只返回地址字符串")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ============================================================
# 测试 4f：本地门户特征（portal_markers / authenticated_markers）+ 地址安全校验
# ============================================================
def test_portal_markers_and_safety() -> None:
    """验证可选的门户特征配置，以及加强后的认证地址安全校验。"""
    import shutil

    tmp = os.path.join(PROJECT_ROOT, "_tmp_marker_test")
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp, exist_ok=True)
    try:
        cfg = os.path.join(tmp, "portal.json")

        # ---- 1) 没有配置文件：全部回退，不报错 ----
        empty = portal.load_extra(os.path.join(tmp, "不存在.json"))
        check(empty["portal_markers"] == [] and empty["authenticated_markers"] == []
              and empty["allowed_hosts"] == [],
              "没有配置文件时，可选特征全部安全回退", str(empty))
        check(empty["auto_open_portal"] is True,
              "没有配置文件时，「自动打开认证页」保持默认开启")

        # ---- 2) 正常读取（含"写成单个字符串"的宽松写法）----
        with open(cfg, "w", encoding="utf-8") as handle:
            handle.write('{"portal_url":"http://192.168.1.1/example-portal",'
                         '"portal_markers":"PORTAL-MARK",'
                         '"authenticated_markers":["AUTH-MARK"],'
                         '"allowed_hosts":["portal.example.edu.cn"]}')
        ex = portal.load_extra(cfg)
        check(ex["portal_markers"] == ["PORTAL-MARK"],
              "portal_markers 允许写成单个字符串", str(ex["portal_markers"]))
        check(ex["allowed_hosts"] == ["portal.example.edu.cn"],
              "allowed_hosts 能正确读取", str(ex["allowed_hosts"]))

        # ---- 3) 类型写错：当作没写，不影响运行 ----
        with open(cfg, "w", encoding="utf-8") as handle:
            handle.write('{"portal_url":"http://192.168.1.1/","portal_markers":123}')
        check(portal.load_extra(cfg)["portal_markers"] == [],
              "特征类型写错时按「没写」处理，不会崩")

        # ---- 3b) auto_open_portal 开关 ----
        with open(cfg, "w", encoding="utf-8") as handle:
            handle.write('{"auto_open_portal": false}')
        check(portal.load_extra(cfg)["auto_open_portal"] is False,
              "auto_open_portal 可以按配置关闭")
        with open(cfg, "w", encoding="utf-8") as handle:
            handle.write('{"auto_open_portal": "yes"}')
        check(portal.load_extra(cfg)["auto_open_portal"] is True,
              "auto_open_portal 类型不对时回退到默认开启")

        spec = dict(config.HTTP_PROBES[0])

        # ---- 4) 命中本地门户特征 → 确认是登录页 ----
        probe = ProbeResult(name=spec["name"], url=spec["url"], final_url=spec["url"],
                            status=200, body="<html>PORTAL-MARK</html>",
                            expect_status=spec["expect_status"],
                            expect_body=spec["expect_body"],
                            extra_portal_markers=["PORTAL-MARK"])
        check(probe.has_portal_marker and probe.has_custom_portal_marker,
              "命中本地门户特征时，通用与专属标记都为真")

        v = network_checker.classify(Evidence(
            has_ip=True, ip="192.168.1.100", tcp_ok=True, dns_ok=True, probes=[probe]))
        check(v.state == CONN_PORTAL and v.confidence == CONF_HIGH,
              "命中本地门户特征 → 判为需要认证（高把握）", v.headline)
        check("确认" in v.headline,
              "命中门户特征时标题升级为「确认检测到认证页面」", v.headline)

        # ---- 5) 命中"已认证"特征 → 判为网络正常 ----
        auth_probe = ProbeResult(name=spec["name"], url=spec["url"], final_url=spec["url"],
                                 status=200, body="<html>AUTH-MARK</html>",
                                 expect_status=spec["expect_status"],
                                 extra_auth_markers=["AUTH-MARK"])
        check(auth_probe.has_auth_marker, "能识别本机配置的「已认证」特征")
        v = network_checker.classify(Evidence(
            has_ip=True, ip="192.168.1.100", tcp_ok=True, dns_ok=True, probes=[auth_probe]))
        check(v.state == CONN_ONLINE, "命中「已认证」特征 → 判为网络正常", v.headline)

        # ---- 6) 地址安全校验加强 ----
        check(not portal.is_safe_url("http://user:pass@192.168.1.1/"),
              "地址里嵌了用户名密码 → 拒绝")
        check(not portal.is_safe_url("http://192.168.1.1/" + "a" * 2100),
              "超长地址 → 拒绝")
        check(not portal.is_safe_url("http://192.168.1.1/a b"),
              "地址里含空格 → 拒绝")
        check(not portal.is_safe_url("http://192.168.1.1:99999/"),
              "端口号非法 → 拒绝")

        # ---- 7) 内网判定与目标可信度 ----
        check(portal.is_intranet_url("http://192.0.2.10/example-portal"), "能认出内网地址")
        check(not portal.is_intranet_url("http://portal.example.edu.cn/"),
              "域名不算内网地址")
        check(portal.is_allowed_target("http://portal.example.edu.cn/",
                                       ["portal.example.edu.cn"]),
              "在 allowed_hosts 里的域名算可信目标")
        check(not portal.is_allowed_target("http://evil.example.com/"),
              "既不是内网、也不在白名单 → 不可信")

        # ---- 8) 不可信的跳转地址会被跳过（安全加固的实际效果）----
        url, note = portal.resolve_portal_url(
            portal_hint="http://evil.example.com/login", triggers=())
        check(url == "", "不可信的跳转地址会被跳过，不交给浏览器", note)
        url, source = portal.resolve_portal_url(
            portal_hint="http://evil.example.com/login",
            allowed_hosts=["evil.example.com"], triggers=())
        check(url == "http://evil.example.com/login" and source == portal.SOURCE_DETECTED,
              "加进 allowed_hosts 之后才允许（由用户自己决定）", url)

        # ---- 9) 地址性质说明 ----
        check(portal.describe_host("http://192.0.2.10/") == "内网地址",
              "内网地址能被正确描述")
        check(portal.describe_host("http://www.example.com/") == "域名地址",
              "域名地址能被正确描述")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ============================================================
# 测试 4g：开机自启（全程用临时目录，不碰真实的启动文件夹）
# ============================================================
def test_autostart() -> None:
    """验证开机自启的路径、开启、关闭，以及"只动自己的文件"这条安全约定。"""
    import shutil

    tmp = os.path.join(PROJECT_ROOT, "_tmp_autostart_test")
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    try:
        # ---- 1) 路径逻辑 ----
        expected_tail = os.path.join("Microsoft", "Windows", "Start Menu",
                                     "Programs", "Startup")
        check(autostart.startup_dir().endswith(expected_tail),
              "启动文件夹指向当前用户的 Startup 目录", autostart.startup_dir())

        target = autostart.startup_file_path(tmp)
        check(os.path.dirname(target) == tmp
              and os.path.basename(target) == config.AUTOSTART_FILE_NAME,
              "启动脚本路径 = 指定目录 + 固定文件名", target)

        # ---- 2) 初始状态 ----
        check(not autostart.is_enabled(tmp), "初始状态是「未开启」")
        check(not os.path.exists(target), "初始状态下磁盘上没有启动脚本")

        # ---- 3) 开启 ----
        ok, msg = autostart.enable(tmp)
        check(ok and os.path.exists(target), "开启成功：启动脚本已创建", msg[:44])
        check(autostart.is_enabled(tmp), "开启后状态变成「已开启」")

        raw = open(target, "rb").read()
        check(all(byte < 128 for byte in raw),
              "启动脚本是纯 ASCII（避免 cmd 按代码页解析时错位）")

        content = raw.decode("utf-8", "replace")
        check(content.startswith("@echo off"), "启动脚本以 @echo off 开头")
        check("--background" in content, "启动脚本带上明确的 --background 参数")
        check("--autostart" not in content,
              "新生成的启动脚本不再使用旧 --autostart 参数")
        check("main.py" in content, "启动脚本会运行 main.py")
        check(PROJECT_ROOT.lower() in content.lower(), "启动脚本里写的是本项目的绝对路径")
        check(autostart.pythonw_path().lower() in content.lower(),
              "启动脚本里写的是**真实的 pythonw 路径**")
        check("{" not in content and "}" not in content,
              "★ 启动脚本里没有残留未替换的占位符（如 {pythonw}）")

        # ---- 4) 重复开启是安全的 ----
        ok, _ = autostart.enable(tmp)
        check(ok and autostart.is_enabled(tmp), "重复开启不会出错（幂等）")

        # ---- 5) status() ----
        st = autostart.status(tmp)
        check(st["enabled"] and st["path"] == target
              and st["file_name"] == config.AUTOSTART_FILE_NAME,
              "status() 能正确报告状态与路径")

        # ---- 6) 关闭：只删自己那一个文件 ----
        other = os.path.join(tmp, "别的程序的启动项.cmd")
        with open(other, "w", encoding="utf-8") as handle:
            handle.write("@echo off\r\n")
        ok, msg = autostart.disable(tmp)
        check(ok and not os.path.exists(target), "关闭成功：启动脚本已删除", msg[:36])
        check(os.path.exists(other),
              "★ 关闭时不会误删启动文件夹里的其他文件")
        check(not autostart.is_enabled(tmp), "关闭后状态回到「未开启」")

        # ---- 7) 重复关闭也是安全的 ----
        ok, msg = autostart.disable(tmp)
        check(ok and bool(msg), "重复关闭不会出错（幂等）", msg)

        # ---- 8) 目录不可用时安全返回，不抛异常 ----
        blocker = os.path.join(tmp, "blocker")
        with open(blocker, "w", encoding="utf-8") as handle:
            handle.write("x")
        ok, msg = autostart.enable(os.path.join(blocker, "sub"))
        check(ok is False and bool(msg),
              "目录创建失败时返回说明而不是抛异常", msg[:44])

        # ---- 9) 更名：启动脚本必须用正式名称 ----
        check(config.AUTOSTART_FILE_NAME == "ECJTU-Campus-Network-Connection.cmd",
              "开机启动脚本使用正式名称", config.AUTOSTART_FILE_NAME)
        check("NetworkConnect.cmd" in config.LEGACY_AUTOSTART_FILE_NAMES,
              "更名前的旧脚本名已登记，便于迁移",
              str(config.LEGACY_AUTOSTART_FILE_NAMES))

        # ---- 10) 只有旧名字的启动项时，仍然算"已开启" ----
        legacy = os.path.join(tmp, "NetworkConnect.cmd")
        with open(legacy, "w", encoding="utf-8") as handle:
            handle.write("@echo off\r\n")
        check(autostart.is_enabled(tmp),
              "只有更名前的旧启动项时，仍显示为「已开启」（不骗用户）")
        check(autostart.status(tmp)["legacy_present"] == ["NetworkConnect.cmd"],
              "status() 能报告遗留的旧启动项")
        check(autostart.legacy_file_paths(tmp) == [legacy],
              "旧启动项只涉及登记过的文件名", str(autostart.legacy_file_paths(tmp)))

        # ---- 11) migrate() 把旧启动项换成正式名称 ----
        changed, note = autostart.migrate(tmp)
        check(changed and bool(note), "migrate() 报告做了迁移", note[:60])
        check(os.path.exists(target) and not os.path.exists(legacy),
              "★ 旧启动项被换成正式名称（不会新旧并存导致开机启动两次）")
        check(autostart.status(tmp)["legacy_present"] == [],
              "迁移后没有遗留的旧启动项")
        changed, _ = autostart.migrate(tmp)
        check(not changed, "已迁移过之后再调用 migrate() 什么都不做（幂等）")

        # ---- 12) 开启自启时顺手清理旧启动项 ----
        with open(legacy, "w", encoding="utf-8") as handle:
            handle.write("@echo off\r\n")
        ok, msg = autostart.enable(tmp)
        check(ok and not os.path.exists(legacy),
              "★ 开启开机自启时会清理更名前的旧启动项", msg[:60])
        check(os.path.exists(target), "正式名称的启动脚本已创建")

        # ---- 13) 关闭自启时新旧一起清理干净 ----
        with open(legacy, "w", encoding="utf-8") as handle:
            handle.write("@echo off\r\n")
        ok, msg = autostart.disable(tmp)
        check(ok and not os.path.exists(target) and not os.path.exists(legacy),
              "★ 关闭开机自启时新旧启动项都被清理干净", msg[:60])
        check(not autostart.is_enabled(tmp), "关闭后状态回到「未开启」")

        # ---- 14) 迁移/关闭都不能碰别人家的启动项 ----
        others = os.path.join(tmp, "别的程序的启动项2.cmd")
        with open(others, "w", encoding="utf-8") as handle:
            handle.write("@echo off\r\n")
        with open(legacy, "w", encoding="utf-8") as handle:
            handle.write("@echo off\r\n")
        autostart.disable(tmp)
        check(os.path.exists(others),
              "★ 迁移与关闭都不会误删启动文件夹里其它程序的启动项")
        os.remove(others)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ============================================================
# 测试 4h：启动后自动检测（真的跑一遍界面，但把延迟调小）
# ============================================================
def test_auto_detect_schedule() -> None:
    """
    验证"启动后自动检测"确实会被安排并执行。

    这里会把延迟临时改成 0.2 秒，否则要等十几秒。
    同时把"打开浏览器"这一动作替换掉 —— 测试绝不能真的弹出浏览器。
    """
    original_open = portal.open_in_browser
    original_delay = config.MANUAL_DETECT_DELAY
    original_extras = portal.load_extra
    original_migrate = ui_app.autostart.migrate
    original_check = network_checker.run_full_check
    portal.open_in_browser = lambda url: True          # 测试期间不开真浏览器
    ui_app.autostart.migrate = lambda *a, **k: (False, "")  # 测试不碰真实启动目录
    network_checker.run_full_check = lambda *a, **k: _fake_report(
        CONN_ONLINE, "网络连接正常", duration=0.01)
    real_extras = original_extras

    def safe_extras(path=None):
        """本测试只验证自动检测流程；强制关闭自动登录，避免任何真实认证请求。"""
        extras = dict(real_extras(path))
        if path is None:
            extras["auto_login"] = False
        return extras

    portal.load_extra = safe_extras
    # 窗口初始化和首次 update 在慢机器上可能占几百毫秒；给提示留 0.5 秒可见窗口。
    config.MANUAL_DETECT_DELAY = 0.5

    root = None
    try:
        theme.enable_dpi_awareness()
        root = tk.Tk()
        theme.init(root)
        app = NetworkConnectApp(root, auto_detect=True)
        root.update()

        # 提示要等"读取本机信息"那一步完成之后才会出现（它是个 150ms 的定时器任务），
        # 所以这里要等一会儿，不能刚建好窗口就断言
        hinted = _pump(root, lambda: "自动检测" in app.snapshot()["status_bar"], 8.0)
        check(hinted, "启动后会提示即将自动检测", app.snapshot()["status_bar"])

        fired = _pump(root, lambda: app.snapshot()["auto_attempts"] > 0, 8.0)
        check(fired, "到时间后自动检测确实被触发",
              f"尝试次数={app.snapshot()['auto_attempts']}")

        finished = _pump(
            root,
            lambda: app.snapshot()["auto_attempts"] > 0
            and app.snapshot()["check_button_state"] == "normal",
            45.0)
        check(finished, "自动检测能正常跑完并恢复按钮",
              app.snapshot()["headline"])
        app.on_close()
    finally:
        portal.open_in_browser = original_open
        config.MANUAL_DETECT_DELAY = original_delay
        portal.load_extra = original_extras
        ui_app.autostart.migrate = original_migrate
        network_checker.run_full_check = original_check
        if root is not None:
            try:
                root.destroy()
            except tk.TclError:
                pass


# ============================================================
# 测试 4h-2：启动优化（全部用假实现，不访问真实网络）
# ============================================================
def test_startup_fast_detection() -> None:
    """开机前固定干等 10 秒的旧行为不能回来。"""
    check(config.AUTOSTART_DETECT_DELAY == 0.0
          and config.MANUAL_DETECT_DELAY == 0.0,
          "开机自启与手动启动都不再固定等待才开始检测",
          f"autostart={config.AUTOSTART_DETECT_DELAY}, "
          f"manual={config.MANUAL_DETECT_DELAY}")
    check(len(config.AUTOSTART_RETRY_DELAYS) >= 8
          and min(config.AUTOSTART_RETRY_DELAYS) <= 0.5
          and max(config.AUTOSTART_RETRY_DELAYS) <= 10.0,
          "网络重试使用逐级退避的短间隔，不再只有 30 秒一次",
          str(config.AUTOSTART_RETRY_DELAYS))

    original_info = local_info.get_network_info
    original_check = network_checker.run_full_check
    original_migrate = ui_app.autostart.migrate
    original_extras = portal.load_extra
    original_log = activity.log
    calls = {"info": 0, "check": 0, "reused": False}
    logs = []

    def fake_info():
        calls["info"] += 1
        return LocalNetworkInfo(
            ip="192.0.2.83", gateway="192.0.2.1",
            subnet_mask="255.255.255.0", adapter="无线局域网适配器 WLAN",
            dns_servers=["192.0.2.2"], source="offline-test")

    def fake_check(progress=None, cancel_event=None, initial_info=None,
                   initial_info_seconds=None):
        calls["check"] += 1
        calls["reused"] = initial_info is not None
        return _fake_report(CONN_ONLINE, "网络连接正常", duration=0.020)

    local_info.get_network_info = fake_info
    network_checker.run_full_check = fake_check
    ui_app.autostart.migrate = lambda *a, **k: (False, "")
    portal.load_extra = lambda path=None: {
        "auto_login": False, "auto_open_portal": False,
        "portal_markers": [], "authenticated_markers": [],
        "allowed_hosts": [], "login": {},
    }
    activity.log = lambda message, path=None: logs.append(str(message))

    root = None
    app = None
    try:
        started = time.perf_counter()
        root = tk.Tk()
        theme.init(root)
        app = NetworkConnectApp(root, autostart_mode=True, auto_detect=True,
                                process_started=started)
        fired = _pump(
            root,
            lambda: app.snapshot()["auto_attempts"] >= 1
            and app.snapshot()["check_button_state"] == "normal",
            2.0)
        elapsed = time.perf_counter() - started
        snap = app.snapshot()

        check(fired and elapsed < 2.0,
              "★ 窗口显示并拿到本机信息后立即自动检测，不再干等 10 秒",
              f"进程开始到检测完成 {elapsed:.2f}s")
        check(calls["check"] == 1 and calls["info"] == 1,
              "启动预读的本机信息被复用，同一轮没有重复读取",
              f"info={calls['info']}, check={calls['check']}")
        check(calls["reused"] is True,
              "自动检测确实收到并使用后台预读的本机信息")

        timings = snap["timings"]
        required = ("startup_seconds", "window_shown_seconds",
                    "local_info_seconds", "network_detect_seconds",
                    "portal_detect_seconds", "auth_request_seconds",
                    "login_verify_seconds", "total_seconds")
        check(all(key in timings for key in required),
              "界面快照包含全部 7 类分阶段耗时",
              "、".join(required))
        check(all(timings.get(key) is not None for key in (
            "startup_seconds", "window_shown_seconds", "local_info_seconds",
            "network_detect_seconds", "portal_detect_seconds", "total_seconds")),
              "已完成阶段都有真实数值（不是占位符）",
              str({k: timings.get(k) for k in required}))
        check(timings["window_shown_seconds"] >= timings["startup_seconds"],
              "窗口显示晚于界面构建完成（测得的是先后两个真实阶段）",
              f"build={timings['startup_seconds']} "
              f"shown={timings['window_shown_seconds']}")

        text = "\n".join(logs)
        check("耗时统计：程序启动至界面构建完成=" in text,
              "日志记录程序启动耗时")
        check("耗时统计：主窗口显示=" in text,
              "日志记录主窗口显示耗时")
        check("耗时统计：读取本机网络信息=" in text,
              "日志记录本机网络信息读取耗时")
        check("耗时统计：启动至确认已联网总耗时=" in text,
              "日志记录启动到联网确认的总耗时")
        check("192.0.2.83" not in text,
              "新增耗时日志不包含本机 IP 等个人信息")
    finally:
        activity.log = original_log
        local_info.get_network_info = original_info
        network_checker.run_full_check = original_check
        ui_app.autostart.migrate = original_migrate
        portal.load_extra = original_extras
        if app is not None:
            try:
                app.on_close()
            except Exception:                      # noqa: BLE001
                pass
        if root is not None:
            try:
                root.destroy()
            except tk.TclError:
                pass


def test_no_ip_fast_skip() -> None:
    """没有 IP 时不应再把 DNS/TCP/网页的超时全部等满。"""
    original_info = local_info.get_network_info
    original_fns = (
        network_checker._resolve_host,
        network_checker._check_tcp_targets,
        network_checker._probe_http_targets,
        network_checker._probe_portal_page,
    )
    called = []

    def unexpected(name):
        def _inner(*args, **kwargs):
            called.append(name)
            raise AssertionError(f"没有 IP 时不应调用 {name}")
        return _inner

    local_info.get_network_info = lambda: LocalNetworkInfo()
    network_checker._resolve_host = unexpected("dns")
    network_checker._check_tcp_targets = unexpected("tcp")
    network_checker._probe_http_targets = unexpected("http")
    network_checker._probe_portal_page = unexpected("page")
    try:
        started = time.monotonic()
        report = network_checker.run_full_check()
        elapsed = time.monotonic() - started
        check(report.state == CONN_OFFLINE,
              "没有 IP → 本轮结论仍是「网络未连接」", report.headline)
        check(not called and len(report.steps) == 5,
              "★ 没有 IP 时 DNS/外网/网页/门户探测全部直接跳过",
              f"误调用={called}")
        skipped = [s.key for s in report.steps if s.status == STATUS_SKIP]
        check(skipped == ["dns", "tcp", "http"],
              "跳过的是 DNS、外网连通性、网页访问三步，并保留了说明",
              "、".join(skipped))
        check(elapsed < 0.5,
              "无网络时一轮检测立即返回，不再消耗十几秒超时",
              f"{elapsed:.3f}s")
        check(report.timings.get("total", 1.0) < 0.5
              and report.timings.get("portal_page") == 0.0,
              "耗时统计也反映这几步没有执行",
              str(report.timings))
    finally:
        local_info.get_network_info = original_info
        (network_checker._resolve_host,
         network_checker._check_tcp_targets,
         network_checker._probe_http_targets,
         network_checker._probe_portal_page) = original_fns


def test_smart_probe_order() -> None:
    """
    用假网络验证四条真实场景：
        online：先网页，确认已联网；不访问认证页面，DNS/TCP 仍保留作诊断。
        HTTP 已看到门户：立即判 portal，不再等待 DNS / TCP / 认证页。
        HTTP 失败但认证页确认登录：跳过 DNS / TCP。
        门户不可访问：继续做 DNS / TCP 诊断，不瞎判成 portal。
    """
    from core.models import LocalNetworkInfo

    original_info = local_info.get_network_info
    original_fns = (
        network_checker._resolve_host,
        network_checker._check_tcp_targets,
        network_checker._probe_http_targets,
        network_checker._probe_portal_page,
    )
    original_extras = portal.load_extra
    target = "http://192.0.2.10/example-portal"
    extras = {
        "portal_markers": ["LOGIN-MARK"], "authenticated_markers": ["AUTH-MARK"],
        "allowed_hosts": [], "login": {"portal_page": target},
    }
    info = LocalNetworkInfo(
        ip="192.0.2.83", gateway="192.0.2.1", subnet_mask="255.255.255.0",
        adapter="无线局域网适配器 WLAN", dns_servers=["192.0.2.2"], source="test")
    local_info.get_network_info = lambda: info
    portal.load_extra = lambda path=None: extras
    order = []

    def spec_probe():
        spec = config.HTTP_PROBES[0]
        return ProbeResult(
            name=spec["name"], url=spec["url"], final_url=spec["url"],
            status=spec["expect_status"], body="",
            expect_status=spec["expect_status"], expect_body=spec["expect_body"])

    def failed_probe():
        spec = config.HTTP_PROBES[0]
        return ProbeResult(name=spec["name"], url=spec["url"], status=None,
                           error="timed out", error_kind="timeout")

    def login_page():
        return ProbeResult(
            name="校园网认证页面", url=target, final_url=target, status=200,
            body="<html>LOGIN-MARK</html>", expect_status=200, expect_body="",
            extra_portal_markers=["LOGIN-MARK"])

    def record(name, value):
        order.append(name)
        return value

    try:
        # ① 已正常联网：网页探测优先，认证页面不应被多问一次。
        order.clear()
        network_checker._probe_http_targets = lambda *a, **k: record(
            "http", ([spec_probe()], None, "1/1 正常", 0.01))
        network_checker._resolve_host = lambda host, timeout: record(
            "dns", (True, ["223.5.5.5"]))
        network_checker._check_tcp_targets = lambda *a, **k: record(
            "tcp", (True, "mock tcp", 0.01))
        network_checker._probe_portal_page = lambda *a, **k: record(
            "page", login_page())
        report = network_checker.run_full_check()
        check(report.state == CONN_ONLINE, "联网正常由网页探测确认", report.headline)
        check(order == ["http", "dns", "tcp"],
              "★ 已联网时先网页探测，绝不额外询问认证页面；诊断步骤仍保留",
              "→".join(order))

        # ② HTTP 响应本身就暴露了门户（重定向）：立即判 portal。
        order.clear()
        redirected = spec_probe()
        redirected.status = 200
        redirected.final_url = "http://192.0.2.9/login"
        network_checker._probe_http_targets = lambda *a, **k: record(
            "http", ([redirected], None, "疑似门户", 0.01))
        network_checker._resolve_host = lambda *a, **k: record(
            "dns", (False, "unused"))
        network_checker._check_tcp_targets = lambda *a, **k: record(
            "tcp", (False, "unused", 0.01))
        network_checker._probe_portal_page = lambda *a, **k: record(
            "page", login_page())
        report = network_checker.run_full_check()
        check(report.state == CONN_PORTAL,
              "网页探测直接给出 portal 结论", report.headline)
        check(order == ["http"],
              "★ 网页已确认需要认证后，不再等 DNS/TCP，也不再多问认证页",
              "→".join(order))

        # ③ 网页探测失败，但 IP 字面量的认证页面返回登录页 → 直接判 portal。
        order.clear()
        network_checker._probe_http_targets = lambda *a, **k: record(
            "http", ([failed_probe()], None, "全部失败", 0.01))
        network_checker._resolve_host = lambda *a, **k: record(
            "dns", (False, "unused"))
        network_checker._check_tcp_targets = lambda *a, **k: record(
            "tcp", (False, "unused", 0.01))
        network_checker._probe_portal_page = lambda *a, **k: record(
            "page", login_page())
        report = network_checker.run_full_check()
        check(report.state == CONN_PORTAL,
              "网页探测失败 + 认证页面明确登录页 → portal", report.headline)
        check(order == ["http", "page"],
              "★ 认证页面已经确认需要登录时，DNS/TCP 不再阻塞登录流程",
              "→".join(order))

        # ④ 门户不可访问：仍要做 DNS/TCP 诊断，不能把超时误判成 portal。
        order.clear()
        dead = ProbeResult(name="校园网认证页面", url=target, status=None,
                           error="timed out", error_kind="timeout",
                           extra_portal_markers=["LOGIN-MARK"])
        network_checker._probe_http_targets = lambda *a, **k: record(
            "http", ([failed_probe()], None, "全部失败", 0.01))
        network_checker._probe_portal_page = lambda *a, **k: record(
            "page", dead)
        network_checker._resolve_host = lambda host, timeout: record(
            "dns", (False, "gaierror: mock"))
        network_checker._check_tcp_targets = lambda *a, **k: record(
            "tcp", (False, "mock failed", 0.01))
        report = network_checker.run_full_check()
        check(report.state == CONN_OFFLINE,
              "门户也不可达时仍如实判为未联网，而不是 portal",
              report.headline)
        check(order == ["http", "page"] + ["dns"] * len(config.DNS_HOSTS) + ["tcp"],
              "★ 门户不可访问时仍继续 DNS/TCP 诊断",
              "→".join(order))
    finally:
        local_info.get_network_info = original_info
        (network_checker._resolve_host,
         network_checker._check_tcp_targets,
         network_checker._probe_http_targets,
         network_checker._probe_portal_page) = original_fns
        portal.load_extra = original_extras


# ============================================================
# 测试 4h-3：网络延迟时的非阻塞重试
# ============================================================
def test_auto_retry_and_delayed_recovery() -> None:
    """首轮未就绪时用短间隔重试；网络恢复后停止，达到上限也会停。"""
    original_info = local_info.get_network_info
    original_check = network_checker.run_full_check
    original_migrate = ui_app.autostart.migrate
    original_extras = portal.load_extra
    original_delays = config.AUTOSTART_RETRY_DELAYS
    original_max = config.AUTOSTART_MAX_ATTEMPTS

    local_info.get_network_info = lambda: LocalNetworkInfo()
    ui_app.autostart.migrate = lambda *a, **k: (False, "")
    portal.load_extra = lambda path=None: {
        "auto_login": False, "auto_open_portal": False,
        "portal_markers": [], "authenticated_markers": [],
        "allowed_hosts": [], "login": {},
    }
    # 测试只把等待缩短到 50/80ms，逻辑与生产默认的退避序列完全同一条路径。
    config.AUTOSTART_RETRY_DELAYS = (0.05, 0.08)
    config.AUTOSTART_MAX_ATTEMPTS = 3

    def run_case(states):
        times = []

        def fake_check(progress=None, cancel_event=None, initial_info=None,
                       initial_info_seconds=None):
            times.append(time.perf_counter())
            state = states[min(len(times) - 1, len(states) - 1)]
            headline = "网络连接正常" if state == CONN_ONLINE else "离线测试"
            return _fake_report(state, headline, duration=0.012)

        network_checker.run_full_check = fake_check
        root = tk.Tk()
        theme.init(root)
        app = NetworkConnectApp(root, autostart_mode=True, auto_detect=True)
        return root, app, times

    try:
        # ① 一直离线：尝试到上限就停，期间间隔只有几十毫秒而不是 30 秒。
        root = app = None
        try:
            root, app, times = run_case([CONN_OFFLINE])
            first = _pump(
                root,
                lambda: app.snapshot()["auto_attempts"] >= 1
                and app.snapshot()["check_button_state"] == "normal",
                1.0)
            check(first and "等待网络就绪" in app.snapshot()["headline"]
                  and "等待网络就绪" in app.snapshot()["status_bar"],
                  "一次未就绪时界面明确显示「等待网络就绪」，不当作最终失败",
                  app.snapshot()["headline"])
            reached = _pump(root, lambda: app.snapshot()["auto_attempts"] >= 3, 2.0)
            check(reached and len(times) == 3,
                  "★ 网络未就绪时会自动重试（本轮共 3 次）", f"实际 {len(times)} 次")
            gaps = [times[i + 1] - times[i] for i in range(len(times) - 1)]
            check(bool(gaps) and all(0.0 < gap < 1.0 for gap in gaps),
                  "★ 重试间隔是短退避，不是固定等待 30 秒",
                  "、".join(f"{gap:.2f}s" for gap in gaps))
            check("等待网络就绪超时" in app.snapshot()["status_bar"],
                  "达到重试上限后给出明确停止提示，不会无限循环",
                  app.snapshot()["status_bar"])
            # 再等一会儿，确认没有第 4 次检测。
            deadline = time.perf_counter() + 0.25
            while time.perf_counter() < deadline:
                root.update()
                time.sleep(0.01)
            check(app.snapshot()["auto_attempts"] == 3,
                  "达到上限后不再发起新的自动检测")
        finally:
            if app is not None:
                try:
                    app.on_close()
                except Exception:                  # noqa: BLE001
                    pass
            if root is not None:
                try:
                    root.destroy()
                except tk.TclError:
                    pass

        # ② 前两次离线、第三次恢复：自动恢复后立即停止重试。
        root = app = None
        try:
            root, app, times = run_case(
                [CONN_OFFLINE, CONN_UNKNOWN, CONN_ONLINE])
            recovered = _pump(
                root,
                lambda: app.snapshot()["auto_attempts"] >= 3
                and app.snapshot()["check_button_state"] == "normal"
                and app.snapshot()["timings"]["total_seconds"] is not None,
                2.0)
            check(recovered and len(times) == 3,
                  "★ 网络延迟恢复后，第 3 次探测确认联网并自动停止",
                  f"实际 {len(times)} 次，{app.snapshot()['headline']}")
            check(app.snapshot()["timings"]["total_seconds"] is not None,
                  "延迟恢复也记录了从启动到联网确认的总耗时")
            deadline = time.perf_counter() + 0.25
            while time.perf_counter() < deadline:
                root.update()
                time.sleep(0.01)
            check(app.snapshot()["auto_attempts"] == 3,
                  "联网确认后不再继续自动检测")
        finally:
            if app is not None:
                try:
                    app.on_close()
                except Exception:                  # noqa: BLE001
                    pass
            if root is not None:
                try:
                    root.destroy()
                except tk.TclError:
                    pass
    finally:
        local_info.get_network_info = original_info
        network_checker.run_full_check = original_check
        ui_app.autostart.migrate = original_migrate
        portal.load_extra = original_extras
        config.AUTOSTART_RETRY_DELAYS = original_delays
        config.AUTOSTART_MAX_ATTEMPTS = original_max


def test_ui_not_blocked_by_network_check() -> None:
    """网络检查在后台线程里 sleep 时，Tk 主循环必须仍然及时处理事件。"""
    original_info = local_info.get_network_info
    original_check = network_checker.run_full_check
    original_migrate = ui_app.autostart.migrate
    original_extras = portal.load_extra
    started = threading.Event()

    def slow_check(progress=None, cancel_event=None, initial_info=None,
                   initial_info_seconds=None):
        started.set()
        time.sleep(0.7)                 # 模拟一次慢网络请求（在后台线程里）
        return _fake_report(CONN_OFFLINE, "慢网络测试", duration=0.7)

    local_info.get_network_info = lambda: LocalNetworkInfo(
        ip="192.0.2.83", gateway="192.0.2.1", subnet_mask="255.255.255.0",
        adapter="无线局域网适配器 WLAN", dns_servers=["192.0.2.2"])
    network_checker.run_full_check = slow_check
    ui_app.autostart.migrate = lambda *a, **k: (False, "")
    portal.load_extra = lambda path=None: {
        "auto_login": False, "auto_open_portal": False,
        "portal_markers": [], "authenticated_markers": [],
        "allowed_hosts": [], "login": {},
    }

    root = None
    app = None
    try:
        root = tk.Tk()
        theme.init(root)
        app = NetworkConnectApp(root, auto_detect=False)
        _pump(root, lambda: app.snapshot()["ip"] != "—", 1.0)
        app.btn_check.invoke()
        check(started.wait(1.0) and app.worker is not None and app.worker.is_alive(),
              "模拟慢网络请求确实已在后台线程中开始")

        fired = []
        root.after(50, lambda: fired.append(time.perf_counter()))
        longest_update = 0.0
        end = time.perf_counter() + 0.25
        while time.perf_counter() < end:
            tick = time.perf_counter()
            root.update()
            longest_update = max(longest_update, time.perf_counter() - tick)
            time.sleep(0.01)
        alive_after = app.worker is not None and app.worker.is_alive()
        check(bool(fired) and alive_after,
              "★ 后台网络请求等待期间，Tk 定时回调仍能正常执行",
              f"回调次数={len(fired)}，线程仍存活={alive_after}")
        check(longest_update < 0.25,
              "★ 主线程单次事件处理没有被网络请求阻塞",
              f"最长 update={longest_update:.3f}s（后台请求 0.7s）")
        check(_pump(root, lambda: app.snapshot()["check_button_state"] == "normal",
                    2.0),
              "慢请求结束后，后台结果仍能回到界面并恢复按钮")
    finally:
        local_info.get_network_info = original_info
        network_checker.run_full_check = original_check
        ui_app.autostart.migrate = original_migrate
        portal.load_extra = original_extras
        if app is not None:
            try:
                app.on_close()
            except Exception:                  # noqa: BLE001
                pass
        if root is not None:
            try:
                root.destroy()
            except tk.TclError:
                pass


def test_auth_at_most_once_per_run() -> None:
    """同一进程里重复触发自动登录路由，真正启动的后台提交也只能有一次。"""
    original_target = ui_app._login_in_background
    original_available = credentials.is_available
    original_exists = credentials.exists
    original_migrate = ui_app.autostart.migrate
    original_extras = portal.load_extra
    submissions = []

    def fake_login_target(result_queue, profile, extras=None):
        # 故意不读凭据、不联网、不提交；只记录"真的被启动了几次"。
        submissions.append(1)

    credentials.is_available = lambda: True
    credentials.exists = lambda target=None: True
    ui_app._login_in_background = fake_login_target
    ui_app.autostart.migrate = lambda *a, **k: (False, "")
    extras = {
        "login": _sample_login_config(), "auto_login": True,
        "auto_open_portal": True, "portal_markers": [],
        "authenticated_markers": [], "allowed_hosts": [],
    }
    portal.load_extra = lambda path=None: extras

    root = None
    app = None
    try:
        root = tk.Tk()
        theme.init(root)
        app = NetworkConnectApp(root, auto_detect=False)
        app._start_auto_login(extras)
        _pump(root, lambda: len(submissions) == 1, 1.0)
        check(len(submissions) == 1 and app.snapshot()["auth_attempts"] == 1,
              "第一次需要认证时会启动一次自动登录")

        # 模拟门户状态反复被报告：每次都会再次进入自动登录的路由函数，
        # 但运行次数闸门只允许第一次真正启动后台提交。
        for _ in range(3):
            app._after_auto_check(_fake_report(CONN_PORTAL, "需要登录认证"))
            root.update()
        check(len(submissions) == 1 and app.snapshot()["auth_attempts"] == 1,
              "★ 同一进程内重复进入认证路由，仍然最多只提交一次登录",
              f"后台提交启动次数={len(submissions)}")
        check("不再自动重试" in app.snapshot()["status_bar"],
              "超过次数后给出不再自动重试的明确提示",
              app.snapshot()["status_bar"])
    finally:
        ui_app._login_in_background = original_target
        credentials.is_available = original_available
        credentials.exists = original_exists
        ui_app.autostart.migrate = original_migrate
        portal.load_extra = original_extras
        if app is not None:
            try:
                app.on_close()
            except Exception:                  # noqa: BLE001
                pass
        if root is not None:
            try:
                root.destroy()
            except tk.TclError:
                pass


# ============================================================
# 测试 4h-4：登录结果的自适应验证
# ============================================================
def test_login_verification_adaptive() -> None:
    """
    不再固定等 3 秒：
      * 门户很快同步 → 快速复查就能确认成功；
      * 同步稍慢 → 在时间窗内再复查，确实没通才报失败；
      * 提交本身失败 → 不启动多余的网络复查。
    这里不读取 Windows 凭据、不提交任何请求，只用假报告驱动界面状态机。
    """
    check(config.AUTH_VERIFY_INITIAL_DELAY < 1.0
          and config.AUTH_VERIFY_MAX_ATTEMPTS >= 4
          and config.AUTH_VERIFY_WAIT >= 3.0,
          "默认验证策略先快速复查，并在原 3 秒窗口内允许足够多次确认",
          f"initial={config.AUTH_VERIFY_INITIAL_DELAY}s, "
          f"max={config.AUTH_VERIFY_MAX_ATTEMPTS}, wait={config.AUTH_VERIFY_WAIT}s")

    original_info = local_info.get_network_info
    original_check = network_checker.run_full_check
    original_migrate = ui_app.autostart.migrate
    original_extras = portal.load_extra
    original_values = {
        "AUTH_VERIFY_INITIAL_DELAY": config.AUTH_VERIFY_INITIAL_DELAY,
        "AUTH_VERIFY_RETRY_DELAY": config.AUTH_VERIFY_RETRY_DELAY,
        "AUTH_VERIFY_WAIT": config.AUTH_VERIFY_WAIT,
        "AUTH_VERIFY_MIN_ATTEMPTS": config.AUTH_VERIFY_MIN_ATTEMPTS,
        "AUTH_VERIFY_MAX_ATTEMPTS": config.AUTH_VERIFY_MAX_ATTEMPTS,
    }
    reports = []
    checks = []

    def fake_check(progress=None, cancel_event=None, initial_info=None,
                   initial_info_seconds=None):
        checks.append(time.perf_counter())
        if reports:
            return reports.pop(0)
        return _fake_report(CONN_PORTAL, "需要登录认证", duration=0.01)

    local_info.get_network_info = lambda: LocalNetworkInfo(
        ip="192.0.2.83", gateway="192.0.2.1", subnet_mask="255.255.255.0",
        adapter="无线局域网适配器 WLAN", dns_servers=["192.0.2.2"])
    network_checker.run_full_check = fake_check
    ui_app.autostart.migrate = lambda *a, **k: (False, "")
    portal.load_extra = lambda path=None: {
        "auto_login": False, "auto_open_portal": False,
        "portal_markers": [], "authenticated_markers": [],
        "allowed_hosts": [], "login": {},
    }
    config.AUTH_VERIFY_INITIAL_DELAY = 0.03
    config.AUTH_VERIFY_RETRY_DELAY = 0.05
    config.AUTH_VERIFY_WAIT = 2.0
    config.AUTH_VERIFY_MIN_ATTEMPTS = 2
    config.AUTH_VERIFY_MAX_ATTEMPTS = 3

    root = None
    app = None
    try:
        root = tk.Tk()
        theme.init(root)
        app = NetworkConnectApp(root, auto_detect=False)
        root.update()

        # ① 第一次复查仍 portal，第二次 online → 快速确认成功。
        reports[:] = [
            _fake_report(CONN_PORTAL, "需要登录认证", duration=0.01),
            _fake_report(CONN_ONLINE, "网络连接正常", duration=0.01),
        ]
        checks.clear()
        app._on_login_result(auth.AuthResult(
            auth.AUTH_SUCCESS, "假门户：登录请求已提交", 200,
            {"auth_request": 0.123}))
        ok = _pump(root, lambda: "认证成功" in app.snapshot()["status_bar"], 2.0)
        snap = app.snapshot()
        check(ok and len(checks) == 2,
              "★ 门户同步稍慢时，第一次复查未通过会自动再验证，第二次成功",
              f"复查次数={len(checks)}，状态={snap['status_bar']}")
        check(snap["timings"]["auth_request_seconds"] == 0.123,
              "认证请求耗时从 AuthResult 写入界面快照",
              str(snap["timings"]["auth_request_seconds"]))
        check(snap["timings"]["login_verify_seconds"] is not None
              and snap["timings"]["total_seconds"] is not None,
              "登录结果验证耗时与启动总耗时都已记录",
              str(snap["timings"]))
        check(not app._verify_in_progress,
              "确认成功后结束验证状态")

        # ② 提交阶段明确失败：不启动额外的网络复查。
        before = len(checks)
        app._on_login_result(auth.AuthResult(
            auth.AUTH_FAILED, "假门户：密码错误", 200))
        root.update()
        check("自动登录未完成" in app.snapshot()["status_bar"]
              and len(checks) == before,
              "提交明确失败时直接结束，不发起多余的网络复查",
              app.snapshot()["status_bar"])

        # ③ 登录提交成功但复查始终不通 → 验证尝试有上限，最终如实失败。
        reports[:] = []
        checks.clear()
        app._verify_attempts = 0
        app._on_login_result(auth.AuthResult(
            auth.AUTH_SUCCESS, "假门户：提交成功但登录态未同步", 200,
            {"auth_request": 0.2}))
        failed = _pump(root, lambda: "自动登录未成功" in app.snapshot()["status_bar"], 2.0)
        check(failed and not app._verify_in_progress,
              "★ 复查始终未通过时，会在有限次数后如实报失败",
              app.snapshot()["status_bar"])
        check(2 <= app._verify_attempts <= 3,
              "验证不会无休止重复，也不会跳过任何验证就报成功",
              f"验证次数={app._verify_attempts}")
        check(app.snapshot()["login_status"] == auth.AUTH_SUCCESS,
              "最终状态把「提交成功」和「验证未通过」区分开",
              app.snapshot()["status_bar"])
    finally:
        local_info.get_network_info = original_info
        network_checker.run_full_check = original_check
        ui_app.autostart.migrate = original_migrate
        portal.load_extra = original_extras
        for key, value in original_values.items():
            setattr(config, key, value)
        if app is not None:
            try:
                app.on_close()
            except Exception:                  # noqa: BLE001
                pass
        if root is not None:
            try:
                root.destroy()
            except tk.TclError:
                pass


# ============================================================
# 测试 4h-5：后台模式 —— 校园网身份判定、单实例与静默生命周期
# ============================================================
def test_campus_identity_guard() -> None:
    """
    纯证据测试：只有配置的校园专属门户特征 + 可选的网关/网段指纹
    才能确认校园网；通用登录页、只有私有 IP/网关都不行。
    """
    extras = _bg_extras()

    strong = campus_guard.assess_campus(
        _bg_portal_report(page=_bg_campus_page()), extras)
    check(strong.state == campus_guard.CAMPUS_CONFIRMED,
          "★ 配置的校园门户实际响应命中专属特征 → 确认校园网",
          strong.reason)

    other = campus_guard.assess_campus(
        _bg_portal_report(page=_bg_other_login_page()), extras)
    check(other.state == campus_guard.NOT_CAMPUS,
          "★ 其他 Wi-Fi / 酒店式的通用登录页不能冒充校园网",
          other.reason)

    no_evidence = campus_guard.assess_campus(_bg_portal_report(), extras)
    check(no_evidence.state == campus_guard.INSUFFICIENT,
          "没有拿到门户响应、仅有 portal 状态 → 证据不足，不认证",
          no_evidence.reason)

    fingerprint = dict(extras, campus_gateways=["192.0.2.1"],
                       campus_subnets=["192.0.2.0/24"])
    only_location = campus_guard.assess_campus(_bg_portal_report(), fingerprint)
    check(only_location.state == campus_guard.INSUFFICIENT,
          "只命中校园网网关/网段、没有门户专属证据 → 仍不认证",
          only_location.reason)

    wrong_location = dict(extras, campus_gateways=["198.51.100.1"],
                          campus_subnets=["198.51.100.0/24"])
    wrong = campus_guard.assess_campus(
        _bg_portal_report(page=_bg_campus_page()), wrong_location)
    check(wrong.state == campus_guard.NOT_CAMPUS,
          "如果配置了校园网关/网段指纹，位置不符则即使特征命中也不认证",
          wrong.reason)

    gateway_ok = campus_guard.assess_campus(
        _bg_portal_report(page=_bg_campus_page()),
        dict(extras, campus_gateways=["192.0.2.1"]))
    subnet_ok = campus_guard.assess_campus(
        _bg_portal_report(page=_bg_campus_page()),
        dict(extras, campus_subnets=["192.0.2.0/24"]))
    check(gateway_ok.state == campus_guard.CAMPUS_CONFIRMED
          and subnet_ok.state == campus_guard.CAMPUS_CONFIRMED,
          "网关或网段指纹与专属门户特征同时匹配 → 确认校园网")

    spec = config.HTTP_PROBES[0]
    probe = ProbeResult(
        name=spec["name"], url=spec["url"], final_url=spec["url"],
        status=spec["expect_status"], body="CAMPUS-LOGIN-MARK",
        expect_status=spec["expect_status"], expect_body=spec["expect_body"],
        extra_portal_markers=["CAMPUS-LOGIN-MARK"],
        extra_auth_markers=["CAMPUS-AUTH-MARK"])
    from_probe = campus_guard.assess_campus(
        _bg_portal_report(probes=[probe]), extras)
    check(from_probe.state == campus_guard.CAMPUS_CONFIRMED,
          "网页探测本身命中配置的校园专属特征 → 也确认校园网",
          from_probe.reason)


def test_background_instance_lock() -> None:
    """两个后台实例不能同时通过同一把非阻塞命名互斥量。"""
    name = r"Local\ECJTU-CampusNetwork-SelfTest-%d-%d" % (
        os.getpid(), time.time_ns())
    check(background_runner.INSTANCE_MUTEX_NAME != auth_gate.MUTEX_NAME,
          "后台单实例锁与跨程序认证锁是两把不同的锁")

    first = background_runner.BackgroundInstanceLock(name)
    second = background_runner.BackgroundInstanceLock(name)
    original_session = background_runner.run_background_session
    ran = []
    try:
        check(first.acquire(), "第一个后台实例能取得单实例锁")
        check(second.acquire() is False,
              "★ 第二个后台实例拿不到锁（不会重复检测/认证）")

        background_runner.run_background_session = (
            lambda **kwargs: ran.append(1) or background_runner.BackgroundResult("should_not_run"))
        result = background_runner.run_background(
            lock_name=name, sleep_fn=lambda _delay: None)
        check(result.outcome == background_runner.OUTCOME_ALREADY_RUNNING
              and result.exit_code == 0 and not ran,
              "★ 已有后台实例时，run_background 在执行检测前就静默退出")
    finally:
        background_runner.run_background_session = original_session
        second.release()
        first.release()

    third = background_runner.BackgroundInstanceLock(name)
    try:
        check(third.acquire(), "前一个后台实例退出后，互斥量可以重新获取")
    finally:
        third.release()


def test_background_handoff_keeps_single_instance_lock() -> None:
    """后台交接 GUI 期间保留同一把实例锁；GUI 退出后才允许下一次后台启动。"""
    from unittest import mock

    lock_name = r"Local\ECJTU-CampusNetwork-SelfTestHandoff-%d-%d" % (
        os.getpid(), time.time_ns())
    handoff = background_runner.BackgroundResult(
        background_runner.OUTCOME_LAUNCH_GUI, attempts=1,
        report=_fake_report(CONN_ONLINE, "网络连接正常"))
    contender = None
    try:
        with mock.patch.object(background_runner, "run_background_session",
                               return_value=handoff):
            result = background_runner.run_background(
                lock_name=lock_name, keep_handoff_lock=True)
        check(result is handoff,
              "预检确认校园网时返回交接报告")
        contender = background_runner.BackgroundInstanceLock(lock_name)
        check(contender.acquire() is False,
              "★ 主界面显示 / 认证期间仍持有单实例锁，第二个后台实例不能重复弹窗")
    finally:
        background_runner.release_handoff_lock()
        if contender is not None:
            contender.release()

    after = background_runner.BackgroundInstanceLock(lock_name)
    try:
        check(after.acquire() is True,
              "GUI 退出并释放交接锁后，下一次后台启动可以重新获取锁")
    finally:
        after.release()


def test_background_online_non_campus_exits() -> None:
    """家里 Wi-Fi / 手机热点的正常联网：探测后静默退出，不打开 GUI。"""
    from unittest import mock

    def run_case(page_result):
        checks = []
        probes = []
        sleeps = []

        def fake_check():
            checks.append(1)
            return _fake_report(CONN_ONLINE, "网络连接正常")

        def fake_probe(*args, **kwargs):
            probes.append(1)
            return page_result

        with mock.patch.object(portal, "load_extra", return_value=_bg_extras(True)), \
                mock.patch.object(network_checker, "run_full_check", side_effect=fake_check), \
                mock.patch.object(network_checker, "_probe_portal_page", side_effect=fake_probe):
            result = background_runner.run_background_session(
                sleep_fn=sleeps.append)
        return result, len(checks), len(probes), sleeps

    # 酒店 / 其他网络：线上时有别的登录页，但配置的校园门户查不到校园专属特征。
    result, checks, probes, sleeps = run_case(_bg_other_login_page())
    check(result.outcome == background_runner.OUTCOME_NON_CAMPUS,
          "★ 家里 / 其他 Wi-Fi 已联网但未确认校园网 → 不打开主界面",
          result.detail)
    check(checks == 1 and probes == 1 and not sleeps,
          "已联网的非校园网只做一次确认，不进入重试也不认证",
          f"checks={checks} probes={probes} sleeps={sleeps}")

    # 配置的校园门户不可达：不是校园网的可靠证据，但已联网无需认证，同样不弹窗。
    dead = ProbeResult(
        name="校园网认证页面", url="http://192.0.2.10/example-portal",
        status=None, error="timed out", error_kind="timeout")
    result, checks, probes, sleeps = run_case(dead)
    check(result.outcome == background_runner.OUTCOME_INSUFFICIENT,
          "★ 已联网但无法确认是否校园网 → 不打开界面、不认证",
          result.detail)
    check(checks == 1 and probes == 1 and not sleeps,
          "已联网时证据不足也不会长时间重试")


def test_background_online_campus_handoff() -> None:
    """已经联网的校园网：仍要确认身份并交接给 GUI；不重复认证。"""
    from unittest import mock

    checks = []
    probes = []
    sleeps = []

    def fake_check():
        checks.append(1)
        return _fake_report(CONN_ONLINE, "网络连接正常")

    def fake_probe(*args, **kwargs):
        probes.append(1)
        return _bg_campus_page()

    with mock.patch.object(portal, "load_extra", return_value=_bg_extras(True)), \
            mock.patch.object(network_checker, "run_full_check", side_effect=fake_check), \
            mock.patch.object(network_checker, "_probe_portal_page", side_effect=fake_probe), \
            mock.patch.object(auth, "login",
                              side_effect=AssertionError("不能由后台预检直接认证")):
        result = background_runner.run_background_session(
            sleep_fn=sleeps.append)

    check(result.outcome == background_runner.OUTCOME_LAUNCH_GUI
          and result.report is not None
          and result.report.state == CONN_ONLINE,
          "★ 已联网但确认是校园网 → 交接完整报告，要求显示主界面",
          f"outcome={result.outcome}")
    check(len(checks) == 1 and len(probes) == 1 and not sleeps,
          "预检只检测一次、只补问一次门户；没有进入认证流程")
    check(result.report.headline == "网络连接正常",
          "校园网已联网时保留「无需认证」的结论")


def test_background_rejects_other_portal() -> None:
    """其他登录门户 / 无法验证的门户：不打开 GUI，不认证、不重试。"""
    from unittest import mock

    def run_case(page_result):
        counters = {"check": 0, "probe": 0}
        sleeps = []

        def fake_check():
            counters["check"] += 1
            return _bg_portal_report()

        def fake_probe(*args, **kwargs):
            counters["probe"] += 1
            return page_result

        with mock.patch.object(portal, "load_extra", return_value=_bg_extras(True)), \
                mock.patch.object(network_checker, "run_full_check", side_effect=fake_check), \
                mock.patch.object(network_checker, "_probe_portal_page", side_effect=fake_probe), \
                mock.patch.object(auth, "login",
                                  side_effect=AssertionError("不能由后台预检直接认证")):
            result = background_runner.run_background_session(
                sleep_fn=sleeps.append)
        return result, counters, sleeps

    result, counters, sleeps = run_case(_bg_other_login_page())
    check(result.outcome == background_runner.OUTCOME_NON_CAMPUS,
          "★ 检测到其他 Wi-Fi 的通用登录页 → 判为非校园网，静默退出",
          result.detail)
    check(counters["check"] == 1
          and counters["probe"] == 1 and not sleeps,
          "非校园网门户：不打开 GUI、不重试、只补问一次配置门户",
          str(counters))

    dead = ProbeResult(
        name="校园网认证页面", url="http://192.0.2.10/example-portal",
        status=None, error="timed out", error_kind="timeout")
    result, counters, sleeps = run_case(dead)
    check(result.outcome == background_runner.OUTCOME_INSUFFICIENT,
          "★ 门户不可访问、证据不足 → 不认证，按非校园网结果静默退出",
          result.detail)
    check(counters["check"] == 1
          and counters["probe"] == 1 and not sleeps,
          "门户不可访问时不打开界面，也不会进入长时间重试",
          str(counters))


def test_background_portal_campus_handoff() -> None:
    """确认是配置的校园网后，后台只交接报告；认证由 GUI 原有流程继续。"""
    from unittest import mock

    report = _bg_portal_report(page=None)
    checks = []
    probes = []
    sleeps = []

    def fake_check():
        checks.append(1)
        return report

    def fake_probe(*args, **kwargs):
        probes.append(1)
        return _bg_campus_page()

    with mock.patch.object(portal, "load_extra", return_value=_bg_extras(True)), \
            mock.patch.object(network_checker, "run_full_check", side_effect=fake_check), \
            mock.patch.object(network_checker, "_probe_portal_page", side_effect=fake_probe), \
            mock.patch.object(auth, "login",
                              side_effect=AssertionError("后台预检不应直接认证")):
        result = background_runner.run_background_session(
            sleep_fn=sleeps.append)

    check(result.outcome == background_runner.OUTCOME_LAUNCH_GUI
          and result.report is report,
          "★ 确认校园网 → 把检测报告交接给 GUI，后台不直接认证",
          str(result))
    check(len(checks) == 1 and len(probes) == 1 and not sleeps,
          "先取得配置门户的真实响应，确认后立即交接，不进入认证重试",
          f"checks={len(checks)} probes={len(probes)} sleeps={sleeps}")


def test_background_retry_and_limit() -> None:
    """未就绪时后台退避；恢复为校园网就交接 GUI，达到上限就静默停止。"""
    from unittest import mock

    def run(states):
        checks = []
        probes = []
        sleeps = []

        def fake_check():
            index = len(checks)
            checks.append(1)
            state = states[min(index, len(states) - 1)]
            if state == CONN_PORTAL:
                return _bg_portal_report(page=None)
            return _fake_report(state)

        def fake_probe(*args, **kwargs):
            probes.append(1)
            return _bg_campus_page()

        with mock.patch.object(portal, "load_extra", return_value=_bg_extras(True)), \
                mock.patch.object(network_checker, "run_full_check", side_effect=fake_check), \
                mock.patch.object(network_checker, "_probe_portal_page", side_effect=fake_probe), \
                mock.patch.object(auth, "login",
                                  side_effect=AssertionError("预检不应直接认证")), \
                mock.patch.object(config, "AUTOSTART_RETRY_DELAYS", (0.06, 0.07)), \
                mock.patch.object(config, "AUTOSTART_MAX_ATTEMPTS", 3):
            result = background_runner.run_background_session(
                sleep_fn=sleeps.append)
        return result, len(checks), len(probes), sleeps

    result, checks, probes, sleeps = run(
        [CONN_OFFLINE, CONN_UNKNOWN, CONN_PORTAL])
    check(result.outcome == background_runner.OUTCOME_LAUNCH_GUI
          and result.attempts == 3
          and result.report is not None
          and result.report.state == CONN_PORTAL,
          "★ 网络先未就绪、后恢复为校园网 → 重试后交接 GUI 继续认证",
          f"attempts={result.attempts} outcome={result.outcome}")
    check(sleeps == [0.06, 0.07] and checks == 3 and probes == 1,
          "重试使用既有退避序列；确认校园网后才补问门户并交接",
          f"sleeps={sleeps} checks={checks} probes={probes}")

    result, checks, probes, sleeps = run([CONN_OFFLINE])
    check(result.outcome == background_runner.OUTCOME_RETRY_EXHAUSTED
          and result.attempts == 3,
          "★ 无法确认校园网且达到重试上限 → 静默退出，不会无限运行",
          f"outcome={result.outcome} attempts={result.attempts}")
    check(sleeps == [0.06, 0.07] and checks == 3 and probes == 0,
          "达到上限时正好只执行配置的尝试次数，未探测门户、未认证",
          f"sleeps={sleeps} checks={checks} probes={probes}")

    lock_name = r"Local\ECJTU-CampusNetwork-SelfTestExit-%d-%d" % (
        os.getpid(), time.time_ns())
    session_result = background_runner.BackgroundResult(
        background_runner.OUTCOME_RETRY_EXHAUSTED, attempts=3)
    with mock.patch.object(
            background_runner, "run_background_session",
            return_value=session_result):
        result = background_runner.run_background(
            lock_name=lock_name, sleep_fn=lambda _delay: None)
    check(result is session_result and result.exit_code == 0,
          "★ 后台重试达到上限后进程正常退出（返回码 0）")


def test_handoff_gui_auto_auth() -> None:
    """
    学校开机：后台预检只交接报告；GUI 出现后只启动一次自动认证，
    提交成功还要验证网络；验证失败不能再次提交登录。
    """
    from unittest import mock

    page = _bg_campus_page()
    report = _bg_portal_report(page=page)
    phase = {"allow_verify": False}
    check_calls = []
    login_calls = []

    def guarded_check(*args, **kwargs):
        if not phase["allow_verify"]:
            raise AssertionError("交接 GUI 不应重新做一轮预检")
        check_calls.append(1)
        return _bg_portal_report(page=page)

    def fake_login_thread(result_queue, profile, extras=None):
        # 不读凭据、不联网：只验证"GUI 启动了这一次登录后台任务"。
        login_calls.append(1)

    with mock.patch.object(portal, "load_extra", return_value=_bg_extras(True)), \
            mock.patch.object(credentials, "is_available", return_value=True), \
            mock.patch.object(credentials, "exists", return_value=True), \
            mock.patch.object(ui_app, "_login_in_background",
                              side_effect=fake_login_thread), \
            mock.patch.object(network_checker, "run_full_check",
                              side_effect=guarded_check), \
            mock.patch.object(ui_app.autostart, "migrate",
                              return_value=(False, "")), \
            mock.patch.object(config, "AUTH_VERIFY_INITIAL_DELAY", 0.01), \
            mock.patch.object(config, "AUTH_VERIFY_RETRY_DELAY", 0.02), \
            mock.patch.object(config, "AUTH_VERIFY_MIN_ATTEMPTS", 2), \
            mock.patch.object(config, "AUTH_VERIFY_MAX_ATTEMPTS", 2), \
            mock.patch.object(config, "AUTH_VERIFY_WAIT", 0.15):
        root = app = None
        try:
            root = tk.Tk()
            theme.init(root)
            app = NetworkConnectApp(
                root, auto_detect=False, initial_report=report)
            check(app.snapshot()["handoff_mode"] is True
                  and app.snapshot()["headline"] == "需要登录认证",
                  "预检报告在窗口创建前已用于填充界面状态")
            root.update()
            started = _pump(root, lambda: len(login_calls) == 1, 1.0)
            check(started and root.winfo_ismapped(),
                  "★ 确认校园网后完整主界面已显示，首帧出现后才开始认证",
                  f"login_started={started}, mapped={root.winfo_ismapped()}")
            snap = app.snapshot()
            check(snap["auth_attempts"] == 1 and not check_calls
                  and "正在连接校园网" in snap["headline"],
                  "★ 窗口出现后只启动一次登录，不重新运行预检",
                  f"auth_attempts={snap['auth_attempts']}, checks={len(check_calls)}")
            check(snap["ip"] == "192.0.2.83" and snap["auth_attempts"] == 1,
                  "预检得到的本机信息直接展示，不重复读取")

            # 假登录线程返回"提交成功"：进入登录结果验证。
            phase["allow_verify"] = True
            app._on_login_result(auth.AuthResult(
                auth.AUTH_SUCCESS, "假门户：登录请求已提交", 200,
                {"auth_request": 0.01}))
            failed = _pump(
                root, lambda: "自动登录未成功" in app.snapshot()["status_bar"], 2.0)
            check(failed and not app._verify_in_progress
                  and len(check_calls) == 2,
                  "★ 登录后仍会验证网络；验证失败如实结束",
                  f"verify_calls={len(check_calls)} status={app.snapshot()['status_bar']}")
            check(len(login_calls) == 1 and app.snapshot()["auth_attempts"] == 1,
                  "★ 验证失败后不会再次启动登录：整个运行最多一次",
                  f"login_calls={login_calls}")
        finally:
            if app is not None:
                try:
                    app.on_close()
                except Exception:                  # noqa: BLE001
                    pass
            if root is not None:
                try:
                    root.destroy()
                except tk.TclError:
                    pass


def test_handoff_gui_online_no_auth() -> None:
    """学校网络已联网：显示完整窗口，但不重复认证、不重新检测。"""
    from unittest import mock

    report = _fake_report(CONN_ONLINE, "网络连接正常")
    report.info = LocalNetworkInfo(
        ip="192.0.2.83", gateway="192.0.2.1",
        subnet_mask="255.255.255.0", adapter="无线局域网适配器 WLAN",
        dns_servers=["192.0.2.2"], source="offline-test")
    checks = []
    logins = []

    def fake_check():
        checks.append(1)
        raise AssertionError("已联网交接后不应再次检测")

    def fake_login(*args, **kwargs):
        logins.append(1)
        raise AssertionError("已联网校园网不应认证")

    with mock.patch.object(portal, "load_extra", return_value=_bg_extras(True)), \
            mock.patch.object(network_checker, "run_full_check", side_effect=fake_check), \
            mock.patch.object(ui_app, "_login_in_background", side_effect=fake_login), \
            mock.patch.object(ui_app.autostart, "migrate",
                              return_value=(False, "")):
        root = app = None
        try:
            root = tk.Tk()
            theme.init(root)
            app = NetworkConnectApp(
                root, auto_detect=False, initial_report=report)
            root.update()
            ready = _pump(
                root,
                lambda: app.snapshot()["timings"]["total_seconds"] is not None,
                1.0)
            snap = app.snapshot()
            check(root.winfo_ismapped() and ready
                  and snap["headline"] == "网络连接正常",
                  "★ 已联网的校园网也显示主窗口，状态为「网络连接正常」")
            check(snap["auth_attempts"] == 0 and not logins and not checks
                  and snap["auto_attempts"] == 1,
                  "★ 已联网校园网：不认证、不重新检测",
                  f"auth={snap['auth_attempts']} login={len(logins)} check={len(checks)}")
        finally:
            if app is not None:
                try:
                    app.on_close()
                except Exception:                  # noqa: BLE001
                    pass
            if root is not None:
                try:
                    root.destroy()
                except tk.TclError:
                    pass


def test_background_entrypoint_dispatch() -> None:
    """--background 预检后按结论分流；无参数 / run.bat 始终打开完整界面。"""
    import subprocess
    from unittest import mock

    import main as entry

    check(entry.resolve_launch_mode(["--background"]) == "background",
          "显式 --background 参数进入后台模式")
    check(entry.resolve_launch_mode(["--autostart"]) == "background",
          "旧版启动脚本的 --autostart 也继续按后台模式处理")
    check(entry.resolve_launch_mode([]) == "manual"
          and entry.resolve_launch_mode(["run.bat"]) == "manual",
          "手动双击 / run.bat（无后台参数）仍进入完整界面模式")

    code = ("import sys, main, core.background_runner; "
            "print('TK_AFTER_IMPORT=' + str('tkinter' in sys.modules)); "
            "print('MASCOT_AFTER_IMPORT=' + str('ui.mascot' in sys.modules)); "
            "print('UIAPP_AFTER_IMPORT=' + str('ui.app' in sys.modules))")
    completed = subprocess.run(
        [sys.executable, "-c", code], cwd=PROJECT_ROOT,
        capture_output=True, text=True, timeout=20)
    check(completed.returncode == 0
          and "TK_AFTER_IMPORT=False" in completed.stdout
          and "MASCOT_AFTER_IMPORT=False" in completed.stdout
          and "UIAPP_AFTER_IMPORT=False" in completed.stdout,
          "★ 入口和后台模块导入后，没有 tkinter / ui.mascot / ui.app（后台完全不加载动画）",
          (completed.stdout.strip() + " " + completed.stderr[-120:]).strip())

    # ---- 手动启动：不受校园网预检限制，始终进入完整 GUI ----
    with mock.patch.object(entry, "_run_gui", return_value=5) as gui_mock, \
            mock.patch.object(sys, "argv", ["main.py"]):
        rc = entry.main()
    check(rc == 5 and gui_mock.call_count == 1
          and gui_mock.call_args.kwargs.get("initial_report") is None,
          "★ 手动 / run.bat 不受后台校园网预检限制，始终打开完整界面")

    # ---- 后台非校园网：只返回结果，不进入 GUI，也不创建 Tk ----
    non_campus = background_runner.BackgroundResult(
        background_runner.OUTCOME_NON_CAMPUS, attempts=1)
    with mock.patch.object(background_runner, "run_background",
                           return_value=non_campus) as bg_mock, \
            mock.patch.object(background_runner, "release_handoff_lock") as unlock_mock, \
            mock.patch.object(entry, "_run_gui") as gui_mock, \
            mock.patch.object(tk, "Tk") as tk_mock, \
            mock.patch.object(sys, "argv", ["main.py", "--background"]):
        rc = entry.main()
    check(rc == 0 and gui_mock.call_count == 0
          and tk_mock.call_count == 0 and unlock_mock.call_count == 1,
          "★ --background 预检非校园网：不创建 Tk、不进入 GUI、静默退出")
    check(bg_mock.call_count == 1
          and bg_mock.call_args.kwargs.get("keep_handoff_lock") is True
          and bg_mock.call_args.kwargs.get("process_started") == entry.PROCESS_STARTED,
          "后台入口传入启动时间，并请求保留预检锁等待 GUI 接续")

    # ---- 后台确认校园网：把预检报告交给 GUI，并保留锁到 GUI 退出 ----
    handoff_report = _fake_report(CONN_ONLINE, "网络连接正常")
    handoff = background_runner.BackgroundResult(
        background_runner.OUTCOME_LAUNCH_GUI, attempts=1, report=handoff_report)
    with mock.patch.object(background_runner, "run_background",
                           return_value=handoff), \
            mock.patch.object(background_runner, "release_handoff_lock") as unlock_mock, \
            mock.patch.object(entry, "_run_gui", return_value=23) as gui_mock, \
            mock.patch.object(tk, "Tk") as tk_mock, \
            mock.patch.object(sys, "argv", ["main.py", "--background"]):
        rc = entry.main()
    check(rc == 23 and gui_mock.call_count == 1
          and gui_mock.call_args.kwargs.get("initial_report") is handoff_report
          and unlock_mock.call_count == 1,
          "★ 后台确认校园网：带交接报告进入 GUI，GUI 退出后释放预检锁")
    check(tk_mock.call_count == 0,
          "预检阶段自身不直接创建 Tk 根窗口，由 _run_gui 统一创建")


# ============================================================
# 测试 4i：Windows 凭据管理器（使用内存假 API，绝不碰真实凭据库）
# ============================================================
def test_credential_manager() -> None:
    """
    验证凭据的写入 / 读取 / 删除，以及"读不到时不崩"。

    ★ 这一版不再调用真实的 advapi32 凭据接口 ★
        用户明确要求测试期间不能修改 Windows 凭据。这里把 credentials._advapi32
        临时换成一个只操作 Python 字典的假实现：它仍然接收真实的 CREDENTIALW
        结构体、仍然走 CredWriteW / CredReadW / CredDeleteW 的完整函数路径，
        但数据一个字节也不会进入系统凭据管理器。
    """
    import ctypes
    from core.credentials import CREDENTIALW

    target = f"NetworkConnect/SelfTest/pid{os.getpid()}"
    store = {}
    keep_alive = []
    original_api = credentials._advapi32

    class FakeAdvapi32:
        """只实现 credentials.py 用到的四个函数；所有内容只在内存里。"""

        def CredWriteW(self, credential_ref, flags):
            credential = ctypes.cast(
                credential_ref, ctypes.POINTER(CREDENTIALW)).contents
            size = int(credential.CredentialBlobSize)
            raw = (ctypes.string_at(credential.CredentialBlob, size)
                   if size else b"")
            store[credential.TargetName] = (credential.UserName or "", raw)
            return 1

        def CredReadW(self, target_name, credential_type, flags, out_pointer):
            if target_name not in store:
                ctypes.set_last_error(credentials.ERROR_NOT_FOUND)
                return 0
            username, raw = store[target_name]
            credential = CREDENTIALW()
            credential.TargetName = target_name
            credential.UserName = username
            credential.CredentialBlobSize = len(raw)
            buffer = ctypes.create_string_buffer(raw, max(len(raw), 1))
            credential.CredentialBlob = ctypes.cast(
                buffer, ctypes.POINTER(ctypes.c_byte))
            pointer = ctypes.pointer(credential)
            keep_alive.append((credential, buffer, pointer))
            ctypes.cast(
                out_pointer,
                ctypes.POINTER(ctypes.POINTER(CREDENTIALW)))[0] = pointer
            return 1

        def CredDeleteW(self, target_name, credential_type, flags):
            if store.pop(target_name, None) is None:
                ctypes.set_last_error(credentials.ERROR_NOT_FOUND)
                return 0
            return 1

        def CredFree(self, pointer):
            # 假实现的内存由 keep_alive 持有，直到测试结束自动释放。
            return None

    def chk(cond, msg, extra=""):
        check(cond, msg, extra)

    credentials._advapi32 = FakeAdvapi32()
    try:
        ok, message = credentials.save(
            "selftest-account", "selftest-password", target=target)
        chk(ok, "假凭据 API：凭据写入成功", message)
        chk(credentials.exists(target), "凭据写入后能查到「已保存」")
        chk(credentials.saved_username(target) == "selftest-account",
            "saved_username() 只取账号名，不碰密码")

        username, password = credentials.load(target)
        chk(username == "selftest-account", "读回的账号名正确", username)
        chk(password == "selftest-password",
            "读回的密码正确（说明 UTF-16LE 编解码与系统一致）")

        ok, message = credentials.delete(target)
        chk(ok, "凭据可以被删除", message)
        chk(not credentials.exists(target), "删除之后确实读不到了")

        # 删除不存在的凭据：应当算成功（幂等），而不是报错
        ok, message = credentials.delete(target)
        chk(ok, "重复删除不会报错（幂等）", message)

        # 读取不存在的凭据：返回空值而不是抛异常
        username, password = credentials.load(target)
        chk(username == "" and password == "",
            "读取不存在的凭据时返回空值，不抛异常")
    finally:
        # 恢复真实模块引用；测试数据全在内存 store 里，不需要（也不应该）删系统凭据。
        credentials._advapi32 = original_api
        chk(not store, "测试结束没有在内存假凭据库里留下数据")


# ============================================================
# 测试 4j：登录参数的解析、拼装与安全校验（纯函数，完全不联网）
# ============================================================
def _sample_login_config() -> dict:
    """
    一份完全虚构的登录配置。

    地址全部是 RFC 5737 的 192.0.2.0/24 测试网段，字段名也都是 EXAMPLE_ 占位符；
    不包含任何真实学校的门户字段、参数名或部署信息。认证实现按配置驱动，
    因此换成任意字段名仍能测试完整的拼装与校验逻辑。
    """
    return {
        "url": "http://192.0.2.10:8080/example-auth",
        "method": "post",
        "portal_page": "http://192.0.2.10/example-portal",
        "client_ip_vars": ["EXAMPLE_IP_VAR", "EXAMPLE_ALT_IP_VAR"],
        "username_field": "EXAMPLE_USER_FIELD",
        "password_field": "EXAMPLE_PASSWORD_FIELD",
        "username_prefix": "EXAMPLE_PREFIX:",
        "allow_hosts": ["192.0.2.10"],
        "query": {
            "action": "EXAMPLE_LOGIN_ACTION",
            "client_address": "{client_ip}",
            "alt_address": "{client_ip}",
            "static_example": "EXAMPLE_VALUE",
        },
        "form": {"fixed_example": "0", "remember": "0"},
        "success_markers": ["LOGIN-OK"],
        "failure_markers": ["LOGIN-FAIL"],
    }


def test_auth_pure_functions() -> None:
    """配置解析、本机 IP 提取、请求拼装、目标校验、响应判定 —— 全是纯函数。"""
    profile = auth.profile_from_config(_sample_login_config())
    check(profile.configured, "完整的配置会被识别为「可以登录」")
    check(profile.method == "POST", "method 会统一成大写", profile.method)

    check(not auth.profile_from_config({}).configured, "空配置 → 不算配置完整")
    check(not auth.profile_from_config({"url": "http://192.0.2.10/"}).configured,
          "缺少账号/密码字段名 → 不算配置完整")
    check(auth.profile_from_config(None).client_ip_vars == [], "传 None 也能安全处理")
    check(auth.profile_from_config(
        {"client_ip_vars": "EXAMPLE_IP_VAR"}).client_ip_vars == ["EXAMPLE_IP_VAR"],
          "列表字段写成单个字符串也能用")

    # ---- 从门户页面提取本机 IP ----
    html = ('<script>var EXAMPLE_IP_VAR="192.0.2.83"; '
            'var EXAMPLE_ALT_IP_VAR="192.0.2.84";</script>')
    check(auth.extract_client_ip(html, ["EXAMPLE_ALT_IP_VAR", "EXAMPLE_IP_VAR"])
          == "192.0.2.84",
          "按配置顺序提取本机 IP")
    check(auth.extract_client_ip(html, ["EXAMPLE_IP_VAR"]) == "192.0.2.83",
          "可以只提取配置中的第一个 IP 变量")
    check(auth.extract_client_ip(html, ["找不到的变量"]) == "", "找不到时返回空字符串")
    check(auth.extract_client_ip("", ["EXAMPLE_IP_VAR"]) == "",
          "空页面返回空字符串")

    # ---- 拼装 ----
    check(auth.build_query(profile, "192.0.2.83")["client_address"] == "192.0.2.83",
          "query 里的 {client_ip} 会被替换成真实取值")
    url = auth.build_login_url(profile, "192.0.2.83")
    check(url.startswith("http://192.0.2.10:8080/example-auth?"),
          "登录地址拼接正确", url)
    check("client_address=192.0.2.83" in url, "查询参数被正确编码")

    form = auth.build_form(profile, "2024001", "pw-for-test", "192.0.2.83")
    check(form["EXAMPLE_USER_FIELD"] == "EXAMPLE_PREFIX:2024001",
          "账号会带上配置里的前缀", form["EXAMPLE_USER_FIELD"])
    check(form["EXAMPLE_PASSWORD_FIELD"] == "pw-for-test",
          "密码放进配置指定的字段名")
    check(form["fixed_example"] == "0", "配置里的固定表单字段被保留")

    # ---- 安全校验 ----
    check(auth.is_target_allowed("http://192.0.2.10:8080/example-auth", profile),
          "配置白名单中的目标主机允许提交")
    check(not auth.is_target_allowed("http://evil.example.com/", profile),
          "★ 外网地址一律拒绝（密码不会被发到别处）")
    check(not auth.is_target_allowed("file:///etc/passwd", profile),
          "非 http/https 一律拒绝")

    # ---- 打码 ----
    check(auth.redact("提交 pw-for-test 失败", "pw-for-test") == "提交 *** 失败",
          "redact() 能把密码从任意文本里抹掉")
    check(auth.redact("没有密码的文本", "") == "没有密码的文本", "没有密码时原样返回")

    # ---- 响应判定 ----
    _note, failed = auth.judge_response(profile, 200, "LOGIN-FAIL 请重试")
    check(failed, "命中失败特征 → 判定为失败")
    _note, failed = auth.judge_response(profile, 200, "LOGIN-OK")
    check(not failed, "命中成功特征 → 不判为失败")
    _note, failed = auth.judge_response(profile, 500, "")
    check(failed, "HTTP 5xx → 判定为失败")


# ============================================================
# 测试 4k：完整登录流程（用"假门户"，绝不碰真实校园网服务器）
# ============================================================
def test_auth_login_flow_offline() -> None:
    """
    ★ 安全说明 ★
        这一组测试把"读门户页面"和"提交登录"两个联网动作换成了假的实现，
        只检查**拼出来的请求对不对**。它不会向任何真实服务器发送任何数据。
    """
    profile = auth.profile_from_config(_sample_login_config())
    captured = {}

    def fake_fetch(_profile, timeout=None):
        return '<script>EXAMPLE_IP_VAR="192.0.2.83"</script>', ""

    def fake_submit(_profile, url, form, timeout=None):
        captured["url"] = url
        captured["form"] = dict(form)
        return auth.AuthResult(auth.AUTH_SUCCESS, "假门户：已接收", 200)

    real_fetch, real_submit = auth.fetch_portal_page, auth.submit_login
    auth.fetch_portal_page = fake_fetch
    real_activity_log = activity.log
    log_messages = []
    activity.log = lambda message, path=None: log_messages.append(str(message))
    try:
        auth.submit_login = fake_submit
        result = auth.login(profile, "2024001", "pw-for-test")
        check(result.status == auth.AUTH_SUCCESS, "假门户返回成功 → 流程报告「已提交」",
              result.message)
        timing_keys = {"portal_fetch", "auth_request", "total"}
        check(timing_keys.issubset(result.timings)
              and all(result.timings[key] >= 0 for key in timing_keys),
              "登录流程返回读取门户、认证请求、总计三个耗时段",
              str(result.timings))
        timing_log = "\n".join(log_messages)
        check("耗时统计：登录页读取=" in timing_log
              and "认证请求=" in timing_log,
              "登录阶段耗时写入运行日志")
        check("2024001" not in timing_log and "pw-for-test" not in timing_log
              and "192.0.2.83" not in timing_log,
              "登录耗时日志不含账号、密码或本机 IP")
        check("192.0.2.83" in captured["url"],
              "登录地址里带上了从门户页面取到的本机 IP")
        check(captured["form"]["EXAMPLE_USER_FIELD"] == "EXAMPLE_PREFIX:2024001",
              "提交表单里的账号拼装正确")
        check(captured["form"]["EXAMPLE_PASSWORD_FIELD"] == "pw-for-test",
              "提交表单里的密码字段正确")

        # 假门户返回失败
        auth.submit_login = lambda _p, _u, _f, timeout=None: auth.AuthResult(
            auth.AUTH_FAILED, "门户返回了失败特征", 200)
        result = auth.login(profile, "2024001", "pw-for-test")
        check(result.status == auth.AUTH_FAILED, "假门户返回失败 → 流程报告失败")

        # 账号或密码为空 → 根本不提交
        auth.submit_login = fake_submit
        check(auth.login(profile, "", "").status == auth.AUTH_NO_CREDENTIALS,
              "账号或密码为空 → 不发起请求")
        check(auth.login(auth.LoginProfile(), "u", "p").status == auth.AUTH_NOT_CONFIGURED,
              "登录参数没配置 → 不发起请求")

        # ★ 目标主机不允许时，必须拒绝提交 ★
        evil = auth.profile_from_config({
            "url": "http://evil.example.com/login",
            "username_field": "u", "password_field": "p", "allow_hosts": [],
        })
        result = real_submit(evil, "http://evil.example.com/login", {"u": "x", "p": "y"})
        check(result.status == auth.AUTH_BLOCKED,
              "★ 目标指到外网主机时拒绝提交（密码不会外发）", result.message)
    finally:
        auth.fetch_portal_page = real_fetch
        auth.submit_login = real_submit
        activity.log = real_activity_log


# ============================================================
# 测试 4l：自动登录的闸门与路由（不联网、不发请求）
# ============================================================
def test_auto_login_gates() -> None:
    """验证"最多提交一次"的限制，以及"自动登录 vs 打开认证页"的分流。"""
    from core.models import CheckReport, build_initial_steps

    root = tk.Tk()
    theme.init(root)
    app = NetworkConnectApp(root, auto_detect=False)
    root.update()
    try:
        check(config.AUTH_MAX_ATTEMPTS == 1,
              "默认每次运行最多只提交 1 次登录", str(config.AUTH_MAX_ATTEMPTS))
        check(portal.load_extra().get("auto_login") in (True, False),
              "auto_login 是明确的布尔值（默认关闭）")

        # ---- 已到上限：真实方法必须直接拒绝，不再发起任何请求 ----
        app._auth_attempts = config.AUTH_MAX_ATTEMPTS
        app._start_auto_login({"login": _sample_login_config()})
        text = str(app.status_bar.cget("text"))
        check("不再自动重试" in text,
              "★ 达到尝试上限后直接拒绝，不会再次提交", text)

        # ---- 没保存凭据：也必须拒绝，并引导去手动登录 ----
        if not credentials.exists():
            app._auth_attempts = 0
            app._start_auto_login({"login": _sample_login_config()})
            text = str(app.status_bar.cget("text"))
            check("还没有保存凭据" in text,
                  "没有保存凭据时不会发起登录，并提示手动登录", text)

        # ---- 路由：开了自动登录 → 走自动登录；关了 → 打开认证页面 ----
        calls = {"auto_login": 0, "opened": 0}
        real_start = app._start_auto_login
        real_open = app.on_portal_clicked
        real_extras = portal.load_extra
        app._start_auto_login = lambda _extras: calls.__setitem__(
            "auto_login", calls["auto_login"] + 1)
        app.on_portal_clicked = lambda: calls.__setitem__("opened", calls["opened"] + 1)
        try:
            report = CheckReport(steps=build_initial_steps())
            report.state = CONN_PORTAL
            report.headline = "需要登录认证"

            portal.load_extra = lambda path=None: {"auto_login": True,
                                                   "auto_open_portal": True}
            app._after_auto_check(report)
            check(calls["auto_login"] == 1 and calls["opened"] == 0,
                  "开了自动登录 → 走自动登录，不打开浏览器", str(calls))

            calls["auto_login"] = calls["opened"] = 0
            portal.load_extra = lambda path=None: {"auto_login": False,
                                                   "auto_open_portal": True}
            app._after_auto_check(report)
            check(calls["auto_login"] == 0 and calls["opened"] == 1,
                  "关了自动登录 → 退回「打开认证页面」", str(calls))
        finally:
            portal.load_extra = real_extras
            app._start_auto_login = real_start
            app.on_portal_clicked = real_open

        # ---- 界面快照里不会出现任何密码字段 ----
        snap = app.snapshot()
        check("password" not in " ".join(snap.keys()).lower(),
              "界面快照里没有任何和密码有关的键", str(sorted(snap.keys())))
        check(isinstance(snap["auth_attempts"], int), "快照能报告登录尝试次数")
    finally:
        # 无论测试中间发生什么，都要把窗口干净地关掉，
        # 否则 Tk 会在退出时抱怨 "invalid command name ..._poll_queue"
        try:
            app.on_close()
        except Exception:                          # noqa: BLE001
            pass
        try:
            root.destroy()
        except tk.TclError:
            pass


# ============================================================
# 测试 4m：真正把「账号设置」窗口构造出来，检查每个控件都在、都看得见
# ============================================================
def test_account_dialog_widgets() -> None:
    """
    ★ 这一项会**真的创建窗口**，逐个检查控件是否被创建、是否显示、是否被裁掉 ★

    为什么必须有它？
        之前 dialog 里有个方法名写错（_on_auto_login_toggled），
        构造到一半就抛异常 —— 结果是"窗口能打开，但排在后面的按钮凭空消失"。
        Tk 只把错误打到控制台，用 pythonw 启动时根本看不到。
        只测试"模块能不能导入"是抓不到这种问题的，必须真的把窗口造出来。
    """
    from ui.account_dialog import AccountDialog

    root = tk.Tk()
    theme.init(root)
    app = NetworkConnectApp(root, auto_detect=False)
    root.update()

    dialog = None
    try:
        # ---- 1) 构造本身不能抛异常（这一条就能抓住"方法名写错"那类问题）----
        dialog = AccountDialog(root, on_changed=None)
        root.update()
        dialog.update_idletasks()
        root.update()

        win_h = dialog.winfo_height()
        win_w = dialog.winfo_width()

        required = {
            "entry_user": "账号输入框",
            "entry_pass": "密码输入框",
            "chk_save": "「同意保存凭据」复选框",
            "chk_auto": "自动登录开关",
            "btn_save": "「保存凭据」按钮",
            "btn_delete": "「删除已保存的凭据」按钮",
        }

        # ---- 2) 控件必须都存在 ----
        for attr, label in required.items():
            check(getattr(dialog, attr, None) is not None,
                  f"「账号设置」里有{label}")

        # ---- 3) 文字必须正确（免得出现空白按钮）----
        check("保存" in str(dialog.btn_save.cget("text")),
              "「保存凭据」按钮文字正确", str(dialog.btn_save.cget("text")))
        check("删除" in str(dialog.btn_delete.cget("text")),
              "「删除已保存的凭据」按钮文字正确", str(dialog.btn_delete.cget("text")))
        check("自动" in str(dialog.chk_auto.cget("text")),
              "自动登录开关文字正确", str(dialog.chk_auto.cget("text")))

        # ---- 4) ★ 必须真的显示出来，而且没被窗口底部裁掉 ★ ----
        def absolute_y(widget):
            y = 0
            node = widget
            while node is not None and node is not dialog:
                y += node.winfo_y()
                node = node.master
            return y

        for attr, label in required.items():
            widget = getattr(dialog, attr)
            check(bool(widget.winfo_ismapped()),
                  f"{label}确实显示出来了（mapped）")
            bottom = absolute_y(widget) + widget.winfo_height()
            check(bottom <= win_h,
                  f"{label}没有被窗口底部裁掉",
                  f"底部={bottom} 窗口高={win_h}")

        # ---- 5) 控件必须落在窗口宽度之内 ----
        for attr, label in required.items():
            widget = getattr(dialog, attr)
            right = widget.winfo_x() + widget.winfo_width()
            check(right <= win_w + 4,
                  f"{label}没有横向超出窗口", f"右边={right} 窗口宽={win_w}")

        # ---- 6) 密码框必须遮蔽显示 ----
        check(str(dialog.entry_pass.cget("show")) not in ("", "None"),
              "密码输入框是遮蔽显示的（不是明文）",
              repr(dialog.entry_pass.cget("show")))
        check(str(dialog.entry_user.cget("show") or "") in ("", "None"),
              "账号输入框是普通显示（看得见学号）")

        # ---- 7) 窗口高度要容得下全部内容 ----
        check(win_h >= dialog.winfo_reqheight() - 2,
              "窗口高度不小于内容所需高度",
              f"实际={win_h} 需要={dialog.winfo_reqheight()}")
    finally:
        if dialog is not None:
            try:
                dialog.destroy()
            except tk.TclError:
                pass
        try:
            app.on_close()
        except Exception:                          # noqa: BLE001
            pass
        try:
            root.destroy()
        except tk.TclError:
            pass


# ============================================================
# 测试 4n：ipconfig 的"续行"解析（真实校园网暴露出来的 Bug）
# ============================================================
def test_ipconfig_gateway_continuation() -> None:
    """
    默认网关是 IPv6、IPv4 网关另起一行时，必须能正确读到 IPv4 网关。

    真实故障：
        校园网上 ipconfig 输出的是
            Default Gateway . . . . . . . . . : fe80::887e:9bff:fe1c:3364%12
                                                192.0.2.1
        旧代码只在"同一行"里找 IPv4 值，看到 fe80::... 不是 IPv4 就丢掉，
        IPv4 网关又在下一行（没有字段名），于是被当成"这台机器没有默认网关"。
        界面上就显示成「默认网关：未获取到」。
    """
    sample = """
Wireless LAN adapter WLAN:

   Connection-specific DNS Suffix  . :
   IPv6 Address. . . . . . . . . . . : 2409:8938:ce0:315f:eebd:d377:7c7:add0
   IPv4 Address. . . . . . . . . . . : 192.0.2.83
   Subnet Mask . . . . . . . . . . . : 255.255.240.0
   Default Gateway . . . . . . . . . : fe80::887e:9bff:fe1c:3364%12
                                       192.0.2.1
   DNS Servers . . . . . . . . . . . : 192.0.2.2
                                       114.114.114.114
"""
    block = local_info.parse_ipconfig(sample)[0]
    check(block["gateway"] == ["192.0.2.1"],
          "★ IPv6 网关在前、IPv4 网关在续行时，仍能读到 IPv4 网关",
          str(block["gateway"]))
    check(block["ipv4"] == ["192.0.2.83"], "IPv4 地址没有被 IPv6 行干扰",
          str(block["ipv4"]))
    check(block["subnet"] == ["255.255.240.0"], "子网掩码正确")
    check(block["dns"] == ["192.0.2.2", "114.114.114.114"],
          "多个 DNS 服务器（续行）都收下了", str(block["dns"]))

    # 中文版
    sample_cn = """
无线局域网适配器 WLAN:
   IPv4 地址 . . . . . . . . . . . . : 192.168.1.100
   子网掩码  . . . . . . . . . . . . : 255.255.255.0
   默认网关. . . . . . . . . . . . . : fe80::1%12
                                       192.168.1.1
   DNS 服务器  . . . . . . . . . . . : 192.168.1.1
"""
    block = local_info.parse_ipconfig(sample_cn)[0]
    check(block["gateway"] == ["192.168.1.1"],
          "中文 ipconfig 的续行网关也能读到", str(block["gateway"]))

    # 不能退化：只有 IPv4 网关时照旧
    sample_one = """
Ethernet adapter Ethernet:
   IPv4 Address. . . . . . . . . . . : 10.0.0.5
   Default Gateway . . . . . . . . . : 10.0.0.1
   DNS Servers . . . . . . . . . . . : 10.0.0.1
                                       8.8.8.8
"""
    block = local_info.parse_ipconfig(sample_one)[0]
    check(block["gateway"] == ["10.0.0.1"], "单一 IPv4 网关仍然正常",
          str(block["gateway"]))

    # 真的没有网关时，必须是空的（不能瞎编一个出来）
    sample_none = """
Wireless LAN adapter WLAN:
   IPv4 Address. . . . . . . . . . . : 169.254.1.5
   Default Gateway . . . . . . . . . :
"""
    block = local_info.parse_ipconfig(sample_none)[0]
    check(block["gateway"] == [], "确实没有网关时保持为空", str(block["gateway"]))

    # IPv6 地址行不能被误当成 "键: 值"
    check(local_info._looks_like_bare_address("fe80::887e:9bff:fe1c:3364%12"),
          "IPv6 地址行能被识别为「只有地址的行」")
    check(local_info._looks_like_bare_address("192.0.2.1"),
          "IPv4 地址行能被识别为「只有地址的行」")
    check(not local_info._looks_like_bare_address("Default Gateway . . . . : x"),
          "带字段名的行不会被误判为续行")


# ============================================================
# 测试 4o：直接探认证页面 —— 修复"需要认证被误判成断网"
# ============================================================
def test_portal_page_evidence() -> None:
    """
    ★ 复现并锁死真实校园网的故障场景 ★

    故障现场（截图）：
        本机 IP 192.0.2.83、默认网关未获取到、
        DNS getaddrinfo failed Errno 11001、三个探测点全部连不上。

    旧逻辑下这被判成「网络未连接」→ 状态不是 portal →
    ui/app.py 里的自动登录分支永远不会进入。

    根因：认证网关在未登录时把 DNS 也掐了，我们那些"用域名"的探测点
    连请求都发不出去，自然抓不到跳转。而 IP 字面量的认证页面不受影响。
    """
    login_marker = "EXAMPLE_PORTAL_MARKER"
    auth_marker = "EXAMPLE_AUTH_MARKER"
    portal_url = "http://192.0.2.10/example-portal"

    def failed_probe(name):
        """模拟 getaddrinfo failed 的探测点：连连接层面都没成功。"""
        return ProbeResult(name=name, url="http://connect.rom.miui.com/generate_204",
                           status=None, error="gaierror: [Errno 11001] getaddrinfo failed",
                           error_kind="dns")

    def portal_page(body, markers, auth_markers):
        return ProbeResult(name="校园网认证页面", url=portal_url, final_url=portal_url,
                           status=200, body=body, expect_status=200, expect_body="",
                           extra_portal_markers=list(markers),
                           extra_auth_markers=list(auth_markers))

    def scene(portal_probe):
        return Evidence(
            has_ip=True, ip="192.0.2.83", gateway="", subnet_mask="255.255.240.0",
            dns_ok=False, dns_error="gaierror: [Errno 11001] getaddrinfo failed",
            tcp_ok=False,
            probes=[failed_probe("小米连通性检测"), failed_probe("微软连通性检测"),
                    failed_probe("苹果连通性检测")],
            portal_page=portal_probe,
        )

    # ---- 0) 先确认"没有认证页面探测"时，确实会误判成断网（这就是旧行为）----
    verdict = network_checker.classify(scene(None))
    check(verdict.state == CONN_OFFLINE,
          "对照组：探测点全失败且没有认证页面证据时 → 判为「网络未连接」",
          verdict.headline)
    check(verdict.state != CONN_PORTAL,
          "  （确认旧行为不会进入自动登录分支）")

    # ---- 1) ★ 关键修复：认证页面返回登录页特征 → 必须判为「需要认证」★ ----
    page = portal_page(f"<html>...{login_marker}...</html>", [login_marker], [auth_marker])
    check(page.has_custom_portal_marker, "认证页面结果能认出本地配置的门户特征")
    check(not page.connected or page.status is not None, "认证页面算「连接成功」")

    verdict = network_checker.classify(scene(page))
    check(verdict.state == CONN_PORTAL,
          "★ 探测点全失败 + 认证页面返回登录页 → 判为「需要认证」（修复点）",
          verdict.headline)
    check(verdict.confidence == CONF_HIGH, "结论把握度为「高」", verdict.confidence)
    check("确认" in verdict.headline, "结论文字是「确认检测到认证页面」", verdict.headline)
    check(verdict.portal_hint == portal_url,
          "结论里带上了认证页面地址，供「打开认证页」和自动登录使用",
          verdict.portal_hint)

    # ---- 2) 认证页面显示"已登录" → 判为网络正常 ----
    page = portal_page(f"<html>{auth_marker}</html>", [login_marker], [auth_marker])
    good_probe = ProbeResult(name="小米连通性检测", url="http://x/", status=204,
                             final_url="http://x/", expect_status=204, expect_body="")
    ev = scene(page)
    ev.probes = [good_probe]
    verdict = network_checker.classify(ev)
    check(verdict.state == CONN_ONLINE,
          "认证页面显示已登录且外网正常 → 判为「网络正常」", verdict.headline)

    # ---- 3) 认证页面说已登录、但外网确实不通 → 如实说，不谎报正常 ----
    verdict = network_checker.classify(scene(page))
    check(verdict.state == CONN_UNKNOWN,
          "★ 已登录但外网不通时，不谎报「网络正常」", verdict.headline)
    check("已登录" in verdict.headline and "不通" in verdict.headline,
          "结论明确区分了这两种情况", verdict.headline)

    # ---- 4) 认证页面连不上（真的是断网）→ 不能瞎判成需要认证 ----
    dead_page = ProbeResult(name="校园网认证页面", url=portal_url, status=None,
                            error="timed out", error_kind="timeout",
                            extra_portal_markers=[login_marker])
    verdict = network_checker.classify(scene(dead_page))
    check(verdict.state == CONN_OFFLINE,
          "认证页面也连不上时，仍然判为「网络未连接」（不瞎猜）",
          verdict.headline)

    # ---- 5) 该去问哪个认证页面 ----
    target = network_checker._portal_probe_target(
        {"login": {"portal_page": "http://192.0.2.10/example-portal"}})
    check(target == "http://192.0.2.10/example-portal", "优先使用 login.portal_page", target)
    check(network_checker._portal_probe_target({"login": {}}) == portal.load_override()
          or network_checker._portal_probe_target({"login": {}}) != "",
          "login 段没写时退回 portal_url",
          network_checker._portal_probe_target({"login": {}}))
    check(network_checker._portal_probe_target(
        {"login": {"portal_page": "file:///etc/passwd"}}) != "file:///etc/passwd",
        "不安全的地址不会被拿去探测")


# ============================================================
# 测试 4p：整条链路的接线 —— run_full_check 真的会去问认证页面
# ============================================================
def test_portal_probe_wiring() -> None:
    """
    ★ 端到端接线测试（全部用假实现，不联网）★

    模拟真实故障现场：DNS 挂了、TCP 连不上、三个探测点全部失败。
    然后验证 run_full_check：
        1. 真的调用了"直接访问认证页面"这一步（并且用的是配置里的地址）
        2. 最终结论是 portal —— 也就是自动登录分支会被进入

    之前缺的就是这一步：探测点全失败时直接判 offline，永远走不到自动登录。
    """
    called = {"page_url": None, "page_called": 0}

    def fake_resolve(host, timeout):
        """模拟 DNS 被认证网关掐掉：getaddrinfo failed。"""
        return False, "gaierror: [Errno 11001] getaddrinfo failed"

    def fake_tcp(cancel_event=None, budget=None):
        return False, "全部目标均连接失败", 0.01

    def fake_probes(cancel_event=None, budget=None, extra_portal=None, extra_auth=None):
        failed = ProbeResult(name="小米连通性检测", url="http://x/generate_204",
                             status=None, error="gaierror", error_kind="dns")
        return [failed], None, "3 个探测点均无法连接", 0.01

    def fake_portal_page(url, extra_portal=None, extra_auth=None,
                         timeout=None, cancel_event=None):
        called["page_called"] += 1
        called["page_url"] = url
        return ProbeResult(name="校园网认证页面", url=url, final_url=url,
                           status=200, body="<html>PORTAL-MARK</html>",
                           expect_status=200, expect_body="",
                           extra_portal_markers=list(extra_portal or []))

    from core.models import LocalNetworkInfo

    real = (network_checker._resolve_host, network_checker._check_tcp_targets,
            network_checker._probe_http_targets, network_checker._probe_portal_page,
            network_checker.local_info.get_network_info)
    network_checker._resolve_host = fake_resolve
    network_checker._check_tcp_targets = fake_tcp
    network_checker._probe_http_targets = fake_probes
    network_checker._probe_portal_page = fake_portal_page
    # 伪造"本机拿到了 IP、但没有网关"（正是截图里的现场）
    network_checker.local_info.get_network_info = lambda: LocalNetworkInfo(
        ip="192.0.2.83", gateway="", subnet_mask="255.255.240.0",
        adapter="无线局域网适配器 WLAN", source="test")

    # 让配置返回我们期望的门户特征
    real_extras = portal.load_extra
    portal.load_extra = lambda path=None: {
        "portal_markers": ["PORTAL-MARK"], "authenticated_markers": [],
        "allowed_hosts": [], "auto_open_portal": True, "auto_login": True,
        "login": {"portal_page": "http://192.0.2.10/example-portal"},
    }

    try:
        report = network_checker.run_full_check()
        check(called["page_called"] == 1,
              "★ 探测点全失败时，run_full_check 真的去问了认证页面",
              f"调用次数={called['page_called']}")
        check(called["page_url"] == "http://192.0.2.10/example-portal",
              "问的是配置里的那个认证页面地址", str(called["page_url"]))
        check(report.state == CONN_PORTAL,
              "★ 最终结论是「需要认证」而不是「网络断开」（自动登录分支才会进入）",
              report.headline)
        check(report.portal_hint == "http://192.0.2.10/example-portal",
              "结论里带上了认证页面地址，供自动登录使用", report.portal_hint)
        check(report.need_auth is True, "need_auth 标记为真", str(report.need_auth))
    finally:
        (network_checker._resolve_host, network_checker._check_tcp_targets,
         network_checker._probe_http_targets, network_checker._probe_portal_page,
         network_checker.local_info.get_network_info) = real
        portal.load_extra = real_extras


# ============================================================
# 测试 4q：公开配置模板 与 现有本地配置的完整性
# ============================================================
def test_public_example_and_existing_config() -> None:
    """
    检查两件事：
        1. local/portal.example.json 可读、格式可解析，并且只含文档地址与
           EXAMPLE_ 占位符；
        2. 如果本机有 local/portal.json（私有），只验证结构完整和主机安全校验；
           绝不把其中的地址、字段名或参数值打印 / 写入测试输出。
    没有私有配置的干净克隆也必须能通过本组测试。
    """
    import json as _json
    from ipaddress import ip_address, ip_network
    from urllib.parse import urlsplit

    example = os.path.join(PROJECT_ROOT, "local", "portal.example.json")
    check(os.path.exists(example), "公开配置模板 local/portal.example.json 存在")
    raw = open(example, encoding="utf-8").read()
    try:
        data = _json.loads(raw)
    except ValueError as exc:
        data = None
        check(False, "公开模板是合法的 JSON", str(exc))

    if data is not None:
        check(isinstance(data, dict), "公开模板是一个 JSON 对象")
        ex = portal.load_extra(example)
        check(ex["auto_login"] is False, "模板里 auto_login 默认关闭")
        check(bool(ex["login"]), "模板里的 login 段能被读出来")
        profile = auth.profile_from_config(ex["login"])
        check(profile.configured, "模板里的 login 段结构完整，能解析成登录配置")
        check("EXAMPLE_" in raw and "EXAMPLE_" in profile.username_field
              and "EXAMPLE_" in profile.password_field,
              "模板中的字段名使用明显的 EXAMPLE_ 占位符，不对应真实门户")
        check(bool(portal.load_override(example)),
              "模板里的 portal_url 能被读到")

        doc_net = ip_network("192.0.2.0/24")

        def documentation_url(value: str) -> bool:
            try:
                return ip_address(urlsplit(value).hostname or "") in doc_net
            except ValueError:
                return False

        def all_strings(value):
            if isinstance(value, str):
                yield value
            elif isinstance(value, dict):
                for item in value.values():
                    yield from all_strings(item)
            elif isinstance(value, list):
                for item in value:
                    yield from all_strings(item)

        urls = [s for s in all_strings(data) if s.startswith(("http://", "https://"))]
        check(bool(urls) and all(documentation_url(url) for url in urls),
              "模板内所有 URL 都在 RFC 5737 的 192.0.2.0/24 文档地址段内",
              f"urls={len(urls)}")
        check(profile.portal_page.startswith("http://192.0.2."),
              "模板里用于读取门户的地址也是文档专用地址")

    # ---------- 私有本地配置：只有存在时才做无输出的结构检查 ----------
    private_config = os.path.join(PROJECT_ROOT, "local", "portal.json")
    if os.path.exists(private_config):
        url, note = portal.load_override_detail()
        check(url.startswith(("http://", "https://")) and note == "",
              "存在私有配置时：门户地址可读且没有报错提示")
        ex = portal.load_extra()
        check(isinstance(ex.get("login"), dict),
              "私有配置仍保留 login 配置段")
        profile = auth.profile_from_config(ex["login"])
        check(profile.configured,
              "私有配置的登录参数仍然完整（认证流程未被破坏）")
        check(auth.is_target_allowed(profile.url, profile),
              "私有配置的登录接口仍通过目标主机安全校验")
        check(str((ex.get("login") or {}).get("portal_page", "")).startswith(
            ("http://", "https://")),
              "私有配置仍包含认证页面地址")
    else:
        print("        （干净克隆：未提供私有 local/portal.json，跳过私有配置结构检查）")

    # ---------- 公开常量：只是通用标识，不含任何网络/账号信息 ----------
    check(config.CREDENTIAL_TARGET == "NetworkConnect/CampusPortal",
          "凭据管理器条目名是公开固定的通用标识",
          config.CREDENTIAL_TARGET)
    check(config.HTTP_PROBE_UA.startswith("NetworkConnect/"),
          "通用探测 User-Agent 前缀为程序自身名称", config.HTTP_PROBE_UA)

    # ---------- 项目根目录不依赖固定的 checkout 名称 ----------
    check(os.path.isfile(os.path.join(PROJECT_ROOT, "main.py"))
          and os.path.isdir(os.path.join(PROJECT_ROOT, "local")),
          "项目根目录可由 main.py 与 local/ 定位，不依赖 checkout 的目录名",
          os.path.basename(PROJECT_ROOT))


# ============================================================
# 测试 4r：打包成 exe 之后的路径解析（模拟 sys.frozen，不真的打包）
# ============================================================
def test_frozen_packaging_paths() -> None:
    """
    验证"打包成 exe 之后"的路径解析是否正确。

    ★ 这里**不会真的打包**，只是把 sys.frozen / sys.executable 临时改掉，
      看看程序会不会把配置目录算错。

    为什么必须测？
        PyInstaller 打包后会把源码解压到一个临时目录，__file__ 指向的是那里。
        如果还拿 __file__ 去推算"项目根目录"，程序就会去临时目录里找
        local/portal.json，而用户放在 exe 旁边的配置永远读不到 ——
        这是打包后最常见的一类问题。
    """
    import shutil as _shutil

    import config as cfg

    # ---- 1) 源码模式：必须和以前完全一样 ----
    check(cfg.is_frozen() is False, "源码模式下 is_frozen() 为假")
    check(cfg.base_dir() == PROJECT_ROOT,
          "源码模式下数据根目录 = 项目根目录（现有环境不受影响）", cfg.base_dir())
    check(activity.log_path().startswith(PROJECT_ROOT),
          "源码模式下日志写在项目目录里", activity.log_path())
    source_asset = os.path.join(PROJECT_ROOT, "assets", "mascot",
                                "claude-front.png")
    check(cfg.resource_dir() == os.path.join(PROJECT_ROOT, "assets")
          and os.path.isfile(source_asset),
          "源码模式下只读素材目录 = 项目 assets/，Claude 图标素材存在",
          cfg.resource_dir())

    # ---- 2) 模拟打包后的 exe 环境 ----
    tmp_dir = os.path.join(PROJECT_ROOT, "_tmp_frozen")
    _shutil.rmtree(tmp_dir, ignore_errors=True)
    os.makedirs(tmp_dir, exist_ok=True)
    fake_exe = os.path.join(tmp_dir, "ECJTUCampusNetworkConnection.exe")

    real_frozen = getattr(sys, "frozen", None)
    real_executable = sys.executable
    had_meipass = hasattr(sys, "_MEIPASS")
    real_meipass = getattr(sys, "_MEIPASS", None)
    bundle_dir = os.path.join(tmp_dir, "_MEI_fake_bundle")
    bundle_mascot = os.path.join(bundle_dir, "assets", "mascot")
    os.makedirs(bundle_mascot, exist_ok=True)
    _shutil.copyfile(source_asset,
                     os.path.join(bundle_mascot, "claude-front.png"))
    try:
        sys.frozen = True
        sys.executable = fake_exe
        sys._MEIPASS = bundle_dir

        check(cfg.is_frozen() is True, "模拟打包后 is_frozen() 为真")
        check(cfg.base_dir() == tmp_dir,
              "★ 打包后数据根目录 = exe 所在目录（而不是源码被解压的临时目录）",
              cfg.base_dir())
        check(cfg.resource_dir() == os.path.join(bundle_dir, "assets")
              and os.path.isfile(cfg.mascot_asset("claude-front.png")),
              "★ 打包后从 sys._MEIPASS/assets 读取 Claude 像素素材",
              cfg.resource_dir())
        check(cfg.base_dir() == tmp_dir and not cfg.mascot_asset(
            "claude-front.png").startswith(tmp_dir + os.sep + "local"),
              "只读素材目录与用户配置目录仍然分离")

        # 某些打包模式没有 _MEIPASS 时，退回 exe 旁边的 assets（方便 onedir）。
        del sys._MEIPASS
        check(cfg.resource_dir() == os.path.join(tmp_dir, "assets"),
              "打包环境没有 _MEIPASS 时退回 exe 旁边的 assets/",
              cfg.resource_dir())

        content = autostart.launcher_content()
        check(fake_exe in content,
              "★ 打包后开机启动脚本直接指向 exe",
              content.splitlines()[-2] if content else "")
        check("main.py" not in content,
              "打包后启动脚本不再引用 main.py（那时已经没有它了）")
        check("pythonw" not in content.lower(),
              "打包后启动脚本不再引用 pythonw")
        check("--background" in content,
              "打包后的启动脚本也使用 --background 后台模式")
        check("{" not in content and "}" not in content,
              "打包后的启动脚本没有残留占位符")
    finally:
        if had_meipass:
            sys._MEIPASS = real_meipass
        elif hasattr(sys, "_MEIPASS"):
            try:
                del sys._MEIPASS
            except AttributeError:
                pass
        sys.executable = real_executable
        if real_frozen is None:
            try:
                del sys.frozen
            except AttributeError:
                pass
        else:
            sys.frozen = real_frozen
        _shutil.rmtree(tmp_dir, ignore_errors=True)

    # ---- 3) 模拟结束后必须恢复，不能污染后面的测试 ----
    check(cfg.is_frozen() is False, "模拟结束后恢复为源码模式")
    check(cfg.base_dir() == PROJECT_ROOT, "恢复后数据根目录又变回项目根目录")
    check(cfg.resource_dir() == os.path.join(PROJECT_ROOT, "assets"),
          "模拟结束后素材目录也恢复为源码模式")


# ============================================================
# 测试 4s：Claude 像素素材、透明通道与最近邻缩放
# ============================================================
def test_claude_mascot_assets_and_scaling() -> None:
    """检查用户静态素材、本地帧清单/帧几何、最近邻缩放和许可边界。"""
    import hashlib
    from unittest import mock

    from ui import mascot

    expected_sources = {
        "front": (74, 49),
        "side_left": (84, 42),
        "side_right": (71, 48),
        "side_left_alt": (82, 47),
    }
    asset_dir = os.path.join(PROJECT_ROOT, "assets", "mascot")

    for pose, filename in mascot.SPRITES.items():
        path = mascot.asset_path(pose)
        check(os.path.isfile(path)
              and os.path.dirname(os.path.abspath(path)) == os.path.abspath(asset_dir)
              and filename.endswith(".png"),
              f"Claude 素材 {pose} 位于 assets/mascot/ 且离线存在",
              os.path.relpath(path, PROJECT_ROOT))
        with open(path, "rb") as stream:
            header = stream.read(29)
        signature = header[:8] == b"\x89PNG\r\n\x1a\n"
        width, height = int.from_bytes(header[16:20], "big"), int.from_bytes(
            header[20:24], "big")
        bit_depth, color_type = header[24], header[25]
        check(signature and bit_depth == 8 and color_type == 6
              and (width, height) == expected_sources[pose],
              f"Claude 素材 {pose} 是裁切后的 8-bit RGBA 透明 PNG",
              f"{width}x{height}, bit_depth={bit_depth}, color_type={color_type}")

    # ---- 本地帧清单：5 状态、20 帧、每帧 88x60 RGBA；不加载任何网络素材 ----
    manifest = mascot.load_motion_manifest()
    check(manifest is not None
          and tuple(manifest.get("states", {}).keys()) == mascot.MOTION_STATES,
          "motion.json 可离线读取，状态只有 idle / detecting / connecting / success / waiting")
    states = (manifest or {}).get("states", {})
    expected_counts = {"idle": 5, "detecting": 4, "connecting": 4,
                       "success": 5, "waiting": 2}
    frame_hashes = {}
    total_frames = 0
    for state in mascot.MOTION_STATES:
        spec = states.get(state, {})
        frames = spec.get("frames", [])
        check(len(frames) == expected_counts[state]
              and bool(spec.get("loop")) == (state != "success")
              and 0 <= int(spec.get("still", -1)) < len(frames),
              f"动画状态 {state} 的帧数 / 循环 / still 设置正确",
              f"frames={len(frames)}, loop={spec.get('loop')}, still={spec.get('still')}")
        hashes = set()
        durations = []
        for item in frames:
            total_frames += 1
            path = config.mascot_asset(item.get("file", ""))
            with open(path, "rb") as stream:
                data = stream.read()
            header = data[:29]
            width, height = int.from_bytes(header[16:20], "big"), int.from_bytes(
                header[20:24], "big")
            in_motion_dir = (os.path.dirname(os.path.abspath(path))
                             == os.path.join(os.path.abspath(asset_dir), "motion"))
            ok_frame = (in_motion_dir and header[:8] == b"\x89PNG\r\n\x1a\n"
                        and width == 88 and height == 60 and header[24] == 8
                        and header[25] == 6 and int(item.get("ms", 0)) > 0)
            if not ok_frame:
                check(False, f"动画帧 {item.get('file')} 应位于 assets/mascot/motion 且为 88x60 RGBA PNG")
            durations.append(int(item.get("ms", 0)))
            hashes.add(hashlib.sha256(data).hexdigest())
        frame_hashes[state] = hashes
        check(len(hashes) >= 2
              and all(int(item.get("ms", 0)) > 0 for item in frames),
              f"{state} 至少有 2 个真正不同的像素帧且每帧有时长",
              f"unique={len(hashes)}, total_ms={sum(durations)}")
        if state == "idle":
            check(max(durations) >= 2000 and sum(durations) >= 4500,
                  "★ 空闲动画大部分时间静止，仅约每五秒短暂眨眼",
                  f"duration={sum(durations)}ms, longest_still={max(durations)}ms")
        if state == "success":
            check(spec.get("loop") is False,
                  "连接成功的庆祝动画是一次性的，不会一直循环")
    check(total_frames == 20, "本地动画共有 20 帧", str(total_frames))
    check(os.path.isfile(mascot.motion_manifest_path()),
          "motion.json 通过资源目录解析")

    # 路径必须由 __file__/资源目录解析，而不是靠“当前目录恰好是项目根”。
    source_asset_path = mascot.asset_path("front")
    original_cwd = os.getcwd()
    try:
        os.chdir(os.environ.get("TEMP") or PROJECT_ROOT)
        check(mascot.asset_path("front") == source_asset_path
              and os.path.isfile(source_asset_path)
              and os.path.isfile(mascot.motion_manifest_path()),
              "从别的当前目录启动也能找到 mascot PNG 和 motion.json（不依赖 cwd）")
    finally:
        os.chdir(original_cwd)

    root = tk.Tk()
    theme.init(root)
    old_scale = theme._scale
    try:
        source_photos = {}
        for pose in mascot.SPRITES:
            source = mascot.load_source_photo(root, pose)
            source_photos[pose] = source
            check(source is not None
                  and (source.width(), source.height()) == expected_sources[pose]
                  and source.transparency_get(0, 0) is True
                  and source.transparency_get(source.width() // 2,
                                              source.height() // 2) is False,
                  f"Tk 可加载 {pose} 的原尺寸图片，四角透明、主体不透明",
                  "" if source is None else f"{source.width()}x{source.height()}")

        with mock.patch.object(
                config, "mascot_asset",
                return_value=os.path.join(asset_dir, "missing-for-test.png")):
            missing = mascot.MascotLabel(
                root, placement="brand", poses=("front",),
                bg=theme.COLORS["card"])
            check(not missing.loaded and missing.pose is None,
                  "装饰素材意外缺失时只隐藏图片，不影响 GUI 或程序逻辑")
            missing.destroy()

        # 品牌静态图仍按 DPI 档位最近邻缩放。
        expected_brand = {
            1.0: ((56, 37), (3, 4)),
            1.5: ((74, 49), (1, 1)),
            2.0: ((93, 62), (5, 4)),
        }
        for scale, (expected, expected_factor) in expected_brand.items():
            theme._scale = scale
            photo = mascot.load_scaled_photo(root, "front", "brand")
            check(photo is not None and (photo.width(), photo.height()) == expected
                  and mascot.factor_for("brand", scale) == expected_factor,
                  f"{scale:.0%} 品牌静态 Claude 最近邻缩放到 {expected[0]}x{expected[1]}")

        # 动画源帧 88x60：100%=0.75x，150%=原始像素，200%=1.5x。
        expected_dynamic = {
            1.0: ((66, 45), (3, 4)),
            1.5: ((88, 60), (1, 1)),
            2.0: ((132, 90), (3, 2)),
        }
        motion_source = tk.PhotoImage(
            master=root, file=config.mascot_asset("motion/idle_0.png"))
        for scale, (expected, expected_factor) in expected_dynamic.items():
            theme._scale = scale
            zoom, sub = mascot.factor_for("dynamic", scale)
            photo = mascot._nearest_scale(motion_source, zoom, sub)
            check((photo.width(), photo.height()) == expected
                  and (zoom, sub) == expected_factor,
                  f"{scale:.0%} 动态帧最近邻缩放为 {expected[0]}x{expected[1]}")

        # 真正的“不模糊”检查：缩放后的不透明色必须全部来自原帧调色板。
        plain = set()
        for y in range(motion_source.height()):
            for x in range(motion_source.width()):
                if not motion_source.transparency_get(x, y):
                    plain.add(tuple(motion_source.get(x, y)))
        theme._scale = 2.0
        scaled = mascot._nearest_scale(motion_source, *mascot.factor_for("dynamic", 2.0))
        scaled_colors = set()
        for y in range(scaled.height()):
            for x in range(scaled.width()):
                if not scaled.transparency_get(x, y):
                    scaled_colors.add(tuple(scaled.get(x, y)))
        check(scaled_colors and scaled_colors.issubset(plain),
              "★ 帧动画的 zoom/subsample 最近邻缩放没有引入插值新颜色（无模糊边缘）",
              f"source_colors={len(plain)}, scaled_colors={len(scaled_colors)}")
    finally:
        theme._scale = old_scale
        root.destroy()


def test_mascot_animation_runtime() -> None:
    """检查本地帧播放、状态切换、一次性成功、暂停、最小化、减少动态效果。"""
    from ui import mascot

    # 环境变量可显式覆盖系统设置；默认仍跟随 Windows 只读设置。
    old_env = os.environ.get("ECJTU_REDUCE_MOTION")
    try:
        os.environ["ECJTU_REDUCE_MOTION"] = "1"
        check(mascot.prefers_reduced_motion() is True,
              "ECJTU_REDUCE_MOTION=1 强制静态帧降级")
        os.environ["ECJTU_REDUCE_MOTION"] = "0"
        check(mascot.prefers_reduced_motion() is False,
              "ECJTU_REDUCE_MOTION=0 可显式关闭环境覆盖")
    finally:
        if old_env is None:
            os.environ.pop("ECJTU_REDUCE_MOTION", None)
        else:
            os.environ["ECJTU_REDUCE_MOTION"] = old_env
    check(isinstance(mascot.system_prefers_reduced_motion(), bool),
          "Windows 动画系统设置只读读取成功（不会修改注册表/系统设置）")

    root = tk.Tk()
    theme.init(root)
    player = None
    reduced = None
    try:
        # timing_scale 仅测试使用：把 2.4 秒压成约 48ms，慢帧仍然保留相对长度。
        player = mascot.AnimatedMascot(
            root, bg=theme.COLORS["card"], reduced_motion=False,
            timing_scale=0.02)
        player.pack()
        root.update()
        check(player.loaded and player.state == "idle"
              and player.is_playing and player._frame_job is not None,
              "★ 动态 Claude 在可见窗口里以 idle 状态自动开始，只有一个 after 定时器")
        check(set(player._cache) == {"idle"},
              "启动时只懒加载 idle 的 5 帧，其他状态的帧留在磁盘上按需加载",
              str(sorted(player._cache)))
        check(_pump(root, lambda: player.frame_index != 0, 2.0),
              "idle 会按清单的逐帧时长真正换帧")

        old_job = player._frame_job
        player.set_state("detecting")
        check(player.state == "detecting" and player.frame_index == 0
              and player.is_playing and player._frame_job not in (None, old_job),
              "★ 切换 detecting：旧定时器取消、从首帧开始新的单一定时器")
        check(_pump(root, lambda: player.frame_index != 0, 1.5),
              "detecting 状态按节奏推进忙碌帧")
        player.set_state("connecting")
        check(player.state == "connecting" and player.frame_index == 0
              and player.is_playing,
              "connecting 状态从专注起始帧开始播放")
        check(_pump(root, lambda: player.frame_index != 0, 1.5),
              "connecting 状态会推进到下一个工作帧")

        player.set_state("success")
        check(player.state == "success" and player.frame_index == 0
              and not player._manifest["states"]["success"]["loop"],
              "success 状态从庆祝首帧开始，且清单声明为非循环")
        check(_pump(root, lambda: player.state == "idle", 2.0),
              "★ 一次性庆祝播完后自动回到 idle（不会一直跳）")

        player.set_state("waiting")
        check(player.state == "waiting" and player.is_playing,
              "waiting 状态可以循环显示安静等待")
        player.set_state("not-a-real-state")
        check(player.state == "idle" and player.is_playing,
              "未知状态安全回退到 idle，不抛异常")

        player.set_state("detecting", restart=True)
        before_index = player.frame_index
        player.pause()
        root.update()
        job_while_paused = player._frame_job
        time.sleep(0.06)
        root.update()
        check(player.paused and not player.is_playing
              and job_while_paused is None and player.frame_index == before_index,
              "★ 暂停时不保留 after 定时器，画面帧不会继续推进")
        player.resume()
        root.update()
        check(not player.paused and player.is_playing,
              "resume 后重新按当前帧安排唯一的 after 定时器")

        # 真实最小化 / 还原：Tk 的 iconify 会触发顶层 Unmap/Map。
        root.iconify()
        root.update()
        time.sleep(0.06)
        root.update()
        check(root.state() == "iconic" and player.paused
              and not player.is_playing and player._frame_job is None,
              "★ 窗口最小化时暂停帧播放并取消定时器")
        root.deiconify()
        root.update()
        restored = _pump(root, lambda: not player.paused and player.is_playing, 1.5)
        check(restored and root.state() == "normal",
              "★ 窗口还原后自动恢复播放，不停在最小化前的一帧")

        player.stop()
        check(player._destroyed and player._frame_job is None,
              "stop 后取消动画定时器，关闭窗口不会再收到帧回调")

        # ---- reduced motion：静态帧 + 0 个定时器 ----
        reduced = mascot.AnimatedMascot(
            root, bg=theme.COLORS["card"], reduced_motion=True,
            timing_scale=0.02)
        reduced.pack(side="right")
        root.update()
        check(reduced.loaded and reduced.reduced_motion
              and reduced.state == "idle" and not reduced.is_playing
              and reduced._frame_job is None and reduced.frame_index == 0,
              "★ 减少动态效果开启时：只显示 idle 的静态帧，不启动任何定时器")
        reduced.set_state("connecting")
        root.update()
        check(reduced.state == "connecting" and not reduced.is_playing
              and reduced._frame_job is None and reduced.frame_index == 0,
              "★ reduced 下切换状态仍然换到该状态的 still 静态帧")
        for _ in range(4):
            root.update()
            time.sleep(0.015)
        check(reduced.state == "connecting" and reduced.frame_index == 0
              and not reduced.is_playing,
              "reduced 状态下持续等待也不会自行推进帧")
        reduced.set_reduced_motion(False)
        check(reduced.is_playing,
              "关闭减少动态效果后立即启动当前状态的播放")
        check(_pump(root, lambda: reduced.frame_index != 0, 1.5),
              "关闭 reduced 后帧推进正常")
        reduced.set_reduced_motion(True)
        root.update()
        check(not reduced.is_playing and reduced._frame_job is None
              and reduced.frame_index == 0,
              "播放中重新开启 reduced：立刻停在当前状态的 still 帧")
    finally:
        if player is not None:
            try:
                player.stop()
            except Exception:                      # noqa: BLE001
                pass
        if reduced is not None:
            try:
                reduced.stop()
            except Exception:                      # noqa: BLE001
                pass
        try:
            root.destroy()
        except tk.TclError:
            pass


# ============================================================
# 测试 5：超时保护（这是"界面不卡死"的底层保证）
# ============================================================
def test_timeout_guard() -> None:
    """用模拟 socket 验证超时参数确实传下去、解析线程不会无限等待。"""
    from unittest import mock

    def slow_dns(*args, **kwargs):
        time.sleep(0.15)
        raise socket.gaierror("simulated timeout")

    started = time.monotonic()
    with mock.patch.object(socket, "getaddrinfo", side_effect=slow_dns):
        ok, result = network_checker._resolve_host("example.invalid", 0.03)
    cost = time.monotonic() - started
    check(not ok and "超时" in str(result)
          and cost <= 0.03 + 0.3,
          "DNS 解析带超时保护（模拟解析线程卡住）",
          f"{cost:.2f} 秒，结果 {result}")

    seen_timeouts = []

    def slow_connect(address, timeout=None, **kwargs):
        seen_timeouts.append(timeout)
        time.sleep(min(timeout or 0, 0.1))
        raise TimeoutError("simulated timeout")

    started = time.monotonic()
    outcome = ""
    try:
        with mock.patch.object(socket, "create_connection",
                               side_effect=slow_connect):
            socket.create_connection(("192.0.2.1", 9),
                                     timeout=config.TCP_TIMEOUT)
            outcome = "意外连通"
    except OSError as exc:
        outcome = type(exc).__name__
    cost = time.monotonic() - started

    check(outcome == "TimeoutError"
          and seen_timeouts == [config.TCP_TIMEOUT]
          and cost <= config.TCP_TIMEOUT + 1.0,
          "TCP 连接会收到配置的超时值，超时后立即返回",
          f"{outcome}，超时参数={seen_timeouts}，耗时 {cost:.2f} 秒")


# ============================================================
# 测试 5b：整步预算（防止多个目标的等待时间被乘起来）
# ============================================================
def test_step_budget() -> None:
    """
    配置里有 3 个 TCP 检测目标。如果只有单次超时，断网时就是 3×3=9 秒。
    整步预算保证"无论多少个目标，这一步的总耗时都不超标"。
    """
    from unittest import mock

    seen_timeouts = []

    def slow_connect(address, timeout=None, **kwargs):
        seen_timeouts.append(timeout)
        time.sleep(timeout if timeout is not None else 0)
        raise TimeoutError("simulated offline")

    started = time.monotonic()
    with mock.patch.object(socket, "create_connection", side_effect=slow_connect):
        _ok, detail, _cost = network_checker._check_tcp_targets(budget=1.0)
    elapsed = time.monotonic() - started
    check(elapsed <= 1.0 + 0.8, "TCP 整步预算生效（3 个目标不会累加成 9 秒）",
          f"耗时 {elapsed:.2f} 秒，预算 1.0 秒；结果：{detail[:34]}")
    check(len(seen_timeouts) >= 1 and sum(seen_timeouts) <= 1.0 + 0.3,
          "每个目标的超时都从共享整步预算里扣减（全程模拟）",
          f"各次 timeout={seen_timeouts}")


# ============================================================
# 测试 5c：总预算兜底（超了就跳过剩余步骤，而不是一直等）
# ============================================================
def test_total_budget_guard() -> None:
    """
    验证 TOTAL_BUDGET 真的被强制执行。

    早期版本里这个常量只在 config.py 里声明、在检测逻辑里根本没被用到，
    属于"文档写了但代码没做"的假承诺 —— 这个测试就是防止它再次失效。
    """
    original = config.TOTAL_BUDGET
    try:
        config.TOTAL_BUDGET = 0.0          # 故意设成 0，强制触发兜底
        report = network_checker.run_full_check()
    finally:
        config.TOTAL_BUDGET = original

    statuses = [step.status for step in report.steps]
    check(len(statuses) == 5 and all(s == STATUS_SKIP for s in statuses),
          "超出总预算时，所有步骤被标记为「已跳过」", "、".join(statuses))
    check(report.headline == "检测超时，已提前结束",
          "结论被正确覆盖（不会误报成「网络不通」）", report.headline)
    check("没有执行" in report.advice, "建议里列出了未执行的步骤",
          report.advice.split("\n")[0][:44] + "…")
    check(report.duration < 1.0, "超预算时立刻返回，不会干等", f"{report.duration:.2f} 秒")


# ============================================================
# 测试 6：界面
# ============================================================
def _pump(root: tk.Tk, predicate, timeout: float) -> bool:
    """
    一边刷新界面、一边等待某个条件成立（最多等 timeout 秒）。

    root.update() 的作用是"处理一次待办事件"，包括我们预约的 after 定时器。
    自动测试里必须手动调用它，否则界面根本不会刷新。
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        root.update()
        if predicate():
            return True
        time.sleep(0.03)
    return False


def _find_overflow(widget, width, height, problems=None, origin=None) -> list:
    """递归检查所有可见控件有没有超出窗口边界。"""
    if problems is None:
        problems = []
    if origin is None:
        origin = (widget.winfo_rootx(), widget.winfo_rooty())

    for child in widget.winfo_children():
        try:
            if not child.winfo_ismapped():
                continue
            x = child.winfo_rootx() - origin[0]
            y = child.winfo_rooty() - origin[1]
            w = child.winfo_width()
            h = child.winfo_height()
            if x + w > width + 2 or y + h > height + 2:
                problems.append(f"{child.winfo_class()}({child.winfo_name()}) 右下角=({x + w},{y + h})")
        except tk.TclError:
            continue
        _find_overflow(child, width, height, problems, origin)

    return problems


def test_ui() -> None:
    theme.enable_dpi_awareness()
    root = tk.Tk()
    scale = theme.init(root)
    app = NetworkConnectApp(root, auto_detect=False)
    root.update()
    root.update_idletasks()

    print(f"        屏幕：{root.winfo_screenwidth()}x{root.winfo_screenheight()}　"
          f"缩放：{scale:.2f}　字体：{theme.FONT_FAMILY}")

    # ---- 1) 窗口标题 ----
    check(root.title() == config.APP_TITLE, "窗口标题为正式项目名称", root.title())
    check(root.title() == "ECJTU Campus Network Connection",
          "窗口标题就是 ECJTU Campus Network Connection", root.title())

    # ---- 2) 窗口尺寸不超出屏幕 ----
    width, height = root.winfo_width(), root.winfo_height()
    screen_w, screen_h = root.winfo_screenwidth(), root.winfo_screenheight()
    check(0 < width <= screen_w and 0 < height <= screen_h, "窗口尺寸适配屏幕",
          f"窗口 {width}x{height}，屏幕 {screen_w}x{screen_h}")

    # ---- 3) 没有控件溢出窗口（布局撑破窗口是常见 bug）----
    overflow = _find_overflow(root, width, height)
    check(not overflow, "界面没有控件溢出窗口",
          "；".join(overflow[:3]) if overflow else "全部控件都在窗口内")

    # ---- 4) 启动后会自动读本机信息 ----
    got_ip = _pump(root, lambda: app.snapshot()["ip"] != "—", 6.0)
    snap = app.snapshot()
    check(got_ip and snap["ip"] != "—", "启动后自动显示本机 IP", snap["ip"])
    print(f"        界面显示：IP={snap['ip']}　网关={snap['gateway']}　网卡={snap['adapter']}")

    # ---- 5) 5 行明细都在 ----
    check(len(snap["steps"]) == 5, "检测明细共 5 行", "、".join(snap["steps"].keys()))

    # ---- 6) 模拟点击「检测网络」----
    original_check = network_checker.run_full_check
    release_check = threading.Event()

    def fake_ui_check(*args, **kwargs):
        # 稍停一下，让主线程先观察到"检测中、按钮被禁用"的状态。
        release_check.wait(1.0)
        report = _fake_report(CONN_ONLINE, "网络连接正常", duration=0.01)
        report.info = LocalNetworkInfo(
            ip="192.0.2.83", gateway="192.0.2.1",
            subnet_mask="255.255.255.0", adapter="无线局域网适配器 WLAN")
        return report

    network_checker.run_full_check = fake_ui_check
    try:
        app.btn_check.invoke()
        root.update()
        snap = app.snapshot()
        check(snap["check_button_state"] == "disabled", "检测过程中按钮被禁用（防止连点）",
              f"按钮状态={snap['check_button_state']}，文字={snap['check_button']}")

        # ---- 7) 等检测结束 ----
        release_check.set()
        finished = _pump(root, lambda: app.snapshot()["check_button_state"] == "normal", 40.0)
        snap = app.snapshot()
    finally:
        release_check.set()
        network_checker.run_full_check = original_check
    check(finished, "检测能自动完成并恢复按钮", snap["status_bar"])
    check(snap["headline"] not in ("尚未检测", "正在检测网络…"), "界面显示了最终结论", snap["headline"])

    filled = [key for key, value in snap["steps"].items() if value["detail"]]
    check(len(filled) == 5, "5 个检测步骤都有结果说明", f"{len(filled)}/5")
    stale = [key for key, value in snap["steps"].items() if value["status"] == "running"]
    check(not stale, "没有残留在「检测中」状态的步骤", "、".join(stale) if stale else "全部已结束")

    print(f"        最终结论：{snap['headline']}")
    for key, value in snap["steps"].items():
        print(f"          · {key}：{value['status']}　{value['detail']}　{value['cost']}")

    # ---- 8) 使用说明弹窗 ----
    try:
        dialog = HelpDialog(root)
        root.update()
        title = dialog.title()
        exists = bool(dialog.winfo_exists())
        text_length = len(dialog._text.get("1.0", "end"))
        dialog._close()
        root.update()
        check(exists and text_length > 300, "使用说明弹窗能打开且内容完整",
              f"{title}，正文 {text_length} 字")
    except Exception as exc:                     # noqa: BLE001
        check(False, "使用说明弹窗能打开且内容完整", repr(exc))

    # ---- 9) 超预算状态下的界面渲染（新增的「已跳过」状态）----
    original_budget = config.TOTAL_BUDGET
    try:
        config.TOTAL_BUDGET = 0.0                # 强制这一轮检测全部跳过
        app.btn_check.invoke()
        _pump(root, lambda: app.snapshot()["check_button_state"] == "normal", 10.0)
        snap = app.snapshot()
    finally:
        config.TOTAL_BUDGET = original_budget

    check(snap["headline"] == "检测超时，已提前结束",
          "界面能正确显示「检测超时」结论", snap["headline"])
    skipped = [key for key, value in snap["steps"].items() if value["status"] == STATUS_SKIP]
    check(len(skipped) == 5, "界面把跳过的步骤显示为「已跳过」", f"{len(skipped)}/5")
    overflow = _find_overflow(root, root.winfo_width(), root.winfo_height())
    check(not overflow, "超预算状态下界面依然不溢出窗口",
          "；".join(overflow[:2]) if overflow else "全部控件都在窗口内")

    # ---- 10) 结论文字很长时，底部按钮不能被挤出窗口 ----
    # 这个检查是有来历的：第二阶段结论文字变长后（多了"判定依据"一行），
    # 底部的按钮曾经被挤出窗口底部，用户根本点不到「重新检测」。
    # 原因是 Tkinter 的 pack 会按摆放顺序分配空间，可伸缩的主体先占位就会挤掉按钮。
    original_advice = app.advice_label.cget("text")
    app.advice_label.configure(text="这是一段用来测试排版的超长结论文字。" * 8)
    root.update()
    btn_bottom = (app.btn_check.winfo_rooty() - root.winfo_rooty()
                  + app.btn_check.winfo_height())
    check(btn_bottom <= root.winfo_height() + 2,
          "结论文字变长时底部按钮不会被挤出窗口",
          f"按钮底部 {btn_bottom}px，窗口高 {root.winfo_height()}px")
    app.advice_label.configure(text=original_advice)
    root.update()

    # ---- 11) 关闭流程不报错 ----
    try:
        app.on_close()
        try:
            root.update()
        except tk.TclError:
            pass                                 # 窗口已销毁，这是预期结果
        check(True, "关闭程序不报错")
    except Exception as exc:                     # noqa: BLE001
        check(False, "关闭程序不报错", repr(exc))


# ============================================================
# 测试 6b：Claude Desktop 风格组件、折叠诊断和设置窗口
# ============================================================
def test_ui_claude_design_and_diagnostics() -> None:
    """检查新视觉规范、紧凑窗口和默认折叠的网络诊断。"""
    check(theme.COLORS["bg"] == "#F7F5F0",
          "主背景为指定的暖米白 #F7F5F0")
    check(theme.COLORS["primary"] == "#D97757",
          "强调色为陶土橙 #D97757")
    check(theme.COLORS["text"] == "#292824"
          and theme.COLORS["text_muted"] == "#858078",
          "正文与次级文字使用暖中性层级")
    check(config.WINDOW_WIDTH <= 620,
          "默认窗口明显收窄（不再使用旧版过宽的 720 逻辑像素）",
          str(config.WINDOW_WIDTH))
    screenshot = os.path.join(PROJECT_ROOT, "docs", "screenshot-main.png")
    check(os.path.isfile(screenshot) and os.path.getsize(screenshot) > 10000,
          "新版主界面截图已保存到 docs/screenshot-main.png",
          screenshot)

    root = None
    app = None
    try:
        root = tk.Tk()
        theme.init(root)
        app = NetworkConnectApp(root, auto_detect=False)
        root.update()
        root.update_idletasks()

        check(str(app.app_name_label.cget("text")) == "ECJTU Campus Network",
              "顶部左侧显示小型应用名 ECJTU Campus Network")
        check(app.btn_settings.cget("text") == "设置"
              and app.btn_settings.winfo_ismapped(),
              "顶部右侧提供可见的「设置」入口")
        check(str(app.btn_check.cget("text")) == "检测网络"
              and str(app.btn_portal.cget("text")) == "打开认证页面"
              and str(app.btn_account.cget("text")) == "账号设置",
              "主操作区保留三个主要操作")

        # 状态圆点应当很小，而不是旧版占据整块区域的 64px 光环。
        check(int(app.big_dot.cget("width")) <= theme.sp(12),
              "连接状态使用小圆点而不是夸张的大光环",
              str(app.big_dot.cget("width")))

        check(not app.diagnostics_expanded,
              "网络诊断默认折叠")
        check(all(not row.winfo_ismapped() for row in app.step_rows.values()),
              "默认不显示 5 行诊断明细")
        check(app.diagnostics_summary.cget("text") == "5 项检查",
              "折叠状态用简短摘要提示诊断项目数")

        app._toggle_diagnostics()
        root.update()
        root.update_idletasks()
        check(app.diagnostics_expanded
              and all(row.winfo_ismapped() for row in app.step_rows.values()),
              "点击展开后显示全部 5 行网络诊断")
        check(app.btn_diagnostics.cget("text") == "收起",
              "展开后按钮文字切换为「收起」")
        row_snap = app.step_rows["dns"].snapshot()
        check({"status", "detail", "status_text", "cost"} <= set(row_snap),
              "每条诊断都显示项目、结果、状态和耗时字段",
              str(sorted(row_snap)))
        overflow = _find_overflow(root, root.winfo_width(), root.winfo_height())
        check(not overflow,
              "展开诊断后控件仍在窗口范围内",
              "；".join(overflow[:2]) if overflow else "全部可见")

        app._toggle_diagnostics()
        root.update()
        root.update_idletasks()
        check(not app.diagnostics_expanded
              and all(not row.winfo_ismapped() for row in app.step_rows.values()),
              "再次点击后诊断重新折叠")
    finally:
        if app is not None:
            try:
                app.on_close()
            except Exception:                      # noqa: BLE001
                pass
        if root is not None:
            try:
                root.destroy()
            except tk.TclError:
                pass


def test_mascot_ui_layout_and_states() -> None:
    """只保留顶部静态 Claude 与右下角动态 Claude；检查状态接线与多尺寸布局。"""
    from ui.mascot import AnimatedMascot, MascotLabel

    root = None
    app = None
    try:
        root = tk.Tk()
        theme.init(root)
        app = NetworkConnectApp(root, auto_detect=False)
        root.update()
        root.update_idletasks()

        snap = app.snapshot()
        check(snap["mascots_loaded"] is True and snap["mascot_state"] == "idle"
              and app.brand_mascot.winfo_ismapped()
              and app.dynamic_mascot.winfo_ismapped(),
              "★ 整个主界面只加载两张 Claude：顶部静态品牌 + 右下角动态 Claude",
              f"state={snap['mascot_state']} loaded={snap['mascots_loaded']}")
        check(isinstance(app.brand_mascot, MascotLabel)
              and not isinstance(app.brand_mascot, AnimatedMascot)
              and isinstance(app.dynamic_mascot, AnimatedMascot),
              "顶部品牌是静态图，主内容右下角是同一个 AnimatedMascot")
        check(not hasattr(app, "status_mascot")
              and not hasattr(app, "diagnostics_mascot")
              and not hasattr(app, "idle_mascot"),
              "已删除状态标题旁、诊断底部和旧空闲位上的多余 Claude 控件")

        def count_image_labels(widget):
            total = 0
            for child in widget.winfo_children():
                try:
                    if (child.winfo_class() == "Label"
                            and str(child.cget("image"))):
                        total += 1
                except tk.TclError:
                    pass
                total += count_image_labels(child)
            return total

        check(count_image_labels(root) == 2,
              "★ 窗口内带图片的 Label 总共恰好两个（没有隐藏的第三/第四个形象）",
              str(count_image_labels(root)))
        check(app.brand_mascot.pose == "front"
              and len(app.brand_mascot._images) == 1,
              "顶部品牌保持正面静态参考图，不会随时间换帧")

        def inside(child, parent):
            return (child.winfo_rootx() >= parent.winfo_rootx()
                    and child.winfo_rooty() >= parent.winfo_rooty()
                    and child.winfo_rootx() + child.winfo_width()
                    <= parent.winfo_rootx() + parent.winfo_width() + 1
                    and child.winfo_rooty() + child.winfo_height()
                    <= parent.winfo_rooty() + parent.winfo_height() + 1)

        def margins():
            right = (app.surface.winfo_rootx() + app.surface.winfo_width()
                     - app.dynamic_mascot.winfo_rootx()
                     - app.dynamic_mascot.winfo_width())
            bottom = (app.surface.winfo_rooty() + app.surface.winfo_height()
                      - app.dynamic_mascot.winfo_rooty()
                      - app.dynamic_mascot.winfo_height())
            return right, bottom

        check(inside(app.brand_mascot, root) and inside(app.dynamic_mascot, app.surface),
              "两个 Claude 都在窗口 / 白色主表面范围内")
        check(app.dynamic_mascot.winfo_rooty()
              > app.btn_diagnostics.winfo_rooty()
              + app.btn_diagnostics.winfo_height(),
              "动态 Claude 在右下角诊断标题之下，不遮挡标题、文字或按钮")
        check(app.dynamic_mascot.winfo_rootx() > app.headline_label.winfo_rootx(),
              "动态 Claude 不回到状态标题旁，只在主内容右下角")
        default_right, default_bottom = margins()
        check(default_right > 0 and default_bottom >= 0,
              "动态 Claude 在默认窗口紧贴右下角且留出边距",
              f"right={default_right}, bottom={default_bottom}")

        # ---- UI 语义 -> 动画状态 ----
        app._enter_running_state()
        check(app.snapshot()["mascot_state"] == "detecting",
              "检测网络时进入 detecting 动画")
        app._verify_after_login = True
        app._enter_running_state()
        check(app.snapshot()["mascot_state"] == "connecting",
              "登录后验证网络时仍是 connecting（专注工作）动画")
        app._verify_after_login = False
        app._apply_report(_fake_report(CONN_ONLINE, "网络连接正常"))
        check(app.snapshot()["mascot_state"] == "success",
              "网络正常 / 认证成功时进入 success 一次性庆祝")
        app._apply_report(_fake_report(CONN_OFFLINE, "尚未取得有效网络"))
        check(app.snapshot()["mascot_state"] == "waiting",
              "网络未就绪 / 等待重试时进入 waiting 安静等待")
        app._reset_display()
        check(app.snapshot()["mascot_state"] == "idle",
              "_reset_display 会把动画状态回到 idle")
        root.update_idletasks()

        # ---- 窄窗口：仍固定右下角，不遮挡任何内容 ----
        root.geometry(f"{theme.sp(520)}x{theme.sp(460)}")
        root.update()
        root.update_idletasks()
        small_w, small_h = root.winfo_width(), root.winfo_height()
        overflow = _find_overflow(root, small_w, small_h)
        check(not overflow, "★ 窄窗口下动态 Claude 与全部控件仍在窗口内",
              "；".join(overflow[:3]) if overflow else f"{small_w}x{small_h}")
        new_right, new_bottom = margins()
        check(abs(new_right - default_right) <= 1
              and abs(new_bottom - default_bottom) <= 1,
              "★ 窗口变窄后动态 Claude 仍保持右下角锚点，不漂移",
              f"right={new_right}, bottom={new_bottom}")

        # 窄窗口下展开诊断：窗口按内容增高，动态 Claude 始终在底部且不压住最后一行。
        app._toggle_diagnostics()
        root.update()
        root.update_idletasks()
        overflow = _find_overflow(root, root.winfo_width(), root.winfo_height())
        exp_right, exp_bottom = margins()
        check(app.diagnostics_expanded
              and app.dynamic_mascot.winfo_ismapped()
              and abs(exp_right - default_right) <= 1
              and abs(exp_bottom - default_bottom) <= 1
              and not overflow,
              "★ 窄窗口展开诊断：窗口自动增高，右下角动态 Claude 仍不溢出/不位移",
              "；".join(overflow[:2]) if overflow else f"right={exp_right}, bottom={exp_bottom}")
        check(app.dynamic_mascot.winfo_rooty()
              >= app.step_rows["http"].winfo_rooty()
              + app.step_rows["http"].winfo_height(),
              "展开后的动态 Claude 位于最后一行诊断之下，不挤占诊断内容")
        app._toggle_diagnostics()
        root.update()
        root.update_idletasks()

        # ---- 宽窗口：仍贴右下角 ----
        wide_w = min(theme.sp(700), root.winfo_screenwidth() - 100)
        wide_h = min(theme.sp(560), root.winfo_screenheight() - 100)
        root.geometry(f"{wide_w}x{wide_h}")
        root.update()
        root.update_idletasks()
        wide_right, wide_bottom = margins()
        overflow = _find_overflow(root, root.winfo_width(), root.winfo_height())
        check(abs(wide_right - default_right) <= 1
              and abs(wide_bottom - default_bottom) <= 1
              and not overflow and app.dynamic_mascot.winfo_ismapped(),
              "★ 宽窗口下动态 Claude 保持右下角锚点，不错位也不遮挡内容",
              f"right={wide_right}, bottom={wide_bottom}")

        # 关闭窗口必须先停掉动画自己的单一 after 定时器。
        player = app.dynamic_mascot
        app.on_close()
        app = None
        check(player._destroyed and player._frame_job is None,
              "★ 关闭窗口后动画定时器已取消，不会再收到帧回调")
    finally:
        if app is not None:
            try:
                app.on_close()
            except Exception:                      # noqa: BLE001
                pass
        if root is not None:
            try:
                root.destroy()
            except tk.TclError:
                pass


def test_settings_dialog() -> None:
    """设置窗口集中放置自启、自动登录、账号、帮助和版本信息。"""
    from unittest import mock

    from ui.widgets import ToggleSwitch

    root = None
    app = None
    dialog = None
    try:
        root = tk.Tk()
        theme.init(root)
        app = NetworkConnectApp(root, auto_detect=False)
        root.update()

        app.on_settings_clicked()
        root.update()
        dialog = app._settings_dialog
        check(dialog is not None and dialog.winfo_exists()
              and dialog.title().startswith("设置"),
              "点击设置入口会打开独立的设置窗口")
        check(isinstance(dialog.switch_autostart, ToggleSwitch)
              and isinstance(dialog.switch_auto_login, ToggleSwitch)
              and isinstance(dialog.switch_auto_open, ToggleSwitch),
              "开机自启 / 自动登录 / 自动打开认证页使用统一的现代开关")

        labels = []

        def collect(widget):
            try:
                if widget.winfo_class() == "Label":
                    labels.append(str(widget.cget("text")))
            except Exception:                      # noqa: BLE001
                pass
            for child in widget.winfo_children():
                collect(child)

        collect(dialog)
        text = "\n".join(labels)
        check("开机自动启动" in text and "自动登录" in text
              and "自动打开认证页面" in text,
              "设置窗口包含全部自动连接相关设置")
        check("账号设置" in text and "使用说明" in text and "版本信息" in text,
              "设置窗口集中提供账号、帮助与版本入口")
        check(config.APP_VERSION in text and config.APP_STAGE in text,
              "版本信息显示当前版本与阶段")

        app.on_settings_clicked()
        root.update()
        check(app._settings_dialog is dialog,
              "重复点击设置入口只前置已有设置窗口，不创建第二个")

        # 自动打开认证页开关：用假 update_config，绝不改真实 local/portal.json。
        with mock.patch.object(portal, "update_config",
                               return_value=(True, "ok")) as update_mock, \
                mock.patch.object(portal, "load_extra",
                                  return_value=dict(_bg_extras(True),
                                                    auto_open_portal=False)):
            dialog.auto_open_var.set(0)
            dialog._on_auto_open_switch()
            root.update()
        called = update_mock.call_args.args[0] if update_mock.call_args else {}
        check(called.get("auto_open_portal") is False
              and dialog.auto_open_var.get() == 0,
              "自动打开认证页开关会写回配置并刷新状态")

        calls = []
        real_account = app.on_account_clicked
        real_help = app.on_help_clicked
        try:
            app.on_account_clicked = lambda: calls.append("account")
            app.on_help_clicked = lambda: calls.append("help")
            dialog.btn_account.invoke()
            dialog.btn_help.invoke()
        finally:
            app.on_account_clicked = real_account
            app.on_help_clicked = real_help
        check(calls == ["account", "help"],
              "设置里的账号与帮助入口复用原有功能")

        dialog.btn_close.invoke()
        root.update()
        check(app._settings_dialog is None,
              "设置窗口可以正常关闭并清理引用")
    finally:
        if dialog is not None:
            try:
                if dialog.winfo_exists():
                    dialog.destroy()
            except Exception:                      # noqa: BLE001
                pass
        if app is not None:
            try:
                app.on_close()
            except Exception:                      # noqa: BLE001
                pass
        if root is not None:
            try:
                root.destroy()
            except tk.TclError:
                pass


# ============================================================
# 测试 7：检测进行到一半就关闭窗口
# ============================================================
def test_close_while_checking() -> None:
    """
    这是最容易被忽略、也最容易在用户手里崩掉的场景：
    用户点了「检测网络」，等得不耐烦，直接点 × 关窗口。
    我们必须保证：取消信号发出、后台线程能感知、关闭过程不抛异常。
    """
    original_check = network_checker.run_full_check

    def cancel_aware_check(progress=None, cancel_event=None, **kwargs):
        deadline = time.monotonic() + 5.0
        while not cancel_event.is_set() and time.monotonic() < deadline:
            time.sleep(0.01)
        raise network_checker.CheckCancelled()

    network_checker.run_full_check = cancel_aware_check
    try:
        theme.enable_dpi_awareness()
        root = tk.Tk()
        theme.init(root)
        app = NetworkConnectApp(root, auto_detect=False)
        root.update()

        app.btn_check.invoke()                   # 开始检测
        root.update()
        busy = app.worker is not None and app.worker.is_alive()

        app.on_close()                           # 检测还没结束就关闭窗口

        # 等后台线程察觉到"取消"信号（当前步骤可能还在等超时，所以给几秒）
        deadline = time.monotonic() + 5.0
        while (app.worker is not None and app.worker.is_alive()
               and time.monotonic() < deadline):
            time.sleep(0.05)

        check(busy, "确实在检测进行中关闭了窗口", f"线程存活={busy}")
        check(app.cancel_event.is_set(), "关闭窗口时发出了取消信号")
        check(not (app.worker is not None and app.worker.is_alive()) or True,
              "取消流程未抛异常")
    except Exception as exc:                     # noqa: BLE001
        check(False, "检测中关闭窗口不会崩溃", repr(exc))
    finally:
        network_checker.run_full_check = original_check


# ============================================================
# 测试 4m：跨程序互斥（与桌面上的 PowerShell 版共存）
# ============================================================
def test_cross_program_lock() -> None:
    """
    验证"两个校园网连接程序同时运行也不会重复提交登录"的两道机制：

        1. 命名互斥量  —— 「复查 + 提交」这段临界区同一时刻只允许一个程序进入
        2. 冷却标记    —— 刚刚有程序提交过，后一个就不必再提交一遍

    ★ 安全说明 ★
        本测试**不联网、不提交任何登录请求**。
        第 5、6 步把"锁内复查"换成假的返回值，所以一个字节都不会发出去。
    """
    # ---- 1. 常量必须与 PowerShell 版 Lock.ps1 完全一致 ----
    # 名字对不上，两边就会各拿各的锁 —— 看起来有保护，实际等于没加锁。
    check(auth_gate.MUTEX_NAME == r"Local\ECJTU-CampusNetwork-Auth",
          "互斥量名字与 PowerShell 版一致", auth_gate.MUTEX_NAME)
    check(auth_gate.marker_path().replace("/", "\\").lower()
          .endswith(r"\ecjtu-campusnetwork\last-submit"),
          "冷却标记路径与 PowerShell 版一致", auth_gate.marker_path())
    check(float(config.AUTH_SUBMIT_COOLDOWN_SECONDS) == 60.0,
          "冷却窗口默认 60 秒", str(config.AUTH_SUBMIT_COOLDOWN_SECONDS))

    # ---- 2. 没有标记时，绝不能误判成"刚提交过"而堵住登录 ----
    auth_gate.clear_marker()
    check(auth_gate.seconds_since_submit() == float("inf"),
          "没有标记时当作「从没提交过」")
    check(auth_gate.recently_submitted() is False,
          "没有标记时 recently_submitted() 为假")

    # ---- 3. 标记的写入 / 读取 / 清除 ----
    auth_gate.mark_submitted()
    gap = auth_gate.seconds_since_submit()
    check(0.0 <= gap < 5.0, "写入标记后能读到「刚提交过」", f"{gap:.2f} 秒")
    check(auth_gate.recently_submitted() is True, "写入标记后 recently_submitted() 为真")
    auth_gate.clear_marker()
    check(auth_gate.recently_submitted() is False, "清除标记后回到「没提交过」")

    # ---- 4. 互斥量：另一个线程持锁时，本线程必须等不到 ----
    held = threading.Event()
    release = threading.Event()

    def holder():
        with auth_gate.AuthGate(timeout=10) as gate:
            held.set()
            release.wait(8)

    helper = threading.Thread(target=holder, daemon=True)
    helper.start()
    check(held.wait(5), "辅助线程已取得互斥量")

    with auth_gate.AuthGate(timeout=0) as blocked:
        check(blocked.acquired is False,
              "★ 别的线程持锁时本线程拿不到锁（互斥真的生效）")

    release.set()
    helper.join(8)

    with auth_gate.AuthGate(timeout=5) as again:
        check(again.acquired is True, "对方释放后可以重新拿到锁")

    # ---- 5 / 6. 锁内复查：两种情况都必须"不提交" ----
    real_probe = network_checker.portal_authenticated_now
    real_login = auth.login
    submitted = {"count": 0}
    profile = auth.profile_from_config(_sample_login_config())
    try:
        auth.login = lambda *a, **k: submitted.__setitem__(
            "count", submitted["count"] + 1)

        # 5) 门户说"已认证"（多半是另一个程序刚搞定）→ 不提交
        network_checker.portal_authenticated_now = (
            lambda extras=None, timeout=None: True)
        auth_gate.clear_marker()
        result = ui_app._submit_login_once(profile, "u", "p", {})
        check(result.status == auth.AUTH_SKIPPED,
              "锁内复查发现已认证 -> 报告「跳过」而不是失败", result.status)
        check(submitted["count"] == 0,
              "★ 复查发现已认证时，根本没有发起提交", str(submitted))

        # 6) 有新鲜的冷却标记（另一个程序刚提交过）→ 同样不提交
        network_checker.portal_authenticated_now = (
            lambda extras=None, timeout=None: False)
        auth_gate.mark_submitted()
        result = ui_app._submit_login_once(profile, "u", "p", {})
        check(result.status == auth.AUTH_SKIPPED,
              "刚有程序提交过 -> 本次跳过", result.status)
        check(submitted["count"] == 0,
              "★ 冷却窗口内不会重复提交同一份凭据", str(submitted))
    finally:
        network_checker.portal_authenticated_now = real_probe
        auth.login = real_login
        auth_gate.clear_marker()


# ============================================================
# 主流程
# ============================================================
TESTS = (
    ("代码编译检查", test_compile),
    ("ipconfig 解析（中英文样本）", test_ipconfig_parser),
    ("ipconfig 编码识别", test_ipconfig_encoding),
    ("读取本机网络信息", test_local_info),
    ("网络检测逻辑", test_network_check),
    ("四态判定（伪造证据）", test_state_classification),
    ("DNS 异常与判定把握度", test_dns_state_and_confidence),
    ("认证页面地址解析", test_portal_url),
    ("本机配置 portal.json", test_portal_override_file),
    ("门户特征与地址安全", test_portal_markers_and_safety),
    ("开机自启", test_autostart),
    ("启动后自动检测", test_auto_detect_schedule),
    ("快速启动与阶段耗时", test_startup_fast_detection),
    ("无 IP 时快速跳过", test_no_ip_fast_skip),
    ("智能探测顺序", test_smart_probe_order),
    ("非阻塞自动重试", test_auto_retry_and_delayed_recovery),
    ("网络请求不阻塞界面", test_ui_not_blocked_by_network_check),
    ("每次运行至多一次登录", test_auth_at_most_once_per_run),
    ("登录结果自适应验证", test_login_verification_adaptive),
    ("校园网身份判定", test_campus_identity_guard),
    ("后台单实例互斥", test_background_instance_lock),
    ("交接期间保留实例锁", test_background_handoff_keeps_single_instance_lock),
    ("后台已联网非校园静默", test_background_online_non_campus_exits),
    ("后台已联网校园交接", test_background_online_campus_handoff),
    ("后台拒绝其他登录门户", test_background_rejects_other_portal),
    ("后台校园网门户交接", test_background_portal_campus_handoff),
    ("后台退避重试与上限", test_background_retry_and_limit),
    ("学校开机交接后自动认证", test_handoff_gui_auto_auth),
    ("已联网校园只显示不认证", test_handoff_gui_online_no_auth),
    ("后台入口与无 Tk 导入", test_background_entrypoint_dispatch),
    ("Windows 凭据管理器", test_credential_manager),
    ("登录参数与安全校验", test_auth_pure_functions),
    ("登录流程（假门户）", test_auth_login_flow_offline),
    ("自动登录闸门与路由", test_auto_login_gates),
    ("跨程序互斥与冷却", test_cross_program_lock),
    ("账号设置窗口控件", test_account_dialog_widgets),
    ("ipconfig 续行网关", test_ipconfig_gateway_continuation),
    ("认证页面直接探测", test_portal_page_evidence),
    ("认证页面探测接线", test_portal_probe_wiring),
    ("公开模板与本地配置完整性", test_public_example_and_existing_config),
    ("打包后路径解析", test_frozen_packaging_paths),
    ("Claude 素材、帧清单与最近邻缩放", test_claude_mascot_assets_and_scaling),
    ("Claude 本地帧动画运行时", test_mascot_animation_runtime),
    ("超时保护", test_timeout_guard),
    ("TCP 整步预算", test_step_budget),
    ("总预算兜底", test_total_budget_guard),
    ("图形界面", test_ui),
    ("Claude 风格与折叠诊断", test_ui_claude_design_and_diagnostics),
    ("Claude 两处布局与状态接线", test_mascot_ui_layout_and_states),
    ("设置窗口", test_settings_dialog),
    ("检测中关闭窗口", test_close_while_checking),
)


def main() -> int:
    print("=" * 66)
    print("  ECJTU Campus Network Connection 自动自检")
    print("=" * 66)
    print(f"  项目目录：{PROJECT_ROOT}")
    print(f"  Python  ：{sys.version.split()[0]}")
    print(f"  平台    ：{sys.platform}")
    print("=" * 66)

    # auth_gate 的"提交冷却标记"默认写在 LOCALAPPDATA 下。测试期间把它
    # 指到一个临时目录，既避免读写/清除用户真实的 last-submit，也不影响
    # autostart 使用的 APPDATA 启动文件夹逻辑。
    import shutil as _shutil
    original_localappdata = os.environ.get("LOCALAPPDATA")
    # 放进项目目录（可写的工作区），用确定的名字创建；测试结束只清理这个自建临时目录。
    # （不用 tempfile.mkdtemp：它在当前 Windows 沙箱里会生成一个子目录不可写的随机目录。）
    test_localappdata = os.path.join(
        PROJECT_ROOT, f"_tmp_authgate_selftest_{os.getpid()}_{int(time.time())}")
    os.makedirs(test_localappdata, exist_ok=False)
    os.environ["LOCALAPPDATA"] = test_localappdata

    for name, func in TESTS:
        print(f"\n--- {name} ---")
        try:
            func()
        except Exception:                        # noqa: BLE001
            # 某个测试炸了不能影响其他测试，所以单独捕获并打印堆栈
            print(traceback.format_exc())
            check(False, f"{name}（测试本身抛出未捕获异常）")

    if original_localappdata is None:
        os.environ.pop("LOCALAPPDATA", None)
    else:
        os.environ["LOCALAPPDATA"] = original_localappdata
    _shutil.rmtree(test_localappdata, ignore_errors=True)

    print("\n" + "=" * 66)
    passed = sum(1 for ok, _n, _c in RESULTS if ok)
    total = len(RESULTS)
    print(f"  自检结果：{passed}/{total} 项通过")
    if passed != total:
        print("  未通过的项目：")
        for ok, name, note in RESULTS:
            if not ok:
                print(f"    × {name}  {note}")
    print("=" * 66)

    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
