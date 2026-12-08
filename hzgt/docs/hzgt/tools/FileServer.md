# 文件服务：`file_server`

启动一个轻量 HTTP 文件服务，支持目录浏览与上传，并在终端显示访问地址和请求统计。

导入：

```python
from hzgt.tools import file_server
```

## 签名

```python
file_server(path=".", host=None, port=5001, bool_run=True,
            bool_https=False, certfile="cert.pem",
            keyfile="privkey.pem", inline=False, logger=None) -> (httpd, urls)
```

- **返回 `(httpd, urls)` 二元组**，`urls` 为可访问地址列表。
- 通过 `path` 参数指定共享目录，**不修改进程 cwd**。
- 启动地址与上传异常写入 `~/.hzgt/logs/fs/fs.log`，同时输出控制台（不直接 `print`）。
- 上传保存路径限制在共享目录内，越界返回 500。
- `bool_run=True` 时在后台守护线程启动 `serve_forever()` 并立即返回；`False` 时只创建服务器，需自行调用 `httpd.serve_forever()`。
- `bool_https=True` 时使用 `certfile` / `keyfile` 启动 HTTPS。
- `inline=True` 时不发送 `Content-Disposition: attachment`，浏览器直接渲染 HTML/CSS/JS，适合文档站点；默认 `False` 以附件下载。

## 参数

| 参数 | 默认 | 说明 |
|---|---|---|
| `path` | `"."` | 共享目录 |
| `host` | `None` | 监听地址；`None` 时按本机地址生成 URL |
| `port` | `5001` | 监听端口 |
| `bool_run` | `True` | 是否在后台守护线程启动；`False` 时仅返回 `httpd` |
| `bool_https` | `False` | 是否启用 HTTPS |
| `certfile` / `keyfile` | `cert.pem` / `privkey.pem` | 证书 |
| `inline` | `False` | `True` 时浏览器内渲染，不下载 |
| `logger` | `None` | 自定义 logger；不传则使用 `hzgt.fs` |

## 示例

手动启动（先拿到 `httpd`，再自行 `serve_forever()`）：

```python
from hzgt.tools import file_server

httpd, urls = file_server(path="./share", host="0.0.0.0", port=5001, bool_run=False)
print(urls)
httpd.serve_forever()      # 阻塞当前线程
```

后台自动启动（默认）：

```python
from hzgt.tools import file_server

httpd, urls = file_server(path="./share", host="0.0.0.0", port=9090)
print(urls)                # 函数已返回，服务器在后台守护线程运行
# 主线程需保持运行，退出进程时服务随之结束
```

HTTPS：

```python
httpd, urls = file_server(path="./share", port=5443,
                          bool_https=True, certfile="cert.pem",
                          keyfile="privkey.pem", bool_run=False)
```

## 页面与上传

- 目录页提供文件列表、下载链接、面包屑导航；
- 上传表单使用 `multipart/form-data`，依赖 `python-multipart>=0.0.34`（已作为基础依赖安装）；
- 上传只允许写入共享目录内部，越界路径返回 500；
- 启动/上传错误写入 `~/.hzgt/logs/fs/fs.log`。

## 命令行等价用法

```bash
hzgt fs ./share -p 9090
```

见 [core/cmdline.md](../core/cmdline.md)。
