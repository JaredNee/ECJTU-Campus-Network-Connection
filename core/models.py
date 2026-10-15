# -*- coding: utf-8 -*-
"""
models.py —— 数据结构定义
===========================

"数据"和"界面"要分家：
    逻辑层算完以后，把结果打包成这里定义的对象，交给界面层去显示。
    界面层不需要知道网络是怎么检测的，只要会读这些字段就行。

用到的语法：@dataclass
    它是 Python 标准库提供的一个"语法糖"。普通写法要写一大堆
    __init__、__repr__，用 @dataclass 只要列出字段和默认值，Python 自动帮你生成。
    对初学者来说，可以把它理解成"带默认值的、更省事的类"。
"""

from dataclasses import dataclass, field
from urllib.parse import urlsplit

# config 是一个"叶子模块"（它不导入项目里的任何东西），所以这里引用它不会造成循环导入。
# 这里只用到正文特征关键字，用于判断"拿回来的是不是登录页面"。
import config

# ============================================================
# 一、步骤状态常量
# ============================================================
# 用常量而不是直接写字符串 "ok"，好处是：写错了 Python 立刻报错，
# 而不是悄悄显示一个空白。这是避免"手滑打错字"的标准技巧。
STATUS_PENDING = "pending"   # 还没开始（界面上显示灰色的"等待中"）
STATUS_RUNNING = "running"   # 正在检测（蓝色"检测中…"）
STATUS_OK = "ok"             # 通过（绿色）
STATUS_WARN = "warn"         # 有异常但不算完全失败（橙色）
STATUS_FAIL = "fail"         # 失败（红色）
STATUS_SKIP = "skip"         # 因为超出总预算而没执行（灰色"已跳过"）
STATUS_UNKNOWN = "unknown"   # 信息不足，无法确定（灰色）—— 第二阶段新增

# 状态 -> 给用户看的中文，集中在这里，方便统一修改
STATUS_TEXT = {
    STATUS_PENDING: "等待中",
    STATUS_RUNNING: "检测中",
    STATUS_OK: "正常",
    STATUS_WARN: "注意",
    STATUS_FAIL: "失败",
    STATUS_SKIP: "已跳过",
    STATUS_UNKNOWN: "不确定",
}


# ============================================================
# 一之二、连接状态（第二阶段引入的"四态"）
# ============================================================
# 为什么要在 ok/warn/fail 之外再加一套？
#     ok/warn/fail 只回答"严不严重"，回答不了"到底是什么情况"。
#     "需要登录认证"和"网络完全断开"都会落到 warn 或 fail，
#     但用户该做的事完全不同 —— 一个要去登录，一个要去查网线。
#     所以这里引入一套语义明确的状态。
CONN_ONLINE = "online"      # 已正常联网
CONN_PORTAL = "portal"      # 连上了网络，但被认证门户拦住，需要登录
CONN_DNS = "dns"            # 能连通 IP，但域名解析不正常（典型：能上 QQ 却打不开网页）
CONN_OFFLINE = "offline"    # 网络完全断开
CONN_UNKNOWN = "unknown"    # 证据互相矛盾，无法确定

STATE_TEXT = {
    CONN_ONLINE: "已正常联网",
    CONN_PORTAL: "需要登录认证",
    CONN_DNS: "DNS 解析异常",
    CONN_OFFLINE: "网络未连接",
    CONN_UNKNOWN: "无法确定",
}

# 连接状态 -> 界面上用的"显示等级"（决定大圆点和标题的颜色）
STATE_TO_LEVEL = {
    CONN_ONLINE: STATUS_OK,
    CONN_PORTAL: STATUS_WARN,
    CONN_DNS: STATUS_WARN,          # DNS 有问题：网络是通的，但用不了，所以是"注意"级别
    CONN_OFFLINE: STATUS_FAIL,
    # "无法确定"用灰色：它表示"信息不足"，而不是"出错了"。
    # 这里和 STATUS_UNKNOWN 的字符串值相同，正好共用同一套灰色配色。
    CONN_UNKNOWN: STATUS_UNKNOWN,
}

