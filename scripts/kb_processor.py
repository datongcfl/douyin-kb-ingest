"""
LLM 知识加工模块 — 转录纠错 + 结构化拆解 + 智能标签。

用法：
  from scripts.kb_processor import process_transcript
  enriched = process_transcript(transcript_text, video_meta, config)
  # 返回 dict：{transcript, structured_analysis, key_judgments, action_items, tags}
"""

from __future__ import annotations

import json
import logging
import os
import re
from typing import Any

logger = logging.getLogger(__name__)

# ── LLM 后端 ──────────────────────────────────────────


def _call_deepseek(prompt: str, api_key: str | None = None, model: str = "deepseek-chat", base_url: str = "https://api.deepseek.com/v1") -> str | None:
    """调用 DeepSeek API。"""
    import urllib.request
    import urllib.error

    key = api_key or os.environ.get("DEEPSEEK_API_KEY", "")
    if not key:
        logger.warning("未设置 DEEPSEEK_API_KEY，跳过 DeepSeek 调用")
        return None

    body = json.dumps({
        "model": model,
        "max_tokens": 4096,
        "temperature": 0.1,
        "messages": [
            {"role": "system", "content": "你是一个专业的知识库内容加工助手。请严格按照用户要求的 JSON 格式输出，不要输出额外的解释或文本。"},
            {"role": "user", "content": prompt},
        ],
    }, ensure_ascii=False).encode("utf-8")

    req = urllib.request.Request(
        f"{base_url}/chat/completions",
        data=body,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {key}",
        },
    )

    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            data = json.loads(resp.read())
            choices = data.get("choices", [])
            if choices:
                return choices[0].get("message", {}).get("content", "")
            return None
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="ignore")[:300]
        if e.code in (401, 403):
            logger.error("DeepSeek 鉴权失败 (HTTP %s): %s。请检查 API Key 是否正确。", e.code, body)
        else:
            logger.warning("DeepSeek API 错误 %s: %s", e.code, body)
        return None
    except Exception as exc:
        logger.warning("DeepSeek API 调用失败: %s", exc)
        return None


def _call_openai_compatible(
    prompt: str,
    api_key: str | None = None,
    model: str = "",
    base_url: str = "",
    max_tokens: int = 4096,
    temperature: float = 0.1,
) -> str | None:
    """Call an OpenAI-compatible /chat/completions endpoint.

    Works with OpenAI-compatible gateways, Qwen/Kimi/Gemini-compatible
    proxies, and self-hosted model servers. The endpoint must accept:
    POST {base_url}/chat/completions with Bearer authentication.
    """
    import urllib.request
    import urllib.error

    key = str(api_key or "").strip()
    if not key:
        logger.warning("自定义模型未配置 API Key，跳过调用")
        return None
    if not str(base_url or "").strip():
        logger.warning("自定义模型未配置 API 地址，跳过调用")
        return None
    if not str(model or "").strip():
        logger.warning("自定义模型未配置模型名，跳过调用")
        return None

    endpoint = str(base_url).strip().rstrip("/")
    if not endpoint.endswith("/chat/completions"):
        endpoint = f"{endpoint}/chat/completions"
    body = json.dumps({
        "model": model,
        "max_tokens": int(max_tokens or 4096),
        "temperature": float(temperature if temperature is not None else 0.1),
        "messages": [
            {"role": "system", "content": "你是一个专业的知识库内容加工助手。请严格按照用户要求的 JSON 格式输出，不要输出额外的解释或文本。"},
            {"role": "user", "content": prompt},
        ],
    }, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        endpoint,
        data=body,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {key}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            data = json.loads(resp.read())
            choices = data.get("choices", [])
            if choices:
                return choices[0].get("message", {}).get("content", "")
            return None
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="ignore")[:300]
        if e.code in (401, 403):
            logger.error("自定义模型鉴权失败 (HTTP %s): %s。请检查 API Key。", e.code, detail)
        else:
            logger.warning("自定义模型 API 错误 %s: %s", e.code, detail)
        return None
    except Exception as exc:
        logger.warning("自定义模型调用失败: %s", exc)
        return None


