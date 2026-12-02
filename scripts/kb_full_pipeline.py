"""完整知识蒸馏管线：抖音采集 → Inbox → 知识蒸馏 → 正式知识区 → 归档。

用法：
    python scripts/kb_full_pipeline.py --config config/kb_ingest.json
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    handlers=[logging.StreamHandler()],
)
logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = PROJECT_ROOT / "config" / "kb_ingest.json"


def _resolve_vault(config_path: Path = DEFAULT_CONFIG) -> Path:
    """确定知识库根路径：KB_VAULT 环境变量 > 主配置 knowledge_base.inbox_dir 的祖先目录 > 硬编码兜底。

    之前这里硬编码默认值 "D:/知识库"，与主程序 config/kb_ingest.json 里
    knowledge_base.inbox_dir（实际是 ".../福昶工作目录/知识库/01_Inbox/抖音采集"）
    的真实知识库根目录不一致，导致本脚本可能操作一个错误/不存在的目录。
    """
    env_val = os.environ.get("KB_VAULT", "").strip()
    if env_val:
        return Path(env_val)
    try:
        cfg = json.loads(config_path.read_text(encoding="utf-8"))
        inbox_dir = str((cfg.get("knowledge_base") or {}).get("inbox_dir", "")).strip()
        if inbox_dir:
            # inbox_dir 形如 ".../知识库/01_Inbox/抖音采集"，知识库根目录是其上两级
            inbox_path = Path(inbox_dir)
            parents = inbox_path.parents
            if len(parents) >= 2:
                return parents[1]
    except Exception as exc:
        logger.warning(f"读取主配置失败，使用兜底路径: {exc}")
    return Path("D:/知识库")


# 外部知识库根路径：KB_VAULT 环境变量 > 主配置推导 > 硬编码兜底
VAULT = _resolve_vault()
INBOX = VAULT / "01_Inbox"
OUTPUT_DIR = VAULT / "04_输出" / "知识蒸馏"
NOTES_DIR = VAULT / "02_笔记"
METHODS_DIR = VAULT / "03_方法"
RESOURCES_DIR = VAULT / "05_资料库"
META_DIR = VAULT / "90_元信息"
ARCHIVE_DIR = VAULT / "99_归档" / "Inbox已处理"
STATE_PATH = META_DIR / "收集箱处理状态.json"


def load_kb_state() -> dict[str, Any]:
    if not STATE_PATH.exists():
        return {"schema_version": 1, "vault": str(VAULT), "created_at": now_iso(), "updated_at": now_iso(), "files": {}}
    return json.loads(STATE_PATH.read_text(encoding="utf-8"))


def save_kb_state(state: dict[str, Any]) -> None:
    state["updated_at"] = now_iso()
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def run_inbox_scan() -> Path | None:
    """运行 kb_inbox_maintainer.py --scan 生成收集箱扫描报告。"""
    import subprocess
    result = subprocess.run(
        # 用 sys.executable 而不是裸 "python"：避免 PATH 里没有 python/指向不同环境导致失败
        [sys.executable, str(META_DIR / "kb_inbox_maintainer.py"), "--scan"],
        cwd=str(VAULT),
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    logger.info(f"扫描结果: {result.stdout.strip()}")
    if result.returncode != 0:
        logger.error(f"扫描失败: {result.stderr}")
        return None
    for line in result.stdout.split("\n"):
        if line.startswith("REPORT="):
            return Path(line.replace("REPORT=", ""))
    return None


def get_douyin_notes() -> list[Path]:
    """获取 01_Inbox/抖音采集 中未处理的笔记。"""
    douyin_dir = INBOX / "抖音采集"
    if not douyin_dir.exists():
        return []
    notes = []
    for path in sorted(douyin_dir.glob("*.md")):
        content = path.read_text(encoding="utf-8")
        if "> 待 AI 消化" in content or "> 待提取" in content:
            notes.append(path)
    return notes


def classify_note(content: str, title: str) -> tuple[str, str]:
    """根据内容判断笔记去向。"""
    content_lower = content.lower()
    has_analysis = "结构化拆解" in content and "> 待 AI 消化" not in content
    has_action = "行动项" in content and "> 待提取" not in content
    has_judgment = "关键判断" in content and "> 待提取" not in content
    has_structured = has_analysis or has_action or has_judgment

    if has_structured:
        if any(kw in content_lower for kw in ["方法", "流程", "步骤", "清单", "sop", "skill"]):
            return "method", "03_方法/skills"
        if any(kw in content_lower for kw in ["报告", "方案", "总结", "调研"]):
            return "output", "04_输出/方案与报告"
        if any(kw in content_lower for kw in ["知识", "概念", "经验", "判断", "结论"]):
            return "note", "02_笔记/AI与Agent"
        return "resource", "05_资料库"
    else:
        return "resource", "05_资料库"


def extract_tags(content: str) -> list[str]:
    """从内容中提取标签。"""
    tags = []
    tag_map = {
        "AI": ["AI", "大模型", "LLM", "GPT", "Claude", "Agent", "智能"],
        "product": ["产品", "需求", "用户", "体验", "设计"],
        "growth": ["流量", "增长", "变现", "私域", "直播", "投流"],
        "knowledge": ["知识库", "笔记", "学习", "方法论"],
        "business": ["商业", "创业", "市场", "公司"],
        "tech": ["代码", "编程", "开发", "架构", "API"],
    }
    for tag, keywords in tag_map.items():
        for kw in keywords:
            if kw.lower() in content.lower():
                tags.append(f"domain/{tag}")
                break
    return tags


def promote_to_note(source_path: Path, content: str) -> Path:
    """晋升为正式笔记。"""
    title = source_path.stem.replace("_", " ")
    title = re.sub(r"\d{4}-\d{2}-\d{2}_", "", title)
    title = re.sub(r"_\d{19}$", "", title).strip()

    tags = extract_tags(content)
    tags.extend(["type/note", "domain/knowledge-base", "source/douyin"])

    frontmatter = {
        "title": title,
        "source": f"https://www.douyin.com/video/{extract_aweme_id(source_path)}" if extract_aweme_id(source_path) else "",
        "created": datetime.now().strftime("%Y-%m-%d"),
        "status": "active",
        "tags": tags,
    }

    fm_lines = ["---"]
    for key, value in frontmatter.items():
        if isinstance(value, list):
            fm_lines.append(f"{key}:")
            for item in value:
                fm_lines.append(f"  - {item}")
        else:
            fm_lines.append(f"{key}: {json.dumps(value)}" if isinstance(value, str) and ":" in value else f"{key}: {value}")
    fm_lines.append("---")

    body = content
    if "## 元数据" in body:
        idx = body.find("## 元数据")
        body = body[idx:]

    new_content = "\n".join(fm_lines) + "\n\n# " + title + "\n\n" + body

    dest_dir = NOTES_DIR / "AI与Agent"
    dest_dir.mkdir(parents=True, exist_ok=True)
    safe_title = re.sub(r'[<>:"/\\|?*]', "_", title)
    dest_path = dest_dir / f"{datetime.now().strftime('%Y-%m-%d')}_{safe_title}.md"

    counter = 2
    while dest_path.exists():
        dest_path = dest_dir / f"{datetime.now().strftime('%Y-%m-%d')}_{safe_title}_{counter}.md"
        counter += 1

    dest_path.write_text(new_content, encoding="utf-8")
    logger.info(f"晋升为笔记: {dest_path}")
    return dest_path


def promote_to_method(source_path: Path, content: str) -> Path:
    """晋升为方法/Skill。"""
    title = source_path.stem.replace("_", " ")
    title = re.sub(r"\d{4}-\d{2}-\d{2}_", "", title)
    title = re.sub(r"_\d{19}$", "", title).strip()

    tags = extract_tags(content)
    tags.extend(["type/method", "domain/knowledge-base"])

    frontmatter = {
        "title": title,
        "created": datetime.now().strftime("%Y-%m-%d"),
        "status": "active",
        "tags": tags,
    }

    fm_lines = ["---"]
    for key, value in frontmatter.items():
        if isinstance(value, list):
            fm_lines.append(f"{key}:")
            for item in value:
                fm_lines.append(f"  - {item}")
        else:
            fm_lines.append(f"{key}: {json.dumps(value)}" if isinstance(value, str) and ":" in value else f"{key}: {value}")
    fm_lines.append("---")

    new_content = "\n".join(fm_lines) + "\n\n# " + title + "\n\n" + content

    dest_dir = METHODS_DIR / "skills"
    dest_dir.mkdir(parents=True, exist_ok=True)
    safe_title = re.sub(r'[<>:"/\\|?*]', "_", title)
    dest_path = dest_dir / f"{datetime.now().strftime('%Y-%m-%d')}_{safe_title}.md"

    counter = 2
    while dest_path.exists():
        dest_path = dest_dir / f"{datetime.now().strftime('%Y-%m-%d')}_{safe_title}_{counter}.md"
        counter += 1

    dest_path.write_text(new_content, encoding="utf-8")
    logger.info(f"晋升为方法: {dest_path}")
    return dest_path


def promote_to_resource(source_path: Path, content: str) -> Path:
    """晋升为资料库条目。"""
    title = source_path.stem.replace("_", " ")
    title = re.sub(r"\d{4}-\d{2}-\d{2}_", "", title)
    title = re.sub(r"_\d{19}$", "", title).strip()

    tags = extract_tags(content)
    tags.extend(["type/resource", "domain/knowledge-base", "source/douyin"])

    frontmatter = {
        "title": title,
        "source": f"https://www.douyin.com/video/{extract_aweme_id(source_path)}" if extract_aweme_id(source_path) else "",
        "created": datetime.now().strftime("%Y-%m-%d"),
        "status": "active",
        "tags": tags,
    }

    fm_lines = ["---"]
    for key, value in frontmatter.items():
        if isinstance(value, list):
            fm_lines.append(f"{key}:")
            for item in value:
                fm_lines.append(f"  - {item}")
        else:
            fm_lines.append(f"{key}: {json.dumps(value)}" if isinstance(value, str) and ":" in value else f"{key}: {value}")
    fm_lines.append("---")

    new_content = "\n".join(fm_lines) + "\n\n# " + title + "\n\n## 原始转录\n\n" + content

    dest_dir = RESOURCES_DIR / "抖音采集批次"
    dest_dir.mkdir(parents=True, exist_ok=True)
    safe_title = re.sub(r'[<>:"/\\|?*]', "_", title)
    dest_path = dest_dir / f"{datetime.now().strftime('%Y-%m-%d')}_{safe_title}.md"

    counter = 2
    while dest_path.exists():
        dest_path = dest_dir / f"{datetime.now().strftime('%Y-%m-%d')}_{safe_title}_{counter}.md"
        counter += 1

    dest_path.write_text(new_content, encoding="utf-8")
    logger.info(f"晋升为资料库: {dest_path}")
    return dest_path


def extract_aweme_id(path: Path) -> str:
    """从文件名中提取抖音 ID。"""
    match = re.search(r"_(\d{19})$", path.stem)
    return match.group(1) if match else ""


def mark_distilled(source_path: Path, dest_path: Path) -> None:
    """标记文件为已蒸馏。"""
    state = load_kb_state()
    rel_path = str(source_path.relative_to(VAULT)).replace("/", "\\")
    if rel_path in state.get("files", {}):
        state["files"][rel_path]["status"] = "distilled"
        state["files"][rel_path]["distilled_at"] = now_iso()
        state["files"][rel_path]["status_note"] = f"晋升到 {str(dest_path.relative_to(VAULT))}"
        save_kb_state(state)
        logger.info(f"标记为 distilled: {rel_path}")


def archive_source(source_path: Path) -> None:
    """归档原始文件。"""
    archive_date = datetime.now().strftime("%Y-%m-%d")
    dest_dir = ARCHIVE_DIR / archive_date
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_path = dest_dir / source_path.name
    counter = 2
    while dest_path.exists():
        dest_path = dest_dir / f"{source_path.stem}_{counter}{source_path.suffix}"
        counter += 1
    source_path.replace(dest_path)
    logger.info(f"归档: {source_path} -> {dest_path}")


def distill_douyin_notes() -> list[tuple[Path, Path]]:
    """蒸馏所有抖音采集笔记。"""
    notes = get_douyin_notes()
    if not notes:
        logger.info("没有发现需要蒸馏的抖音笔记")
        return []

    results = []
    for note_path in notes:
        logger.info(f"处理笔记: {note_path}")
        content = note_path.read_text(encoding="utf-8")

        note_type, dest_dir = classify_note(content, note_path.stem)

        try:
            if note_type == "method":
                dest_path = promote_to_method(note_path, content)
            elif note_type == "note":
                dest_path = promote_to_note(note_path, content)
            else:
                dest_path = promote_to_resource(note_path, content)

            mark_distilled(note_path, dest_path)
            archive_source(note_path)
            results.append((note_path, dest_path))
        except Exception as exc:
            logger.error(f"处理失败 {note_path}: {exc}")

    return results


def run_kb_worker(config_path: str) -> bool:
    """运行抖音采集 worker。"""
    import subprocess
    result = subprocess.run(
        ["python", "scripts/douyin_kb_worker.py", "--config", config_path],
        cwd=str(Path(__file__).resolve().parents[1]),
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    logger.info(f"抖音采集结果: {result.stdout.strip()[-200:] if len(result.stdout) > 200 else result.stdout}")
    if result.returncode != 0:
        logger.error(f"抖音采集失败: {result.stderr}")
        return False
    return True


def generate_distillation_report(results: list[tuple[Path, Path]]) -> Path:
    """生成知识蒸馏报告。"""
    stamp = datetime.now().strftime("%Y-%m-%d-%H%M%S")
    report_path = OUTPUT_DIR / f"{stamp}-抖音知识蒸馏报告.md"

    lines = [
        "---",
        "tags:",
        "  - type/report",
        "  - domain/knowledge-base",
        "  - source/douyin",
        f"created: {datetime.now().strftime('%Y-%m-%d')}",
        "status: active",
        "---",
        "",
        f"# 抖音知识蒸馏报告 {stamp}",
        "",
        "## 蒸馏统计",
        "",
        f"- 蒸馏笔记数: {len(results)}",
        "",
        "## 晋升清单",
        "",
        "| 原始位置 | 目标位置 |",
        "|---|---|",
    ]

    for source, dest in results:
        lines.append(f"| `{source.name}` | `{dest.relative_to(VAULT)}` |")

    lines.extend([
        "",
        "## 目标分布",
        "",
    ])

    counts = {}
    for _, dest in results:
        parent = str(dest.parent.relative_to(VAULT))
        counts[parent] = counts.get(parent, 0) + 1

    for parent, count in counts.items():
        lines.append(f"- `{parent}`: {count} 条")

    lines.extend([
        "",
        "## 自动处理完成",
        "",
        "- 所有抖音采集笔记已从 01_Inbox 晋升到正式知识区",
        "- 原始文件已归档到 99_归档",
        "- 状态已更新为 distilled",
        "",
    ])

    report_path.write_text("\n".join(lines), encoding="utf-8")
    logger.info(f"生成蒸馏报告: {report_path}")
    return report_path


def main() -> int:
    parser = argparse.ArgumentParser(description="抖音采集完整知识蒸馏管线")
    parser.add_argument("--config", required=True, help="kb_ingest.json 配置路径")
    parser.add_argument("--skip-download", action="store_true", help="跳过下载，只做蒸馏")
    args = parser.parse_args()

    logger.info("=== 抖音采集完整知识蒸馏管线启动 ===")

    if not args.skip_download:
        logger.info("步骤1: 运行抖音采集")
        if not run_kb_worker(args.config):
            logger.error("抖音采集失败，退出")
            return 1

    logger.info("步骤2: 扫描收集箱")
    report = run_inbox_scan()
    if report:
        logger.info(f"生成扫描报告: {report}")

    logger.info("步骤3: 蒸馏抖音笔记")
    results = distill_douyin_notes()

    logger.info("步骤4: 生成蒸馏报告")
    generate_distillation_report(results)

    logger.info("=== 抖音采集完整知识蒸馏管线完成 ===")
    logger.info(f"共蒸馏 {len(results)} 条笔记")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
