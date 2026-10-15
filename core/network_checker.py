# -*- coding: utf-8 -*-
"""
network_checker.py —— 网络检测主流程（本项目的核心）
======================================================

设计思路：分层诊断
    检测网络不能只给一个"通 / 不通"，那样用户根本不知道该怎么办。
    界面保留 5 个诊断步骤（本机 → 网关 → DNS → 外网 → 网页），
    但实际执行顺序优先走最快能定性的路径：
        * 本机网络接口   —— 我有没有拿到 IP？
        * 默认网关       —— 我知道路由器在哪吗？
        * 网页访问       —— 网页正常，还是被校园网门户劫持了？先看这个！
        * 直接询问认证页面（必要时，无独立界面行）—— 门户亲口说：登录页还是已登录？
        * DNS / 外网连通性 —— 只在网页与门户还不能下结论、或需要完整诊断时执行。

    没有 IP 时还会直接跳过 3~5，尽快交给自动重试；已经确认需要认证时
    跳过 DNS/TCP，不让登录流程被这些超时拖住。判定规则仍由 classify() 统一负责。

    哪一步先失败，问题就大概率出在哪一层，给出的建议才准确。

关于"界面不卡死"：
    这个模块全是"阻塞式"的网络调用，每一项都设置了超时。
    但它仍然必须运行在后台线程里 —— 因为多次超时会累加，
    如果在主线程跑，界面就会假死几秒。线程的调度在 ui/app.py 里做。

关于"第二阶段：校园网自动认证"：
    本模块已经把"是否被认证门户劫持"判断出来了（report.need_auth / portal_hint），
    将来写认证功能时可以直接用这两个字段，不用重复造轮子。
"""

import ipaddress
import socket
import ssl
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime

import config
from core import activity, local_info, portal
from core.models import (
    CONF_HIGH,
    CONF_MEDIUM,
    CONN_DNS,
    CONN_OFFLINE,
    CONN_ONLINE,
    CONN_PORTAL,
    CONN_UNKNOWN,
    STATE_TO_LEVEL,
    STATUS_FAIL,
    STATUS_OK,
    STATUS_RUNNING,
    STATUS_SKIP,
    STATUS_WARN,
    CheckReport,
    CheckStep,
    Evidence,
    ProbeResult,
    Verdict,
    build_initial_steps,
    host_of,
)


class CheckCancelled(Exception):
    """用户中途关闭窗口 / 取消了检测时抛出，用来快速退出检测流程。"""


# ============================================================
# 小工具函数
# ============================================================
def _raise_if_cancelled(cancel_event) -> None:
    """如果用户已经取消，就抛异常终止后续检测。"""
    if cancel_event is not None and cancel_event.is_set():
        raise CheckCancelled()


def _make_step(key: str, title: str, status: str, detail: str = "", cost: float = 0.0) -> CheckStep:
    """快速造一个 CheckStep 对象（少写点重复代码）。"""
    return CheckStep(key=key, title=title, status=status, detail=detail, cost=round(cost, 2))


def _shorten(text: str, limit: int = 56) -> str:
    """
    把过长的文字截断。

    为什么需要它？因为校园网的认证门户地址往往是这种超长 URL：
        http://portal.example.invalid/login?client_address=192.0.2.83&route=...
    直接塞进界面会把某一行的排版撑坏（文字被从数字中间硬断开，很难看）。
    """
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."


def _is_private_ip(ip: str) -> bool:
    """
    判断一个 IP 是不是"内网 / 保留地址"。

    用途（第二阶段新增的关键校验）：
        如果解析一个公网域名（如 www.baidu.com）却得到了内网地址，
        那几乎可以肯定是认证网关接管了 DNS，把所有域名都指向它自己。
        用户看起来"DNS 正常"，实际上根本出不了校园网。
        这是一条很强的"需要认证"证据。
    """
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False          # 不是合法 IP，当作"不是内网地址"处理
    return addr.is_private or addr.is_loopback or addr.is_link_local


def _same_subnet(ip: str, gateway: str, mask: str):
    """
    判断本机 IP 和默认网关是不是在同一个子网里。

    正常的内网里，两者一定同网段（例如 192.168.1.100 和 192.168.1.1，掩码 255.255.255.0）。
    如果不在同一网段，说明这台机器的路由配置不寻常（常见于 VPN，或者手工改过网络配置），
    此时检测结论的可信度会下降，应该如实告诉用户。

    返回值：True / False；掩码缺失或地址非法时返回 None（表示"无法判断"）。
    """
    if not (ip and gateway and mask):
        return None
    try:
        network = ipaddress.ip_network(f"{ip}/{mask}", strict=False)
        return ipaddress.ip_address(gateway) in network
    except ValueError:
        return None


def _error_kind(reason) -> str:
    """
    把网络异常归个类，供后面判定使用。

    最值得注意的是 "cert"：HTTPS 证书校验失败意味着**有设备在中间拦截**，
    这几乎是认证门户的铁证 —— 正规网站不会让你的证书校验失败。
    """
    if isinstance(reason, ssl.SSLCertVerificationError):
        return "cert"

    text = str(reason).lower()
    if "certificate" in text or "cert verify" in text:
        return "cert"
    if isinstance(reason, (TimeoutError, socket.timeout)) or "timed out" in text:
        return "timeout"
    return "connect"


# ============================================================
# 第 3 步用：带超时的 DNS 解析
# ============================================================
def _resolve_host(host: str, timeout: float):
    """
    解析域名，最多等 timeout 秒。

    为什么这里要再开一个线程？
        因为 socket.getaddrinfo() 这个函数**不支持超时参数**。
        Windows 的 DNS 查询最长可能要等十几秒，如果直接调用，界面就卡住了。
        解决办法：把它丢到一个临时线程里跑，主流程只等 timeout 秒，
        等不到就直接判定"超时"，不再陪它耗着。
        （那个临时线程是 daemon，程序退出时会被自动回收，不会拖住程序。）

    返回值：(是否成功, IP 列表或错误说明)
    """
    box = {}        # 用字典当"信箱"，让子线程把结果放进来

    def worker():
        try:
            infos = socket.getaddrinfo(host, 80, proto=socket.IPPROTO_TCP)
            # infos 里是 [(地址族, 类型, 协议, 规范名, (IP, 端口)), ...]
            box["result"] = sorted({item[4][0] for item in infos})
        except Exception as exc:                 # noqa: BLE001 —— 这里就是要吞掉所有异常
            box["error"] = f"{type(exc).__name__}: {exc}"

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    thread.join(timeout)                         # 最多等 timeout 秒

    if thread.is_alive():
        return False, "解析超时"
    if "error" in box:
        return False, box["error"]
    return True, box.get("result", [])


