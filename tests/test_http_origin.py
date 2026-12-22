# -*- coding: utf-8 -*-
"""本地 HTTP 写接口的跨站保护 + UI 静态资源约束。

跑法：python -m unittest discover -s tests -v
"""
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import hub  # noqa: E402


class TestPostOriginGuard(unittest.TestCase):
    def test_same_origin_allowed(self):
        self.assertTrue(hub.post_origin_ok("http://127.0.0.1:8899", "127.0.0.1:8899", "same-origin"))
        self.assertTrue(hub.post_origin_ok("http://localhost:8899", "localhost:8899", None))

    def test_cross_site_rejected(self):
        self.assertFalse(hub.post_origin_ok("http://evil.example", "127.0.0.1:8899", "cross-site"))
        self.assertFalse(hub.post_origin_ok("http://127.0.0.1:3000", "127.0.0.1:8899", "same-site"))
        self.assertFalse(hub.post_origin_ok("http://127.0.0.1:8899", None, None))

    def test_non_browser_client_allowed(self):
        # curl / 本地脚本 / MCP 直调不带 Origin，也不带 Sec-Fetch-Site
        self.assertTrue(hub.post_origin_ok(None, "127.0.0.1:8899", None))
        self.assertTrue(hub.post_origin_ok("", "127.0.0.1:8899", "none"))

    def test_sec_fetch_site_none_with_foreign_origin_rejected(self):
        self.assertFalse(hub.post_origin_ok("https://attacker.test", "127.0.0.1:8899", "none"))


class TestUiAssets(unittest.TestCase):
    def setUp(self):
        self.ui = ROOT / "ui" / "index.html"
        self.html = self.ui.read_text(encoding="utf-8")

    def test_no_deprecated_three_script(self):
        # build/three.min.js 自 r150 起弃用、r160 移除：页面不能再用 <script src> 直接引它
        self.assertNotIn('<script src="three.min.js">', self.html)
        self.assertIn("three.module.min.js", self.html)
        self.assertTrue((ROOT / "ui" / "three.module.min.js").is_file())

    def test_no_mcp_management_entry(self):
        for bad in ('data-p="mcp"', "renderMcp", "mcpSyncServer", "doMcpSync", "mcp-body"):
            self.assertNotIn(bad, self.html)

    @unittest.skipUnless(shutil.which("node"), "需要 node 才能做 JS 语法检查")
    def test_inline_scripts_parse(self):
        blocks = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", self.html, re.S)
        self.assertGreater(len(blocks), 0)
        tmp = Path(tempfile.mkdtemp(prefix="sm-js-"))
        try:
            for i, js in enumerate(blocks):
                f = tmp / f"inline{i}.js"
                f.write_text(js, encoding="utf-8")
                r = subprocess.run(["node", "--check", str(f)], capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, f"inline script #{i} 语法错误:\n{r.stderr[:800]}")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
