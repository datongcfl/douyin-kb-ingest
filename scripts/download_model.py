# -*- coding: utf-8 -*-
"""下载/加载本地 SenseVoice 模型，供 GUI 和 agent 预检使用。"""
from __future__ import annotations

import sys
import time


def main() -> int:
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