def _call_claude(prompt: str, api_key: str | None = None, model: str = "claude-sonnet-4-6") -> str | None:
    """调用 Claude API。"""
    import urllib.request
    import urllib.error

    key = api_key or os.environ.get("ANTHROPIC_API_KEY", "")
    if not key:
        logger.warning("未设置 ANTHROPIC_API_KEY，跳过 Claude 调用")
        return None

    body = json.dumps({
        "model": model,
        "max_tokens": 4096,
        "messages": [{"role": "user", "content": prompt}],
    }, ensure_ascii=False).encode("utf-8")

    req = urllib.request.Request(
        "https://api.anthropic.com/v1/messages",
        data=body,
        headers={
            "Content-Type": "application/json",
            "x-api-key": key,
            "anthropic-version": "2023-06-01",
        },
    )

    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            data = json.loads(resp.read())
            content = data.get("content", [])
            if content and isinstance(content, list):
                return content[0].get("text", "")
            return None
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="ignore")[:300]
        logger.warning("Claude API 错误 %s: %s", e.code, body)
        return None
    except Exception as exc:
        logger.warning("Claude API 调用失败: %s", exc)
        return None


def _call_ollama(prompt: str, model: str = "qwen3") -> str | None:
    """调用本地 Ollama。"""
    import urllib.request
    import urllib.error

    body = json.dumps({
        "model": model,
        "prompt": prompt,
        "stream": False,
        "options": {"num_predict": 4096, "temperature": 0.1},
    }, ensure_ascii=False).encode("utf-8")

    try:
        req = urllib.request.Request("http://localhost:11434/api/generate", data=body)
        with urllib.request.urlopen(req, timeout=180) as resp:
            data = json.loads(resp.read())
            return data.get("response", "")
    except (urllib.error.URLError, ConnectionRefusedError):
        logger.debug("Ollama 不可用，尝试其他后端")
        return None
    except Exception as exc:
        logger.warning("Ollama 调用失败: %s", exc)
        return None


# ── Prompt 模板 ───────────────────────────────────────

_PROCESSOR_PROMPT = """你是知识库的内容加工助手。请对以下视频转录文本进行处理，输出 JSON。

## 视频元数据
- 标题：{title}
- 时长：{duration}
- 来源：{source}

## 转录文本
{transcript}

## 处理要求
1. **纠错润色**：修正同音词、专有名词错误（如 "飞个马"→"Figma"），保持原意
2. **结构化拆解**：提取核心观点、论证逻辑、领域概念（3-6条）
3. **关键判断**：提炼作者的核心判断/结论（2-4条）
4. **行动项**：基于内容生成可执行的后续行动（2-3条）
5. **智能标签**：根据内容推荐3-6个标签（格式：领域/子类，如 AI/Coding、产品/增长）

## 输出格式（严格JSON）
```json
{{
  "corrected_transcript": "纠错后的转录全文",
  "structured_analysis": [
    "观点1：...",
    "观点2：..."
  ],
  "key_judgments": [
    "判断1：...",
    "判断2：..."
  ],
  "action_items": [
    "行动1：...",
    "行动2：..."
  ],
  "tags": ["领域/子类1", "领域/子类2", "..."]
}}
```"""

_SHORT_PROCESSOR_PROMPT = """你是知识库的内容加工助手。处理以下视频转录文本，输出 JSON。

标题：{title} | 时长：{duration}

转录：
{transcript}

要求：纠错、提取观点、判断、行动项、标签。输出 JSON：
```json
{{"corrected_transcript":"纠错后全文","structured_analysis":["观点"],"key_judgments":["判断"],"action_items":["行动"],"tags":["标签"]}}
```"""


# ── 公共 API ──────────────────────────────────────────

