"""hzgt status / doctor / logs / clean 命令。"""

import importlib.util
import os
import platform
import shutil
import sys
from pathlib import Path

import click

from ..__version import __version__ as hzgt_version
from .base import __HELP_CTRL_SET_DICT
from .config import (
    CONFIG_DIR,
    CONFIG_FILE,
    LOG_DIR,
    ensure_dirs,
    load_config,
    resolve_pip_index,
)
from .console import console
from .help import CanvasCommand


_OPTIONAL_MODULES = {
    "mysql": "pymysql",
    "pg": "psycopg",
    "pg2": "psycopg2",
    "mqtt": "paho",
    "ftp": "pyftpdlib",
}


def _module_installed(module: str) -> bool:
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        return False


@click.command(cls=CanvasCommand, context_settings=__HELP_CTRL_SET_DICT, epilog="")
def status():
    """查看 hzgt 运行环境、配置与可选依赖状态。"""

    def _label(text: str) -> str:
        return console.style(text, "label", "status")

    def _path(value) -> str:
        return console.style(str(value), "path", "status")

    lines = [
        f"{_label('版本:')}     {hzgt_version}",
        f"{_label('Python:')}   {platform.python_version()}  ({_path(sys.executable)})",
        f"{_label('平台:')}     {platform.system()} {platform.release()}",
        f"{_label('工作目录:')} {_path(os.getcwd())}",
        f"{_label('配置:')}     {_path(CONFIG_FILE)} "
        f"({'已创建' if CONFIG_FILE.is_file() else '默认，尚未创建'})",
        f"{_label('日志目录:')} {_path(LOG_DIR)}",
        f"{_label('终端:')}     {'TTY' if console.is_tty else '非 TTY（纯文本模式）'}",
        "",
        _label("可选依赖:"),
    ]
    for extra, module in _OPTIONAL_MODULES.items():
        state = "已安装" if _module_installed(module) else "未安装"
        lines.append(f"  {extra:<6} {state}")
    console.panel("HZGT 状态", lines, raw=True)


@click.command(cls=CanvasCommand, context_settings=__HELP_CTRL_SET_DICT, epilog="")
def doctor():
    """检查 hzgt 的运行环境是否正常。"""
    checks: list[tuple[str, bool, str, bool]] = []

    checks.append(("Python >= 3.8", sys.version_info >= (3, 8), platform.python_version(), True))

    try:
        ensure_dirs()
        writable = os.access(CONFIG_FILE.parent, os.W_OK)
        detail = str(CONFIG_FILE.parent)
    except Exception as exc:
        writable = False
        detail = f"{CONFIG_FILE.parent}: {exc}"
    checks.append(("用户目录", writable, detail, True))

    site = Path(__file__).resolve().parent.parent / "docs" / "site" / "index.html"
    checks.append(("文档站点", site.is_file(), str(site), True))
    checks.append(("pip", importlib.util.find_spec("pip") is not None, "python -m pip", True))
    checks.append(("python-multipart", _module_installed("python_multipart"), "文件上传解析", True))
    checks.append(("psutil", _module_installed("psutil"), "网卡信息", True))

    for extra, module in _OPTIONAL_MODULES.items():
        checks.append((f"可选 {extra}", _module_installed(module), module, False))

    index = resolve_pip_index()
    try:
        import requests

        # 部分镜像（如清华源）会拒绝没有 User-Agent 的请求并返回 403
        response = requests.get(
            index, headers={"User-Agent": "hzgt-doctor"}, timeout=4, stream=True
        )
        reachable = response.status_code < 400
        detail = f"{index} (HTTP {response.status_code})"
        response.close()
    except Exception as exc:
        reachable = False
        detail = f"{index} ({exc})"
    checks.append(("包索引", reachable, detail, True))

    lines = []
    for name, ok, detail, required in checks:
        if ok:
            marker = console.style("[ok]", "ok", "doctor")
        elif required:
            marker = console.style("[!!]", "warn", "doctor")
        else:
            marker = console.style("[--]", "skip", "doctor")
        label = console.style(f"{name:<18}", "label", "doctor")
        lines.append(f"{marker} {label} {detail}")

    failed = sum(1 for _, ok, _, required in checks if required and not ok)
    missing_optional = sum(1 for _, ok, _, required in checks if not required and not ok)
    lines += [
        "",
        f"共 {len(checks)} 项检查：必需项异常 {failed} 项，可选依赖未安装 {missing_optional} 个",
    ]
    console.panel("HZGT 环境检查", lines, raw=True)


def _human_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{int(value)}B" if unit == "B" else f"{value:.1f}{unit}"
        value /= 1024
    return f"{value:.1f}GB"


_LOG_COMPONENTS = ["fs", "docs", "ftps", "fileserver"]


def _tail_lines(path: Path, count: int) -> list[str]:
    """从文件末尾按块读取最后 ``count`` 行，避免把大日志整体载入内存。"""
    count = max(1, int(count))
    with path.open("rb") as handle:
        handle.seek(0, os.SEEK_END)
        position = handle.tell()
        block = 4096
        chunks: list[bytes] = []
        newlines = 0
        # 多读一行作为边界，保证截取的位置落在完整行上
        while position > 0 and newlines <= count:
            size = min(block, position)
            position -= size
            handle.seek(position)
            chunk = handle.read(size)
            chunks.append(chunk)
            newlines += chunk.count(b"\n")
            block = min(block * 2, 1 << 20)
    data = b"".join(reversed(chunks)).decode("utf-8", errors="replace")
    return data.splitlines()[-count:]


