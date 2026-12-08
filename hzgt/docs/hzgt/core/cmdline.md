# 命令行：`hzgt`

`hzgt` 是统一命令行入口，用于启动 FTPS / HTTP 文件服务、预览文档、查看本机 IP、
运行示例、安装可选依赖、升级自身，以及查看和修改配置与日志。

安装后命令名为 `hzgt`：

```bash
hzgt --help
hzgt -v
```

直接运行 `hzgt` 会进入交互式子环境，可省略 `hzgt` 前缀；详见下文。

## 显示方式

- 交互终端下，帮助、表格与启动信息使用带颜色和边框的面板；
  `fs` / `ftps` / `docs` / `install` 使用固定画布，日志滚动显示最近若干条，
  长时间运行不闪烁。
- 服务类命令会显示可用网址；`fs` / `docs` 还会实时显示请求数、上传数与运行时长。
- 非交互环境（管道、IDE、CI）自动改为纯文本逐行输出，不显示颜色和光标控制。
- 按 `Ctrl+C` 退出时恢复光标和原屏幕；未捕获异常会显示简化后的错误信息。

## 交互式子环境

直接运行 `hzgt`（不带参数）且处于真实终端时，会进入 hzgt 子环境：

```text
-->> ips
-->> demo 1
-->> exit
```

- 行首提示符为 `-->>`，直接输入命令名即可，无需再写 `hzgt` 前缀。
- `↑` / `↓` 浏览本次会话输入过的命令；历史只保留在当前子环境，退出后清空。
- 进入子环境时会输出完整的命令帮助；输入 `hzgt`、`help`、`h`、`/h` 或 `-h` 都会再次显示。
- `help fs` / `h fs` 查看单条命令的完整参数说明。
- `exit` / `quit` / `q` / `/q` / `/e` / 空提示符下的 `Ctrl+C` 退出，
  并输出「已退出 HZGT 子环境。」；`Ctrl+D` / `Ctrl+Z` 同样退出。
- 命令运行中按 `Ctrl+C` 只中断当前命令（如 `fs` / `docs` / `ftps`），随后输出
  「正在退出 ...」并返回子环境，不会卡住输入。
- 非 TTY（管道、IDE）下不会进入子环境，而是输出纯文本帮助；可用
  `HZGT_NO_REPL=1` 强制关闭子环境。

## 配色

命令行颜色可以在随包安装的 `theme.ini` 中调整，值为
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
| `hzgt ftps` | FTP 服务：显示帮助 / `-au` 添加用户 / `start` 启动 |
| `hzgt fs` | 启动文件服务器 |
| `hzgt docs` | 启动本地文档服务器 |
| `hzgt ips` | 输出本机网络接口地址 |
| `hzgt demos` / `hzgt demo` | 运行示例程序（支持编号，如 `hzgt demo 1`） |
| `hzgt install` | 把可选依赖安装到当前 Python 环境（包索引按 `pip.url_num` 选择，默认清华源） |
| `hzgt del` | 卸载 `hzgt install` 安装的可选依赖 |
| `hzgt upgrade` | 检测当前源与 PyPI 后，确认升级 hzgt 自身 |
| `hzgt set` / `get` / `reset` | 修改、读取、重置用户配置 |
| `hzgt status` | 查看版本、环境、配置与可选依赖 |
| `hzgt doctor` | 检查运行环境是否正常 |
| `hzgt logs` | 查看 `~/.hzgt/logs` 下的日志（可按 fs / docs / ftps / fileserver / upgrade 过滤） |
| `hzgt clean` | 清理日志与缓存 |

全局选项：

| 选项 | 说明 |
|---|---|
| `-h` / `--help` | 帮助 |
| `-v` / `--version` | 显示版本后退出 |

## `hzgt ftps`

```bash
hzgt ftps [DIRECTORY] [-r RES] [-p PORT] [-pe PERM] [-u USER] [-pw PASSWORD]
          [-rl READ_LIMIT] [-wl WRITE_LIMIT] [-s/--start] [-au/--add-user]
```

