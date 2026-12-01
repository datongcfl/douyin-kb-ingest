# -*- coding: utf-8 -*-
"""下载/加载本地 SenseVoice 模型，供 GUI 和 agent 预检使用。"""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.preflight import DEFAULT_CONFIG, model_is_ready


def main() -> int:
    if model_is_ready(DEFAULT_CONFIG):
        print("MODEL_ALREADY_READY", flush=True)
        return 0
    from funasr import AutoModel

    print("MODEL_START", flush=True)
    started = time.time()
    AutoModel(
        model="iic/SenseVoiceSmall",
        trust_remote_code=True,
        device="cpu",
        disable_update=True,
    )
    print(f"MODEL_OK in {time.time() - started:.1f}s", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
