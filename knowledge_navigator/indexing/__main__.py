"""兼容 ``python -m knowledge_navigator.indexing`` 的命令行入口。"""

from ..cli import main

__all__ = ["main"]


if __name__ == "__main__":
    raise SystemExit(main())
