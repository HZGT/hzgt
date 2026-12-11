"""hzgt ftps 命令与 FTP 用户配置。"""

import json
import os
import sys
import time
from pathlib import Path
from typing import Optional

import click

from ...core._internal.constants import CURRENT_USERNAME
from ...core.fileop import ensure_dir
from ...net.ipss import getip
from ...net.ftp import Ftpserver
from ..base import __HELP_CTRL_SET_DICT, _elapsed_text
from ..config import CONFIG_DIR
from ..ui.console import console
from ..ui.help import CanvasCommand
from ..ui.live import LiveDashboard


_FTP_PERMISSIONS = [
    ("e", "切换目录 (CWD)"),
    ("l", "列出文件 (LIST / NLST)"),
    ("r", "下载文件 (RETR)"),
    ("a", "追加写入 (APPE)"),
    ("d", "删除文件/目录 (DELE / RMD)"),
    ("f", "重命名 (RNFR / RNTO)"),
    ("m", "创建目录 (MKD)"),
    ("w", "上传文件 (STOR / STOU)"),
    ("M", "修改权限 (SITE CHMOD)"),
    ("T", "修改时间 (MFMT)"),
]
_FTP_PERM_CHARS = {item[0] for item in _FTP_PERMISSIONS}


def _prompt_ftp_user(default_dir: str, default_password: str, used_names: set[str]) -> dict:
    """逐步询问一个新 FTP 用户的目录、用户名、密码与权限。"""
    directory = os.path.abspath(os.path.expanduser(default_dir))
    while True:
        value = click.prompt("  共享目录", default=directory, show_default=True)
        # 先保留用户输入，校验失败时下次直接以它为默认值继续修改
        directory = os.path.abspath(os.path.expanduser(value))

        if os.path.isdir(directory):
            break

        # 目录不存在时不自动创建，必须由用户明确确认，避免输错路径后静默建空目录
        console.warn(f"目录不存在: {directory}")
        if click.confirm("  是否创建该目录？", default=False):
            try:
                ensure_dir(directory)
                break
            except OSError as exc:
                console.error(f"目录不可用: {exc}；原输入已保留，请直接修改")

    username = ""
    while True:
        username = click.prompt("  用户名", default=username or "", show_default=False).strip()
        if not username:
            console.error("用户名不能为空")
            continue
        if username in used_names:
            console.error(f"用户名 {username} 已存在，请换一个")
            continue
        break

    password = click.prompt(
        "  密码", default=default_password, hide_input=True, show_default=False,
    )

    console.table(
        ["权限", "说明"], [list(item) for item in _FTP_PERMISSIONS],
        title="可用权限", section="ftps", column_styles=["perm", "value"],
    )
    perm = "elradfmwMT"
    while True:
        raw = click.prompt("  权限串", default=perm, show_default=True)
        invalid = [char for char in raw if char not in _FTP_PERM_CHARS]
        if invalid:
            bad = console.style("".join(dict.fromkeys(invalid)), "error")
            console.error(f"无效权限字符: {bad}；原输入已保留，请直接修改")
            perm = raw
            continue
        if not raw.strip():
            console.error("权限串不能为空")
            continue
        perm = raw
        break

    return {
        "directory": directory,
        "user": username,
        "password": password,
        "perm": perm,
    }


def _ftps_config_path() -> Path:
    """FTP 用户配置路径（JSON）。"""
    return CONFIG_DIR / "ftps.json"


def _ftps_load_users(path: Path) -> list[dict]:
    """读取已保存的 FTP 用户；文件不存在时返回空列表。"""
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        console.error(f"FTP 用户配置读取失败: {exc}")
        raise SystemExit(1)
    users = data.get("users") if isinstance(data, dict) else None
    if not isinstance(users, list):
        console.error(f"FTP 用户配置格式错误: {path}")
        raise SystemExit(1)
    return [item for item in users if isinstance(item, dict)]


