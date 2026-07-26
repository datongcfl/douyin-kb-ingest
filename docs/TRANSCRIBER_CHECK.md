# 云转写自检说明

这个自检只检查转写 provider，不会下载抖音视频，也不会触发本地 SenseVoice 兜底。

## 当前稳定策略

- `transcribe.provider = xfyun`
- `transcribe.fallback_provider = none`
- `transcribe.allow_local_fallback = false`
- `runtime.max_items_per_run = 1`
- `llm.enabled = false`

这样云转写不可用时会失败并进入可重试状态，不会自动跑本地重模型把电脑拖死。

## 讯飞长音频转写配置

当前使用的是讯飞 `raasr.xfyun.cn/v2/api` 语音转写 WebAPI，不是 IAT 实时听写。

`config\kb_ingest.json` 中只保存 APPID，不保存 SecretKey：

```json
"xfyun_app_id": "40b1efed",
"xfyun_secret_key_env": "XFYUN_SECRET_KEY"
```

在 PowerShell 当前窗口临时设置 SecretKey：

```powershell
$env:XFYUN_SECRET_KEY="你的SecretKey"
```

长期使用建议设置到 Windows 用户环境变量，不要写入项目配置文件。

## 配置检查

```powershell
cd D:\福昶工作目录\抖音采集\douyin_kb_ingest
python scripts\check_transcriber.py --config config\kb_ingest.json --provider xfyun --no-call
```

没有配置讯飞密钥时，预期输出：

```text
provider_not_available: xfyun
```

## 音频调用检查

填好 `config\kb_ingest.json` 中的讯飞字段后，再用一个短音频测试：

```powershell
python scripts\check_transcriber.py --config config\kb_ingest.json --provider xfyun --audio path\to\short.wav
```

建议先用 30 秒以内的音频。

## 注意

如果没有设置 `XFYUN_SECRET_KEY`，自检会明确失败，但不会进入主流程，也不会触发本地模型。
