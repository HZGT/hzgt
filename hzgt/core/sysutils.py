"""系统相关工具：管理员权限判断与外部命令流式执行。

``run_cmd`` 逐行 yield 输出，支持超时、stderr 单独收集与非零返回码检查。
"""

import ctypes
import io
import locale
import os
import subprocess
import sys
import threading
from typing import Union, List, Generator, Optional

from ._internal.process import _StderrCollector


def is_admin() -> bool:
    """
    检查当前是否以管理员权限运行

    Returns:
        bool: Windows系统下返回是否具有管理员权限，其他系统返回是否为root用户
    """
    try:
        if sys.platform.startswith('win'):
            # Windows系统：检查管理员权限
            return ctypes.windll.shell32.IsUserAnAdmin()
        else:
            # Unix/Linux/macOS系统：检查是否为root用户
            return os.geteuid() == 0
    except Exception:
        # 其他异常情况，默认返回False
        return False


# Windows 内部命令白名单
if sys.platform.startswith('win'):
    WINDOWS_INTERNAL_CMDS = {
        'echo', 'dir', 'cd', 'type', 'copy', 'del', 'erase', 'ren', 'rename',
        'md', 'mkdir', 'rd', 'rmdir', 'cls', 'color', 'date', 'time', 'ver',
        'vol', 'path', 'prompt', 'set', 'title', 'pushd', 'popd', 'shift',
        'exit', 'pause', 'start', 'assoc', 'ftype', 'tree', 'where', 'for', 'if', 'rem'
    }


def _normalize_cmd(_cmd: Union[str, List[str]]) -> tuple:
    """校验命令并返回 ``(命令参数, 是否使用 shell)``。"""
    if isinstance(_cmd, str):
        if not _cmd.strip():
            raise ValueError("命令不能为空")
        return _cmd, sys.platform.startswith('win')
    if isinstance(_cmd, (list, tuple)):
        if not _cmd:
            raise ValueError("命令不能为空")
        cmd = list(_cmd)
        if sys.platform.startswith('win') and cmd[0].lower() in WINDOWS_INTERNAL_CMDS:
            cmd = ['cmd', '/c'] + cmd
        return cmd, False
    raise TypeError("_cmd 必须是字符串或字符串列表")


def _command_text(cmd_args) -> str:
    """把命令参数格式化为异常消息中的单行文本。"""
    return cmd_args if isinstance(cmd_args, str) else ' '.join(cmd_args)


def _stop_process(process: subprocess.Popen) -> None:
    """终止进程：先 terminate，超时后 kill。"""
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def _stderr_message(collector: Optional[_StderrCollector]) -> str:
    """返回异常消息中的 stderr 片段；没有收集器时返回空串。"""
    if collector is None:
        return ''
    return f"\nstderr:\n{collector.get_stderr()}"


def run_cmd(
        _cmd: Union[str, List[str]],
        encoding: Optional[str] = None,
        errors: str = 'replace',
        timeout: Optional[float] = None,
        merge_stderr: bool = True,
        check: bool = True
) -> Generator[str, None, None]:
    """
    执行命令并返回生成器，逐行输出结果（不包括换行符）。

    Args:
        _cmd: 要执行的命令，可以是字符串或字符串列表。
        encoding: 输出编码，默认为系统区域设置编码（locale.getpreferredencoding）。
        errors: 编码错误处理方式，默认为'replace'。
        timeout: 超时时间（秒），None表示无超时限制。超时后已输出的行仍会 yield，
                 然后抛出 TimeoutError。
        merge_stderr: 是否将 stderr 合并到 stdout 输出流。
                      - True: stderr 与 stdout 混合输出（默认）。
                      - False: stderr 被完全忽略（重定向到 os.devnull），
                                但会在命令失败时附加到异常消息中。
        check: 是否检查返回码，默认为 True。若为 True，当命令返回非零退出码时抛出 Exception。

    Yields:
        str: 命令输出的每一行（已去除末尾换行符）。

    Raises:
        ValueError: 命令为空。
        TimeoutError: 命令执行超时（超时前已输出的行仍会被 yield），异常消息包含 stderr（若收集到）。
        Exception: 命令执行失败（返回码非0）且 check=True，异常消息包含返回码、命令和 stderr（若收集到）。
    """
    if encoding is None:
        encoding = locale.getpreferredencoding(False) or sys.getdefaultencoding()

    cmd_args, use_shell = _normalize_cmd(_cmd)

    # 配置标准错误处理
    stderr_target = subprocess.STDOUT if merge_stderr else subprocess.PIPE

    # 启动进程
    process: subprocess.Popen = subprocess.Popen(
        cmd_args,
        stdout=subprocess.PIPE,
        stderr=stderr_target,
        shell=use_shell,
        universal_newlines=False,
        bufsize=-1,
    )

    # 如果需要单独收集 stderr，创建收集器
    stderr_collector = None if merge_stderr else _StderrCollector(
        process.stderr, encoding, errors)

    timeout_event = threading.Event()
    timer = None

    def timeout_handler():
        timeout_event.set()
        process.terminate()

    if timeout is not None:
        timer = threading.Timer(timeout, timeout_handler)
        timer.daemon = True
        timer.start()

    try:
        text_stream = io.TextIOWrapper(
            process.stdout,
            encoding=encoding,
            errors=errors,
            newline=''
        )

        for line in text_stream:
            yield line.rstrip('\r\n')

        return_code = process.wait()

        if timeout_event.is_set():
            # 超时后确保进程退出
            _stop_process(process)
            raise TimeoutError(
                f"命令执行超时 ({timeout}秒): [{_command_text(cmd_args)}]\n"
                f"{_stderr_message(stderr_collector)}\n")

        if check and return_code != 0:
            if stderr_collector:
                # 先等收集线程结束，确保 stderr 完整
                stderr_collector.stop()
            raise RuntimeError(
                f"命令执行失败，返回码 {return_code}: [{_command_text(cmd_args)}]\n"
                f"{_stderr_message(stderr_collector)}\n")

    except (GeneratorExit, KeyboardInterrupt):
        _stop_process(process)
        raise
    finally:
        if timer is not None:
            timer.cancel()
        if stderr_collector:
            stderr_collector.stop()
        _stop_process(process)