# ============================================================
# 第 4 步用：TCP 连通性
# ============================================================
def _check_tcp_targets(cancel_event=None, budget: float = None):
    """
    依次尝试连接配置里的几个外网地址，只要有一个成功就算"外网通"。

    为什么用 TCP 而不是 ping？
        * ping 走的是 ICMP 协议，很多网络/防火墙直接把它屏蔽了，
          会导致"明明能上网，却 ping 不通"的误判。
        * TCP 连接更接近"浏览器真实上网"的行为，结果更可信。
        * 而且创建 socket 不需要管理员权限。

    关于时间控制（这是"不卡死"的第二道保险）：
        只有单次超时是不够的 —— 配置里有 3 个目标，断网时会被乘成 3×3=9 秒。
        所以这里再加一条"整步预算"：把剩余预算平摊给还没试过的目标，
        无论目标有多少，这一步的总耗时都不会超过 budget 秒。

    参数：
        cancel_event —— 用户取消时会被 set
        budget       —— 整步预算秒数，默认取 config.TCP_STEP_BUDGET

    返回值：(是否成功, 说明文字, 耗时秒数)
    """
    if budget is None:
        budget = config.TCP_STEP_BUDGET

    errors = []
    started = time.monotonic()
    deadline = started + budget
    total_targets = len(config.TCP_TARGETS)
    tried = 0

    for name, host, port in config.TCP_TARGETS:
        _raise_if_cancelled(cancel_event)

        remaining = deadline - time.monotonic()
        if remaining <= 0.2:
            errors.append(f"还有 {total_targets - tried} 个目标因超出整步预算未尝试")
            break

        # 取"单次上限"和"平摊到剩余目标的预算"里更小的那个
        timeout = min(config.TCP_TIMEOUT, remaining / max(1, total_targets - tried))
        tried += 1

        try:
            # create_connection 内部会自动处理"域名解析 + 建立连接"，
            # timeout 同时约束这两步，不会无限等待。
            with socket.create_connection((host, port), timeout=timeout):
                cost = time.monotonic() - started
                return True, f"已连通 {name}（{host}:{port}）", cost
        except OSError as exc:
            # 连不上是正常情况（比如断网），记录下来继续试下一个目标
            errors.append(f"{host}:{port} → {type(exc).__name__}")

    cost = time.monotonic() - started
    if errors:
        detail = "全部目标均连接失败；" + errors[0]
    else:
        detail = "没有可用的检测目标"
    return False, detail, cost


# ============================================================
# 第 5 步用：HTTP 探测（判断是否被校园网认证门户劫持）
# ============================================================
class _RedirectRecorder(urllib.request.HTTPRedirectHandler):
    """
    一个小助手：记录"请求被重定向到哪里去了"。

    为什么要记录？
        校园网没认证的时候，你请求任何网址，网关都会把你"踢"到认证页面。
        这种跳转正是判断"需要登录认证"的关键证据。
    """

    def __init__(self):
        self.redirects = []

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self.redirects.append((code, newurl))
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _probe_one(spec: dict, timeout: float,
               extra_portal=None, extra_auth=None) -> ProbeResult:
    """
    探测**一个**地址，把结果装进 ProbeResult。

    注意职责划分：这个函数只负责"收集数据"，不做任何判断。
    判断交给 classify()，那样才能脱离网络做单元测试。

    extra_portal / extra_auth 来自 local/portal.json 的可选配置；
    没配置时是 None，判定逻辑会自动回退到内置的通用特征。
    """
    url = spec.get("url", "")
    result = ProbeResult(
        name=spec.get("name") or url,
        url=url,
        is_https=url.lower().startswith("https://"),
        expect_status=spec.get("expect_status", 200),
        expect_body=spec.get("expect_body", ""),
        extra_portal_markers=list(extra_portal or []),
        extra_auth_markers=list(extra_auth or []),
    )

    recorder = _RedirectRecorder()
    # 故意禁用系统代理：避免某些代理软件干扰判断，让结果更"干净"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), recorder)

    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": config.HTTP_PROBE_UA,
            "Cache-Control": "no-cache",
            "Pragma": "no-cache",
        },
    )

    started = time.monotonic()
    try:
        with opener.open(request, timeout=timeout) as response:
            result.status = response.status
            result.body = response.read(config.HTTP_PROBE_MAX_BODY).decode("utf-8", "replace")
            result.final_url = response.geturl()
    except urllib.error.HTTPError as exc:
        # 4xx/5xx 也算"收到了响应"。正文里可能就藏着登录页的线索，所以照读不误。
        # （注意：HTTPError 是 URLError 的子类，必须写在前面才能被正确捕获）
        result.status = exc.code
        result.final_url = exc.geturl() if hasattr(exc, "geturl") else url
        try:
            result.body = exc.read(config.HTTP_PROBE_MAX_BODY).decode("utf-8", "replace")
        except Exception:                        # noqa: BLE001
            result.body = ""
    except urllib.error.URLError as exc:
        result.error = str(exc.reason)
        result.error_kind = _error_kind(exc.reason)
    except (TimeoutError, socket.timeout):
        result.error = "请求超时"
        result.error_kind = "timeout"
    except OSError as exc:
        result.error = f"网络错误（{type(exc).__name__}）"
        result.error_kind = "connect"

    result.cost = time.monotonic() - started
    return result


def _looks_like_portal(probe: ProbeResult) -> bool:
    """这一个探测点是否已经暴露了认证门户的特征。"""
    if probe.redirected:
        return True
    if probe.connected and not probe.matched and probe.has_portal_marker:
        return True
    return False


def _check_https(timeout: float) -> ProbeResult:
    """
    HTTPS 交叉验证（第二阶段新增）。

    这里看的不是"正文对不对"，而是**能不能建立起一张可信的证书**：
        * 连接成功     -> 真的能上网（这是正面证据）
        * 证书校验失败 -> 中间有设备在拦截，几乎可以确定是认证门户
    所以 classify() 只用它的 connected / error_kind，不用 matched。
    """
    return _probe_one(
        {
            "name": "HTTPS 交叉验证",
            "url": config.HTTPS_CHECK_URL,
            "expect_status": 0,        # 不使用状态码比对（原因见上）
            "expect_body": "",
        },
        timeout,
    )