# ============================================================
# 一之三、判定把握度
# ============================================================
# 用途只有一个：**别把话说满**。
#     有硬证据（被跳转 / 返回登录页 / 证书被拦截）时用 high，标题就说"需要登录认证"；
#     只有间接线索（比如 DNS 解析结果异常）时用 medium，标题要说"疑似"；
#     证据不足时用 low，标题直接说"无法确定"。
CONF_HIGH = "high"
CONF_MEDIUM = "medium"
CONF_LOW = "low"


# ============================================================
# 二、单个检测步骤
# ============================================================
@dataclass
class CheckStep:
    """代表检测流程里的一步，比如"默认网关"这一步。"""

    key: str                                   # 内部标识，如 "gateway"
    title: str                                 # 显示名称，如 "默认网关"
    status: str = STATUS_PENDING               # 当前状态
    detail: str = ""                           # 说明文字，如 "192.168.1.1"
    cost: float = 0.0                          # 这一步花了多少秒


# ============================================================
# 三、本机网络信息
# ============================================================
# 网卡名字里出现这些词，说明它多半是虚拟网卡（虚拟机 / VPN / 隧道）。
# 为什么关心这个？因为这种情况下"检测到的东西"描述的是那条隧道，而不是
# 你真正连着的校园无线网，结论需要打个折扣，所以要如实告诉用户。
VIRTUAL_ADAPTER_MARKERS = (
    "vmware", "hyper-v", "vethernet", "virtualbox", "vbox",
    "tap-", "tun", "wintun", "wireguard", "openvpn", "zerotier", "tailscale",
    "loopback", "docker", "wsl", "vpn", "虚拟",
)


@dataclass
class LocalNetworkInfo:
    """从本机读出来的网络信息（不发起任何网络请求，速度很快）。"""

    ip: str = ""                                        # 本机 IP，如 192.168.1.100
    gateway: str = ""                                   # 默认网关，如 192.168.1.1
    subnet_mask: str = ""                               # 子网掩码，如 255.255.255.0
    adapter: str = ""                                   # 网卡名字，如 "以太网适配器 以太网"
    dns_servers: list = field(default_factory=list)     # DNS 服务器列表
    source: str = ""                                    # 信息来源（方便排查问题）

    # ---- 下面是"计算出来的属性"，用 @property 装饰，读的时候像读字段一样 ----

    @property
    def has_ip(self) -> bool:
        """是否拿到了一个"能用"的 IP 地址。"""
        if not self.ip:
            return False
        if self.ip.startswith("127."):
            return False                # 127.x.x.x 是回环地址，说明没有真实网卡在用
        if self.ip.startswith("169.254."):
            return False                # 169.254.x.x 是 Windows 自动分配的地址，
                                        # 出现它就说明"网线插着但没拿到 IP"（DHCP 失败）
        return True

    @property
    def ip_state(self) -> str:
        """给界面用的状态：ok / warn / fail。"""
        if self.has_ip:
            return STATUS_OK
        if self.ip.startswith("169.254."):
            return STATUS_WARN          # 有链路但没拿到地址，属于"注意"级别
        return STATUS_FAIL

    @property
    def ip_display(self) -> str:
        """界面上显示的 IP 文本（拿不到时给人话，而不是空白）。"""
        if not self.ip:
            return "未获取到"
        if self.ip.startswith("169.254."):
            return f"{self.ip}（自动分配）"
        return self.ip

    @property
    def is_virtual_adapter(self) -> bool:
        """当前在用的网卡看起来是不是虚拟网卡（虚拟机 / VPN / 隧道）。"""
        name = (self.adapter or "").lower()
        return any(marker in name for marker in VIRTUAL_ADAPTER_MARKERS)

    @property
    def gateway_display(self) -> str:
        """界面上显示的网关文本。"""
        return self.gateway if self.gateway else "未获取到"

    @property
    def adapter_display(self) -> str:
        """
        界面上显示的网卡名。

        ipconfig 给出的名字比较长（如"无线局域网适配器 WLAN"、"以太网适配器 以太网"），
        放在并排三格的信息卡片里会顶到边界。所以这里做个小简化：
        取"适配器"（或英文 adapter）之前的那部分，得到"无线局域网"、"以太网"这样的简洁名称。
        """
        if not self.adapter:
            return "未识别"

        for separator in ("适配器", "adapter", "Adapter", "ADAPTER"):
            index = self.adapter.find(separator)
            if index > 0:
                short = self.adapter[:index].strip()
                if short:
                    return short
        return self.adapter


