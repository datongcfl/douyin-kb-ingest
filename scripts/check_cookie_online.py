# -*- coding: utf-8 -*-
"""在线验证抖音 Cookie：打开 headless Chromium 访问 /user/self。"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.douyin_dl_inline import DouyinDownloader  # noqa: E402


def main() -> int:
    path = Path(os.environ["APPDATA"]) / "douyin_kb_ingest" / "cookies.local.json"
    try:
        cookies = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"COOKIE_ONLINE_INVALID: {exc}", flush=True)
        return 1
    try:
        valid = DouyinDownloader.check_cookies_valid(cookies)
    except Exception as exc:
        print(f"COOKIE_ONLINE_INVALID: {exc}", flush=True)
        return 1
    print("COOKIE_ONLINE_VALID" if valid else "COOKIE_ONLINE_INVALID", flush=True)
    return 0 if valid else 1


if __name__ == "__main__":
    raise SystemExit(main())