def _summarize_probes(probes: list, https) -> str:
    """把多个探测点的结果压缩成一句话，给界面明细行显示。"""
    if not probes:
        return "没有可用的探测点"

    redirected = [p for p in probes if p.redirected]
    if redirected:
        target = host_of(redirected[0].final_url) or _shorten(redirected[0].final_url, 40)
        return f"请求被跳转到 {target}（疑似认证门户）"

    marked = [p for p in probes if p.connected and not p.matched and p.has_portal_marker]
    if marked:
        return f"{marked[0].name} 返回了登录页面内容"

    matched = [p for p in probes if p.matched]
    if matched:
        text = f"{len(matched)}/{len(probes)} 个探测点正常"
        if https is not None:
            text += "，HTTPS 验证" + ("通过" if https.connected else "未通过")
        return text

    if all(not p.connected for p in probes):
        return f"{len(probes)} 个探测点均无法连接（{probes[0].error or '失败'}）"

    # 有响应、但内容或状态码不符合预期：把实际拿到什么说清楚，便于排查
    connected = [p for p in probes if p.connected]
    if connected:
        first = connected[0]
        return (f"{first.name} 返回 HTTP {first.status}，"
                f"与预期的 {first.expect_status} 不符")

    return f"{len(matched)}/{len(probes)} 个探测点符合预期"


def _probe_step_status(ev: Evidence) -> str:
    """第 5 步在界面上显示什么颜色。"""
    if ev.redirected_probes or ev.https_cert_error:
        return STATUS_WARN                                   # 门户：橙色
    if any(p.connected and not p.matched and p.has_portal_marker for p in ev.probes):
        return STATUS_WARN
    if ev.matched_probes:
        return STATUS_OK                                     # 真通：绿色
    if ev.all_probes_failed:
        return STATUS_FAIL                                   # 全连不上：红色
    return STATUS_WARN                                       # 其余：橙色


def _probe_http_targets(cancel_event=None, budget: float = None,
                        extra_portal=None, extra_auth=None):
    """
    依次探测配置里的多个连通性检测地址，收集网页访问方面的证据。

    策略（第二阶段新增）：
        * **一旦发现门户特征就立刻收工** —— 已经能下结论了，没必要再等
        * 所有探测点共用一份整步预算，防止等待时间被"乘起来"
        * 只有当某个探测点"完全符合预期"时，才额外做一次 HTTPS 交叉验证
          （HTTPS 无法被门户透明劫持，能通就是真的连上网了）

    返回：(探测结果列表, HTTPS 结果或 None, 给界面看的一句说明, 总耗时)
    """
    if budget is None:
        budget = config.HTTP_STEP_BUDGET

    started = time.monotonic()
    deadline = started + budget
    probes = []
    https_result = None
    total = len(config.HTTP_PROBES)
    tried = 0

    for spec in config.HTTP_PROBES:
        _raise_if_cancelled(cancel_event)

        remaining = deadline - time.monotonic()
        if remaining <= 0.3:
            break

        # 把剩余预算平摊给还没试过的探测点，保证整步不超 HTTP_STEP_BUDGET
        timeout = min(config.HTTP_TIMEOUT, remaining / max(1, total - tried))
        tried += 1

        probe = _probe_one(spec, timeout, extra_portal, extra_auth)
        probes.append(probe)

        if _looks_like_portal(probe):
            break                                # 已经拿到门户证据，不必再试别的

    # 有探测点完全正常 → 用 HTTPS 交叉验证一次（预算同样从这一步里出）
    if any(p.matched for p in probes):
        _raise_if_cancelled(cancel_event)
        remaining = deadline - time.monotonic()
        if remaining > 0.5:
            https_result = _check_https(min(config.HTTPS_CHECK_TIMEOUT, remaining))

    cost = time.monotonic() - started
    return probes, https_result, _summarize_probes(probes, https_result), cost


# ============================================================
# 四态判定（第二阶段核心）：把证据判成 online / portal / offline / unknown
# ============================================================
def _portal_probe_target(extras: dict) -> str:
    """
    找出"该去问哪一个认证页面"。

    优先用 local/portal.json 里 login.portal_page（登录流程用的那个），
    其次退回 portal_url。两者都必须通过地址安全检查。
    """
    candidates = []
    login = extras.get("login") if isinstance(extras, dict) else None
    if isinstance(login, dict):
        candidates.append(str(login.get("portal_page", "")).strip())
    candidates.append(portal.load_override())

    for url in candidates:
        if url and portal.is_safe_url(url):
            return url
    return ""


def _probe_portal_page(url: str, extra_portal=None, extra_auth=None,
                       timeout: float = None,
                       cancel_event=None) -> ProbeResult:
    """
    直接访问"你已经配置好的认证页面"，问它到底是登录页还是已登录页。

    ★ 为什么必须在检测流程里做这一步 ★
        认证网关在"还没登录"的时候，经常把 DNS 也一起掐掉。
        而我们的连通性探测点用的都是域名（connect.rom.miui.com 之类），
        DNS 一死，请求连发都发不出去（getaddrinfo failed），
        自然也就抓不到"被跳转到登录页"这个现象。

        结果就是：真正的病因明明是"需要登录认证"，程序却报"网络断开"，
        于是自动登录永远不会被触发 —— 这正是之前真实校园网测试暴露的问题。

        而你配置的认证页面是 **IP 字面量地址**（例如 http://192.0.2.10/example-portal），
        不需要 DNS、也不怕网关拦截：直接问它，就能拿到确定答案。

    返回 ProbeResult。连不上时 connected 为 False，此时不作任何判断。
    """
    if timeout is None:
        timeout = config.HTTP_TIMEOUT

    result = ProbeResult(
        name="校园网认证页面",
        url=url,
        is_https=url.lower().startswith("https://"),
        expect_status=200,
        # 故意留空：认证页面的正文不可能为空，所以它的 matched 永远是 False，
        # 不会污染"探测点符合预期"这个正面证据。
        expect_body="",
        extra_portal_markers=list(extra_portal or []),
        extra_auth_markers=list(extra_auth or []),
    )

    if cancel_event is not None and cancel_event.is_set():
        result.error = "已取消"
        result.error_kind = "cancelled"
        return result

    recorder = _RedirectRecorder()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), recorder)
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": config.HTTP_PROBE_UA,
            "Cache-Control": "no-cache",
            "Pragma": "no-cache",
        },
    )

    started = time.monotonic()
    try:
        with opener.open(request, timeout=timeout) as response:
            result.status = response.status
            result.body = response.read(config.HTTP_PROBE_MAX_BODY).decode("utf-8", "replace")
            result.final_url = response.geturl()
    except urllib.error.HTTPError as exc:
        # 4xx/5xx 也算"收到了响应"，正文里可能有线索
        result.status = exc.code
        result.final_url = exc.geturl() if hasattr(exc, "geturl") else url
        try:
            result.body = exc.read(config.HTTP_PROBE_MAX_BODY).decode("utf-8", "replace")
        except Exception:                        # noqa: BLE001
            result.body = ""
    except urllib.error.URLError as exc:
        result.error = str(exc.reason)
        result.error_kind = _error_kind(exc.reason)
    except (TimeoutError, socket.timeout):
        result.error = "请求超时"
        result.error_kind = "timeout"
    except OSError as exc:
        result.error = f"网络错误（{type(exc).__name__}）"
        result.error_kind = "connect"

    result.cost = time.monotonic() - started
    return result


