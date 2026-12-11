"""裸 ``hzgt`` 进入的交互式子环境。

子环境不接管系统 shell，只执行 hzgt 自己的命令：直接输入命令名即可，
``-h`` / ``help`` 查看帮助，``↑/↓`` 浏览本次会话历史，``exit`` / ``quit`` 退出，
``Ctrl+C`` 中断当前命令。
"""

from __future__ import annotations

import os
import shlex
import signal
import sys
from pathlib import Path

import click

from .base import ExitSubshell
from .ui.console import console
from .ui.traceback import format_exception

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)


def _ignore_sigint() -> None:
    """退出阶段忽略后续 Ctrl+C，避免 colorama 等库初始化时二次中断打印堆栈。"""
    try:
        signal.signal(signal.SIGINT, signal.SIG_IGN)
    except Exception:
        pass


def _show_repl_help(group: click.Group) -> None:
    """显示子环境帮助：命令列表与子环境专用操作。"""
    ctx = click.Context(group, info_name="hzgt")
    lines = ["在子环境内直接输入命令，无需 hzgt 前缀：", ""]
    for name in group.list_commands(ctx):
        command = group.get_command(ctx, name)
        if command is None:
            continue
        summary = command.get_short_help_str(limit=52)
        lines.append("  " + console.style(f"{name:<10}", "help_command") + " " + summary)
    lines += [
        "",
        "  help / h / /h <命令>   查看某条命令的完整参数说明",
        "  exit / quit / q        退出子环境（也可用 /q、/e）",
        "  ↑ / ↓                  浏览本次会话的历史命令",
        "",
        "Ctrl+C 中断当前命令，Ctrl+D / Ctrl+Z 退出。",
    ]
    console.panel("HZGT 子环境帮助", lines, raw=True)


def _show_command_help(group: click.Group, name: str) -> None:
    """渲染单个子命令的帮助。"""
    ctx = click.Context(group, info_name="hzgt")
    command = group.get_command(ctx, name)
    if command is None:
        console.error(f"未知命令: {name}")
        return
    sub_ctx = click.Context(command, info_name=name, parent=ctx)
    console.help(command.get_help(sub_ctx), f"hzgt {name}")


def _read_line_windows(prompt: str, history: list[str]) -> str:
    """Windows 终端下的单行编辑器，仅提供本次会话的上下键历史。"""
    import msvcrt

    from ..core.terminal import TerminalCanvas

    TerminalCanvas.init_environment()
    buffer: list[str] = []
    cursor = 0
    index = len(history)
    draft = ""

    def redraw() -> None:
        text = "".join(buffer)
        sys.stdout.write("\r" + prompt + text + "\x1b[K")
        tail_width = TerminalCanvas.display_width(text[cursor:])
        if tail_width:
            sys.stdout.write(f"\x1b[{tail_width}D")
        sys.stdout.flush()

    redraw()
    while True:
        ch = msvcrt.getwch()
        if ch in ("\r", "\n"):
            sys.stdout.write("\n")
            sys.stdout.flush()
            return "".join(buffer)
        if ch == "\x03":
            sys.stdout.write("^C\n")
            sys.stdout.flush()
            raise KeyboardInterrupt
        if ch in ("\x04", "\x1a"):
            if not buffer:
                sys.stdout.write("\n")
                sys.stdout.flush()
                raise EOFError
            continue
        if ch == "\x08":
            if cursor > 0:
                del buffer[cursor - 1]
                cursor -= 1
                redraw()
            continue
        if ch in ("\x00", "\xe0"):
            code = msvcrt.getwch()
            if code == "H":      # ↑
                if index > 0:
                    if index == len(history):
                        draft = "".join(buffer)
                    index -= 1
                    buffer = list(history[index])
                    cursor = len(buffer)
            elif code == "P":    # ↓
                if index < len(history):
                    index += 1
                    if index == len(history):
                        buffer = list(draft)
                    else:
                        buffer = list(history[index])
                    cursor = len(buffer)
            elif code == "K":    # ←
                cursor = max(0, cursor - 1)
            elif code == "M":    # →
                cursor = min(len(buffer), cursor + 1)
            elif code == "G":    # Home
                cursor = 0
            elif code == "O":    # End
                cursor = len(buffer)
            elif code == "S":    # Delete
                if cursor < len(buffer):
                    del buffer[cursor]
            redraw()
            continue
        if ch == "\t" or not ch.isprintable():
            continue
        buffer.insert(cursor, ch)
        cursor += 1
        redraw()


