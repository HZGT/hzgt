"""兼容入口：命令行实现位于 :mod:`hzgt.cli.app`。"""

from hzgt.cli.app import main

__all__ = ["main"]

if __name__ == "__main__":
    main()