def portal_authenticated_now(extras: dict = None, timeout: float = None) -> bool:
    """
    快速问一次门户：当前是不是已经登录了？

    用途：跨程序互斥里的"重复提交"防护。
        两个连接程序（本项目与桌面上的 PowerShell 版）共用一把命名互斥量。
        先拿到锁的那个提交登录，后拿到锁的那个**先复查一次** —— 如果网络已经
        通了，就没必要再提交一遍同样的凭据。这个函数就是那次复查。

    为什么放在本模块而不是 auth.py？
        判断"已登录"要靠 local/portal.json 里的 authenticated_markers，
        而解析这份配置、探测认证页面的逻辑本来就在本模块里，复用最自然。

    返回：
        True  —— 确定已登录
        False —— 其它一切情况（连不上、没配置、拿到的就是登录页）
                 复查只用来"省掉一次多余的提交"，绝不能因为复查本身失败
                 就把正常的登录流程挡掉，所以这里对失败一律返回 False。
    """
    if extras is None:
        extras = portal.load_extra()
    if not isinstance(extras, dict):
        return False

    target = _portal_probe_target(extras)
    if not target:
        return False

    if timeout is None:
        # 复查要快：它只是"顺带问一句"，不该让自动登录多等好几秒
        timeout = min(config.HTTP_TIMEOUT, 4.0)

    page = _probe_portal_page(
        target,
        extra_portal=extras.get("portal_markers"),
        extra_auth=extras.get("authenticated_markers"),
        timeout=timeout)

    # 只记录探测结果，不写门户地址（地址里可能带会话令牌）。
    activity.log(f"互斥锁内复查：connected={page.connected} "
                 f"已登录特征={page.has_auth_marker}")
    return bool(page.has_auth_marker)


