# -*- coding: utf-8 -*-
"""本机网络接口信息解析（core 内部实现）。

负责遍历、过滤、排序网络接口并缓存原始结果；对外由
:mod:`hzgt.core.ipss` 的 ``getip`` / ``get_server_urls`` 导出。
"""

import copy
import os
import socket
from functools import lru_cache
from ipaddress import ip_address
from typing import Optional, List, Dict, Any, Union

import psutil


# ---------- 地址族 ----------
_VALID_FAMILIES = ("ipv4", "ipv6", "mac")


def _normalize_family(family: Optional[str]) -> Optional[str]:
    """把 family 归一化为小写字符串；None 表示不过滤。"""
    if family is None:
        return None
    if not isinstance(family, str):
        raise ValueError(
            f"family 参数必须为 'ipv4'、'ipv6'、'mac' 或 None，而不是 {family!r}"
        )
    normalized = family.strip().lower()
    if normalized not in _VALID_FAMILIES:
        raise ValueError(
            f"family 参数必须为 'ipv4'、'ipv6'、'mac' 或 None，而不是 {family!r}"
        )
    return normalized


# ---------- 私有辅助函数 ----------
def _strip_ip_scope(address: str) -> Union[tuple[str, str], tuple[str, None]]:
    """分离IP地址中的 % 作用域标识 """
    if '%' in address:
        return address.split('%', 1)[0], address.split('%', 1)[1]
    return address, None


def _get_addr_properties(address: str, family: int):
    """
    返回 (is_loopback, is_link_local)
    对于MAC地址或解析失败的地址，两者均为False
    """
    if family not in (socket.AF_INET, socket.AF_INET6):
        return False, False
    try:
        clean_addr, _ = _strip_ip_scope(address)
        ip_obj = ip_address(clean_addr)
        return ip_obj.is_loopback, ip_obj.is_link_local
    except Exception:
        return False, False


def _get_wlan_names(wlan_names: Optional[List[str]]) -> List[str]:
    """获取无线接口名称前缀列表（用于排序放最后）"""
    if wlan_names is not None:
        return [name.strip().lower() for name in wlan_names if name and name.strip()]
    env_names = os.environ.get('GETIP_WLAN_NAMES', 'wlan')
    return [name.strip().lower() for name in env_names.split(',') if name.strip()]


def _validate_params(
        index: Optional[int],
        family: Optional[str],
        include_mac: bool
) -> tuple:
    """
    验证参数并返回：
    - socket_family: 对应的socket地址族，或None
    - force_include_mac: 是否需要强制包含MAC（当family='mac'时）
    """
    if index is not None and not isinstance(index, int):
        raise TypeError("参数 'index' 必须为 整数 或 None")

    family = _normalize_family(family)
    family_mapping = {
        "ipv4": socket.AF_INET,
        "ipv6": socket.AF_INET6,
        "mac": psutil.AF_LINK
    }
    socket_family = None
    force_include_mac = include_mac

    if family is not None:
        socket_family = family_mapping[family]
        if family == "mac":
            force_include_mac = True  # 强制包含MAC

    return socket_family, force_include_mac


def _build_interface_dict(
        socket_family: Optional[int],
        ignore_loopback: bool,
        ignore_link_local: bool,
        include_mac: bool
) -> Dict[str, Dict]:
    """
    遍历所有网络接口，构建原始数据字典：
    {
        iface_name: {
            'name': iface_name,
            'ipv4': [{'address':..., 'is_loopback':..., 'is_link_local':...}, ...],
            'ipv6': [...],
            'mac':  [{'address':...}, ...]
        }
    }
    已应用family、ignore_loopback、ignore_link_local过滤。
    """
    interface_dict = {}
    for iface_name, iface_addrs in psutil.net_if_addrs().items():
        if iface_name not in interface_dict:
            interface_dict[iface_name] = {
                'name': iface_name,
                'ipv4': [],
                'ipv6': [],
                'mac': []
            }

        for addr_info in iface_addrs:
            cur_family = addr_info.family
            raw_address = addr_info.address

            if socket_family is not None and cur_family != socket_family:
                continue

            is_loopback, is_link_local = _get_addr_properties(raw_address, cur_family)

            if ignore_loopback and is_loopback:
                continue
            if ignore_link_local and is_link_local:
                continue

            clean_address, _ = _strip_ip_scope(raw_address)
            addr_info_dict = {
                'address': clean_address,
                'is_loopback': is_loopback,
                'is_link_local': is_link_local
            }

            if cur_family == socket.AF_INET:
                interface_dict[iface_name]['ipv4'].append(addr_info_dict)
            elif cur_family == socket.AF_INET6:
                interface_dict[iface_name]['ipv6'].append(addr_info_dict)
            elif cur_family == psutil.AF_LINK and include_mac:
                interface_dict[iface_name]['mac'].append({'address': clean_address})

    return interface_dict


