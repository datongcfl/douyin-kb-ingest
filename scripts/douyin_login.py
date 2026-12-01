# -*- coding: utf-8 -*-
"""打开可见浏览器扫码登录，并保存应用 Cookie。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.douyin_dl_inline import DouyinDownloader  # noqa: E402


def main() -> int:
    path = Path(os.environ["APPDATA"]) / "douyin_kb_ingest" / "cookies.local.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    cookies = DouyinDownloader.login_interactive(str(path))
    if not cookies:
        print("[ERROR] 没有获取到 Cookie", flush=True)
        return 1
    print(f"[OK] 已保存 {len(cookies)} 个 Cookie：{path}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