def classify(ev: Evidence) -> Verdict:
    """
    【纯函数，不联网】根据收集到的证据，判定当前属于四种状态中的哪一种。

    判定顺序**不能随便调换**，理由逐条写在下面。

    为什么要单独拆成纯函数？
        因为判定规则是这个项目里最容易出错、最需要反复推敲的部分。
        拆成纯函数以后，就可以用"伪造的证据"做单元测试，
        不需要真的断网、真的接校园网，也能验证四条分支全都正确。
    """
    reasons = []

    # ---------- ① 网络完全断开：连 IP 都没有 ----------
    if not ev.has_ip:
        if ev.dhcp_failed:
            advice = (
                f"网卡只拿到了系统自动分配的地址（{ev.ip}），说明没有从路由器或学校的"
                "地址分配服务拿到有效 IP。可以尝试：\n"
                "① 断开 WiFi 再重新连接一次；\n"
                "② 确认连的是学校的学生网络，而不是访客网络或其他网络；\n"
                "③ 重启一下无线网卡（设置 → 网络和 Internet → 高级网络设置）。"
            )
            return Verdict(CONN_OFFLINE, "网络未连接（未取到 IP）", advice,
                           ["网卡只拿到了 169.254 开头的自动分配地址"])

        advice = (
            "本机没有拿到有效的 IP 地址。请依次检查：\n"
            "① 网线是否插好，或无线是否已连接到正确的 WiFi；\n"
            "② 网络适配器是否被禁用（设置 → 网络和 Internet → 高级网络设置）；\n"
            "③ 可以试着开关一次飞行模式，强制重新获取地址。"
        )
        return Verdict(CONN_OFFLINE, "未检测到可用的网络连接", advice,
                       ["没有检测到有效的本机 IP 地址"])

    # ---------------- 从这里开始，本机已经有 IP 了 ----------------

    # ---------- ② 需要认证：把"硬证据"和"间接线索"分开 ----------
    # 为什么这一步要排在"能上网"前面？
    #     学校可能把某个探测点放进了白名单，于是出现"一个探测点正常、
    #     另一个被跳转"的矛盾情况。这时候用户实际上是**上不了网的**，
    #     判成"需要认证"才不会误导他去做无用的排查。
    #
    # 为什么还要分强弱？
    #     因为有几条线索其实存在别的解释。把"疑似"当成"确定"说出来，
    #     会把用户引向错误的处理方式 —— 宁可说"疑似"，也不要武断。
    strong_reasons = []      # 硬证据：几乎不可能是别的原因
    weak_reasons = []        # 间接线索：还有别的解释

    # ---------- ⓪ 最硬的证据：直接问过你配置的那个认证页面 ----------
    #
    # 为什么把它放在最前面？
    #     它是"门户亲口说的话"，比任何间接推断都可靠；
    #     而且它是 IP 字面量地址，**不需要 DNS** ——
    #     认证网关把 DNS 一起掐掉的时候（此时所有域名探测点连请求都发不出去），
    #     只有这一步还能问出确定的答案。
    #     缺了它，真实校园网里"需要认证"就会被误报成"网络断开"，
    #     自动登录也就永远不会被触发。
    if ev.portal_page_says_login:
        page = ev.portal_page
        hit = "本机配置的门户特征" if page.has_custom_portal_marker else "登录页面特征"
        reasons.append(
            f"直接访问认证页面 {host_of(page.url)}，返回内容命中了{hit}")
        hint = page.url
        advice = (
            "已经直接问过你配置的认证页面，它返回的就是登录页 —— 可以确定需要登录。\n"
            "如果开启了自动登录，程序会用保存的凭据提交一次；"
            "也可以点下面的「打开校园网认证页」自己登录。"
        )
        return Verdict(CONN_PORTAL, "确认检测到校园网认证页面",
                       advice, reasons, hint, CONF_HIGH)

    if ev.portal_page_says_authed:
        page = ev.portal_page
        if ev.matched_probes or (ev.https is not None and ev.https.connected):
            reasons.append(f"认证页面 {host_of(page.url)} 显示已登录，且外网探测正常")
            advice = (
                f"本机联网正常，可以正常访问互联网。当前 IP：{ev.ip}\n"
                "提示：校园网的登录状态可能过期，之后若突然上不了网，重新检测一次即可。"
            )
            return Verdict(CONN_ONLINE, "网络连接正常", advice, reasons)

        # 登录了但外网仍然不通 —— 如实说出来，不要谎报"网络正常"
        reasons.append(f"认证页面 {host_of(page.url)} 显示已登录，但外网探测全部失败")
        advice = (
            "校园网这边显示你已经登录了，但外网还是连不通。\n"
            "可能是学校出口故障，或者本机 DNS 设置有问题。\n"
            "可以稍后重新检测；如果一直这样，试试打开一个网页看看浏览器里的提示。"
        )
        return Verdict(CONN_UNKNOWN, "校园网已登录，但外网仍然不通",
                       advice, reasons, page.url, CONF_MEDIUM)

    # 硬证据 1：请求被跳转到了别的主机
    for probe in ev.redirected_probes:
        strong_reasons.append(f"{probe.name} 的请求被跳转到 {host_of(probe.final_url)}")

    # 硬证据 2：拿回来的正文是登录页面
    # 这里优先看"本机配置的门户特征"：命中它就等于拿到了该门户的指纹，
    # 比通用关键字确定得多，可以直接说"确认"。
    for probe in ev.probes:
        if not (probe.connected and not probe.matched and not probe.redirected):
            continue
        if probe.has_custom_portal_marker:
            strong_reasons.append(
                f"{probe.name} 的内容命中了本机配置的门户特征（确认是登录页）")
            break
        if probe.has_portal_marker:
            strong_reasons.append(f"{probe.name} 返回的是登录页面内容")
            break

    # 硬证据 3：HTTPS 证书被中间设备拦截
    if ev.https_cert_error:
        strong_reasons.append("HTTPS 证书校验失败，说明有设备在中间拦截流量")

    # 间接线索：公网域名被解析成了内网地址。
    # 这确实很像认证网关接管了 DNS，但"DNS 服务器自身配置异常"也会造成同样现象，
    # 所以只能算线索 —— 结论里必须说"疑似"。
    if ev.dns_private:
        shown = ev.dns_ips[0] if ev.dns_ips else "内网地址"
        weak_reasons.append(
            f"公网域名 {ev.dns_host or '（测试域名）'} 被解析成了内网地址 {shown}，"
            "可能是认证网关接管了 DNS")

    if strong_reasons or weak_reasons:
        hint = ev.redirected_probes[0].final_url if ev.redirected_probes else ""
        reasons.extend(strong_reasons or weak_reasons)

        if strong_reasons:
            if ev.custom_portal_confirmed:
                headline = "确认检测到校园网认证页面"
                advice = (
                    "页面内容命中了你在本地配置里写的门户特征 —— 可以确定这就是登录页。\n"
                    "点下面的「打开校园网认证页」，在浏览器里完成登录，然后回来重新检测。\n"
                    "提示：本版本不会代替你提交任何登录表单。"
                )
            else:
                headline = "已连上网络，但需要登录认证"
                advice = (
                    "网络请求被拦截并跳转到了登录页面，这是校园网要求先登录的典型表现。\n"
                    "可以点下面的「打开校园网认证页」，用浏览器完成登录，然后回来重新检测。\n"
                    "提示：本版本不会代替你提交任何登录表单。"
                )
            return Verdict(CONN_PORTAL, headline, advice, reasons, hint, CONF_HIGH)

        advice = (
            "发现了一条线索：域名解析结果不太正常，可能是认证网关接管了 DNS。\n"
            "但这还不足以确定 —— DNS 服务器自身配置异常也会有类似表现。\n"
            "建议点下面的「打开校园网认证页」用浏览器确认：如果弹出登录页，"
            "那就是需要登录；如果直接能上网，那就是 DNS 设置的问题。"
        )
        return Verdict(CONN_PORTAL, "已连上网络，疑似需要登录认证",
                       advice, reasons, hint, CONF_MEDIUM)

    # ---------- ③ 已正常联网：必须有"正面证据" ----------
    # 注意：TCP 握手成功**不能**算正面证据 —— 认证网关会代替目标服务器
    # 完成握手，所以"握手成功"在有门户的网络里也会出现。真正可靠的证据是
    # "探测点返回了我们预期的内容"，门户不可能恰好返回那段特定文字。
    matched = ev.matched_probes
    if matched or ev.auth_marker_seen:
        if ev.auth_marker_seen:
            # 本地配置的"已认证"特征出现了 —— 门户自己说你已经登录了，
            # 这是比"探测点内容符合预期"更直接的正面证据。
            reasons.append("页面里出现了本机配置的「已认证」特征，说明当前已经登录")
        if matched:
            reasons.append(f"{len(matched)}/{len(ev.probes)} 个探测点返回了预期内容")
        if ev.https is not None and ev.https.connected:
            reasons.append("HTTPS 交叉验证通过（证书可信）")
        advice = (
            f"本机联网正常，可以正常访问互联网。当前 IP：{ev.ip}\n"
            "提示：校园网的登录状态可能过期，之后若突然上不了网，重新检测一次即可。"
        )
        return Verdict(CONN_ONLINE, "网络连接正常", advice, reasons)

    # ---------- ④ DNS 异常：能连通 IP，却解析不出域名 ----------
    # 判据：网络路径本身是通的（TCP 连 IP 成功），但域名解析失败。
    # 用户遇到的表现通常是"能上 QQ / 微信，但网页打不开"。
    #
    # 注意：这一支**绝不说"需要认证"**。DNS 失败有很多种原因，
    # 认证网关只是其中一种可能，证据不足以断言，所以只说 DNS 异常。
    if ev.tcp_ok and not ev.dns_ok:
        reasons.append("能够连通外部 IP 地址，但域名解析失败")
        if ev.dns_servers:
            reasons.append(f"本机配置的 DNS 服务器：{'、'.join(ev.dns_servers[:2])}")
        advice = (
            "能连上外部的 IP 地址，但解析不出域名 —— 这是典型的 DNS 问题。\n"
            "常见原因与处理办法：\n"
            "① 本机 DNS 设置异常：可在「网络适配器」属性里把 DNS 改回「自动获取」；\n"
            "② 学校 DNS 服务器临时故障，稍等一会儿再试；\n"
            "③ 如果校园网需要先登录，也可能表现为解析失败 —— 可以点下面的\n"
            "   「打开校园网认证页」确认一下。"
        )
        return Verdict(CONN_DNS, "DNS 解析异常", advice, reasons, "", CONF_MEDIUM)

    # ---------- ⑤ 有 IP，但域名解析、外网、网页访问全都失败 ----------
    if not ev.dns_ok and not ev.tcp_ok and ev.all_probes_failed:
        reasons.append("域名解析、外网连通性、网页访问三项全部失败")
        advice = (
            f"本机已获得 IP（{ev.ip}），但域名解析、外网连接和网页访问全部失败。\n"
            "常见原因：\n"
            "① 校园网登录已过期（请用浏览器打开任意网页，看看是否弹出登录页）；\n"
            "② 学校出口网络临时故障；\n"
            "③ 本机网络设置异常，可尝试禁用再启用网络适配器。"
        )
        return Verdict(CONN_OFFLINE, "无法访问外网", advice, reasons)

    # ---------- ⑥ 其余情况：如实说"无法确定"，不硬猜 ----------
    # 与其把"其实不知道"塞进"外网可连通但网页异常"，不如老实说明。
    reasons.append("各项检测的结果互相矛盾，无法得出确定结论")
    if ev.tcp_ok:
        reasons.append("TCP 能连通，但网页内容不符合预期")
    if ev.all_probes_failed:
        reasons.append("所有探测点都没有返回内容（可能被静默丢弃）")

    advice = (
        "这次检测拿到的证据互相矛盾，程序无法确定网络状态。\n"
        "常见原因：认证网关静默丢弃了探测请求、系统代理或 VPN 干扰、"
        "或者探测目标网站自己出了故障。\n"
        "建议手动用浏览器打开任意网页看一下：如果弹出登录页，就是需要认证；"
        "如果网页能正常打开，那就是网络正常。"
    )
    return Verdict(CONN_UNKNOWN, "无法确定网络状态", advice, reasons)