def _show_log_tail(path: Path, count: int) -> None:
    """显示日志文件最后 ``count`` 行。"""
    try:
        tail = _tail_lines(path, count)
    except OSError as exc:
        console.error(f"读取日志失败: {exc}")
        raise SystemExit(1)
    # 不截断日志行：面板按终端宽度自动换行，保证最后 N 行内容完整可读
    console.panel(f"日志 · {path.name}", tail or ["（空）"], raw=False)
    console.write(console.style(f"文件: {path}", "file", "logs"))


@click.command(cls=CanvasCommand, context_settings=__HELP_CTRL_SET_DICT, epilog="")
@click.argument("name", required=False,
                type=click.Choice(_LOG_COMPONENTS, case_sensitive=False))
@click.option("-n", "--lines", default=None, type=click.IntRange(min=1),
              help="显示最后 N 行；组件日志默认取 logs.lines（初始 20）")
def logs(name, lines):
    """查看用户日志（默认位于 ~/.hzgt/logs）。

    \b
    hzgt logs                列出全部日志文件
    hzgt logs -n 30          查看最新日志的最后 30 行
    hzgt logs fs             查看 fs 日志的最后 20 行
    hzgt logs fs -n 30       查看 fs 日志的最后 30 行
    hzgt logs docs           查看 docs 日志
    hzgt logs ftps           查看 ftps 日志

    \b
    不写 -n 时，组件日志的默认行数读取配置项 logs.lines：
      hzgt get logs.lines
      hzgt set logs.lines 50
    """
    ensure_dirs()
    default_lines = max(1, int(load_config()["logs"]["lines"]))

    if name:
        component = name.lower()
        path = LOG_DIR / component / f"{component}.log"
        if not path.is_file():
            console.warn(f"暂无 {component} 日志: {path}")
            return
        _show_log_tail(path, lines if lines is not None else default_lines)
        return

    if lines is not None:
        candidates = (
            sorted(LOG_DIR.rglob("*.log"), key=lambda p: p.stat().st_mtime, reverse=True)
            if LOG_DIR.is_dir() else []
        )
        if not candidates:
            console.warn("暂无日志文件")
            return
        _show_log_tail(candidates[0], lines)
        return

    if not LOG_DIR.is_dir():
        console.info("暂无日志目录")
        console.write(console.style(f"日志目录: {LOG_DIR}", "file", "logs"))
        return
    files = sorted(LOG_DIR.rglob("*.log"))
    if not files:
        console.info("暂无日志文件")
        console.write(console.style(f"日志目录: {LOG_DIR}", "file", "logs"))
        return
    rows = [[p.relative_to(LOG_DIR).as_posix(), _human_size(p.stat().st_size)] for p in files]
    console.table(
        ["文件", "大小"], rows,
        title=f"日志目录 · {LOG_DIR}", section="logs",
        column_styles=["path", "size"],
    )


@click.command(cls=CanvasCommand, context_settings=__HELP_CTRL_SET_DICT, epilog="")
@click.option('-l', '--logs', 'clean_logs', is_flag=True, help='只清理日志')
@click.option('-c', '--cache', 'clean_cache', is_flag=True, help='只清理缓存')
@click.option('-y', '--yes', is_flag=True, help='跳过确认')
@click.option('-n', '--dry-run', is_flag=True, help='只显示将删除的文件')
def clean(clean_logs, clean_cache, yes, dry_run):
    """清理 hzgt 日志与缓存（默认两者都清理）。

    \b
    hzgt clean              清理日志和缓存（会先确认）
    hzgt clean -l           只清理日志
    hzgt clean -c           只清理缓存
    hzgt clean -n           只查看将删除的内容
    hzgt clean -y           跳过确认
    """
    ensure_dirs()
    targets: list[Path] = []
    both = not (clean_logs or clean_cache)
    if clean_logs or both:
        targets.append(LOG_DIR)
    if clean_cache or both:
        targets.append(CONFIG_DIR / "cache")

    files = [
        path for target in targets if target.is_dir()
        for path in target.rglob("*") if path.is_file()
    ]
    if not files:
        console.info("没有需要清理的文件")
        return

    rows = [[path.as_posix(), _human_size(path.stat().st_size)] for path in files]
    total = sum(path.stat().st_size for path in files)
    console.table(
        ["文件", "大小"], rows,
        title=f"待清理 · 共 {len(files)} 个文件 / {_human_size(total)}",
        section="logs", column_styles=["path", "size"],
    )

    if dry_run:
        console.info("dry-run：未删除任何文件")
        return

    if not yes:
        if not console.is_tty:
            console.error("非交互环境请加 -y 确认清理")
            raise SystemExit(1)
        click.confirm("确认删除以上文件？", abort=True)

    errors: list[str] = []
    for target in targets:
        if not target.exists():
            continue
        try:
            if target.is_dir():
                shutil.rmtree(target)
            else:
                target.unlink()
        except OSError as exc:
            errors.append(f"{target}: {exc}")
    ensure_dirs()

    remaining = [path for path in files if path.exists()]
    deleted = len(files) - len(remaining)
    try:
        deleted_size = total - sum(path.stat().st_size for path in remaining)
    except OSError:
        deleted_size = total

    if deleted:
        console.success(f"已清理 {deleted} 个文件（{_human_size(deleted_size)}）")
    for message in errors:
        console.error(f"删除失败: {message}")
    if remaining:
        console.warn(f"仍有 {len(remaining)} 个文件未删除（可能被占用）")
