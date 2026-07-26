#!/usr/bin/env python3
"""Check a configured transcription provider without running the full pipeline."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.douyin_kb_worker import _media_duration_seconds, _prepare_audio_for_transcription
from scripts.transcribers import TranscriberFactory


def load_config(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def main() -> int:
    parser = argparse.ArgumentParser(description="Check one transcription provider.")
    parser.add_argument("--config", default="config/kb_ingest.json")
    parser.add_argument("--audio", help="Existing audio/video file to test.")
    parser.add_argument("--provider", help="Override transcribe.provider.")
    parser.add_argument("--no-call", action="store_true", help="Only validate config and dependency loading.")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    config = load_config(Path(args.config))
    options = dict(config.get("transcribe", {}))
    provider = (args.provider or options.get("provider") or "local").lower()

    transcriber = TranscriberFactory.create(provider, options)
    if transcriber is None:
        print(f"provider_not_found: {provider}")
        return 2

    if not transcriber.initialize():
        print(f"provider_not_available: {provider}")
        return 3

    print(f"provider_ready: {provider}")

    if args.no_call:
        transcriber.close()
        return 0

    if not args.audio:
        print("audio_required: pass --audio or use --no-call")
        transcriber.close()
        return 4

    source = Path(args.audio)
    if not source.exists():
        print(f"audio_not_found: {source}")
        transcriber.close()
        return 4

    duration = _media_duration_seconds(source)
    print(f"source_duration_seconds: {duration}")

    audio_path, tmpdir = _prepare_audio_for_transcription(source, options)
    try:
        try:
            result = transcriber.transcribe(audio_path)
        except Exception as exc:
            print("success: False")
            print(f"provider: {provider}")
            print(f"error: {exc}")
            return 5
        print(f"success: {result.success}")
        print(f"provider: {result.provider}")
        print(f"duration: {result.duration}")
        print(f"text_chars: {len(result.text or '')}")
        if result.error:
            print(f"error: {result.error}")
        if result.text:
            print("text_preview:")
            print(result.text[:300])
        return 0 if result.success else 5
    finally:
        transcriber.close()
        if tmpdir is not None:
            import shutil

            shutil.rmtree(tmpdir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