| 参数/选项 | 默认 | 说明 |
|---|---|---|
| `DIRECTORY` | 当前目录 | 无已保存用户时使用的 FTP 主目录 |
| `-r/--res` | 本机局域网 IPv4 | 监听地址 |
| `-p/--port` | `5001` | 监听端口 |
| `-pe/--perm` | `elradfmwMT` | 默认用户权限串 |
| `-u/--user` | 当前用户名 | 默认用户名（仅在无已保存用户时使用） |
| `-pw/--password` | 当前用户名 | 默认密码（仅在无已保存用户时使用） |
| `-rl/--read-limit` | `20` | 读取限速（MB/s） |
| `-wl/--write-limit` | `20` | 写入限速（MB/s） |
| `-s/--start` | 关闭 | 使用已保存用户启动 FTP 服务 |
| `-au/--add-user` | 关闭 | 交互式添加一个用户并保存，不启动 |

权限位：`e` 切目录、`l` 列表、`r` 下载、`a` 追加、`d` 删除、`f` 重命名、`m` 建目录、
`w` 上传、`M` 改权限、`T` 改修改时间。

```bash
hzgt ftps                      # 显示帮助
hzgt ftps -au                  # 添加一个用户并保存，不启动
hzgt ftps start                # 使用已保存用户启动（等价于 -s/--start）
hzgt ftps -s ./share -p 2121   # 无已保存用户时，用指定目录启动
```

用户保存在 `~/.hzgt/ftps.json`，密码为明文，仅建议在内网使用。`-au` 每次只添加
一个用户，用户名不能与已有用户重复；添加完成后必须再执行 `hzgt ftps start`
（或 `-s/--start`）才会启动。启动后画布显示监听地址、FTP 常用命令（`open <地址> <端口>`、
`user <用户名> <密码>`、`ls`、`get`、`put`、`bye`）、用户列表、运行时间与限速。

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
hzgt install [EXTRA] [PIP_ARGS]... [-n/--dry-run] [-fr/--force_reinstall]
```

把可选依赖安装到**当前解释器**（执行 `sys.executable -m pip install ...`）。

默认包索引按 `命令行 -i > HZGT_INDEX_URL > 配置 pip.url_num（1-6） > 清华源` 的顺序解析；
`EXTRA` 之外的参数原样传给 `pip install`。如果自己传了 `-i` / `--index-url`，
就不再追加默认镜像。

如果该 `EXTRA` 的依赖已经安装且可用，命令不会重复执行 pip，而是提示：

```text
[ok] mysql 依赖已安装，可直接使用。
如需强制重新安装，请加 -fr/--force_reinstall。
```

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
hzgt install mysql -fr                  # 已安装时强制重新安装
hzgt install mysql -U --no-cache-dir    # 额外参数透传给 pip
hzgt install mysql -i https://pypi.org/simple   # 覆盖默认镜像
```

## `hzgt del`

```bash
hzgt del EXTRA [-n/--dry-run]
```

卸载 `hzgt install EXTRA` 安装的依赖，只卸载该 EXTRA 对应的分发包，不卸载 hzgt 本身。

```bash
hzgt del mysql          # 卸载 PyMySQL + cryptography
hzgt del all            # 卸载全部可选依赖
hzgt del mqtt -n        # 只查看会执行的卸载命令
```

## `hzgt upgrade`

```bash
hzgt upgrade [-c/--check] [-dr/--dry-run] [-i INDEX_URL] [--pre/--no-pre] [-y/--yes]
```

先检测**当前选择的源**，再检测 **PyPI 官方源**，取两者中的最高版本：

- 发现新版本时先询问是否更新，确认后才执行 `pip install -U hzgt`；
- `-y/--yes` 跳过确认，直接升级；
- 非交互环境（管道、CI）没有 `-y` 时会拒绝直接升级。

| 选项 | 说明 |
|---|---|
| `-c/--check` | 只检查是否有新版本，不安装 |
| `-dr/--dry-run` | 只打印将执行的 pip 命令 |
| `-i/--index-url` | 覆盖主包索引（默认读取 `pip.url_num`） |
| `--pre/--no-pre` | 是否允许预发布版本（默认读取 `upgrade.pre`） |
| `-y/--yes` | 跳过升级确认 |

```bash
hzgt upgrade          # 检测两个源，确认后升级
hzgt upgrade -y       # 不询问，直接升级
hzgt upgrade -c       # 只看是否有新版本
hzgt upgrade -dr      # 只看将执行的命令
```

升级时优先使用检测到最高版本的源；两个源版本相同时使用当前选择的源。

每次升级都会把 pip 的完整输出写入 `~/.hzgt/logs/upgrade/upgrade.log`：

- 直接升级时，成功提示版本变化（如 `2026.12.5 → 2026.12.6`）和日志位置；
  失败时补打最后 20 行 pip 输出（TTY 画布退出后仍可见），并提示常见原因、
  重试方式与换源方式。
