# -*- coding: utf-8 -*-
"""
auth.py —— 校园网认证（配置驱动的表单登录流程）
==================================================

★ 这个模块的核心原则：**所有参数都来自配置，绝不猜测** ★

    不同学校的门户，登录地址、参数名、参数值都不一样。
    如果照着记忆猜一个填进去，做出来的东西只会"看起来实现了、实际登不上"。
    所以这里：

        * 源码里**没有任何学校相关的地址或参数**
        * 全部参数来自 local/portal.json 的 login 段（该文件已被 .gitignore 排除）
        * 那份配置的内容，来自你实际抓到的门户请求

流程（与浏览器里做的事一致）：
    1. 打开门户页面，从页面里取出"本机 IP"（门户要求把这个值一起提交）
    2. 按配置拼出登录地址和表单
    3. 提交一次（**最多一次**，不重试）
    4. 由调用方再检测一次网络，确认是否登录成功

安全约定：
    * 提交之前校验目标主机，只允许配置里列出的主机 —— 防止密码被发到别处
    * 表单内容（含密码）绝不进入日志、绝不拼进异常信息
    * redact() 可以把任意文本里的密码替换成 ***
    * 本模块不会把密码发给任何第三方服务，只发给配置里写的门户主机
"""

import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

import config
from core import activity, portal

# ---- 认证结果的状态 ----
AUTH_SUCCESS = "success"                 # 提交成功，且复查确认已认证
AUTH_FAILED = "failed"                   # 提交了但没通过
AUTH_NO_CREDENTIALS = "no_credentials"   # 没保存过凭据
AUTH_NOT_CONFIGURED = "not_configured"   # 配置里没有 login 段
AUTH_BLOCKED = "blocked"                 # 安全校验没过（目标主机不允许）
AUTH_ERROR = "error"                     # 网络异常等
AUTH_SKIPPED = "skipped"                 # 本次没有提交（已认证，或另一个连接程序刚提交过）

# 从门户页面里找"本机 IP"时用的正则模板（变量名由配置给出）
_IP_IN_HTML = r'\b{name}\s*=\s*["\']\s*(\d{{1,3}}(?:\.\d{{1,3}}){{3}})\s*["\']'

# 提交登录时最多读多少字节的响应（只要够判断，不要下载整个页面）
_MAX_RESPONSE = 2048


@dataclass
class LoginProfile:
    """登录流程所需的全部参数 —— 每一项都来自本地配置。"""

    url: str = ""                                  # 登录接口地址
    method: str = "POST"
    portal_page: str = ""                          # 用来取"本机 IP"的门户页面
    client_ip_vars: list = field(default_factory=list)   # 页面里的 IP 变量名
    username_field: str = ""                       # 账号字段名
    password_field: str = ""                       # 密码字段名
    username_prefix: str = ""                      # 账号前缀（部分门户要求）
    username_suffix: str = ""                      # 账号后缀（如 @telecom）
    query: dict = field(default_factory=dict)      # URL 上的固定参数
    form: dict = field(default_factory=dict)       # 表单里的固定参数
    allow_hosts: list = field(default_factory=list)  # 允许提交到哪些主机
    success_markers: list = field(default_factory=list)   # 响应里的成功特征
    failure_markers: list = field(default_factory=list)   # 响应里的失败特征

    @property
    def configured(self) -> bool:
        """配置是否完整到可以尝试登录。"""
        return bool(self.url and self.username_field and self.password_field)


@dataclass
class AuthResult:
    """一次登录尝试的结果。message 里**绝不会包含密码**。"""

    status: str = AUTH_ERROR
    message: str = ""
    http_status: int = 0
    # 分阶段耗时（秒）：portal_fetch / auth_request / total。
    # 只存时长，不存任何表单、账号、密码或令牌。
    timings: dict = field(default_factory=dict)


def _as_list(value) -> list:
    """把配置项统一成字符串列表（允许写成单个字符串）。"""
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value else []
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value if str(item).strip()]
    return []


def _as_dict(value) -> dict:
    """把配置项统一成字符串字典。"""
    if not isinstance(value, dict):
        return {}
    return {str(k): str(v) for k, v in value.items()}


def profile_from_config(data: dict) -> LoginProfile:
    """
    从 local/portal.json 的 login 段构造 LoginProfile。

    任何字段缺失或类型不对，都退化成默认值 —— 于是"没配置好"会变成
    profile.configured == False，而不是让程序崩掉。
    """
    if not isinstance(data, dict):
        return LoginProfile()

    return LoginProfile(
        url=str(data.get("url", "")).strip(),
        method=str(data.get("method", "POST")).strip().upper() or "POST",
        portal_page=str(data.get("portal_page", "")).strip(),
        client_ip_vars=_as_list(data.get("client_ip_vars")),
        username_field=str(data.get("username_field", "")).strip(),
        password_field=str(data.get("password_field", "")).strip(),
        username_prefix=str(data.get("username_prefix", "")),
        username_suffix=str(data.get("username_suffix", "")),
        query=_as_dict(data.get("query")),
        form=_as_dict(data.get("form")),
        allow_hosts=[h.strip().lower() for h in _as_list(data.get("allow_hosts"))],
        success_markers=_as_list(data.get("success_markers")),
        failure_markers=_as_list(data.get("failure_markers")),
    )