def _ftps_save_users(path: Path, users: list[dict]) -> None:
    """保存 FTP 用户配置。"""
    ensure_dir(path.parent)
    path.write_text(
        json.dumps({"users": users}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _ftps_add_user(default_dir: str, default_password: str,
                   used_names: Optional[set[str]] = None) -> dict:
    """交互式添加单个用户；非 TTY 下直接报错。"""
    if not sys.stdin.isatty():
        console.error("-au/--add-user 需要在交互式终端中运行")
        raise SystemExit(2)

    console.panel("添加 FTP 用户", [
        "按提示逐步填写，直接回车使用默认值。",
        "权限字符输错会保留原输入，直接修改即可。",
    ])
    return _prompt_ftp_user(default_dir, default_password, set(used_names or ()))


@click.command(cls=CanvasCommand, context_settings=__HELP_CTRL_SET_DICT, epilog="")  # epilog 末尾额外信息
@click.argument('directory', default=lambda: os.getcwd(), required=False, type=click.STRING)
@click.option("-r", "--res", default=lambda: getip(-1, family="ipv4"), type=click.STRING,
              help="监听地址：可填 IP，或 hzgt ips 的索引（负数用 -- -1）", show_default="自动选择")
@click.option("-p", "--port", default=5001, type=click.INT, help="监听端口", show_default=True)
@click.option("-pe", "--perm", default="elradfmwMT", type=click.STRING, help="权限串，见下方说明",
              show_default=True)
@click.option("-u", "--user", default=CURRENT_USERNAME, type=click.STRING, help="默认用户名（仅在无已保存用户时使用）",
              show_default=True)
@click.option("-pw", "--password", default=CURRENT_USERNAME, type=click.STRING, help="默认密码（仅在无已保存用户时使用）",
              show_default=True)
@click.option("-rl", "--read-limit", default=20, type=click.INT, help="读取限速（MB/s）",
              show_default=True)
@click.option("-wl", "--write-limit", default=20, type=click.INT, help="写入限速（MB/s）",
              show_default=True)
@click.option("-s", "--start", "start_server", is_flag=True, default=False,
              help="使用已保存用户启动 FTP 服务")
@click.option("-au", "--add-user", "add_user", is_flag=True, default=False,
              help="交互式添加一个用户并保存，不启动服务")
@click.pass_context
def ftps(ctx, directory, res, port, perm, user, password, read_limit, write_limit,
         start_server, add_user):
    """FTP 服务端：添加用户、启动服务。

    \b
    示例:
      hzgt ftps                      # 显示本帮助
      hzgt ftps -au                  # 添加一个用户（保存后不启动）
      hzgt ftps start                # 使用已保存用户启动
      hzgt ftps -s                   # 同上
      hzgt ftps -s ./share -p 2121   # 无保存用户时，用指定目录启动

    \b
    用户保存在 ~/.hzgt/ftps.json。-au 每次只添加一个用户；添加完成后需显式
    执行 hzgt ftps start（或 -s/--start）才会启动服务。

    \b
    权限串 perm 的每一位:
      e  切换目录    l  列出文件    r  下载
      a  追加写入    d  删除        f  重命名
      m  创建目录    w  上传        M  修改权限
      T  修改时间

    默认用户名/密码为当前计算机用户名，仅建议在内网临时使用。
    """
    if directory and directory.lower() == "start":
        start_server = True
        directory = os.getcwd()

    if add_user and start_server:
        console.error("-au/--add-user 不能与 -s/--start 同时使用")
        raise SystemExit(2)

    config_path = _ftps_config_path()

    if add_user:
        saved = _ftps_load_users(config_path)
        used = {str(item.get("username", "")) for item in saved}
        item = _ftps_add_user(directory, password, used)
        saved.append({
            "username": item["user"],
            "homedir": os.path.abspath(item["directory"]),
            "password": item["password"],
            "perm": item["perm"],
            "msg_login": "Login successful.",
            "msg_quit": "Goodbye.",
        })
        _ftps_save_users(config_path, saved)
        console.success(f"用户 {item['user']} 已添加: {item['directory']}（{item['perm']}）")
        console.info(f"配置文件: {config_path}")
        console.info("启动: hzgt ftps start")
        return

    if not start_server:
        click.echo(ctx.get_help())
        console.info("提示: 添加用户用 hzgt ftps -au；启动用 hzgt ftps start（或 -s/--start）。")
        return

    saved = _ftps_load_users(config_path)
    if saved:
        users = [{
            "directory": item.get("homedir", directory),
            "user": item.get("username", user),
            "password": item.get("password", ""),
            "perm": item.get("perm", perm),
        } for item in saved]
    else:
        users = [{
            "directory": os.path.abspath(directory),
            "user": user,
            "password": password,
            "perm": perm,
        }]

    login = f"open {res} {port}"
    live = LiveDashboard("HZGT FTP 服务")
    started = time.monotonic()
    interrupted = False
    try:
        with live:
            status = [f"监听地址: {res}:{port}"]
            for item in users:
                status.append(
                    f"用户: {item['user']} -> {item['directory']} ({item['perm']})"
                )
            live.set_status(status)
            live.set_urls([f"ftp://{res}:{port}"])
            live.set_notes("FTP 常用命令", [
                login,
                f"user {users[0]['user']} {users[0]['password']}",
                "ls",
                "get <远程文件>",
                "put <本地文件>",
                "bye",
            ])
            live.set_stats_provider(lambda: [
                f"运行: {_elapsed_text(started)}    用户: {len(users)}    "
                f"读限速: {read_limit}MB/s    写限速: {write_limit}MB/s"
            ])
            server = Ftpserver(logger=live.logger("hzgt.cli.ftps"))
            for item in users:
                server.add_user(
                    item["directory"], item["user"], item["password"], perm=item["perm"]
                )
            server.start(res, port, read_limit=read_limit * 1024,
                         write_limit=write_limit * 1024)
    except KeyboardInterrupt:
        interrupted = True
        console.write()
        console.warn("正在退出 HZGT FTP 服务 ...")
    except OSError as exc:
        console.error(f"无法启动 FTP 服务（端口 {port} 可能被占用）: {exc}")
        raise SystemExit(1)
    if interrupted:
        console.success("HZGT FTP 服务已退出。")
