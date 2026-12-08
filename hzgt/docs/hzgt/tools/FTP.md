# FTP：`Ftpserver` / `Ftpclient`

封装 FTPS 服务端与客户端：用户、权限、限速、证书管理，以及上传、下载和目录操作。

导入：

```python
from hzgt.tools import Ftpserver, Ftpclient
```

## `Ftpserver(logger=None)`

| 方法 | 说明 |
|---|---|
| `add_user(homedir, username="anonymous", password="", perm="", msg_login=..., msg_quit=...)` | 添加用户；`perm` 为空时使用默认权限 |
| `enable_anonymous(homedir, perm="elr", ...)` | 开启匿名用户 |
| `remove_user(username)` | 删除用户 |
| `correct_user(oldusername, newdir="", newusername="", newpassword="", newperm="")` | 修改用户目录/用户名/密码/权限，空参数保持不变 |
| `get_users()` | 返回用户配置深拷贝 |
| `set_global_limits(read_limit=300, write_limit=300)` | 全局限速（KB/s） |
| `enable_chroot(enable=True)` | 启用/恢复 pyftpdlib 默认 `AbstractedFS` 用户目录隔离（当前两种取值均使用默认实现） |
| `enable_ssl(certfile, keyfile=None, ssl_version=None)` | 启用 FTPS 证书 |
| `save_config(filepath)` / `load_config(filepath)` | JSON 配置保存/加载 |
| `start(host="127.0.0.1", port=2121, read_limit=20480, write_limit=20480, max_cons=30, max_cons_per_ip=10, passive_ports=range(6000,7000))` | **阻塞**启动 |
| `serve_in_thread(**kwargs)` | 后台线程启动，返回 `Thread` |
| `shutdown()` | 停止服务并释放资源 |

```python
from hzgt.tools import Ftpserver

s = Ftpserver()
s.add_user("/srv/ftp", username="u1", password="p1", perm="elradfmwMT")
s.start(host="0.0.0.0", port=2121)
```

后台启动：

```python
thread = s.serve_in_thread(host="127.0.0.1", port=2121)
...
s.shutdown()
```

默认日志目录为 `~/.hzgt/logs/ftps/`；日志文件为纯文本（不带 ANSI 颜色），彩色只在终端控制台展示。

## `Ftpclient(host, port=2121, username="anonymous", password="", timeout=30, encoding="utf-8", passive=True, logger=None)`

构造时立即连接并登录；失败抛 `RuntimeError`。

### 文件传输

| 方法 | 返回 | 说明 |
|---|---|---|
| `upload(local_file, remote_name="", blocksize=8192, callback=None, resume=False)` | None | 上传 |
| `download(remote_file, local_path=".", local_name="", blocksize=8192, resume=False, callback=None)` | None | 下载（`resume=True` 断点续传） |
| `upload_dir(local_dir, remote_dir="", blocksize=8192, callback=None)` | None | 递归上传 |
| `download_dir(remote_dir, local_dir=".", blocksize=8192, callback=None)` | None | 递归下载 |
| `upload_files(local_files, remote_dir="", blocksize=8192, callback=None)` | None | 批量上传 |
| `download_files(remote_files, local_dir=".", blocksize=8192, resume=False, callback=None)` | None | 批量下载 |

### 目录与判断

| 方法 | 返回 | 说明 |
|---|---|---|
| `dir(*args)` | `List[str]` | 当前目录明细 |
| `list_files(path="")` | `List[str]` | 文件名列表 |
| `list_details(path="")` | `List[dict]` | MLSD 结构化列表 |
| `nlst(path="")` | 原始结果 | `NLST` |
| `exists(path)` / `is_dir(path)` / `is_file(path)` | bool | 判断 |
| `cwd(path)` / `pwd()` | 路径 | 切换 / 当前目录 |
| `mkd(dirname)` / `rmd(dirname)` / `rmtree(remote_dir)` | — | 建目录 / 删空目录 / 递归删除 |
| `delete(filename)` / `rename(old, new)` | 服务器响应 | 删除 / 重命名 |
| `size(filename)` | int | 文件字节数 |
| `chmod(path, mode)` | None | 修改权限 |
| `send_command(cmd)` | 响应 | 发送任意 FTP 命令 |
| `set_mode(mode="I")` | None | `I` 二进制 / `A` ASCII |
| `set_passive(passive=True)` | None | 被动/主动模式 |
| `keep_alive(interval=60, stop_event=None)` | None | 保活；传 `threading.Event` 可停止 |
| `reconnect()` / `quit()` | None | 重连 / 退出并关闭连接 |

```python
from hzgt.tools import Ftpclient

with Ftpclient("127.0.0.1", 2121, "u1", "p1") as ftp:
    ftp.upload("./a.txt", "a.txt")
    print(ftp.dir())
    ftp.download("a.txt", "./down", "copy.txt")
```

异常：连接/登录、MLSD、权限修改失败抛 `RuntimeError`。

> `upload_dir` 完成后会停留在远程目标目录，后续使用相对路径前建议显式 `cwd("/")`；
> `download_dir` 会在结束时恢复调用前的远程目录。