def process_transcript(
    transcript: str,
    video_meta: dict[str, Any] | None = None,
    config: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """对转录文本进行 LLM 加工。

    Args:
        transcript: 原始转录文本
        video_meta: 视频元数据 {title, source, duration_text, ...}
        config: LLM 配置 {backend, api_key, model, enabled}

    Returns:
        dict with corrected_transcript, structured_analysis,
        key_judgments, action_items, tags — 或 None（LLM 不可用时）
    """
    llm_config = (config or {}).get("llm", {})
    if not llm_config.get("enabled", False):
        return None

    meta = video_meta or {}
    title = meta.get("title", "未知")
    duration = meta.get("duration_text", "未知")
    source = meta.get("source", "")

    # 根据文本长度选 prompt — 优先用用户自定义模板，其次内置默认
    if len(transcript) <= 2000:
        template = llm_config.get("short_prompt_template", "") or _SHORT_PROCESSOR_PROMPT
        prompt = template.format(
            title=title, duration=duration, transcript=transcript
        )
    else:
        template = llm_config.get("prompt_template", "") or _PROCESSOR_PROMPT
        prompt = template.format(
            title=title, duration=duration, source=source, transcript=transcript
        )

    # 按优先级尝试 LLM 后端
    backend = llm_config.get("backend", "deepseek")
    response = None

    # 解析 API Key：环境变量优先，配置明文仅作 fallback（与转写器规则一致）
    _env_name = str(llm_config.get("api_key_env", "") or "").strip()
    _resolved_key = os.environ.get(_env_name, "").strip() if _env_name else ""
    if backend in ("openai_compatible", "custom") and llm_config.get("api_key"):
        # A custom gateway usually has its own key; do not accidentally use
        # a pre-existing DEEPSEEK_API_KEY just because it is in the environment.
        _resolved_key = str(llm_config.get("api_key") or "").strip()
    if not _resolved_key:
        _resolved_key = str(llm_config.get("api_key", "") or "").strip()
        if _resolved_key:
            import logging
            logging.getLogger(__name__).warning(
                "llm.api_key 使用了明文密钥，建议改用环境变量 %s", _env_name
            )

    if backend == "deepseek":
        response = _call_deepseek(
            prompt,
            api_key=_resolved_key,
            model=llm_config.get("model", "deepseek-chat"),
            base_url=llm_config.get("base_url", "https://api.deepseek.com/v1"),
        )

    if backend in ("openai_compatible", "custom"):
        response = _call_openai_compatible(
            prompt,
            api_key=_resolved_key,
            model=llm_config.get("model", ""),
            base_url=llm_config.get("base_url", ""),
            max_tokens=int(llm_config.get("max_tokens", 4096) or 4096),
            temperature=float(llm_config.get("temperature", 0.1) or 0.1),
        )

    if backend == "claude":
        response = _call_claude(
            prompt,
            api_key=_resolved_key,
            model=llm_config.get("model", "claude-sonnet-4-6"),
        )

    if not response and backend in ("ollama", "auto"):
        response = _call_ollama(prompt, model=llm_config.get("ollama_model", "qwen3"))

    if not response and backend == "auto":
        response = _call_deepseek(
            prompt,
            api_key=_resolved_key,
            model=llm_config.get("model", "deepseek-chat"),
            base_url=llm_config.get("base_url", "https://api.deepseek.com/v1"),
        )

    if not response and backend == "auto":
        response = _call_claude(
            prompt,
            api_key=_resolved_key,
            model=llm_config.get("model", "claude-sonnet-4-6"),
        )

    if not response:
        logger.warning("所有 LLM 后端均不可用，跳过加工")
        return None

    # 解析 JSON 响应
    return _parse_response(response)


def _parse_response(text: str) -> dict[str, Any] | None:
    """从 LLM 响应中提取 JSON（支持嵌套对象）。"""
    # 尝试直接解析
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    # 尝试从 ```json ... ``` 代码块提取（支持嵌套花括号）
    match = re.search(r"```(?:json)?\s*(\{)", text)
    if match:
        start = match.start(1)
        depth = 0
        end = start
        for i, ch in enumerate(text[start:], start):
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    end = i + 1
                    break
        if end > start:
            try:
                return json.loads(text[start:end])
            except json.JSONDecodeError:
                pass

    # 尝试从第一个 { 到最后一个 } 提取
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        try:
            return json.loads(text[start:end + 1])
        except json.JSONDecodeError:
            pass

    logger.warning("无法解析 LLM 响应为 JSON（前200字符: %s），返回原文本", text[:200])
    # 至少提取标签
    tags = extract_tags_from_content(text)
    return {"corrected_transcript": text, "structured_analysis": [], "key_judgments": [], "action_items": [], "tags": tags}


def extract_tags_from_content(text: str, existing_tags: list[str] | None = None) -> list[str]:
    """从加工后的内容中提取标签（轻量级，不需要 LLM）。

    作为 LLM 加工失败时的兜底标签生成。
    """
    tags = []
    keyword_map = {
        "AI": ["AI", "大模型", "LLM", "GPT", "Claude", "Agent", "智能", "机器学习"],
        "coding": ["代码", "编程", "开发", "Python", "前端", "后端", "架构", "API"],
        "product": ["产品", "需求", "用户", "体验", "设计", "功能", "迭代"],
        "growth": ["流量", "增长", "变现", "私域", "直播", "投流", "账号"],
        "knowledge": ["知识库", "笔记", "学习", "方法论", "框架", "模型"],
        "business": ["商业", "创业", "公司", "管理", "团队", "市场"],
    }
    for tag, keywords in keyword_map.items():
        for kw in keywords:
            if kw.lower() in text.lower():
                tags.append(f"domain/{tag}")
                break
    if not tags:
        tags.append("domain/general")
    return tags


# ── obsidian 笔记内容生成 ─────────────────────────────

def build_obsidian_sections(enriched: dict[str, Any] | None, transcript: str) -> dict[str, str]:
    """根据 LLM 加工结果，生成 Obsidian 笔记的各段内容。

    Returns:
        {
            "transcript_section": "## 逐字转录\\n...",
            "analysis_section": "## 结构化拆解\\n...",
            "judgment_section": "## 关键判断\\n...",
            "action_section": "## 行动项\\n...",
        }
    """
    if enriched:
        corrected = enriched.get("corrected_transcript", transcript)
        analysis = enriched.get("structured_analysis", [])
        judgments = enriched.get("key_judgments", [])
        actions = enriched.get("action_items", [])
        tags = enriched.get("tags", [])

        transc = f"## 逐字转录\n\n{corrected}" if corrected else f"## 逐字转录\n\n{transcript}"

        if analysis:
            items = "\n".join(f"- {item}" for item in analysis)
            analysis_s = f"## 结构化拆解\n\n{items}"
        else:
            analysis_s = "## 结构化拆解\n\n> 待 AI 消化"

        if judgments:
            items = "\n".join(f"- {item}" for item in judgments)
            judgment_s = f"## 关键判断\n\n{items}"
        else:
            judgment_s = "## 关键判断\n\n> 待提取"

        if actions:
            items = "\n".join(f"- [ ] {item}" for item in actions)
            action_s = f"## 行动项\n\n{items}"
        else:
            action_s = "## 行动项\n\n> 待提取"

        return {
            "transcript_section": transc,
            "analysis_section": analysis_s,
            "judgment_section": judgment_s,
            "action_section": action_s,
            "tags": tags,
        }
    else:
        return {
            "transcript_section": f"## 逐字转录\n\n{transcript}",
            "analysis_section": "## 结构化拆解\n\n> 待 AI 消化",
            "judgment_section": "## 关键判断\n\n> 待提取",
            "action_section": "## 行动项\n\n> 待提取",
            "tags": [],
        }
