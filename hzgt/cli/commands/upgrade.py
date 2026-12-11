"""hzgt upgrade 命令。"""

import importlib.util
import subprocess
import sys
import time

import click

from ...__version import __version__ as hzgt_version
from ...core.fileop import ensure_dir
from ..base import ExitSubshell, __HELP_CTRL_SET_DICT
from ..upgrade import (
    _download_upgrade_wheel,
    _installed_version,
    _is_windows_launcher,
    _kill_other_hzgt_processes,
    _latest_version,
    _pip_index_candidates,
    _pip_index_label,
    _schedule_background_upgrade,
    _version_tuple,
)
from ..config import LOG_DIR, load_config, resolve_pip_index
from ..ui.console import console, strip_ansi
from ..ui.help import CanvasCommand
from ..ui.live import LiveDashboard


@click.command(cls=CanvasCommand, context_settings=__HELP_CTRL_SET_DICT, epilog="")
@click.option('-c', '--check', is_flag=True, help='只检查最新版本，不执行安装')
@click.option('-dr', '--dry-run', is_flag=True, help='只显示将执行的 pip 命令')
@click.option('-i', '--index-url', default=None, type=click.STRING,
              help='覆盖主包索引（默认读取 pip.url_num 配置）')
@click.option('--pre/--no-pre', 'pre', default=None,
              help='是否允许预发布版本（默认读取 upgrade.pre 配置）')
@click.option('-y', '--yes', is_flag=True, help='跳过升级确认，直接执行')
def upgrade(check, dry_run, index_url, pre, yes):
    """把 hzgt 自身升级到最新版本。

    \b
    hzgt upgrade                检查（当前源 + PyPI）并确认后升级
    hzgt upgrade -y             跳过确认直接升级
    hzgt upgrade -c             只检查是否有新版本
    hzgt upgrade -dr            只打印将执行的 pip 命令
    hzgt upgrade -i https://pypi.org/simple

    \b
    包索引按序号配置（默认 1=清华源），可用 hzgt set pip.url_num 修改。
    检测时先查当前选择的源，再查 PyPI 官方源，取两者中的最高版本。
    """
    primary = resolve_pip_index(index_url)
    use_pre = bool(load_config()["upgrade"]["pre"]) if pre is None else pre
    _, lines, latest, best_index = _detect_versions(primary, use_pre)
    current = hzgt_version
    installed = _installed_version()

    console.panel("hzgt 升级", lines)

    if latest:
        console.write(f"最新版本: {latest}（{_pip_index_label(best_index)}）")
        if _version_tuple(latest) <= _version_tuple(current):
            console.success("当前已是最新版本。")
            return
    else:
        console.warn("所有检测源均无法获取最新版本。")

    if check:
        if latest:
            console.warn(f"有新版本可用: {latest}")
            console.info("执行 hzgt upgrade 即可升级。")
        else:
            console.error("无法获取最新版本。")
            raise SystemExit(1)
        return

    if installed is None:
        console.warn("未检测到 pip 安装记录，升级可能不会更新当前源码。")

    cmd = [sys.executable, "-m", "pip", "install", "-U",
           "--force-reinstall", "--no-deps", "hzgt", "-i", best_index]
    if use_pre:
        cmd.append("--pre")

    if dry_run:
        console.info("安装命令: " + " ".join(cmd))
        if _is_windows_launcher():
            console.info("Windows 下会先执行 pip download，退出 hzgt 后再本地安装。")
        return

    if not yes:
        if not console.is_tty:
            console.error("非交互环境请加 -y 确认升级")
            raise SystemExit(1)
        if latest:
            prompt = f"检测到新版本 {latest}（{_pip_index_label(best_index)}），是否更新？"
        else:
            prompt = "无法获取最新版本，是否仍尝试升级？"
        click.confirm(prompt, abort=True)

    if importlib.util.find_spec("pip") is None:
        console.error("当前环境没有 pip，无法升级")
        raise SystemExit(1)

    # Windows 下 hzgt.exe 被当前进程占用，pip 无法替换；
    # 先在前台下载 wheel，退出后再由后台进程本地安装。
    if _is_windows_launcher():
        if not _start_windows_background(latest, best_index, use_pre):
            return

    log_path, log_error = _run_pip_install(cmd, current, latest, best_index)
    console.success(f"升级完成: {current} → {latest or '最新版'}")
    console.info("重新打开终端后生效。")
    if log_error is None:
        console.info(f"完整日志: {log_path}")
    else:
        console.warn(f"升级日志写入失败: {log_error}")
    raise ExitSubshell()


