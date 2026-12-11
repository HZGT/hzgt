# -*- coding: utf-8 -*-
"""本机网络接口信息：读取、过滤、排序与 URL 生成。

``getip`` 按接口名称合并 IPv4/IPv6/MAC，缓存原始结果并对外返回副本；
``get_server_urls`` 把绑定地址展开为可访问 URL。底层接口遍历与过滤实现
位于 :mod:`hzgt.core._internal.netif`。
"""

import copy
from ipaddress import ip_address
from typing import Optional, List, Dict, Any, Union

from ..core._internal.netif import _getip_cached, _normalize_family, _strip_ip_scope


def getip(
        index: Optional[int] = None,
        details: bool = False,
        family: Optional[str] = None,
        ignore_loopback: bool = False,
        ignore_link_local: bool = False,
        include_mac: bool = False,
        include_wildcard: bool = True,
        wlan_names: Optional[List[str]] = None
) -> Union[List[Dict[str, Any]], Dict[str, Any], List[str], str]:
    """
    获取本机网络接口的IP地址信息（缓存结果，但每次返回独立副本）。

    处理IPv6地址时自动去除 `%` 之后的作用域标识（如 `fe80::1%eth0` → `fe80::1`）。

    :param index: 如果指定，则返回地址列表中指定索引的单个结果
    :param details: 为True时返回包含详细信息的字典列表；为False时仅返回IP地址字符串
    :param family: 过滤地址族，可选 'ipv4' / 'ipv6' / 'mac'（大小写不敏感），None 表示全部
    :param ignore_loopback: 为True时过滤掉环回地址（127.0.0.1, ::1）
    :param ignore_link_local: 为True时过滤掉链路本地地址（169.254.x.x, fe80::/10）
    :param include_mac: 为True时包含mac地址信息
    :param include_wildcard: 为True且details=False时，在最终IP列表中添加通配地址（0.0.0.0和::）
    :param wlan_names: 视为无线接口的名称前缀列表（用于排序放最后）。默认从环境变量
                       GETIP_WLAN_NAMES 读取（逗号分隔），若未设置则使用 ('wlan',)
    :return: 根据参数返回字典列表、单个字典、IP字符串列表或单个IP字符串
    :raises TypeError: 当index参数类型错误时
    :raises ValueError: 当family参数不合法时
    :raises IndexError: 当index超出地址列表范围时
    """
    # 先归一化再进缓存，避免 "ipv4" 与 "IPv4" 生成不同缓存条目
    family = _normalize_family(family)
    return copy.deepcopy(_getip_cached(
        index=index,
        details=details,
        family=family,
        ignore_loopback=ignore_loopback,
        ignore_link_local=ignore_link_local,
        include_mac=include_mac,
        include_wildcard=include_wildcard,
        wlan_names=wlan_names,
    ))


def clear_ip_cache() -> None:
    """清空 getip 的缓存（网络接口变化后可手动调用）。"""
    _getip_cached.cache_clear()


def get_server_urls(
        host: str,
        port: int,
        protocol: str = "http",
        include_ipv4: bool = False,
) -> List[str]:
    """
    根据绑定的主机地址和端口，返回所有可访问的 URL 列表。

    自动识别主机地址的地址族（ipv4/ipv6）和通配属性：
    - 若主机是通配地址（"0.0.0.0" 或 "::"），则返回对应地址族的所有有效 ip，
      包括环回地址和链路本地地址。
    - 若主机是 ipv6 通配地址（"::"）且 `include_ipv4=True`，则同时返回
      ipv4 和 ipv6 地址（即双栈模式下的所有可用地址）。
    - 否则仅返回主机地址本身对应的 URL。

    :param host: 绑定的主机地址（例如 "0.0.0.0", "::", "192.168.1.100", "::1"）
    :param port: 端口号
    :param protocol: 协议 ("http" 或 "https")
    :param include_ipv4: 当 host 为 "::" 时，是否同时返回 ipv4 地址
    :return: URL 字符串列表
    """
    # 分离作用域标识
    addr_part, _ = _strip_ip_scope(host)

    # 验证并获取地址信息
    try:
        ip = ip_address(addr_part)
    except ValueError:
        return []

    normalized = str(ip)
    host_type = "ipv4" if ip.version == 4 else "ipv6"
    is_wildcard = normalized in ("0.0.0.0", "::")

    if is_wildcard:
        # 处理 IPv6 通配且要求包含 IPv4 的情况
        if host_type == "ipv6" and include_ipv4:
            # 获取所有 IP（包含 IPv4 和 IPv6）
            all_ips = getip(
                details=False,
                family=None,
                ignore_loopback=False,
                ignore_link_local=True,
                include_wildcard=False
            )
            urls = []
            for addr in all_ips:
                if ':' in addr:  # IPv6
                    urls.append(f"{protocol}://[{addr}]:{port}")
                else:             # IPv4
                    urls.append(f"{protocol}://{addr}:{port}")
            return urls
        else:
            # 仅获取对应地址族的 IP
            all_ips = getip(
                details=False,
                family=host_type,
                ignore_loopback=False,
                ignore_link_local=True,
                include_wildcard=False
            )
            if host_type == "ipv6":
                return [f"{protocol}://[{addr}]:{port}" for addr in all_ips]
            else:
                return [f"{protocol}://{addr}:{port}" for addr in all_ips]

    # 非通配地址：直接返回该地址的 URL
    if host_type == "ipv6":
        return [f"{protocol}://[{normalized}]:{port}"]
    else:
        return [f"{protocol}://{normalized}:{port}"]
