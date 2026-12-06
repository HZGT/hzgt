# 命令行：`cmdline`

模块位置：`hzgt/cmdline.py`。发布名与入口点保持现状，安装后命令名为 `hzgt`：

```bash
hzgt --help
hzgt -v
```

> `cmdline.py` 位于包根目录而不是 `core/`，因为它编排的是 `tools` 侧能力（FTP、文件服务）
> 与 `core.ipss`，属于统一入口而不是基础工具；文档放在 core 分组仅为了与“基础入口”一起查阅。
>
> 文件内只保留命令定义与入口编排；IP 结果格式化、click 换行补丁、纯文本表格渲染等
> 辅助实现已集中到内部模块 `hzgt/_cli/formatting.py`，不属于对外公开 API。

## 输出方式

所有命令统一走 `hzgt/_cli` 的输出层，不再使用 click 的默认 echo：

| 模块 | 作用 |
|---|---|
| `_cli/console.py` | 行式 Console：面板、表格、帮助、颜色与 TTY 降级 |
| `_cli/live.py` | 长驻命令的画布日志面板，只保留最近几条日志 |
| `_cli/help.py` | 把 click 帮助文本渲染成 Console 面板 |
| `_cli/traceback.py` | 过滤第三方堆栈，只保留项目/hzgt 相关帧 |

- **TTY**：帮助、表格、启动信息使用带颜色和边框的面板；`fs` / `ftps` / `docs` / `install`
  使用备用屏幕画布，状态区、可用网址、统计区和日志区固定布局，日志区滚动显示最近若干条。
- **画布刷新**：先构造完整帧再按行 diff，只重写内容变化的行；仅终端尺寸变化时整屏重绘，
  因此长时间运行不会闪烁。
- **服务统计**：`fs` / `docs` 统计区实时显示请求数、上传数与运行时长；可用网址来自
  `get_server_urls`，固定展示在统计区上方。
- **非 TTY**（管道、IDE、CI）：自动去掉 ANSI 和光标控制，按纯文本逐行输出。
- `Ctrl+C` 退出时恢复光标和原屏幕。
- 未捕获异常由 `hzgt.cmdline:main` 统一渲染，第三方库堆栈折叠为省略提示。

入口点：`hzgt=hzgt.cmdline:main`。

## 交互式子环境

直接运行 `hzgt`（不带参数）且处于真实终端时，会进入 hzgt 子环境：

```text
-->> ips
-->> demo 1
-->> exit
```

- 行首提示符为 `-->>`，直接输入命令名即可，无需再写 `hzgt` 前缀。
- 进入子环境时会输出完整的命令帮助；输入 `hzgt`、`help`、`h`、`/h` 或 `-h` 都会再次显示。
- `help fs` / `h fs` 查看单条命令的完整参数说明。
- `exit` / `quit` / `q` / `/q` / `/e` / 空提示符下的 `Ctrl+C` 退出，
  并输出「已退出 HZGT 子环境。」；`Ctrl+D` / `Ctrl+Z` 同样退出。
- 命令运行中按 `Ctrl+C` 只中断当前命令（如 `fs` / `docs` / `ftps`），随后输出
  「正在退出 ...」并返回子环境，不会卡住输入。
- 非 TTY（管道、IDE）下不会进入子环境，而是输出纯文本帮助；可用
  `HZGT_NO_REPL=1` 强制关闭子环境。

## 配色

所有命令行颜色集中在 `hzgt/_cli/theme.ini`（随包安装的内部配置），值为
`hzgt.core.strop.restrop` 的 `m/f/b` 参数，例如：

```ini
[common]
frame = f=6          # 边框青色
header = f=7,m=1     # 表头粗体白
path = f=4           # 路径蓝色
size = f=3           # 大小黄色
```

按命令分段（`[ips]`、`[logs]`、`[doctor]`、`[status]`、`[ftps]`、`[server]`），
修改后下一次执行命令自动生效。

## 子命令

| 命令 | 作用 |
|---|---|
| `hzgt ftps` | 启动 FTP 服务端 |
| `hzgt fs` | 启动文件服务器 |
| `hzgt docs` | 启动本地文档服务器 |
| `hzgt ips` | 输出本机网络接口地址 |
| `hzgt demos` / `hzgt demo` | 运行示例程序（支持编号，如 `hzgt demo 1`） |
| `hzgt install` | 把可选依赖安装到当前 Python 环境（默认清华镜像） |
| `hzgt upgrade` | 检查并升级 hzgt 自身 |
| `hzgt set` / `get` / `reset` | 修改、读取、重置用户配置 |
| `hzgt status` | 查看版本、环境、配置与可选依赖 |
| `hzgt doctor` | 检查运行环境是否正常 |
| `hzgt logs` | 查看 `~/.hzgt/logs` 下的日志（可按 fs / docs / ftps 过滤） |
| `hzgt clean` | 清理日志与缓存 |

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
| `-au/--add-user` | 关闭 | 交互式追加用户（目录/用户名/密码/权限） |

权限位：`e` 切目录、`l` 列表、`r` 下载、`a` 追加、`d` 删除、`f` 重命名、`m` 建目录、
`w` 上传、`M` 改权限、`T` 改修改时间。

