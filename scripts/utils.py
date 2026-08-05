"""Shared utilities used across the douyin_kb_ingest project.

Avoids duplicated URL-extraction / share-text parsing logic
between the worker, the GUI, and the downloader.
"""

import re
from typing import Optional


# Matches douyin short-link or full video/profile URL
_URL_RE = re.compile(r"https://[^\s]+")


def extract_url(text: str) -> Optional[str]:
    """Pull the first https:// URL out of a douyin share text line.

    >>> extract_url('title #tag https://v.douyin.com/xxx/ copy this...')
    'https://v.douyin.com/xxx/'
    >>> extract_url('https://www.douyin.com/video/123')
    'https://www.douyin.com/video/123'
    """
    m = _URL_RE.search(text or "")
    if not m:
        return None
    return m.group(0).rstrip(".,;!?)】』")


def parse_share_context(text: str) -> tuple[str, list[str]]:
    """From a douyin share text line, return (clean_title, [tags]).

    Example input:
        'how to code #ai #coding  https://v.douyin.com/xxx/ copy this...'

    Returns:
        ('how to code', ['ai', 'coding'])
    """
    clean_title = ""
    tags: list[str] = []

    if not text:
        return clean_title, tags

    # Find URL position — everything before it is the share context
    url_match = _URL_RE.search(text)
    prefix = text[: url_match.start()].strip() if url_match else text.strip()
    prefix = prefix.rstrip(".,;!?)】』~- ")

    # Extract #tags
    tags_raw = re.findall(r"#\s*([^\s#]+)", prefix)
    tags = [t.strip() for t in tags_raw if t.strip()]

    # Remove tags from the title hint
    clean_title = re.sub(r"#\s*[^\s#]+", "", prefix).strip()

    return clean_title, tags


def classify_douyin_url(url: str) -> str:
    """Classify a douyin URL as 'video', 'profile', 'short', or 'unknown'.

    Rules (ordered):
      - /user/self or /user/MS4w… → 'profile'
      - /video/123 or ?modal_id=123 → 'video'
      - v.douyin.com / iesdouyin.com → 'short'
    """
    from urllib.parse import urlparse

    parsed = urlparse(url)
    path = parsed.path
    query = parsed.query

    # /user/self?showTab=like  → profile  (even if modal_id is present)
    if "/user/" in path:
        return "profile"

    # /video/123  or  ?modal_id=123
    if "/video/" in path or "modal_id=" in query:
        return "video"

    host = (parsed.hostname or "").lower()
    if host in {"v.douyin.com", "www.iesdouyin.com", "iesdouyin.com", "share.douyin.com"}:
        return "short"

    return "unknown"


def is_placeholder_src(src: str) -> bool:
    """判断 CDN URL 是否为占位/无视频流来源（图文音乐、图片、静态资源等）。

    从 douyin_dl_inline._is_placeholder_src 提取到 utils，供 worker 与 downloader 共用，
    避免跨模块依赖私有函数（审查 #5）。
    """
    s = (src or "").lower()
    if not s:
        return True
    if "uuu_265.mp4" in s:
        return True
    if "douyinstatic.com" in s:
        return True
    if s.split("?")[0].endswith((".jpg", ".jpeg", ".png", ".webp")):
        return True
    return False
