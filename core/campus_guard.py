# -*- coding: utf-8 -*-
"""
campus_guard.py —— 后台自动认证前的“这真的是校园网吗？”检查
================================================================

为什么不能沿用“检测到认证门户”就自动登录？
    家里路由器的登录页、酒店/机场的酒店认证页、手机热点提示页，
    都可能让通用的连通性探测出现“被跳转 / 有登录文字”的证据。
    如果直接把这种页面当成校园网，就会拿保存的校园网账号去尝试登录，
    或者只是白等超时——两者都不应该发生。

这里的原则是“宁可少认证一次，也不把凭据和请求发到不确定的环境”：
    * 必须实际拿到认证页面的响应；
    * 响应必须命中本机 local/portal.json 里配置的校园专属特征
      （portal_markers / authenticated_markers）；
    * 通用关键字（“登录”“密码”等）只能说明“这里有个登录页”，不能证明是 ECJTU；
    * 如果配置里额外写了 campus_gateways / campus_subnets（可选的本地校园网指纹），
      还会再核对当前网关/网段；不匹配就不认证；
    * 没有这些额外字段时，不拿“Wi-Fi 已连接”“能上网”“私有 IP”之类通用信息
      来推断校园网，只采信上面实际门户响应里的专属特征。

本模块不联网、不读凭据，只做纯判断，方便用伪造证据完整测试。
"""

import ipaddress
from dataclasses import dataclass


CAMPUS_CONFIRMED = "campus_confirmed"
NOT_CAMPUS = "not_campus"
INSUFFICIENT = "insufficient_evidence"


@dataclass(frozen=True)
class CampusAssessment:
    """校园网身份判断结果；reason 只含通用说明，不含地址/账号等隐私。"""

    state: str
    reason: str


def _as_items(value) -> list:
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, (list, tuple, set)):
        return [str(item).strip() for item in value if str(item).strip()]
    return []


def _has_strong_marker(probe) -> bool:
    """门户响应是否命中了本机配置的校园专属特征（而不是通用登录关键词）。"""
    if probe is None or not getattr(probe, "connected", False):
        return False
    return bool(probe.has_custom_portal_marker or probe.has_auth_marker)


def has_strong_campus_evidence(report, page=None) -> bool:
    """现有证据里是否已经出现“配置的校园门户特征”。"""
    evidence = getattr(report, "evidence", None)
    if evidence is not None:
        if _has_strong_marker(getattr(evidence, "portal_page", None)):
            return True
        if any(_has_strong_marker(probe) for probe in evidence.probes):
            return True
    return _has_strong_marker(page)


def location_verdict(evidence, extras: dict):
    """
    核对可选的校园网关 / 网段指纹。

    返回：
        None  —— 配置里没有有效的校园网关/网段清单（不据此否决，也不据此确认）
        True  —— 当前 IP 或网关命中了配置的校园网范围
        False —— 配置了清单但当前不在范围内
    """
    extras = extras or {}
    gateways = {item.lower() for item in _as_items(extras.get("campus_gateways"))}
    subnets = []
    for item in _as_items(extras.get("campus_subnets")):
        try:
            subnets.append(ipaddress.ip_network(item, strict=False))
        except ValueError:
            continue

    # 全部是无效配置时按“没有配置”处理，避免误把所有人挡在门外。
    if not gateways and not subnets:
        return None

    gateway = str(getattr(evidence, "gateway", "") or "").strip().lower()
    ip_text = str(getattr(evidence, "ip", "") or "").strip()
    if gateway and gateway in gateways:
        return True

    for candidate in (ip_text, gateway):
        if not candidate:
            continue
        try:
            address = ipaddress.ip_address(candidate)
        except ValueError:
            continue
        if any(address in network for network in subnets):
            return True
    return False


def assess_campus(report, extras: dict, page=None) -> CampusAssessment:
    """
    判断一个已经检测为“需要认证”的报告是不是本配置的校园网。

    调用方应在报告缺少 portal_page 时先主动访问一次配置的校园门户，
    再把结果通过 page 或 report.evidence.portal_page 传进来。
    """
    evidence = report.evidence
    if page is None:
        page = getattr(evidence, "portal_page", None)

    if has_strong_campus_evidence(report, page):
        location = location_verdict(evidence, extras)
        if location is False:
            return CampusAssessment(
                NOT_CAMPUS,
                "门户特征命中，但当前网关/网段不在配置的校园网指纹内，不认证")
        return CampusAssessment(
            CAMPUS_CONFIRMED, "配置的校园门户响应命中了本机配置的专属特征")

    saw_portal = bool(
        getattr(evidence, "redirected_probes", [])
        or any(
            getattr(probe, "connected", False)
            and (probe.has_portal_marker or probe.has_auth_marker)
            for probe in evidence.probes
        )
        or (page is not None and getattr(page, "connected", False))
    )
    if saw_portal:
        return CampusAssessment(
            NOT_CAMPUS,
            "检测到了需要认证的门户，但未命中本配置的校园门户特征，不认证")
    return CampusAssessment(
        INSUFFICIENT,
        "没有获得可确认校园网身份的门户响应，证据不足，不认证")
