"""GUI 入口。::

    python -m gui.app [--config path/to/kb_ingest.json]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication

from .main_window import MainWindow
from . import __version__
from .pipeline_worker import PIPELINE_ROOT


def main() -> int:
    parser = argparse.ArgumentParser(description=f"抖音知识库入库 GUI v{__version__}")
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="配置文件路径 (默认 config/kb_ingest.json)",
    )
    args = parser.parse_args()

    app = QApplication(sys.argv)
    app.setApplicationName("douyin-kb-gui")
    app.setOrganizationName("douyin-kb")

    # 工作目录切到 pipeline 根，避免相对路径混乱
    import os
    os.chdir(str(PIPELINE_ROOT))

    w = MainWindow(initial_config=args.config)
    w.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