def _detect_versions(primary: str, use_pre: bool):
    """依次检测候选索引，返回展示行、最新版本与最佳索引。"""
    candidates = _pip_index_candidates(primary)
    lines = [
        f"当前版本: {hzgt_version}",
        f"安装记录: {_installed_version() or '未检测到（可能以源码方式运行）'}",
        f"检测源:   {_pip_index_label(candidates[0])}",
    ]
    for extra in candidates[1:]:
        lines.append(f"          {_pip_index_label(extra)}")

    # 依次检测；主源失败不影响 PyPI 回退
    results: list[tuple[str | None, str, Exception | None]] = []
    for index in candidates:
        try:
            results.append((_latest_version(index, allow_pre=use_pre), index, None))
        except Exception as exc:
            results.append((None, index, exc))

    lines.append("")
    lines.append("检测结果:")
    for version, index, exc in results:
        label = _pip_index_label(index)
        if version is None:
            lines.append(f"  {label}: 失败（{exc}）")
        else:
            lines.append(f"  {label}: {version}")

    successes = [(version, index) for version, index, exc in results if version]
    latest = None
    best_index = primary
    if successes:
        # 并列时保留先检测到的源（当前源优先）
        latest, best_index = max(successes, key=lambda item: _version_tuple(item[0]))
    return candidates, lines, latest, best_index


def _start_windows_background(latest, best_index: str, use_pre: bool) -> bool:
    """Windows 下前台下载 wheel，安排后台安装，然后请求退出当前进程。

    下载失败时返回 ``False``，调用方应直接结束本次升级。
    """
    console.info(f"正在下载 hzgt {latest or '最新版本'} ...")
    wheel, error = _download_upgrade_wheel(best_index, use_pre, latest)
    if wheel is None:
        console.error("下载失败，已取消升级，当前版本不变。")
        if error:
            console.warn(error)
        console.info("可稍后重试 hzgt upgrade，或更换包索引。")
        return False

    console.success(f"下载完成: {wheel.name}")
    # 下载成功后再结束其他会话，避免下载失败时白杀进程
    killed = _kill_other_hzgt_processes()
    if killed:
        console.info(f"已结束 {killed} 个其他 hzgt 进程，优先执行本次更新。")
    log_path = _schedule_background_upgrade(wheel)
    if log_path is None:
        console.info(
            f"请退出 hzgt 后手动执行: {sys.executable} -m pip install "
            f"--force-reinstall --no-deps --no-index \"{wheel}\""
        )
        raise SystemExit(1)
    console.warn("Windows 下 hzgt.exe 正在运行，当前进程无法替换自身。")
    console.info("即将退出 hzgt，退出后自动安装已下载的新版本。")
    console.info(f"日志: {log_path}")
    console.info("安装通常几秒内完成，再次进入 hzgt 即为新版本。")
    raise ExitSubshell()


def _run_pip_install(cmd: list, current: str, latest, best_index: str):
    """执行 pip 安装并实时展示输出，返回 ``(日志路径, 日志写入异常)``。"""
    live = LiveDashboard("升级 hzgt")
    output: list[str] = []
    try:
        process = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
    except OSError as exc:
        console.error(f"无法启动 pip: {exc}")
        console.info("请检查当前 Python 环境是否可用，或改用 python -m pip 手动安装。")
        raise SystemExit(1)

    with live:
        live.set_status([
            f"当前版本: {current}",
            f"目标版本: {latest or '最新版'}",
            f"包索引:   {_pip_index_label(best_index)}",
            f"执行命令: {' '.join(cmd)}",
        ])
        for line in process.stdout:
            text = strip_ansi(line.rstrip())
            output.append(text)
            live.push_log(text)
        returncode = process.wait()

    # 无论成功失败都落盘，便于查看完整 pip 输出
    log_path = LOG_DIR / "upgrade" / "upgrade.log"
    log_error = None
    try:
        ensure_dir(log_path.parent)
        log_path.write_text(
            "\n".join([
                f"# hzgt upgrade {time.strftime('%Y-%m-%d %H:%M:%S')}",
                f"# 当前版本: {current}",
                f"# 目标版本: {latest or '最新版'}",
                f"# 包索引: {best_index}",
                f"# 执行命令: {' '.join(cmd)}",
                f"# 退出码: {returncode}",
                "",
                *output,
            ]) + "\n",
            encoding="utf-8",
        )
    except OSError as exc:
        log_error = exc

    if returncode != 0:
        console.error(f"升级失败，pip 退出码 {returncode}")
        if console.is_tty and output:
            # 画布只保留少量日志，失败后补打末尾输出，避免用户看不到原因
            console.panel("升级失败 · pip 输出（末尾 20 行）", output[-20:])
        elif not output:
            console.warn("pip 没有输出任何内容。")
        console.info("常见原因：网络/镜像不可用、权限不足、当前 Python 环境不可写。")
        console.info("可重试 hzgt upgrade，或用 hzgt set pip.url_num 更换包索引。")
        if log_error is None:
            console.info(f"完整日志: {log_path}")
        else:
            console.warn(f"升级日志写入失败: {log_error}")
        raise SystemExit(returncode)
    return log_path, log_error
