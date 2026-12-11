"""core 基础能力：字符串、文件、日志、网络、配置、命令执行。"""

# 字符串操作
from .strop import pic, restrop

# 文件
from .fileop import bitconv, getfsize, ensure_dir, ensure_file, ensure_suffix, truncate_fname

# 装饰器 gettime 获取函数执行时间
from .decorator import gettime, vargs, dual_support

# 日志
from .log import set_log

# 自动配置类
from ..config.autoconfig import ConditionalDefault, AutoConfig

# IP 地址相关
from ..net.ipss import getip, get_server_urls, clear_ip_cache

# cmd
from .sysutils import is_admin, run_cmd
# 终端画布：仅依赖标准库，直接导入。
from .terminal import TerminalCanvas


__all__ = [
    "pic", "restrop",
    "bitconv", "getfsize", "ensure_dir", "ensure_file", "ensure_suffix", "truncate_fname",
    "gettime", "vargs", "dual_support",
    "set_log", 
    "getip", "get_server_urls", "clear_ip_cache",
    "ConditionalDefault", "AutoConfig",
    "is_admin", "run_cmd", "TerminalCanvas",
]