- Windows 下通过 `hzgt.exe` 运行时，`pip` 无法替换正在占用的 `hzgt.exe`，
  所以升级分成“先下载、结束其他会话、再退出、后安装”四步：
  1. 确认后先在前台执行 `pip download`，把 wheel 下载到
     `~/.hzgt/logs/upgrade/downloads/`；TTY 下直接显示 pip 的下载进度条，
     下载失败会取消升级，当前版本不变；
  2. 下载成功后结束其他正在运行的 hzgt 进程（当前会话除外），优先完成本次更新；
  3. 提示并自动退出 hzgt 子环境；
  4. 独立后台进程（`python.exe` + `CREATE_NO_WINDOW`，不能用 `pythonw.exe`，
     否则 pip 会把 `hzgt.exe` 改写成无窗口启动）等当前进程退出后，
     用 `pip install --no-index <已下载 wheel>` 本地安装。
  - 安装通常几秒内完成，再次进入 hzgt 即为新版本；
  - 如果进入时安装尚未完成，会提示“后台正在安装新版本”；
  - 结果写入同一日志，并在下次启动 hzgt 时提示成功或失败。

升级成功（或 Windows 下已安排后台安装）后会自动退出 hzgt 子环境，避免后台
进程一直等待当前进程退出。

源码方式运行时（没有 pip 安装记录）会给出提示，确认后仍会尝试升级。

## `hzgt set` / `get` / `reset`

用户配置保存在 `~/.hzgt/config.ini`，通过库内的 `readini` / `saveini` 读写。

| 键 | 默认 | 说明 |
|---|---|---|
| `pip.url_num` | `1` | `install` / `upgrade` 使用的包索引序号（1=清华源，6=PyPI 官方） |
| `cli.max_logs` | `8` | 画布日志面板保留的日志行数 |
| `logs.lines` | `20` | `hzgt logs <组件>` 未指定 `-n` 时默认显示的行数 |
| `upgrade.pre` | `false` | 升级时是否允许预发布版本 |

包索引按序号选择，不需要记地址：

| 序号 | 源 | 地址 |
|---|---|---|
| 1 | 清华源（默认） | `https://pypi.tuna.tsinghua.edu.cn/simple` |
| 2 | 阿里云 | `https://mirrors.aliyun.com/pypi/simple` |
| 3 | 中科大 | `https://pypi.mirrors.ustc.edu.cn/simple` |
| 4 | 腾讯云 | `https://mirrors.cloud.tencent.com/pypi/simple` |
| 5 | 华为云 | `https://repo.huaweicloud.com/repository/pypi/simple` |
| 6 | PyPI 官方（原生） | `https://pypi.org/simple` |

`config.ini` 由 `saveini` 写入后会自动补回详细注释：`pip.url_num` 上方会列出
全部序号、当前选择、默认源（清华）与原生源（PyPI）。

说明：

- `get` 的键说明来自代码里的 `KEYS`，不读取 `config.ini` 中的注释；
- `set` / `reset` 保存时会重新生成标准注释，手工添加的注释不会保留；
- 需要在读写 INI 时保留注释，使用
  `readini(path, keep_comments=True)` 得到 `IniDict`，再交给 `saveini`。

```bash
hzgt get                                   # 列出全部配置
hzgt get pip.url_num                       # 当前序号、对应源、默认源、原生源与全部候选
hzgt set pip.url_num                       # 列出候选源，按提示输入序号
hzgt set pip.url_num 2                     # 直接选择 2 号源（阿里云）
hzgt set cli.max_logs 12
hzgt set upgrade.pre true
hzgt reset pip.url_num                     # 恢复默认包索引（1=清华源，会确认）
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
hzgt logs upgrade       # 查看升级日志
hzgt logs fileserver    # 同 hzgt logs fs（兼容旧名称）
hzgt clean              # 清理日志与缓存（先确认）
hzgt clean -l -n        # 只查看将清理的日志
hzgt clean -y           # 跳过确认
```

CLI 的日志统一写入 `~/.hzgt/logs/<命令>/<文件>.log`，不再写到当前工作目录。
`logs <组件>` 不带 `-n` 时显示行数由配置 `logs.lines` 控制（默认 20）；
`clean` 默认清理 `~/.hzgt/logs` 与 `~/.hzgt/cache`。

`doctor` 检查包索引时会带上 `User-Agent`，避免清华源对无 UA 请求返回 403 的误判。
