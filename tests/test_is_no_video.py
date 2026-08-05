"""单元测试: _is_no_video_content 修后行为（从工作区 _tools 沉淀到项目 tests/）。"""
import sys

import pytest

from scripts.douyin_kb_worker import _is_no_video_content


@pytest.mark.parametrize(
    "name,data,expected",
    [
        ("1. fetch 失败 (空 dict) — 不应判无视频",
         {}, False),
        ("2. 真视频 (aweme/detail API 全字段)",
         {"duration_ms": 29557, "video": {"play_addr": {"url_list": ["https://v11-weba.douyinvod.com/.../foo.mp4"]}, "bit_rate": [{"play_addr": {"url_list": ["https://..."]}}]}}, False),
        ("3. fallback 路径 (修后应当 = 不是无视频) — 7-30 失败的根因",
         {"duration_ms": 0, "video": {"play_addr": {"url_list": ["https://v11-weba.douyinvod.com/5c053c27c3e6acd8667d1f527437a03b/6a6aee32/video/tos/cn/tos-cn-ve-15c000-ce/oMFvXGxqTAeKEoDgE4nSy9zCenbfIydEAxCwQD/"]}}, "desc": "手舞·中国纹样"}, False),
        ("4. fetch 不完整 (duration=None, 无 URL) — 应判 False (待重试)",
         {"duration_ms": None, "video": {}}, False),
        ("5. 真图文作品 (duration=0, 无 URL, 无 bit_rate)",
         {"duration_ms": 0, "video": {"play_addr": {"url_list": []}, "bit_rate": []}, "images": [...]}, True),
        ("6. 真图文 (play_addr 只有 uuu_265 占位 mp4)",
         {"duration_ms": 0, "video": {"play_addr": {"url_list": ["https://v3-default.douyinvod.com/.../uuu_265.mp4"]}, "bit_rate": []}}, True),
        ("7. 7-30 真实数据 shape",
         {"aweme_id": "7659827320044176753", "desc": "手舞·中国纹样", "video": {"play_addr": {"url_list": ["https://v11-weba.douyinvod.com/.../oMFvXGxqTAeKEoDgE4nSy9zCenbfIydEAxCwQD/"]}}, "duration_ms": 0}, False),
    ],
    ids=lambda x: x if isinstance(x, str) else str(x),
)
def test_is_no_video_content(name, data, expected):
    assert _is_no_video_content(data) is expected, name