def _filter_and_sort_interfaces(
        interface_dict: Dict[str, Dict],
        socket_family: Optional[int],
        include_mac: bool,
        wlan_names: List[str]
) -> List[Dict]:
    """
    过滤掉空接口，转换为列表格式，并按规则排序（无线接口放最后）。
    返回列表中的每个字典格式同原函数中的接口字典。
    """
    all_interfaces = []
    for iface_name, data in interface_dict.items():
        # 根据family过滤空接口
        if socket_family == socket.AF_INET and not data['ipv4']:
            continue
        if socket_family == socket.AF_INET6 and not data['ipv6']:
            continue
        if socket_family == psutil.AF_LINK and not data['mac']:
            continue

        simplified = {'name': iface_name}
        if data['ipv4']:
            simplified['ipv4'] = data['ipv4']
        if data['ipv6']:
            simplified['ipv6'] = data['ipv6']
        if include_mac and data['mac']:
            simplified['mac'] = data['mac']

        if len(simplified) > 1:  # 至少包含一个地址
            all_interfaces.append(simplified)

    # 排序：无线接口放最后，同类按名称（不区分大小写，避免排序键退化为空串）
    def _sort_key(iface):
        name_lower = iface['name'].lower()
        is_wlan = any(name_lower.startswith(prefix) for prefix in wlan_names)
        return (1 if is_wlan else 0, name_lower)

    all_interfaces.sort(key=_sort_key)
    return all_interfaces


def _extract_ips_from_interface(iface_dict: Dict, family: Optional[str]) -> List[str]:
    """从单个接口字典中提取指定family的IP地址列表"""
    ips = []
    if family in (None, "ipv4") and 'ipv4' in iface_dict:
        ips.extend(addr['address'] for addr in iface_dict['ipv4'])
    if family in (None, "ipv6") and 'ipv6' in iface_dict:
        ips.extend(addr['address'] for addr in iface_dict['ipv6'])
    if family == "mac" and 'mac' in iface_dict:
        ips.extend(addr['address'] for addr in iface_dict['mac'])
    return ips


def _collect_all_ips(
        all_interfaces: List[Dict],
        family: Optional[str],
        include_mac: bool,
        include_wildcard: bool
) -> List[str]:
    """收集所有IP地址（用于details=False且index=None时）"""
    all_ips = []

    if include_wildcard:
        if family in (None, "ipv4"):
            all_ips.append('0.0.0.0')
        if family in (None, "ipv6"):
            all_ips.append('::')

    if family == "ipv4":
        keys = ['ipv4']
    elif family == "ipv6":
        keys = ['ipv6']
    elif family == "mac":
        keys = ['mac']
    else:
        keys = ['ipv4', 'ipv6']
        if include_mac:
            keys.append('mac')

    for iface in all_interfaces:
        for key in keys:
            if key in iface:
                all_ips.extend(addr['address'] for addr in iface[key])
    return all_ips


@lru_cache
def _getip_cached(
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
    获取本机网络接口的IP地址信息，按接口名称合并。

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
    # 1. 参数验证
    family = _normalize_family(family)
    socket_family, force_include_mac = _validate_params(index, family, include_mac)
    wlan_prefixes = _get_wlan_names(wlan_names)

    # 2. 构建接口字典
    interface_dict = _build_interface_dict(
        socket_family,
        ignore_loopback,
        ignore_link_local,
        force_include_mac
    )

    # 3. 过滤空接口并排序
    all_interfaces = _filter_and_sort_interfaces(
        interface_dict,
        socket_family,
        force_include_mac,
        wlan_prefixes
    )

    # 4. 根据参数返回结果
    if index is not None:
        if index >= len(all_interfaces):
            raise IndexError(f"索引 {index} 超出范围，列表共有 {len(all_interfaces)} 个接口")
        result = all_interfaces[index]

        if not details:
            ips = _extract_ips_from_interface(result, family)
            return ips[0] if len(ips) == 1 else ips
        # 返回副本，避免调用方修改污染 lru_cache
        return copy.deepcopy(result)

    if details:
        return copy.deepcopy(all_interfaces)

    # 返回IP地址列表
    return _collect_all_ips(all_interfaces, family, force_include_mac, include_wildcard)