```bash
hzgt ftps ./share -p 2121 -u demo -pw demo
hzgt ftps ./share -au          # 按提示逐步添加额外用户
```

启动后画布固定显示监听地址、可用地址、FTP 常用命令（`open <地址> <端口>`、
`user <用户名> <密码>`、`ls`、`get`、`put`、`bye`）、用户列表、运行时间与限速，
命令可直接复制到 FTP 客户端。
`-au/--add-user` 会逐步询问目录、用户名、密码与权限；权限字符输错时保留原输入，
标红无效字符后让用户直接修改。

## `hzgt fs`

```bash
hzgt fs [DIRECTORY] [-r RES] [-p PORT]
```

| 参数/选项 | 默认 | 说明 |
|---|---|---|
| `DIRECTORY` | 当前目录 | 共享目录 |
| `-r/--res` | 本机局域网 IPv4 | 监听地址；也可传 `hzgt ips` 列表的索引（负数用 `-- -1`） |
| `-p/--port` | `9090` | 监听端口 |

启动后面板会固定显示共享目录、可用网址、请求/上传统计与运行时长，下方滚动显示请求日志。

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

文档站点以 `inline=True` 方式提供：`Content-Disposition` 不再设置为 attachment，浏览器直接渲染页面，而不是下载 HTML 文件。面板同样固定展示文档页地址、请求统计与运行时长。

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

TTY 下按画布风格输出：简单模式为带序号的面板与地址总数；详情模式为带标题的网格表格或
分块明细，并附带接口/IPv4/IPv6/MAC 汇总。非 TTY 与 JSON 模式仍输出纯文本。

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
hzgt demos                       # 列出可用 demo（带编号）
hzgt demo 1                      # 直接运行第 1 个 demo
hzgt demo 1 --diagnose           # 参数原样传给 demo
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

默认包索引按 `命令行 -i > HZGT_INDEX_URL > 配置 pip.url > 清华源` 的顺序解析；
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

## `hzgt upgrade`

```bash
hzgt upgrade [-c/--check] [-dr/--dry-run] [-i INDEX_URL] [--pre/--no-pre]
```

查询 PyPI 上的最新版本并展示，然后直接执行 `pip install -U hzgt`。

| 选项 | 说明 |
|---|---|
| `-c/--check` | 只检查是否有新版本，不安装 |
| `-dr/--dry-run` | 只打印将执行的 pip 命令 |
| `-i/--index-url` | 覆盖包索引（默认读取 `pip.url`） |
| `--pre/--no-pre` | 是否允许预发布版本（默认读取 `upgrade.pre`） |

```bash
hzgt upgrade
hzgt upgrade -c
hzgt upgrade -dr
```

源码方式运行时（没有 pip 安装记录）会给出提示，升级仍会执行。

## `hzgt set` / `get` / `reset`

用户配置保存在 `~/.hzgt/config.ini`，通过库内的 `readini` / `saveini` 读写。

| 键 | 默认 | 说明 |
|---|---|---|
| `pip.url` | 清华源 | `install` / `upgrade` 使用的包索引 |
| `cli.max_logs` | `8` | 画布日志面板保留的日志行数 |
| `logs.lines` | `20` | `hzgt logs <组件>` 未指定 `-n` 时默认显示的行数 |
| `upgrade.pre` | `false` | 升级时是否允许预发布版本 |

`config.ini` 由 `saveini` 写入后会自动补回详细注释，说明每个键的作用与默认值。

```bash
hzgt get                                   # 列出全部配置
hzgt get pip.url                           # 读取单个配置
hzgt set pip.url https://pypi.org/simple   # 设置默认源
hzgt set cli.max_logs 12
hzgt set upgrade.pre true
hzgt reset pip.url                         # 恢复单个默认值（会确认）
hzgt reset                                 # 恢复全部默认值（会确认，删除配置文件）
hzgt reset -y                              # 跳过确认
```

## `hzgt status` / `doctor` / `logs`

```bash
hzgt status             # 版本、Python、平台、配置/日志位置、可选依赖
hzgt doctor             # 检查 Python、目录权限、文档站点、pip、可选依赖、包索引
hzgt logs               # 列出 ~/.hzgt/logs 下的日志文件
hzgt logs -n 30         # 查看最新日志最后 30 行
hzgt logs fs            # 查看 fs 日志最后 20 行（默认取 logs.lines）
hzgt logs fs -n 30      # 查看 fs 日志最后 30 行
hzgt logs docs          # 查看 docs 日志
hzgt logs ftps          # 查看 ftps 日志
hzgt clean              # 清理日志与缓存（先确认）
hzgt clean -l -n        # 只查看将清理的日志
hzgt clean -y           # 跳过确认
```

CLI 的日志统一写入 `~/.hzgt/logs/<命令>/<文件>.log`，不再写到当前工作目录。
`logs <组件>` 不带 `-n` 时显示行数由配置 `logs.lines` 控制（默认 20）；
`clean` 默认清理 `~/.hzgt/logs` 与 `~/.hzgt/cache`。

`doctor` 检查包索引时会带上 `User-Agent`，避免清华源对无 UA 请求返回 403 的误判。
