# -*- coding: utf-8 -*-
"""子进程输出辅助（core 内部实现）。"""

import io
import threading


class _StderrCollector:
    """后台收集 stderr 输出"""

    def __init__(self, stderr_pipe, encoding, errors):
        self.stderr_pipe = stderr_pipe
        self.encoding = encoding
        self.errors = errors
        self.lines = []
        self._stop_event = threading.Event()
        self._thread = threading.Thread(target=self._collect, daemon=True)
        self._thread.start()

    def _collect(self):
        try:
            reader = io.TextIOWrapper(
                self.stderr_pipe,
                encoding=self.encoding,
                errors=self.errors,
                newline=''
            )
            for line in reader:
                if self._stop_event.is_set():
                    break
                self.lines.append(line.rstrip('\r\n'))
        except (ValueError, OSError):
            # 管道可能已关闭
            pass

    def stop(self):
        """停止收集线程并等待其退出（避免 stderr 被截断）。"""
        self._stop_event.set()
        # 关闭管道以释放线程
        if self.stderr_pipe:
            try:
                self.stderr_pipe.close()
            except Exception:
                pass
        if self._thread.is_alive():
            self._thread.join(timeout=1)
        if self._thread.is_alive():
            self._thread.join(timeout=1)

    def get_stderr(self):
        """返回已收集的 stderr 文本（多行以 ``\\n`` 连接）。"""
        return '\n'.join(self.lines)