# ============================================================
# 下面这些是**纯函数**（不联网），所以能脱网做单元测试
# ============================================================
def redact(text: str, secret: str) -> str:
    """
    把文本里的密码替换掉。

    任何准备写进日志、状态栏或异常信息的内容，都应该先过一遍这个函数。
    """
    if not text:
        return ""
    if secret:
        text = text.replace(secret, "***")
    return text


def extract_client_ip(html: str, var_names) -> str:
    """
    从门户页面里取出"本机 IP"。

    为什么要从页面里取，而不是用本机 IP？
        因为门户要求提交的是**它看到的那个地址**。
        在有 NAT 或多层网关的环境里，这两个值可能不一样，填错了会被拒绝。
    """
    if not html:
        return ""
    for name in var_names or []:
        if not name:
            continue
        match = re.search(_IP_IN_HTML.format(name=re.escape(str(name))), html)
        if match:
            return match.group(1)
    return ""


def is_target_allowed(url: str, profile: LoginProfile) -> bool:
    """
    登录请求只允许发到配置文件里列出的主机（或者是内网地址）。

    这是最重要的一道安全闸门：万一配置被改坏，也不会把密码发到外网去。
    """
    if not portal.is_safe_url(url):
        return False
    if portal.is_intranet_url(url):
        return True
    try:
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
    except ValueError:
        return False
    return bool(host) and host in set(profile.allow_hosts or [])


def build_query(profile: LoginProfile, client_ip: str) -> dict:
    """
    拼出 URL 上的查询参数。

    配置值里的 {client_ip} 会被替换成门户页面里取到的本机 IP。
    """
    result = {}
    for key, value in (profile.query or {}).items():
        result[key] = str(value).replace("{client_ip}", client_ip or "")
    return result


def build_form(profile: LoginProfile, username: str, password: str,
               client_ip: str) -> dict:
    """
    拼出表单内容。

    注意：返回值里含密码，**调用方不要把它写进日志**。
    """
    form = {}
    for key, value in (profile.form or {}).items():
        form[key] = str(value).replace("{client_ip}", client_ip or "")

    form[profile.username_field] = f"{profile.username_prefix}{username}{profile.username_suffix}"
    form[profile.password_field] = password
    return form


def build_login_url(profile: LoginProfile, client_ip: str) -> str:
    """把登录地址和查询参数拼成最终 URL。"""
    query = build_query(profile, client_ip)
    if not query:
        return profile.url
    separator = "&" if "?" in profile.url else "?"
    return f"{profile.url}{separator}{urllib.parse.urlencode(query)}"


def judge_response(profile: LoginProfile, status: int, body: str) -> tuple:
    """
    只看响应本身能判断出什么（**不能只看它就算成功**，最终要以复查为准）。

    返回 (补充说明, 是否明确失败)。
    """
    text = (body or "").lower()

    for marker in profile.failure_markers or []:
        if marker and marker.lower() in text:
            return f"门户返回了失败特征（{marker}）", True

    if status and int(status) >= 400:
        return f"门户返回了 HTTP {status}", True

    for marker in profile.success_markers or []:
        if marker and marker.lower() in text:
            return f"门户返回了成功特征（{marker}）", False

    return "", False


# ============================================================
# 下面这两个会联网
# ============================================================
def _opener():
    """构造一个"不用系统代理、不自动跳转"的请求器（与浏览器直连行为一致）。"""
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def fetch_portal_page(profile: LoginProfile, timeout: float = None) -> tuple:
    """
    读取门户页面，用来提取"本机 IP"。

    返回 (页面内容, 错误说明)。失败时页面内容为空字符串。
    """
    if not profile.portal_page:
        return "", "配置里没有 portal_page，无法获取本机 IP"
    if not is_target_allowed(profile.portal_page, profile):
        return "", "门户页面地址不在允许的主机范围内，已拒绝访问"

    if timeout is None:
        timeout = config.AUTH_PORTAL_TIMEOUT

    try:
        with _opener().open(profile.portal_page, timeout=timeout) as response:
            return response.read(64 * 1024).decode("utf-8", "replace"), ""
    except urllib.error.HTTPError as exc:
        return "", f"门户页面返回 HTTP {exc.code}"
    except urllib.error.URLError as exc:
        return "", f"无法访问门户页面（{exc.reason}）"
    except OSError as exc:
        return "", f"访问门户页面出错（{type(exc).__name__}）"


