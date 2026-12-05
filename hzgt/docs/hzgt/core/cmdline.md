# 命令行：`cmdline`

模块位置：`hzgt/cmdline.py`。发布名与入口点保持现状，安装后命令名为 `hzgt`：

```bash
hzgt --help
hzgt -v
```

> `cmdline.py` 位于包根目录而不是 `core/`，因为它编排的是 `tools` 侧能力（FTP、文件服务）
> 与 `core.ipss`，属于统一入口而不是基础工具；文档放在 core 分组仅为了与“基础入口”一起查阅。

## 子命令

| 命令 | 作用 |
|---|---|
| `hzgt ftps` | 启动 FTP 服务端 |
| `hzgt fs` | 启动文件服务器 |
| `hzgt docs` | 启动本地文档服务器 |
| `hzgt ips` | 输出本机网络接口地址 |
| `hzgt demos` | 运行示例程序（如 TerminalCanvas 演示） |
| `hzgt install` | 把可选依赖安装到当前 Python 环境（默认清华镜像） |

全局选项：

| 选项 | 说明 |
|---|---|
| `-h` / `--help` | 帮助 |
| `-v` / `--version` | 显示版本后退出 |

## `hzgt ftps`

```bash
hzgt ftps [DIRECTORY] [-r RES] [-p PORT] [-pe PERM] [-u USER] [-pw PASSWORD]
          [-rl READ_LIMIT] [-wl WRITE_LIMIT]
```

| 参数/选项 | 默认 | 说明 |
|---|---|---|
| `DIRECTORY` | 当前目录 | FTP 主目录 |
| `-r/--res` | 本机局域网 IPv4 | 监听地址 |
| `-p/--port` | `5001` | 监听端口 |
| `-pe/--perm` | `elradfmwMT` | 权限串 |
| `-u/--user` | 当前用户名 | 登录用户 |
| `-pw/--password` | 当前用户名 | 登录密码 |
| `-rl/--read-limit` | `20` | 读取限速（MB/s） |
| `-wl/--write-limit` | `20` | 写入限速（MB/s） |

权限位：`e` 切目录、`l` 列表、`r` 下载、`a` 追加、`d` 删除、`f` 重命名、`m` 建目录、
`w` 上传、`M` 改权限、`T` 改修改时间。

```bash
hzgt ftps ./share -p 2121 -u demo -pw demo
```

## `hzgt fs`

```bash
hzgt fs [DIRECTORY] [-r RES] [-p PORT]
```

| 参数/选项 | 默认 | 说明 |
|---|---|---|
| `DIRECTORY` | 当前目录 | 共享目录 |
| `-r/--res` | 本机局域网 IPv4 | 监听地址；也可传 `hzgt ips` 列表的索引（负数用 `-- -1`） |
| `-p/--port` | `9090` | 监听端口 |

```bash
hzgt fs ./share -p 9090
hzgt fs ./share -r 0
```

## `hzgt docs`

```bash
hzgt docs [-r RES] [-p PORT] [--open/--no-open]
```

| 参数/选项 | 默认 | 说明 |
|---|---|---|
| `-r/--res` | 本机局域网 IPv4 | 监听地址；也可传 `hzgt ips` 列表的索引（负数用 `-- -3`） |
| `-p/--port` | `9091` | 监听端口 |
| `--open/--no-open` | 打开 | 启动后是否自动用浏览器打开 `docs/site/index.html` |

服务的是包内自带的 HTML 站点 `hzgt/docs/site`，浏览器默认打开其 `index.html`，不扫描其它路径。

文档站点以 `inline=True` 方式提供：`Content-Disposition` 不再设置为 attachment，浏览器直接渲染页面，而不是下载 HTML 文件。

```bash
hzgt docs                    # 端口 9091，自动打开 index.html
hzgt docs -p 8000 --no-open
hzgt docs -r 0               # 绑定 hzgt ips 的第 0 个地址
```

## `hzgt ips`

```bash
hzgt ips [INDEX] [-d] [-f {ipv4,ipv6,mac,all}] [--no-mac] [-t] [-j]
```

| 参数/选项 | 说明 |
|---|---|
| `INDEX` | 取第 N 个接口；负数索引写作 `hzgt ips -- -1` |
| `-d/--details` | 显示接口名与地址明细 |
| `-f/--family` | 筛选 `ipv4` / `ipv6` / `mac` / `all`，默认 `all` |
| `--no-mac` | `family=all` 时不显示 MAC |
| `-t/--table` | 表格输出（自动启用详情） |
| `-j/--j` | JSON 输出（适合程序处理） |

示例：

```bash
hzgt ips                  # 所有 IP
hzgt ips 0                # 第一个 IP
hzgt ips -- -1            # 最后一个 IP
hzgt ips -f ipv4          # 只看 IPv4
hzgt ips -t               # 表格详情
hzgt ips -j -f ipv4 -- -1 # JSON + 只取 IPv4 最后一个
```

> 选项必须放在 `--` 之前：正确写法 `hzgt ips -j -- -1`，错误写法 `hzgt ips -- -1 -j`。

## `hzgt demos`

```bash
hzgt demos                       # 列出可用 demo
hzgt demos terminal              # TerminalCanvas 面板演示（Ctrl+C 退出）
hzgt demos terminal --diagnose   # 只看终端环境诊断
```

在 `hzgt/demos/` 下新增一个模块并定义 `run(argv=None)`，命令会自动出现，
无需修改 `cmdline.py`。例如新增 `hzgt/demos/echo.py` 后即可运行 `hzgt demos echo`。

## `hzgt install`

```bash
hzgt install [EXTRA] [PIP_ARGS]... [-n/--dry-run]
```

把可选依赖安装到**当前解释器**（执行 `sys.executable -m pip install ...`），
依赖定义与 `setup.py` 共用 `hzgt/__version/_extras.py`。

默认使用清华镜像 `https://pypi.tuna.tsinghua.edu.cn/simple`；
`EXTRA` 之外的参数原样传给 `pip install`。如果自己传了 `-i` / `--index-url`，
就不再追加默认镜像。

| EXTRA | 内容 |
|---|---|
| `mysql` | PyMySQL + cryptography |
| `pg` | psycopg v3 |
| `pg2` | psycopg2 |
| `mqtt` | paho-mqtt |
| `ftp` | pyftpdlib |
| `all` | 上述运行库合集 |

```bash
hzgt install mysql
hzgt install all --dry-run              # 只查看会执行的命令
hzgt install mysql -U --no-cache-dir    # 额外参数透传给 pip
hzgt install mysql -i https://pypi.org/simple   # 覆盖默认镜像
```