# ============================================================
# 三之二、探测证据（第二阶段新增）
# ============================================================
# 这里体现一个重要的设计思想：**把"收集数据"和"下结论"分开**。
#     * ProbeResult / Evidence 只装数据，不带任何判断逻辑的副作用
#     * "怎么判断"写成下面的只读属性（纯计算）
#     * 真正的判定函数 classify() 因此变成纯函数：
#       可以用伪造的证据做单元测试，完全不需要联网
# 这样做的好处是：判定规则可以被完整测试，而且规则本身一眼就能看懂。


def normalize_url(url: str) -> tuple:
    """把网址归一化成 (主机, 路径)，用来判断"是不是被跳转到别处了"。"""
    parts = urlsplit(url or "")
    host = (parts.netloc or "").lower()
    path = (parts.path or "/").rstrip("/") or "/"
    return host, path


def host_of(url: str) -> str:
    """从网址里取出主机名（不含端口）。取不到就返回空字符串。"""
    return normalize_url(url)[0].split(":")[0]


@dataclass
class ProbeResult:
    """一个 HTTP / HTTPS 探测点的原始结果。"""

    name: str = ""                      # 探测点名字，如"小米连通性检测"
    url: str = ""                       # 请求的地址
    is_https: bool = False
    status: object = None               # HTTP 状态码；None 表示连接层面就失败了
    body: str = ""                      # 已解码并截断的正文
    final_url: str = ""                 # 一路重定向之后最终停在哪个地址
    error: str = ""                     # 连接失败时的原因
    error_kind: str = ""                # timeout / cert / connect / other
    cost: float = 0.0                   # 花了多少秒
    expect_status: object = 0           # 正常情况下应有的状态码
    expect_body: str = ""               # 正常情况下正文应包含的文字
    # 下面两个来自 local/portal.json 的可选配置，默认空列表（不配置时行为不变）
    extra_portal_markers: list = field(default_factory=list)    # "这是登录页"的特征
    extra_auth_markers: list = field(default_factory=list)      # "已经登录了"的特征

    def _body_has(self, markers) -> bool:
        """正文里是否出现了给定的任一特征字符串（大小写不敏感）。"""
        text = (self.body or "").lower()
        return any(str(m).lower() in text for m in markers if m)

    @property
    def connected(self) -> bool:
        """连接层面是否成功（拿到了 HTTP 响应，哪怕状态码是 404）。"""
        return self.status is not None

    @property
    def redirected(self) -> bool:
        """是否被跳转到了别的地址 —— 认证门户最典型的特征。"""
        if not self.final_url:
            return False
        return normalize_url(self.final_url) != normalize_url(self.url)

    @property
    def matched(self) -> bool:
        """
        是否"完全符合预期"：状态码对 + 正文对 + 而且没有被跳转。

        这是判断"真的能上网"的**正面证据** —— 认证门户不可能
        恰好返回我们期望的那段特定内容，所以它比"没发现问题"可靠得多。
        """
        if not self.connected or self.redirected:
            return False
        if int(self.status) != int(self.expect_status):
            return False
        if self.expect_body:
            return self.expect_body.lower() in self.body.lower()
        return self.body.strip() == ""

    @property
    def has_portal_marker(self) -> bool:
        """
        正文看起来像登录页。

        特征来自两处：程序内置的通用关键字 + 你在 local/portal.json 里
        配置的门户专属特征。不配置时就只有通用关键字，行为与之前一致。
        """
        return self._body_has(tuple(config.PORTAL_BODY_MARKERS) + tuple(self.extra_portal_markers))

    @property
    def has_custom_portal_marker(self) -> bool:
        """
        命中了**你在本地配置里写的**门户特征。

        这比通用关键字确定得多（相当于拿到了该门户的"指纹"），
        所以可以用它给出"确认检测到认证页面"这种更肯定的结论。
        """
        return self._body_has(self.extra_portal_markers)

    @property
    def has_auth_marker(self) -> bool:
        """
        正文里出现了"已认证"的特征 —— 说明当前已经登录过了。

        这类特征只可能来自本地配置，因为它是各家门户特有的字符串。
        """
        return self._body_has(self.extra_auth_markers)


