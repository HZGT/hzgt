"""CLI 公共辅助：服务统计、包索引、版本检测与后台升级。"""

import importlib.metadata
import importlib.util
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Optional

from ..core.fileop import ensure_dir
from .config import (
    DEFAULT_PIP_URL_NUM,
    LOG_DIR,
    PYPI_INDEX,
    _index_key,
    pip_index_items,
    pip_index_name,
    pip_index_num_by_url,
)
from .console import console

__HELP_CTRL_SET_DICT = {'help_option_names': ['-h', '--help']}


class ExitSubshell(Exception):
    """请求退出 hzgt 交互式子环境（用于升级等需要重启的场景）。"""


def _elapsed_text(started: float) -> str:
    """把单调时钟差格式化成 ``HH:MM:SS``。"""
    seconds = max(0, int(time.monotonic() - started))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def _server_stats(server, started: float) -> list[str]:
    """读取文件服务器的请求/上传计数，供画布统计区刷新。"""
    requests = getattr(server, "request_count", 0)
    uploads = getattr(server, "upload_count", 0)
    return [f"请求: {requests}    上传: {uploads}    运行: {_elapsed_text(started)}"]


def _close_server(server, *, started: bool = False) -> None:
    """关闭服务器。

    只有 ``serve_forever`` 已经启动过才能调用 ``shutdown()``：Python 的
    ``BaseServer.shutdown`` 在循环从未启动时会永久等待事件，造成卡死。
    """
    if server is None:
        return
    if started:
        try:
            server.shutdown()
        except Exception:
            pass
    try:
        server.server_close()
    except Exception:
        pass



def _pip_index_candidates(primary: str) -> list[str]:
    """返回待检测的索引：主源在前，PyPI 官方源在后（去重）。"""
    indexes = [primary]
    if _index_key(primary) != _index_key(PYPI_INDEX):
        indexes.append(PYPI_INDEX)
    return indexes


def _pip_index_label(url: str) -> str:
    """把索引地址转换为 ``序号. 源名称``；未收录时原样返回地址。"""
    num = pip_index_num_by_url(url)
    return f"{num}. {pip_index_name(num)}" if num else str(url)


_BACKGROUND_UPGRADE_CODE = r'''
import json
import subprocess
import sys
import time
from pathlib import Path

pid = int(sys.argv[1])
wheel = sys.argv[2]
log_path = Path(sys.argv[3])
status_path = Path(sys.argv[4])
pending_path = Path(sys.argv[5])

# 等待当前 hzgt 进程退出，释放 hzgt.exe（最多等待 120 秒，避免 PID 被复用后卡死）
try:
    import psutil
    deadline = time.time() + 120
    while time.time() < deadline and psutil.pid_exists(pid):
        time.sleep(0.5)
except Exception:
    time.sleep(2)

time.sleep(0.5)
# wheel 已在前台下载完成，这里只做本地安装，速度快且不依赖网络
cmd = [sys.executable, "-m", "pip", "install",
       "--force-reinstall", "--no-deps", "--no-index", wheel]
log_path.parent.mkdir(parents=True, exist_ok=True)
with log_path.open("a", encoding="utf-8") as fp:
    fp.write("\n# 后台安装开始\n")
    fp.flush()
    rc = subprocess.call(cmd, stdout=fp, stderr=subprocess.STDOUT)
    fp.write(f"# 后台安装退出码: {rc}\n")
    fp.flush()
status_path.write_text(
    json.dumps({"ok": rc == 0, "code": rc, "log": str(log_path)}, ensure_ascii=False),
    encoding="utf-8",
)
try:
    pending_path.unlink()
except OSError:
    pass
'''

_BACKGROUND_UPGRADE_LOG: Optional[Path] = None


def _is_windows_launcher() -> bool:
    """当前是否通过 Windows 的 hzgt.exe 控制台程序运行。"""
    if os.name != "nt":
        return False
    launcher = Path(sys.argv[0])
    if launcher.name.lower() not in ("hzgt", "hzgt.exe"):
        return False
    if not launcher.is_absolute():
        launcher = Path(sys.executable).parent / launcher.name
    if launcher.suffix.lower() != ".exe":
        launcher = launcher.with_suffix(".exe")
    return launcher.is_file()