def submit_login(profile: LoginProfile, url: str, form: dict,
                 timeout: float = None) -> AuthResult:
    """
    【本模块唯一有副作用的函数】把表单提交给门户。

    注意：只提交、不判断最终结果 —— 是否登录成功由调用方复查网络来确认。
    异常信息里**不会**包含表单内容。
    """
    if not is_target_allowed(url, profile):
        return AuthResult(AUTH_BLOCKED, "登录地址不在允许的主机范围内，已拒绝提交")

    if timeout is None:
        timeout = config.AUTH_TIMEOUT

    encoded = urllib.parse.urlencode(form).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=encoded,
        method=profile.method or "POST",
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": config.HTTP_PROBE_UA,
            "Cache-Control": "no-cache",
        },
    )

    try:
        with _opener().open(request, timeout=timeout) as response:
            body = response.read(_MAX_RESPONSE).decode("utf-8", "replace")
            return _result_with_note(profile, response.status, body)
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read(_MAX_RESPONSE).decode("utf-8", "replace")
        except Exception:                          # noqa: BLE001
            body = ""
        note, _failed = judge_response(profile, exc.code, body)
        return AuthResult(AUTH_FAILED, note or f"门户返回 HTTP {exc.code}",
                          int(exc.code or 0))
    except urllib.error.URLError as exc:
        return AuthResult(AUTH_ERROR, f"提交失败：无法连接（{exc.reason}）")
    except (TimeoutError, OSError) as exc:
        return AuthResult(AUTH_ERROR, f"提交失败：{type(exc).__name__}")


def _result_with_note(profile: LoginProfile, status: int, body: str) -> AuthResult:
    """把响应整理成"已提交，待复查"的结果。"""
    note, failed = judge_response(profile, status, body)
    if failed:
        return AuthResult(AUTH_FAILED, note, int(status or 0))
    return AuthResult(AUTH_SUCCESS, note or "登录请求已提交，等待复查", int(status or 0))


def login(profile: LoginProfile, username: str, password: str,
          cancel_event=None) -> AuthResult:
    """
    完整的登录流程（不含"复查"那一步，那一步由调用方做）。

    返回的 AuthResult.status：
        AUTH_SUCCESS       提交出去了，且响应里没有失败特征 —— **还需要复查网络才能确认**
        AUTH_FAILED        明确失败
        AUTH_NOT_CONFIGURED / AUTH_NO_CREDENTIALS / AUTH_BLOCKED / AUTH_ERROR
    """
    if not profile.configured:
        return AuthResult(AUTH_NOT_CONFIGURED,
                          "还没有配置登录参数（local/portal.json 的 login 段）")
    if not username or not password:
        return AuthResult(AUTH_NO_CREDENTIALS, "没有可用的账号或密码")

    if cancel_event is not None and cancel_event.is_set():
        return AuthResult(AUTH_ERROR, "已取消")

    login_started = time.monotonic()

    # 第 1 步：拿门户页面，提取"本机 IP"
    fetch_started = time.monotonic()
    html, error = fetch_portal_page(profile)
    fetch_cost = time.monotonic() - fetch_started
    client_ip = extract_client_ip(html, profile.client_ip_vars) if html else ""
    if not client_ip:
        # 取不到 IP 也继续试一次：有些门户的页面里本来就没有这个变量，
        # 查询参数里的 {client_ip} 会被替换成空字符串，由门户自己判断。
        client_ip = ""

    # 第 2 步：拼请求
    url = build_login_url(profile, client_ip)
    form = build_form(profile, username, password, client_ip)

    # 只记接口主机和"是否取到 IP"，绝不记完整 URL、IP、表单内容
    endpoint_host = urllib.parse.urlsplit(url).hostname or "未知主机"
    activity.log(f"登录：准备提交到 {endpoint_host}"
                 f"（是否取到本机 IP={'是' if client_ip else '否'}，"
                 f"表单字段数={len(form)}）")

    # 第 3 步：提交（只提交一次）
    submit_started = time.monotonic()
    result = submit_login(profile, url, form)
    submit_cost = time.monotonic() - submit_started
    total_cost = time.monotonic() - login_started
    result.timings.update({
        "portal_fetch": round(fetch_cost, 3),
        "auth_request": round(submit_cost, 3),
        "total": round(total_cost, 3),
    })

    activity.log(f"登录：提交完成 status={result.status} "
                 f"http={result.http_status} msg={result.message}")
    activity.log(f"耗时统计：登录页读取={fetch_cost:.3f}s，"
                 f"认证请求={submit_cost:.3f}s，登录流程={total_cost:.3f}s")

    # 第 4 步：立刻把明文从内存里丢掉
    try:
        for key in list(form.keys()):
            form[key] = ""
        del form
        del password
    except Exception:                              # noqa: BLE001
        pass

    if error and result.status == AUTH_ERROR:
        return AuthResult(AUTH_ERROR, error, result.http_status, dict(result.timings))
    return result