def _environment_notes(ev: Evidence) -> str:
    """
    生成"环境影响"提示。

    这些提示**不改变结论本身**，但会影响结论的可信度，所以统一追加在建议的最后。
    比如：检测走的其实是 VPN 隧道，那结论描述的就是那条隧道，而不是校园无线网。
    """
    notes = []

    if ev.adapter_virtual:
        notes.append(
            "注意：当前使用的网卡看起来是虚拟网卡（虚拟机 / VPN / 隧道），"
            "检测结果描述的是它，不一定代表你所连的校园无线网。")

    if ev.gateway_in_subnet is False:
        notes.append(
            f"注意：默认网关（{ev.gateway}）和本机 IP（{ev.ip}）不在同一个子网，"
            "这通常是 VPN 或手工改过网络配置造成的，判断结果可能受影响。")

    return "\n".join(notes)


def _conclude(report: CheckReport) -> None:
    """
    把 classify() 的判定结果写回报告对象（界面只认 CheckReport）。

    保留这个函数名是为了兼容第一阶段的调用方式：run_full_check 仍然调 _conclude()。
    """
    verdict = classify(report.evidence)

    report.state = verdict.state
    report.level = STATE_TO_LEVEL.get(verdict.state, CONN_UNKNOWN)
    report.headline = verdict.headline
    report.advice = verdict.advice
    report.reasons = verdict.reasons
    report.confidence = verdict.confidence
    report.need_auth = (verdict.state == CONN_PORTAL)
    if verdict.portal_hint:
        report.portal_hint = verdict.portal_hint

    # 对"需要认证"和"无法确定"这两种情况，额外把判定依据告诉用户 ——
    # 这两种状态最需要用户理解"程序凭什么这么判断"。
    # （其余状态的依据已经显示在明细行的每一行里了）
    if verdict.reasons and verdict.state in (CONN_PORTAL, CONN_DNS, CONN_UNKNOWN):
        report.advice = f"{verdict.advice}\n判定依据：{'；'.join(verdict.reasons[:2])}"

    # 环境提示（虚拟网卡 / 网关不同网段）对任何状态都适用，统一追加在最后
    notes = _environment_notes(report.evidence)
    if notes:
        report.advice = f"{report.advice}\n{notes}"


def _apply_skipped_conclusion(report: CheckReport, skipped_keys: list) -> None:
    """
    有步骤因为超出总预算被跳过时，用它覆盖结论。

    为什么必须覆盖？
        被跳过的步骤并没有真实结果。如果还按常规逻辑下结论，
        就会把"没执行"当成"失败"，输出"网络不通"这种不准确的判断，
        把用户引到完全错误的排查方向上去。
    """
    report.level = STATUS_WARN
    report.headline = "检测超时，已提前结束"

    if len(skipped_keys) >= len(report.steps):
        # 全都没跑，就没必要把 5 个名字都列一遍了
        what = "所有检测步骤都没有执行"
    else:
        titles = []
        for key in skipped_keys:
            step = report.find_step(key)
            if step is not None:
                titles.append(step.title)
        what = f"以下步骤没有执行：{'、'.join(titles)}"

    # 注意 "20秒" 中间**不加空格**：
    # 界面上的文字是按空格断行的，一旦写成 "20 秒"，
    # 就有可能被拆成"……20"和"秒……"两行，读起来很别扭。
    report.advice = (
        f"检测耗时超过了安全上限（{config.TOTAL_BUDGET:.0f}秒），{what}。\n"
        "这通常说明网络响应非常慢，或者已经断网。\n"
        "可以先检查网线 / 无线连接是否正常，再重新点击「检测网络」。"
    )


