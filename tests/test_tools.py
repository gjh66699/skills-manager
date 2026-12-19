# -*- coding: utf-8 -*-
"""mcp_server 工具定义的自检

跑法：python -m unittest discover -s tests -v
或直接：python tests/test_tools.py

零依赖，只用标准库。重点是守住 annotations 的正确性 ——
这块写错不会报错，但会让调用方误判工具行为（比如把破坏性工具当成只读）。
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import mcp_server  # noqa: E402


class TestToolSchema(unittest.TestCase):
    """工具定义的基本形状"""

    def test_tools_not_empty(self):
        self.assertGreater(len(mcp_server.TOOLS), 0)

    def test_names_unique(self):
        names = [t["name"] for t in mcp_server.TOOLS]
        dup = {n for n in names if names.count(n) > 1}
        self.assertEqual(dup, set(), f"工具名重复: {dup}")

    def test_each_tool_has_required_fields(self):
        for t in mcp_server.TOOLS:
            with self.subTest(tool=t["name"]):
                self.assertTrue(t.get("name"), "缺少 name")
                self.assertTrue(t.get("description"), "缺少 description")
                self.assertIsInstance(t.get("inputSchema"), dict, "inputSchema 不是对象")
                self.assertEqual(t["inputSchema"].get("type"), "object")

    def test_description_is_meaningful(self):
        """描述不能太短，agent 靠它判断该不该调"""
        for t in mcp_server.TOOLS:
            with self.subTest(tool=t["name"]):
                self.assertGreaterEqual(len(t["description"]), 10,
                                        "描述过短，模型难以判断用途")


class TestAnnotations(unittest.TestCase):
    """行为标注 —— 规范要求，写错影响安全判断"""

    REQUIRED = ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint")

    def test_every_tool_has_annotations(self):
        missing = [t["name"] for t in mcp_server.TOOLS if "annotations" not in t]
        self.assertEqual(missing, [], f"这些工具缺 annotations: {missing}")

    def test_all_hints_are_boolean(self):
        for t in mcp_server.TOOLS:
            ann = t.get("annotations") or {}
            for k in self.REQUIRED:
                with self.subTest(tool=t["name"], field=k):
                    self.assertIn(k, ann, f"{t['name']} 缺 {k}")
                    self.assertIsInstance(ann[k], bool, f"{t['name']}.{k} 不是布尔值")

    def test_readonly_and_destructive_are_exclusive(self):
        """只读工具不该同时被标成破坏性"""
        for t in mcp_server.TOOLS:
            ann = t.get("annotations") or {}
            with self.subTest(tool=t["name"]):
                self.assertFalse(
                    ann.get("readOnlyHint") and ann.get("destructiveHint"),
                    f"{t['name']} 同时标了只读和破坏性",
                )

    def test_destructive_tools_are_not_readonly(self):
        """宣称破坏性的工具必须是非只读的"""
        for t in mcp_server.TOOLS:
            ann = t.get("annotations") or {}
            if ann.get("destructiveHint"):
                with self.subTest(tool=t["name"]):
                    self.assertFalse(ann.get("readOnlyHint"))


class TestKnownDangerousTools(unittest.TestCase):
    """几个公认会改磁盘的工具，必须标成破坏性；防止以后改回去"""

    MUST_BE_DESTRUCTIVE = (
        "remove_skill", "purge_broken_links",
        "set_agent_skills", "unlink_skill", "agents_reset",
    )

    def test_flagged(self):
        by_name = {t["name"]: t for t in mcp_server.TOOLS}
        for name in self.MUST_BE_DESTRUCTIVE:
            with self.subTest(tool=name):
                self.assertIn(name, by_name, f"找不到工具 {name}")
                self.assertTrue(by_name[name]["annotations"]["destructiveHint"],
                                f"{name} 应该标为破坏性")

    def test_readonly_ones(self):
        by_name = {t["name"]: t for t in mcp_server.TOOLS}
        for name in ("list_skills", "list_agents", "diagnose", "mount_strategies", "context_budget"):
            with self.subTest(tool=name):
                self.assertTrue(by_name[name]["annotations"]["readOnlyHint"],
                                f"{name} 应该标为只读")


class TestProgressiveLoadingTools(unittest.TestCase):
    """渐进式加载的三层工具必须存在且全是只读"""

    L1 = ("list_skills", "search_skills", "get_skill_metadata", "list_categories")
    L2 = ("get_skill_instructions",)
    L3 = ("list_skill_resources", "read_skill_resource")
    GOVERNANCE = ("validate_skill", "detect_duplicates",
                  "check_dependencies", "check_compatibility")

    def test_all_present_and_readonly(self):
        by_name = {t["name"]: t for t in mcp_server.TOOLS}
        for name in self.L1 + self.L2 + self.L3 + self.GOVERNANCE:
            with self.subTest(tool=name):
                self.assertIn(name, by_name, f"缺少工具 {name}")
                self.assertTrue(by_name[name]["annotations"]["readOnlyHint"],
                                f"{name} 是读取工具，必须标为只读")

    def test_every_tool_has_handler(self):
        """TOOLS 里声明的每个工具都必须有实现，否则调用时才报错"""
        names = {t["name"] for t in mcp_server.TOOLS}
        missing = names - set(mcp_server.HANDLERS)
        self.assertEqual(missing, set(), f"这些工具没有实现: {sorted(missing)}")

    def test_no_orphan_handlers(self):
        """实现里不该留着没对外声明的工具"""
        names = {t["name"] for t in mcp_server.TOOLS}
        orphan = set(mcp_server.HANDLERS) - names
        self.assertEqual(orphan, set(), f"这些实现没有声明: {sorted(orphan)}")

    def test_read_tools_are_not_write_actions(self):
        """读取工具绝不能落进自动备份的写操作集合"""
        by_name = {t["name"]: t for t in mcp_server.TOOLS}
        for name, t in by_name.items():
            if t["annotations"]["readOnlyHint"]:
                with self.subTest(tool=name):
                    self.assertNotIn(name, mcp_server.hub.WRITE_ACTIONS)

    def test_metadata_write_tools_are_not_destructive(self):
        """只改 catalog.json 的工具不算破坏性，但也不是只读"""
        by_name = {t["name"]: t for t in mcp_server.TOOLS}
        for name in ("set_skill_metadata", "set_project_profile"):
            with self.subTest(tool=name):
                ann = by_name[name]["annotations"]
                self.assertFalse(ann["readOnlyHint"])
                self.assertFalse(ann["destructiveHint"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
