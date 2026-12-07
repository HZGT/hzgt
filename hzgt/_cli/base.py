"""CLI 公共辅助：服务统计、包索引、版本检测与后台升级。"""

import importlib.metadata
import json
import os
import re
import subprocess
import sys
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
index = sys.argv[2]
log_path = Path(sys.argv[3])
status_path = Path(sys.argv[4])
use_pre = sys.argv[5] == "1"

# 等待当前 hzgt 进程退出，释放 hzgt.exe
try:
    import psutil
    while psutil.pid_exists(pid):
        time.sleep(0.5)
except Exception:
    time.sleep(2)

time.sleep(1.0)
cmd = [sys.executable, "-m", "pip", "install", "-U", "hzgt", "-i", index]
if use_pre:
    cmd.append("--pre")
log_path.parent.mkdir(parents=True, exist_ok=True)
with log_path.open("a", encoding="utf-8") as fp:
    fp.write("\n# 后台升级开始\n")
    fp.flush()
    rc = subprocess.call(cmd, stdout=fp, stderr=subprocess.STDOUT)
    fp.write(f"# 后台升级退出码: {rc}\n")
    fp.flush()
status_path.write_text(
    json.dumps({"ok": rc == 0, "code": rc, "log": str(log_path)}, ensure_ascii=False),
    encoding="utf-8",
)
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


def _schedule_background_upgrade(index: str, use_pre: bool) -> Optional[Path]:
    """Windows 下启动独立进程，等当前 hzgt 退出后执行 pip 升级。"""
    global _BACKGROUND_UPGRADE_LOG
    if _BACKGROUND_UPGRADE_LOG is not None:
        console.info("已有后台升级任务在等待退出，无需重复安排。")
        return _BACKGROUND_UPGRADE_LOG
    helper = LOG_DIR / "upgrade" / "upgrade_helper.py"
    ensure_dir(helper.parent)
    helper.write_text(_BACKGROUND_UPGRADE_CODE, encoding="utf-8")
    log_path = helper.parent / "upgrade.log"
    status_path = helper.parent / "status.json"
    try:
        status_path.unlink()
    except OSError:
        pass
    flags = 0
    if os.name == "nt":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    try:
        subprocess.Popen(
            [sys.executable, str(helper), str(os.getpid()), index,
             str(log_path), str(status_path), "1" if use_pre else "0"],
            creationflags=flags,
            close_fds=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            cwd=str(Path.home()),
        )
    except OSError as exc:
        console.error(f"后台升级启动失败: {exc}")
        return None
    _BACKGROUND_UPGRADE_LOG = log_path
    return log_path


def report_background_upgrade() -> None:
    """显示上次后台升级的结果（下次启动时调用）。"""
    _status = LOG_DIR / "upgrade" / "status.json"
    if not _status.is_file():
        return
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