def _read_line(prompt: str, history: list[str]) -> str:
    """读取一行；Windows 终端用自带编辑器支持 ↑/↓ 历史，其它环境交给 input()。"""
    if os.name == "nt" and sys.stdin.isatty() and sys.stdout.isatty():
        try:
            return _read_line_windows(prompt, history)
        except (KeyboardInterrupt, EOFError):
            raise
        except Exception:
            return input(prompt)
    return input(prompt)


def _split_command(text: str) -> list[str]:
    """按 Windows 习惯拆分命令：保留反斜杠路径，去掉成对引号。"""
    parts = shlex.split(text, posix=False)
    result = []
    for part in parts:
        if len(part) >= 2 and part[0] == part[-1] and part[0] in ("'", '"'):
            part = part[1:-1]
        result.append(part)
    return result


def _run_command(group: click.Group, argv: list[str]) -> None:
    """执行一条子命令，所有异常都收敛到子环境内，不退出 REPL。"""
    try:
        group.main(args=argv, standalone_mode=False, prog_name="hzgt")
    except click.exceptions.Exit:
        pass
    except click.Abort:
        console.warn("已取消")
    except KeyboardInterrupt:
        console.write()
        console.warn("已中断当前命令，返回 HZGT 子环境。")
    except click.ClickException as exc:
        if isinstance(exc, click.UsageError) and exc.ctx is not None:
            console.write(exc.ctx.get_usage())
        console.error(exc.format_message())
    except SystemExit as exc:
        code = exc.code
        if code not in (0, None):
            console.error(f"命令退出码: {code}")
    except ExitSubshell:
        raise
    except BaseException as exc:
        console.write(format_exception(exc, project_roots=[_PROJECT_ROOT]), err=True)


def run_repl(group: click.Group, version: str) -> None:
    """进入 hzgt 子环境，直到用户输入 exit / quit 或 EOF。"""
    console.panel(f"HZGT 子环境 · v{version}", [
        "直接输入命令，无需 hzgt 前缀；输入 help 查看全部命令。",
        "示例: ips  /  fs ./share -p 9000  /  demo 1  /  set pip.url_num 2",
    ])
    # 进入子环境时输出完整命令帮助，而不是只给两行示例
    _show_repl_help(group)

    history: list[str] = []
    while True:
        try:
            line = _read_line("-->> ", history)
        except KeyboardInterrupt:
            # 空提示符下的 Ctrl+C 视为退出；先屏蔽后续中断再打印退出信息
            _ignore_sigint()
            console.write()
            console.success("已退出 HZGT 子环境。")
            break
        except EOFError:
            console.write()
            console.success("已退出 HZGT 子环境。")
            break

        text = line.strip()
        if not text:
            continue
        if not history or history[-1] != text:
            history.append(text)

        lower = text.lower()
        if lower in ("exit", "quit", "q", "/q", "/e"):
            console.success("已退出 HZGT 子环境。")
            break
        if lower in ("hzgt", "help", "h", "/h", "-h", "--help", "?"):
            _show_repl_help(group)
            continue
        if lower.startswith(("help ", "h ")):
            _show_command_help(group, text.split(maxsplit=1)[1].strip())
            continue

        try:
            argv = _split_command(text)
        except ValueError as exc:
            console.error(f"命令解析失败: {exc}")
            continue

        if argv and argv[0] == "hzgt":
            argv = argv[1:]
        if not argv:
            _show_repl_help(group)
            continue

        try:
            _run_command(group, argv)
        except ExitSubshell:
            console.success("已退出 HZGT 子环境。")
            break
