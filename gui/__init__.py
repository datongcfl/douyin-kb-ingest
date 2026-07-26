"""抖音知识库入库工具的 PySide6 GUI 前端。

入口::
    python -m gui.app
或双击 ``run_gui.bat``。
"""

from pathlib import Path

_root = Path(__file__).resolve().parent.parent
__version__ = Path(_root, "VERSION").read_text(encoding="utf-8").strip()