# ============================================================
# 对外主入口
# ============================================================
def run_full_check(progress=None, cancel_event=None, initial_info=None,
                   initial_info_seconds=None) -> CheckReport:
    """
    执行一整轮网络检测。

    参数：
        progress     —— 回调函数。每当某一步有结果，就调用 progress(step)，
                        界面层用它来实时刷新那一行。注意：这个回调会在
                        **后台线程**里被调用，所以界面层不能直接在里面改 UI，
                        必须把数据塞进队列，交给主线程处理（见 ui/app.py）。
        cancel_event —— threading.Event 对象。用户关闭窗口时会被 set，
                        检测流程看到它就会尽快退出。
        initial_info —— 可选：启动时在后台刚读到的 LocalNetworkInfo。
                        自动检测会把它传进来，避免连续执行两次 ipconfig。
        initial_info_seconds —— 读取上面那份信息已经花掉的时间，仅用于统计。

    返回：CheckReport 对象（包含结论、5 个步骤、本机信息和分阶段耗时）
    """
    started = time.monotonic()
    report = CheckReport(steps=build_initial_steps())
    report.finished_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    report.timings = {
        "local_info": 0.0,
        "dns": 0.0,
        "tcp": 0.0,
        "http_probes": 0.0,
        "portal_page": 0.0,
        "total": 0.0,
    }

    # 第二阶段的"证据袋"：每一项检测往里填数据，最后由 classify() 统一下结论。
    # 检测流程只负责"收集"，不负责"判断" —— 这样判定规则才能被单独测试。
    evidence = Evidence()
    report.evidence = evidence

    # 读取本机可选的门户特征配置（local/portal.json 里的 portal_markers /
    # authenticated_markers）。没配置或配置无效时这里返回空列表，
    # 检测逻辑自动回退到内置通用特征 —— 也就是"配置缺失也能正常工作"。
    extras = portal.load_extra()
    timings = report.timings

    def emit(step: CheckStep) -> None:
        """更新报告里的某一步，并通知界面。"""
        report.update_step(step)
        if progress is not None:
            progress(step)

    def make(key: str, status: str, detail: str = "", cost: float = 0.0) -> CheckStep:
        """
        造一个步骤对象，标题自动从 build_initial_steps() 里取。

        好处：步骤名称只在 models.build_initial_steps() 里定义一次，
        不会出现"逻辑层和界面层两处名字写得不一样"的低级错误。
        """
        template = report.find_step(key)
        title = template.title if template is not None else key
        return _make_step(key, title, status, detail, cost)

    # ---- 总预算兜底 ----
    # 每开始一步之前都先看一眼总耗时。正常情况下永远不会超（最坏情况约 17.5 秒，
    # 推算过程写在 config.py 里），它是一条兜底线：万一将来新增了检测项、
    # 或者某个底层库没有遵守我们给它的超时，也不会让用户对着"检测中…"无限等下去。
    skipped_keys = []

    def over_budget() -> bool:
        """这一轮检测是不是已经超出总预算了。"""
        return (time.monotonic() - started) > config.TOTAL_BUDGET

    def skip(key: str) -> None:
        """把一个步骤标记成"因超预算而跳过"，并通知界面刷新那一行。"""
        skipped_keys.append(key)
        emit(make(key, STATUS_SKIP, "已跳过（超出总预算，避免长时间等待）"))

    def skip_early(key: str, detail: str) -> None:
        """因更快的路径已经得出结论而跳过（不是超预算，不能覆盖结论）。"""
        emit(make(key, STATUS_SKIP, detail))

    # ---- 开场：把 5 步全部标成"检测中"，让界面立刻有反应 ----
    for step in build_initial_steps():
        emit(CheckStep(key=step.key, title=step.title, status=STATUS_RUNNING))

    try:
        # ---------- 第 1 步：本机网络接口 ----------
        _raise_if_cancelled(cancel_event)
        info = report.info        # 先取一份，这样即使这一步被跳过，后面也能安全地读它
        step_started = time.monotonic()
        if over_budget():
            skip("local_ip")
        else:
            if initial_info is not None:
                # 启动预读已经拿到结果，直接复用，避免同一轮内重复运行 ipconfig。
                info = initial_info
                cost = float(initial_info_seconds or 0.0)
            else:
                info = local_info.get_network_info()
                cost = time.monotonic() - step_started
            report.info = info
            timings["local_info"] = round(cost, 3)

            # 把本机信息填进证据袋
            evidence.has_ip = info.has_ip
            evidence.ip = info.ip
            evidence.gateway = info.gateway
            evidence.subnet_mask = info.subnet_mask
            evidence.dhcp_failed = info.ip.startswith("169.254.")
            evidence.adapter_virtual = info.is_virtual_adapter
            # 网关和本机是否同网段：用来判断"结论可信度"的一条合理性校验
            evidence.gateway_in_subnet = _same_subnet(
                info.ip, info.gateway, info.subnet_mask)

            if info.has_ip:
                detail = info.ip
                if info.adapter:
                    detail += f"　·　{info.adapter}"
                if info.is_virtual_adapter:
                    detail += "（虚拟网卡）"
                emit(make("local_ip", STATUS_OK, detail, cost))
            elif info.ip.startswith("169.254."):
                emit(make(
                    "local_ip", STATUS_WARN,
                    f"{info.ip}（系统自动分配的地址，说明没有从路由器拿到 IP）", cost))
            else:
                emit(make("local_ip", STATUS_FAIL,
                          "没有检测到可用的网卡地址", cost))

        # ---------- 第 2 步：默认网关 ----------
        _raise_if_cancelled(cancel_event)
        if over_budget():
            skip("gateway")
        else:
            step_started = time.monotonic()
            if info.gateway:
                detail = info.gateway
                if info.dns_servers:
                    detail += f"　·　DNS {', '.join(info.dns_servers[:2])}"
                emit(make("gateway", STATUS_OK, detail,
                          time.monotonic() - step_started))
            elif info.has_ip:
                emit(make("gateway", STATUS_WARN,
                          "未读取到默认网关，可能只连接到了内网",
                          time.monotonic() - step_started))
            else:
                emit(make("gateway", STATUS_FAIL,
                          "未获取到（因为本机还没有 IP）",
                          time.monotonic() - step_started))

        if not evidence.has_ip:
            # 没有可用 IP 时，DNS / TCP / 网页都不可能成功。
            # 不再让这些步骤各自等满超时，直接如实跳过，交给自动重试。
            for key in ("dns", "tcp", "http"):
                if over_budget():
                    skip(key)
                else:
                    skip_early(key, "没有可用 IP，已跳过（等待网络就绪后自动重试）")
        elif over_budget():
            # 本机信息 / 网关阶段已经超出总预算。
            skip("http")
            skip("dns")
            skip("tcp")
        else:
            # ---------- 先做网页探测：它最快能区分 online / portal ----------
            # 原来的顺序是 DNS → 外网 TCP → 网页。未登录时 DNS 往往一起失灵，
            # 真正有用的证据反而是网页探测和 IP 字面量的认证页面；把网页探测
            # 提前，并在已经确认需要认证时跳过 DNS / TCP，可以少等十几秒。
            _raise_if_cancelled(cancel_event)
            probes, https_result, http_detail, http_cost = _probe_http_targets(
                cancel_event,
                extra_portal=extras["portal_markers"],
                extra_auth=extras["authenticated_markers"])
            evidence.probes = probes
            evidence.https = https_result
            timings["http_probes"] = round(http_cost, 3)
            emit(make("http", _probe_step_status(evidence), http_detail, http_cost))

            state_after_http = classify(evidence).state
            remaining_skipped = False

            if state_after_http == CONN_PORTAL:
                # 网页本身已经露出了门户特征（跳转/登录页/证书拦截），
                # 结论在 classify() 中排在 DNS/TCP 前面，继续探测不会改变它。
                for key in ("dns", "tcp"):
                    skip_early(key, "网页探测已确认需要认证，优先转入登录；无需继续等待")
                remaining_skipped = True
            elif over_budget():
                skip("dns")
                skip("tcp")
                remaining_skipped = True
            else:
                # 只有在还没确认联网、也没确认需要认证时，才去直接问配置的认证页面。
                # 已经联网时完全不会多发这一次认证页请求。
                if state_after_http != CONN_ONLINE:
                    target = _portal_probe_target(extras)
                    if target:
                        _raise_if_cancelled(cancel_event)
                        page_started = time.monotonic()
                        page = _probe_portal_page(
                            target,
                            extra_portal=extras["portal_markers"],
                            extra_auth=extras["authenticated_markers"],
                            cancel_event=cancel_event)
                        timings["portal_page"] += round(
                            time.monotonic() - page_started, 3)
                        evidence.portal_page = page
                        # 只记录主机和判断结果，不把可能带令牌的完整地址写进日志。
                        activity.log(
                            "检测：已询问配置的认证页面 -> "
                            f"connected={page.connected} status={page.status} "
                            f"登录页特征={page.has_custom_portal_marker or page.has_portal_marker} "
                            f"已登录特征={page.has_auth_marker} "
                            f"错误={page.error or page.error_kind or '无'}")

                if classify(evidence).state == CONN_PORTAL:
                    for key in ("dns", "tcp"):
                        if over_budget():
                            skip(key)
                        else:
                            skip_early(key, "认证页面已确认需要登录，优先转入登录；无需继续等待")
                    remaining_skipped = True

            if not remaining_skipped:
                # ---------- DNS 域名解析（只在还不能下结论时执行）----------
                _raise_if_cancelled(cancel_event)
                if over_budget():
                    skip("dns")
                else:
                    step_started = time.monotonic()
                    deadline = step_started + config.DNS_STEP_BUDGET
                    resolved_host, resolved_ips, last_error = "", [], "未执行"
                    tried = 0
                    for host in config.DNS_HOSTS:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0.2:
                            break
                        # 把剩余预算平摊给还没试过的域名：
                        # 既保证每个域名都有机会被解析，又保证整步不超过 DNS_STEP_BUDGET
                        timeout = min(config.DNS_TIMEOUT,
                                      remaining / max(1, len(config.DNS_HOSTS) - tried))
                        tried += 1
                        ok, result = _resolve_host(host, timeout)
                        if ok and result:
                            resolved_host, resolved_ips = host, result
                            break
                        last_error = result if isinstance(result, str) else "解析失败"

                    # 关键校验：公网域名如果被解析成内网地址，
                    # 说明 DNS 被网络里的设备接管了 —— 这是一条"需要认证"线索。
                    private_hits = [ip for ip in resolved_ips if _is_private_ip(ip)]

                    evidence.dns_ok = bool(resolved_host)
                    evidence.dns_host = resolved_host
                    evidence.dns_ips = resolved_ips
                    evidence.dns_private = bool(resolved_host and private_hits)
                    evidence.dns_error = last_error
                    evidence.dns_servers = list(info.dns_servers)

                    dns_cost = time.monotonic() - step_started
                    timings["dns"] = round(dns_cost, 3)
                    if evidence.dns_private:
                        emit(make("dns", STATUS_WARN,
                                  f"{resolved_host} → {private_hits[0]}"
                                  "（内网地址，DNS 疑似被网络设备接管）", dns_cost))
                    elif resolved_host:
                        emit(make("dns", STATUS_OK,
                                  f"{resolved_host} → {resolved_ips[0]}", dns_cost))
                    else:
                        emit(make("dns", STATUS_FAIL,
                                  f"解析失败：{last_error}", dns_cost))

                _raise_if_cancelled(cancel_event)
                if over_budget():
                    skip("tcp")
                elif classify(evidence).state == CONN_PORTAL:
                    # DNS 被接管这类线索已经足以按原规则判成"需要认证"，
                    # 外网 TCP 结论不会改变它，先别让用户为这一步再等 5 秒。
                    skip_early("tcp", "DNS 证据已指向认证门户，优先转入登录；无需继续等待")
                else:
                    # ---------- 外网连通性 ----------
                    tcp_ok, tcp_detail, tcp_cost = _check_tcp_targets(cancel_event)
                    evidence.tcp_ok = tcp_ok
                    evidence.tcp_detail = tcp_detail
                    timings["tcp"] = round(tcp_cost, 3)
                    emit(make("tcp", STATUS_OK if tcp_ok else STATUS_FAIL,
                              tcp_detail, tcp_cost))

    except CheckCancelled:
        # 用户主动取消：不生成结论，直接原样返回（界面会自己处理）
        report.level = STATUS_WARN
        report.headline = "检测已取消"
        report.advice = "你取消了本次检测，可以随时重新点击「检测网络」。"
        report.duration = time.monotonic() - started
        timings["total"] = round(report.duration, 3)
        report.finished_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        return report

    # ---------- 汇总结论 ----------
    _conclude(report)
    if skipped_keys:
        # 有步骤因为超预算没跑，必须覆盖上面的结论：
        # 否则会拿"没执行"当"失败"，给出"网络不通"这种不准确的判断。
        _apply_skipped_conclusion(report, skipped_keys)
    report.duration = time.monotonic() - started
    timings["total"] = round(report.duration, 3)
    report.finished_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    activity.log(
        f"检测完成：state={report.state} headline={report.headline} "
        f"dns_ok={report.evidence.dns_ok} tcp_ok={report.evidence.tcp_ok} "
        f"匹配探测点={len(report.evidence.matched_probes)} "
        f"用时={report.duration:.2f}s")
    activity.log(
        "耗时统计：网络检测={:.3f}s（本机信息={:.3f}s，DNS={:.3f}s，"
        "外网连通={:.3f}s，网页探测={:.3f}s，门户探测={:.3f}s）".format(
            report.duration, timings["local_info"], timings["dns"],
            timings["tcp"], timings["http_probes"], timings["portal_page"]))
    return report
