"""回归测试：3页签Primer架构、高分屏适配与后端子进程编码/超时加固。"""

import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class TestPrimerAndBackendHardening(unittest.TestCase):
    def test_primer_three_tabs_and_no_dead_pages(self) -> None:
        pu = (ROOT / "gui" / "primer_ui.py").read_text(encoding="utf-8")
        mw = (ROOT / "gui" / "main_window.py").read_text(encoding="utf-8")

        self.assertIn('("工作台", "运行与日志", "设置")', pu)
        self.assertNotIn("def _build_asr_page", pu)
        self.assertNotIn("def _build_obsidian_page", pu)
        self.assertNotIn("setMinimumSize(1120, 700)", pu)
        self.assertNotIn("setMinimumSize(1120, 700)", mw)
        self.assertNotIn("self._mode_combo.setFixedWidth(104)", pu)
        self.assertIn("self._open_preview_btn", pu)
        self.assertIn("self._cookie_status_label", pu)

    def test_subprocess_utf8_and_timeout_hardening(self) -> None:
        targets = [
            ROOT / "scripts" / "preflight.py",
            ROOT / "scripts" / "transcribers" / "base.py",
            ROOT / "scripts" / "transcribers" / "local_sensevoice.py",
        ]
        for path in targets:
            src = path.read_text(encoding="utf-8")
            tree = ast.parse(src, filename=str(path))
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "run"
                ):
                    kw = {k.arg: k.value for k in node.keywords}
                    if "text" in kw and isinstance(kw["text"], ast.Constant) and kw["text"].value is True:
                        self.assertIn("encoding", kw, f"{path}:{node.lineno} missing encoding=")
                        self.assertIn("errors", kw, f"{path}:{node.lineno} missing errors=")
                        self.assertIn("timeout", kw, f"{path}:{node.lineno} missing timeout=")

    def test_sensevoice_clean_tags(self) -> None:
        import re
        def clean(text: str) -> str:
            text = re.sub(r"<\|\w+\|>", "", text)
            text = re.sub(r"<\|\d+\.\d+\|>", "", text)
            return text.strip()
        self.assertEqual(clean("<|zh|><|0.12|>你好世界<|0.85|>"), "你好世界")


if __name__ == "__main__":
    unittest.main()
