"""TerminalCanvas 终端面板演示。

命令行入口：

    hzgt demos terminal
    hzgt demos terminal --diagnose
"""

import time
from datetime import datetime

from .. import restrop
from ..core import TerminalCanvas


def _print_fallback():
    """非 TTY 环境下的降级输出，让用户知道程序跑起来了。"""
    print("[提示] 当前 stdout 不是 TTY，无法做光标定位。")
    print("       请在系统终端（Windows Terminal / PowerShell / cmd / macOS Terminal）")
    print("       中直接运行，不要在 IDE 的 Run / Output 窗口里跑。")
    print("       下面是降级输出：")
    for i in range(10):
        print("  [{}] Status: Online   request #{:03d}".format(i, i))
        time.sleep(0.2)


def _run_demo(cv):
    """
    Demo 主循环。覆盖 TerminalCanvas 的对外方法：

        size / fit / display_width / put / put_row / put_center / put_right
        hline / box / clear_row / clear_rows / move_to / write_raw / render
    """
    spinners = "|/-\\"
    logs = []
    tick = 0
    last_hint = ""

    # 显式用一次静态方法 display_width（顺便演示怎么算宽度）
    banner = " Powered By hzgt "
    banner_w = cv.display_width(banner)

    while True:
        rows, cols = cv.size()
        online = (tick % 10) != 9

        # ---- 首次进入：设置终端窗口标题（OSC 0） ----
        if tick == 0:
            cv.set_title("hzgt TerminalCanvas Demo")

        # ---- 1) 标题栏：put_row + fit + 反色（颜色走 restrop） ----
        cv.put_row(1, restrop(cv.fit(banner, cols), m=7))

        # ---- 2) 双线分隔 ----
        cv.hline(2, "═")

        # ---- 3) 状态区：put_row 写三行；put_center 写一行居中标题 ----
        status_text = "Online" if online else "Reconnecting..."
        # 行内拼接：状态词用彩色且不自动收尾（bool_autoreset=False），
        # 由 fit 末尾的统一 reset 收尾，演示行内颜色不终止的用法。
        status_colored = (
            " Tunnel Status   "
            + restrop(status_text, f=2 if online else 1, m=1, bool_autoreset=False)
        )
        cv.put_row(3, cv.fit(status_colored, cols))
        cv.put_row(4, cv.fit(" Version         3.0.6", cols))
        cv.put_row(5, cv.fit(
            " Time            " + datetime.now().strftime("%Y-%m-%d %H:%M:%S"), cols))

        # put_center 前先 clear_row，避免上一帧更长的内容残留
        cv.clear_row(6)
        cv.put_center(6, "──  System Monitor  ──")

        # ---- 4) 单线分隔 ----
        cv.hline(7, "─")

        # ---- 5) 日志区：clear_rows 清干净，再 put 绝对定位逐行写 ----
        log_start = 8
        log_end = max(log_start, rows - 2)
        cv.clear_rows(log_start, log_end)

        logs.append("[{}]  request #{:03d}  ->  {}".format(
            datetime.now().strftime("%H:%M:%S"),
            tick,
            "200 OK" if online else "timeout",
        ))
        max_logs = max(1, log_end - log_start + 1)
        while len(logs) > max_logs:
            logs.pop(0)
        for j, line in enumerate(logs):
            cv.put(log_start + j, 1, cv.fit(line, cols))

        # ---- 6) 右侧信息框：box + put ----
        if cols >= 70 and (log_end - log_start) >= 6:
            box_h = 8
            box_w = 28
            box_col = cols - box_w + 1
            cv.box(log_start, box_col, box_h, box_w, title=" Stats ")
            info = [
                "Frame:  {}".format(tick),
                "Status: {}".format("OK" if online else "FAIL"),
                "Width:  {}".format(cols),
                "Height: {}".format(rows),
                "Banner: {} cols".format(banner_w),
                "Logs:   {}".format(len(logs)),
            ]
            for j, line in enumerate(info):
                if j >= box_h - 2:
                    break
                cv.put(log_start + 1 + j, box_col + 2,
                       cv.fit(line, box_w - 4), clear_line=False)

        # ---- 7) 底部分隔线 + 右对齐版本号（put_right） ----
        cv.hline(rows - 1, "─")
        cv.clear_row(rows)
        cv.put_right(rows, " v3.0.6 ")

        # ---- 8) 左下角呼吸指示器：fit 保证宽度固定，不残留 ----
        spinner = spinners[tick % len(spinners)]
        hint = "{}  Frame {}".format(spinner, tick)
        if hint != last_hint:
            cv.put(rows, 1,
                   cv.fit(hint, min(20, cols // 3)),
                   clear_line=False)
            last_hint = hint

        # ---- 9) 一次性刷出 ----
        cv.render()

        tick += 1
        time.sleep(0.15)


def run_terminal_demo():
    """运行 TerminalCanvas 面板演示；Ctrl+C 退出。

    进入备用屏幕后若 ``is_tty`` 为 False，自动降级为纯文本输出。
    """
    cv = TerminalCanvas(alt_screen=True, hide_cursor=True)

    try:
        with cv:
            if not cv.is_tty:
                _print_fallback()
                return
            _run_demo(cv)
    except KeyboardInterrupt:
        pass


def diagnose_terminal():
    """输出终端环境诊断信息。"""
    TerminalCanvas.init_environment()
    TerminalCanvas.diagnose()


def run(argv=None):
    """demo 统一入口。

    :param argv: 命令行剩余参数；包含 ``--diagnose`` 时只输出环境诊断。
    """
    if argv and "--diagnose" in argv:
        diagnose_terminal()
        return
    run_terminal_demo()
