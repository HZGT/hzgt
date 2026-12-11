"""click 帮助输出的画布化适配。"""

from __future__ import annotations

import click

from .console import console


def _show_help(ctx: click.Context, param: click.Parameter, value: bool) -> None:
    if not value or ctx.resilient_parsing:
        return
    console.help(ctx.get_help(), ctx.command_path)
    ctx.exit()


class _CanvasHelpMixin:
    """关闭 click 自带的帮助选项，改用 Console 渲染。"""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("add_help_option", False)
        super().__init__(*args, **kwargs)
        if not any("--help" in option.opts for option in self.params if isinstance(option, click.Option)):
            self.params.append(click.Option(
                ["-h", "--help"],
                is_flag=True,
                is_eager=True,
                expose_value=False,
                callback=_show_help,
                help="显示帮助并退出",
            ))


class CanvasCommand(_CanvasHelpMixin, click.Command):
    pass


class CanvasGroup(_CanvasHelpMixin, click.Group):
    pass