@dataclass
class Evidence:
    """
    一轮检测收集到的**全部判定依据**。

    它只是一个"数据袋子"。检测流程负责往里填数据，
    classify() 负责根据它下结论 —— 两者分开，结论逻辑才好测试。
    """

    # ---- 第 1 步：本机网络接口 ----
    has_ip: bool = False
    ip: str = ""
    gateway: str = ""
    subnet_mask: str = ""
    dhcp_failed: bool = False           # 拿到的是 169.254.x.x（自动分配地址）
    adapter_virtual: bool = False       # 走的是虚拟网卡（虚拟机 / VPN），结论要打折
    gateway_in_subnet: object = None    # 网关是否和本机同子网；None = 掩码缺失，无法判断

    # ---- 第 3 步：域名解析 ----
    dns_ok: bool = False
    dns_host: str = ""
    dns_ips: list = field(default_factory=list)
    dns_private: bool = False           # 公网域名被解析成了内网地址（DNS 被接管）
    dns_error: str = ""
    dns_servers: list = field(default_factory=list)   # 本机配置的 DNS 服务器

    # ---- 第 4 步：外网连通性（TCP 握手）----
    tcp_ok: bool = False
    tcp_detail: str = ""

    # ---- 第 5 步：网页访问 ----
    probes: list = field(default_factory=list)      # list[ProbeResult]
    https: object = None                            # ProbeResult 或 None
    # 直接访问"你配置的那个认证页面"的结果（ProbeResult 或 None）。
    # 它是最确定的证据：那台门户亲口说的话。而且它是 IP 字面量地址，
    # 不需要 DNS —— 认证网关把 DNS 掐掉时，只有它还问得出来。
    portal_page: object = None

    # ---- 便捷判断 ----
    @property
    def matched_probes(self) -> list:
        """完全符合预期的探测点。"""
        return [p for p in self.probes if p.matched]

    @property
    def redirected_probes(self) -> list:
        """被跳转的探测点。"""
        return [p for p in self.probes if p.redirected]

    @property
    def all_probes_failed(self) -> bool:
        """所有探测点都在连接层面失败了（且确实探测过）。"""
        return bool(self.probes) and all(not p.connected for p in self.probes)

    @property
    def https_cert_error(self) -> bool:
        """HTTPS 是否因为证书问题失败（中间有人拦截的强证据）。"""
        return bool(self.https is not None and getattr(self.https, "error_kind", "") == "cert")

    @property
    def auth_marker_seen(self) -> bool:
        """是否有探测点拿回了"已认证"页面（本地配置的 authenticated_markers）。"""
        return any(p.connected and p.has_auth_marker for p in self.probes)

    @property
    def custom_portal_confirmed(self) -> bool:
        """是否有探测点命中了本地配置的门户特征（确定见到了登录页）。"""
        return any(p.connected and p.has_custom_portal_marker for p in self.probes)

    @property
    def portal_page_says_login(self) -> bool:
        """直接访问配置的认证页面时，它明确表示"还没登录"。"""
        page = self.portal_page
        if page is None or not page.connected:
            return False
        return bool(page.has_custom_portal_marker or page.has_portal_marker)

    @property
    def portal_page_says_authed(self) -> bool:
        """直接访问配置的认证页面时，它明确表示"已经登录了"。"""
        page = self.portal_page
        return bool(page is not None and page.connected and page.has_auth_marker)


