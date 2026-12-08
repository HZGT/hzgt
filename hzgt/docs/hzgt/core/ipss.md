# 网络：`getip` / `get_server_urls`

获取本机可用 IP，并生成局域网 / 本机可直接访问的服务地址。

导入：

```python
from hzgt.core import (
    getip, get_server_urls, clear_ip_cache,
)
```

## `getip`

```python
def getip(index=None, details=False, family=None,
          ignore_loopback=False, ignore_link_local=False,
          include_mac=False, include_wildcard=True,
          wlan_names=None)
```

四种返回：

| 参数 | 返回 |
|---|---|
| `details=True` + `index=None` | `List[dict]` |
| `details=True` + `index` | `dict` |
| `details=False` + `index` | `str`（单地址）或 `List[str]` |
| `details=False` + `index=None` | `List[str]` |

- `family`：`'ipv4'` / `'ipv6'` / `'mac'`，大小写不敏感；`None` 表示不过滤。
- 无线接口排在最后；同类按名称（不区分大小写）排序。
- `ignore_loopback` / `ignore_link_local` 过滤回环与链路本地地址。
- `include_wildcard` 控制是否包含 `0.0.0.0` 这类通配地址。
- 返回的是副本；接口变化后可调用 `clear_ip_cache()`。

```python
from hzgt.core import getip, clear_ip_cache

ips = getip(family="ipv4", ignore_loopback=True)
first = getip(0, family="ipv4")
detail = getip(details=True)
clear_ip_cache()
```

接口详情字典字段：`name`、`ipv4`、`ipv6`、`mac`（按 `include_mac` 决定是否返回），
每个地址项包含 `address` 等字段。

## `get_server_urls`

```python
def get_server_urls(host, port, protocol="http",
                    include_ipv4=False) -> List[str]
```

根据绑定地址生成可访问 URL 列表：

- 传入通配地址（如 `0.0.0.0` / `::`）时展开为所有有效 IP；
- `include_ipv4=True` 时同时包含 IPv4 与 IPv6；
- 普通主机名 / IP 直接拼接。

```python
get_server_urls("127.0.0.1", 8080)
# ["http://127.0.0.1:8080"]
```

## `clear_ip_cache`

清空接口信息缓存；之后再次 `getip()` 会重新采集。