def module_installed(name: str) -> bool:
    """判断模块是否已安装（只查 spec，不实际导入）。"""
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def _kill_other_hzgt_processes() -> int:
    """结束除当前进程及其父进程外的其他 hzgt 会话，返回结束的进程数。

    升级需要替换 ``hzgt.exe``，其他 hzgt 会话会一直占用文件，所以优先清理。
    """
    if os.name != "nt":
        return 0
    try:
        import psutil
    except ImportError:
        return 0
    current = os.getpid()
    ancestors: set[int] = set()
    try:
        parent = psutil.Process(current).parent()
        while parent is not None:
            ancestors.add(parent.pid)
            parent = parent.parent()
    except Exception:
        pass
    targets = []
    for proc in psutil.process_iter(["pid", "name", "cmdline"]):
        info = proc.info
        pid = info.get("pid")
        if pid is None or pid == current or pid in ancestors:
            continue
        name = (info.get("name") or "").lower()
        cmdline = " ".join(info.get("cmdline") or []).lower()
        if name in ("hzgt.exe", "hzgt") or "hzgt.exe" in cmdline:
            targets.append(proc)
    if not targets:
        return 0
    killed = 0
    for proc in targets:
        try:
            proc.kill()
            killed += 1
        except Exception:
            pass
    try:
        psutil.wait_procs(targets, timeout=2)
    except Exception:
        pass
    return killed


def _download_upgrade_wheel(index: str, use_pre: bool,
                            version: Optional[str] = None
                            ) -> tuple[Optional[Path], Optional[str]]:
    """
    在前台调用 ``pip download`` 下载 hzgt wheel，返回 ``(wheel 路径, 错误信息)``。

    先下载再退出，可以把网络错误留在当前 hzgt 里提示；退出后只需本地安装，
    这样再次进入 hzgt 时基本已是新版本。``version`` 不为空时固定下载该版本，
    避免镜像站索引滞后时装到更旧的版本。
    """
    dest = LOG_DIR / "upgrade" / "downloads"
    ensure_dir(dest)
    for old in dest.glob("hzgt-*.whl"):
        try:
            old.unlink()
        except OSError:
            pass
    requirement = f"hzgt=={version}" if version else "hzgt"
    try:
        tty = sys.stdout.isatty()
    except Exception:
        tty = False
    cmd = [
        sys.executable, "-m", "pip", "download",
        "--no-deps", "--only-binary=:all:",
        "--progress-bar", "on" if tty else "off",
        "--dest", str(dest), requirement, "-i", index,
    ]
    if use_pre:
        cmd.append("--pre")
    try:
        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        )
    except OSError as exc:
        return None, str(exc)

    output = bytearray()
    timed_out = False

    def _on_timeout():
        nonlocal timed_out
        timed_out = True
        try:
            proc.kill()
        except Exception:
            pass

    timer = threading.Timer(300, _on_timeout)
    timer.start()
    try:
        assert proc.stdout is not None
        while True:
            chunk = proc.stdout.read(2048)
            if not chunk:
                break
            output.extend(chunk)
            if len(output) > 65536:
                del output[:-32768]
            if tty:
                # 直接转发 pip 的进度条（含 \r），保持实时刷新
                try:
                    stream = getattr(sys.stdout, "buffer", None)
                    if stream is not None:
                        stream.write(chunk)
                        stream.flush()
                    else:
                        sys.stdout.write(chunk.decode("utf-8", "replace"))
                        sys.stdout.flush()
                except Exception:
                    pass
        rc = proc.wait()
    finally:
        timer.cancel()
        if tty:
            try:
                sys.stdout.write("\n")
                sys.stdout.flush()
            except Exception:
                pass
    if timed_out:
        return None, "下载超时（300 秒）"
    wheels = sorted(dest.glob("hzgt-*.whl"), key=lambda p: p.stat().st_mtime)
    if rc != 0 or not wheels:
        if tty:
            return None, f"pip download 退出码 {rc}"
        text = output.decode("utf-8", "replace")
        lines = text.strip().splitlines()
        return None, "\n".join(lines[-8:]) or f"pip download 退出码 {rc}"
    return wheels[-1], None