@dataclass
class Verdict:
    """classify() 的产物：一个状态 + 一段人话 + 判定依据。"""

    state: str = CONN_UNKNOWN
    headline: str = ""
    advice: str = ""
    reasons: list = field(default_factory=list)     # 判定依据，逐条给用户看
    portal_hint: str = ""                           # 疑似认证门户地址
    # 判定把握度，见文件开头的 CONF_* 常量。默认按"有把握"处理，
    # 只有拿不准的分支才会显式降级成 medium / low。
    confidence: str = CONF_HIGH


# ============================================================
# 四、一整轮检测的报告
# ============================================================
@dataclass
class CheckReport:
    """一次"检测网络"的完整结果，是逻辑层交给界面层的最终产物。"""

    level: str = STATUS_PENDING                                  # 总体结论：ok / warn / fail
    headline: str = "尚未检测"                                    # 大字标题，如 "网络连接正常"
    advice: str = "点击下方「检测网络」开始检测。"                 # 给用户的建议
    steps: list = field(default_factory=list)                    # 所有 CheckStep
    info: LocalNetworkInfo = field(default_factory=LocalNetworkInfo)
    finished_at: str = ""                                        # 检测完成时间，如 "14:32:05"
    duration: float = 0.0                                        # 整轮耗时（秒）
    # 分阶段耗时（秒）：local_info / dns / tcp / http_probes / portal_page / total。
    # 只存时长和阶段名，不含任何请求内容、账号或令牌，供日志和启动优化测试使用。
    timings: dict = field(default_factory=dict)

    # 下面两个字段是给"第二阶段：校园网自动认证"预留的接口。
    # 第二阶段起，它们由 classify() 的四态判定结果来填写。
    need_auth: bool = False        # 是否疑似需要校园网认证（等价于 state == portal）
    portal_hint: str = ""          # 疑似认证门户的地址

    # ---- 第二阶段新增：四态判定 ----
    state: str = CONN_UNKNOWN                      # 四态之一，见文件开头的 CONN_* 常量
    evidence: Evidence = field(default_factory=Evidence)   # 本轮收集到的全部证据
    reasons: list = field(default_factory=list)    # 判定依据（逐条人话，给界面显示）
    confidence: str = CONF_HIGH                    # 判定把握度，见 CONF_* 常量

    def find_step(self, key: str):
        """按 key 找某一步，找不到返回 None。"""
        for step in self.steps:
            if step.key == key:
                return step
        return None

    def update_step(self, new_step: CheckStep) -> None:
        """用新的步骤对象替换掉旧的（界面靠这个来刷新某一行）。"""
        for index, step in enumerate(self.steps):
            if step.key == new_step.key:
                self.steps[index] = new_step
                return
        self.steps.append(new_step)     # 没找到就直接追加，保证不丢数据


def build_initial_steps() -> list:
    """
    生成"还没开始检测"时的 5 个步骤。

    作用有两个：
        1. 界面一打开就能把 5 行都画出来，用户点检测后逐行变绿，
           比"检测完才突然冒出来"更直观。
        2. 它是"步骤标题"的唯一来源 —— 检测逻辑那边也是来这里取标题的，
           避免同一个名字在两个文件里各写一遍、改一处忘一处。
    """
    return [
        CheckStep(key="local_ip", title="本机网络接口"),
        CheckStep(key="gateway", title="默认网关"),
        CheckStep(key="dns", title="域名解析 DNS"),
        CheckStep(key="tcp", title="外网连通性"),
        CheckStep(key="http", title="网页访问状态"),
    ]