def _schedule_background_upgrade(wheel: Path) -> Optional[Path]:
    """启动独立后台进程，等当前 hzgt 退出后安装已下载的 wheel。

    Windows 下使用 ``CREATE_NO_WINDOW`` 隐藏窗口，但解释器仍必须是
    ``python.exe``：pip 会按运行它的解释器生成 ``hzgt.exe`` 启动器，
    若用 ``pythonw.exe`` 安装，控制台脚本会被改写成无窗口启动。
    """
    global _BACKGROUND_UPGRADE_LOG
    if _BACKGROUND_UPGRADE_LOG is not None:
        console.info("已有后台升级任务在等待退出，无需重复安排。")
        return _BACKGROUND_UPGRADE_LOG
    helper = LOG_DIR / "upgrade" / "upgrade_helper.py"
    ensure_dir(helper.parent)
    helper.write_text(_BACKGROUND_UPGRADE_CODE, encoding="utf-8")
    log_path = helper.parent / "upgrade.log"
    status_path = helper.parent / "status.json"
    pending_path = helper.parent / "pending.json"
    for path in (status_path, pending_path):
        try:
            path.unlink()
        except OSError:
            pass
    try:
        pending_path.write_text(
            json.dumps({"wheel": wheel.name}, ensure_ascii=False),
            encoding="utf-8",
        )
    except OSError:
        pass
    flags = 0
    if os.name == "nt":
        flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    try:
        subprocess.Popen(
            [sys.executable, str(helper), str(os.getpid()), str(wheel),
             str(log_path), str(status_path), str(pending_path)],
            creationflags=flags,
            close_fds=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            cwd=str(Path.home()),
        )
    except OSError as exc:
        try:
            pending_path.unlink()
        except OSError:
            pass
        console.error(f"后台升级启动失败: {exc}")
        return None
    _BACKGROUND_UPGRADE_LOG = log_path
    return log_path


def report_background_upgrade() -> None:
    """显示上次后台升级的结果（下次启动时调用）。"""
    _status = LOG_DIR / "upgrade" / "status.json"
    _pending = LOG_DIR / "upgrade" / "pending.json"
    if not _status.is_file():
        if _pending.is_file():
            try:
                age = time.time() - _pending.stat().st_mtime
            except OSError:
                age = 0
            if age < 600:
                console.warn("后台正在安装新版本，请稍后重新运行 hzgt。")
            else:
                try:
                    _pending.unlink()
                except OSError:
                    pass
        return
    # 已有最终状态时，清理 helper 可能来不及删除的 pending 标记
    try:
        _pending.unlink()
    except OSError:
        pass
    try:
        data = json.loads(_status.read_text(encoding="utf-8"))
    except Exception:
        data = None
    try:
        _status.unlink()
    except OSError:
        pass
    if not isinstance(data, dict):
        return
    if data.get("ok"):
        console.success("上次后台升级成功，重新打开终端后生效。")
    else:
        console.error(f"上次后台升级失败（退出码 {data.get('code')}）。")
        if data.get("log"):
            console.info(f"完整日志: {data.get('log')}")


def _pip_index_choice_lines(current: Optional[int] = None) -> list[str]:
    """生成包索引候选列表，标注默认源、原生源与当前选择。"""
    lines = []
    native = _index_key(PYPI_INDEX)
    for num, name, url in pip_index_items():
        tags = []
        if num == DEFAULT_PIP_URL_NUM:
            tags.append("默认")
        if _index_key(url) == native:
            tags.append("原生")
        if num == current:
            tags.append("当前")
        suffix = f"（{'、'.join(tags)}）" if tags else ""
        lines.append(f"{num:>2}. {name}{suffix}  {url}")
    return lines


def _version_tuple(text) -> tuple:
    """把版本号拆成可比较的整数元组，忽略前缀与分隔符差异。"""
    return tuple(int(part) for part in re.findall(r"\d+", str(text)))


def _is_prerelease(version: str) -> bool:
    """判断版本号是否为预发布版（a/b/rc/dev 等）。"""
    return bool(re.search(r"(?:a|b|rc|alpha|beta|pre|preview|dev)\d*$", str(version), re.IGNORECASE))


def _latest_version(index: str, *, allow_pre: bool = False, timeout: float = 8.0) -> str:
    """从安装所用的包索引（PEP 503 Simple）查询 hzgt 最新版本。"""
    import requests

    url = index.rstrip("/") + "/hzgt/"
    response = requests.get(url, timeout=timeout)
    response.raise_for_status()
    versions = set(re.findall(r"hzgt-([0-9][^-]*?)(?:-py[0-9]|\.tar\.gz|\.zip)", response.text))
    if not versions:
        raise ValueError(f"索引中未找到 hzgt: {url}")
    if not allow_pre:
        stable = {version for version in versions if not _is_prerelease(version)}
        if stable:
            versions = stable
    return max(versions, key=_version_tuple)


def _installed_version():
    """返回 pip 安装记录中的版本；源码运行时返回 ``None``。"""
    try:
        return importlib.metadata.version("hzgt")
    except importlib.metadata.PackageNotFoundError:
        return None
