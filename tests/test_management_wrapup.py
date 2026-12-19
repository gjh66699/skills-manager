# -*- coding: utf-8 -*-
"""管理端收尾回归测试。

1. 只读适配器白名单：25 个工具全部只读，明确排除 git_status / agent_probe / scan_path；
2. 子进程端到端：放行治理查询、拒绝被排除工具与写工具；
3. 上游来源提取：支持 metadata.homepage / official_repository；渠道名不算具体来源。
"""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import catalog  # noqa: E402
import hub  # noqa: E402
import mcp_readonly  # noqa: E402
import mcp_server  # noqa: E402

EXPECTED_ALLOW = {
    "hub_overview", "list_agents", "agent_skills", "list_skills",
    "search_skills", "get_skill_metadata", "list_categories",
    "get_skill_instructions", "list_skill_resources", "read_skill_resource",
    "validate_skill", "detect_duplicates", "check_dependencies", "check_compatibility",
    "detect_conflicts", "metadata_coverage", "check_updates",
    "diagnose", "mcp_list", "mount_strategies", "context_budget",
    "list_projects", "get_project_profile", "export_project_profile",
    "recommend_skills_for_project", "verify_project_effect",
    "list_catalog_backups", "verify_catalog_backup",
}
EXPECTED_EXCLUDED = {"git_status", "agent_probe", "scan_path", "check_upstream_updates"}


class TestReadonlyAdapterScope(unittest.TestCase):
    def test_allowlist_is_expected(self):
        self.assertEqual(set(mcp_readonly.ALLOW), EXPECTED_ALLOW)
        self.assertEqual(set(mcp_readonly.EXCLUDED), EXPECTED_EXCLUDED)

    def test_allowlist_all_readonly_and_no_write(self):
        ro = {t["name"] for t in mcp_server.TOOLS if t["annotations"]["readOnlyHint"]}
        self.assertTrue(set(mcp_readonly.ALLOW) <= ro)
        self.assertEqual(ro - set(mcp_readonly.ALLOW), EXPECTED_EXCLUDED)
        self.assertFalse(set(mcp_readonly.ALLOW) & set(mcp_server.hub.WRITE_ACTIONS))
        self.assertFalse(set(mcp_readonly.ALLOW) & set(mcp_server.MCP_WRITE_TOOLS))
        for n in mcp_readonly.ALLOW:
            self.assertIn(n, mcp_server.HANDLERS, f"{n} 没有处理器")

    def test_configure_filters_tools(self):
        import copy
        # configure 在副本上验证过滤逻辑（避免改动已导入的 mcp_server 模块）
        class FakeUpstream:
            pass
        fake = FakeUpstream()
        fake.TOOLS = list(mcp_server.TOOLS)
        fake.HANDLERS = dict(mcp_server.HANDLERS)
        fake.hub = hub
        fake.MCP_WRITE_TOOLS = mcp_server.MCP_WRITE_TOOLS
        fake.SERVER_INFO = dict(mcp_server.SERVER_INFO)
        mcp_readonly.configure(fake)
        names = {t["name"] for t in fake.TOOLS}
        self.assertEqual(names, EXPECTED_ALLOW)
        self.assertEqual(set(fake.HANDLERS), EXPECTED_ALLOW)
        self.assertEqual(fake.SERVER_INFO["name"], "skills-manager-readonly")


class TestReadonlyAdapterE2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        msgs = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-06-18", "capabilities": {}}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        ]
        calls = [
            ("detect_conflicts", {}), ("metadata_coverage", {}),
            ("verify_project_effect", {"project": "saot"}),
            ("list_catalog_backups", {"limit": 2}),
            ("check_updates", {}),
            ("git_status", {}), ("scan_path", {"path": str(ROOT / "docs")}),
            ("agent_probe", {"root": str(hub.HOME / ".dsh")}),
            ("check_upstream_updates", {"name": "agent-e-storage"}),
            ("rollback_catalog", {"id": "x"}), ("set_skill_metadata", {"name": "x"}),
        ]
        for i, (n, a) in enumerate(calls, 3):
            msgs.append({"jsonrpc": "2.0", "id": i, "method": "tools/call",
                         "params": {"name": n, "arguments": a}})
        p = subprocess.run(
            [sys.executable, str(ROOT / "mcp_readonly.py")],
            input="\n".join(json.dumps(m, ensure_ascii=False) for m in msgs) + "\n",
            capture_output=True, text=True, timeout=240, cwd=str(ROOT))
        cls.reps = {}
        for line in p.stdout.splitlines():
            if line.strip():
                d = json.loads(line)
                if d.get("id") is not None:
                    cls.reps[d["id"]] = d
        cls.calls = calls

    def test_tool_count(self):
        tools = [t["name"] for t in self.reps[2]["result"]["tools"]]
        self.assertEqual(len(tools), len(EXPECTED_ALLOW))
        self.assertEqual(set(tools), EXPECTED_ALLOW)

    def test_governance_queries_allowed(self):
        for i in (3, 4, 5, 6, 7):
            name = self.calls[i - 3][0]
            with self.subTest(tool=name):
                r = self.reps[i]["result"]
                self.assertFalse(r.get("isError"), f"{name} 应可调用")
                json.loads(r["content"][0]["text"])

    def test_excluded_and_write_tools_rejected(self):
        for i in range(8, 8 + 5):
            name = self.calls[i - 3][0]
            with self.subTest(tool=name):
                self.assertIn("error", self.reps[i], f"{name} 应被拒绝")
                self.assertIn("未知工具", self.reps[i]["error"]["message"])


class TestUpstreamExtraction(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="meta-up-"))
        self._orig = (hub.central_skills_dir, catalog.CATALOG_FILE,
                      catalog.CATALOG_BACKUP_DIR, catalog.CATALOG_HISTORY_FILE)
        hub.central_skills_dir = lambda: self.tmp
        catalog.CATALOG_FILE = self.tmp / "catalog.json"
        catalog.CATALOG_BACKUP_DIR = self.tmp / "backup"
        catalog.CATALOG_HISTORY_FILE = self.tmp / "backup" / "history.json"
        catalog._dir_index_cache.clear()
        catalog._fm_cache.clear()
        catalog._body_cache.clear()

    def tearDown(self):
        (hub.central_skills_dir, catalog.CATALOG_FILE,
         catalog.CATALOG_BACKUP_DIR, catalog.CATALOG_HISTORY_FILE) = self._orig
        catalog._dir_index_cache.clear()
        catalog._fm_cache.clear()
        catalog._body_cache.clear()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _skill(self, name, text, sidecar=None):
        d = self.tmp / name
        d.mkdir(parents=True, exist_ok=True)
        (d / "SKILL.md").write_text(text, encoding="utf-8")
        if sidecar is not None:
            (d / "_skillhub_meta.json").write_text(json.dumps(sidecar), encoding="utf-8")
        return d

    def test_metadata_official_repository(self):
        self._skill("demo", "---\nname: demo\ndescription: demo skill for upstream test\n"
                            "metadata:\n  official_repository: https://github.com/acme/demo\n"
                            "  version: '2.0.0'\n---\nbody\n")
        m = catalog.skill_meta("demo", {"skills": {}})
        self.assertEqual(m["upstream"], {"type": "git", "ref": "https://github.com/acme/demo"})
        self.assertEqual(m["sources"]["upstream"], "metadata")
        self.assertEqual(m["version"], "2.0.0")

    def test_metadata_homepage(self):
        self._skill("demo2", "---\nname: demo2\ndescription: demo skill for homepage test\n"
                             "metadata:\n  homepage: https://example.org/demo2\n---\nbody\n")
        m = catalog.skill_meta("demo2", {"skills": {}})
        self.assertEqual(m["upstream"]["ref"], "https://example.org/demo2")
        self.assertEqual(m["upstream"]["type"], "homepage")
        self.assertEqual(m["sources"]["upstream"], "metadata")

    def test_channel_only_sidecar_is_not_upstream(self):
        self._skill("chan", "---\nname: chan\ndescription: skill from a channel only\n---\nbody\n",
                    sidecar={"source": "marketplace", "namespace": "ns"})
        m = catalog.skill_meta("chan", {"skills": {}})
        self.assertEqual((m["upstream"] or {}).get("ref", ""), "")
        self.assertFalse(bool((m["upstream"] or {}).get("ref")))

    def test_channel_only_catalog_entry_is_not_upstream(self):
        self._skill("chan2", "---\nname: chan2\ndescription: catalog channel-only entry\n---\nbody\n")
        m = catalog.skill_meta("chan2", {"skills": {"chan2": {
            "upstream": {"type": "marketplace", "ref": "marketplace"}}}})
        self.assertEqual((m["upstream"] or {}).get("ref", ""), "")
        self.assertNotEqual(m["sources"]["upstream"], "catalog")


class TestProfilePositioning(unittest.TestCase):
    def test_verify_project_effect_positioning(self):
        r = catalog.verify_project_effect("saot")
        self.assertTrue(r.get("ok"))
        self.assertEqual(r.get("positioning"), "discovery-and-recommendation-resource-set")
        self.assertIn("不是 Agent 能力白名单", r.get("explanation", ""))
        self.assertIn("不限制", r.get("explanation", ""))


class TestCfgFingerprintAgentArg(unittest.TestCase):
    """按 agent 传自身名字的参数不算配置漂移；真正的路径差异仍要报。"""

    def _cfg(self, args):
        return {"type": "stdio", "command": "node.exe", "args": args}

    def test_per_agent_arg_is_normalized(self):
        base = "C:/x/workbuddy-bridge-installed/bin/shared.mjs"
        a = hub.cfg_fingerprint(self._cfg([base, "antigravity"]), "antigravity")
        b = hub.cfg_fingerprint(self._cfg([base, "codex"]), "codex")
        self.assertEqual(a, b)
        # 不传 agent_id 时仍按字面不同
        self.assertNotEqual(hub.cfg_fingerprint(self._cfg([base, "antigravity"])),
                            hub.cfg_fingerprint(self._cfg([base, "codex"])))

    def test_real_path_difference_still_detected(self):
        a = hub.cfg_fingerprint(self._cfg(["C:/x/backend/studio_mcp.py", "Codex"]), "codex")
        b = hub.cfg_fingerprint(self._cfg(["C:/x/release/win-unpacked/resources/backend/studio_mcp.py"]),
                                "workbuddy")
        self.assertNotEqual(a, b)


class TestListBackupsFilter(unittest.TestCase):
    """本地快照列表只列真正的配置快照目录。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bk-filter-"))
        self._orig = hub.BACKUP_DIR
        hub.BACKUP_DIR = self.tmp

    def tearDown(self):
        hub.BACKUP_DIR = self._orig
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_filters_non_snapshot_dirs(self):
        # 1) 正常新格式快照
        d = self.tmp / "20261220-000001"; d.mkdir()
        (d / "k1.json").write_text("{}", encoding="utf-8")
        (d / "manifest.json").write_text(json.dumps({"files": {"k1": {
            "origin": "C:/x/mcp.json", "name": "mcp.json", "stored": "k1.json",
            "size": 2, "time": "t"}}}), encoding="utf-8")
        # 2) catalog 自己的快照库
        (self.tmp / "catalog").mkdir()
        (self.tmp / "catalog" / "history.json").write_text("[]", encoding="utf-8")
        # 3) 技能安装归档（manifest 没有 files 字典）
        inst = self.tmp / "skills-install-20261217"; inst.mkdir()
        (inst / "manifest.json").write_text(json.dumps({"installed": {}, "after_count": 116}),
                                            encoding="utf-8")
        (inst / "CHANGES.md").write_text("x", encoding="utf-8")
        # 4) 旧格式快照（无 manifest）
        old = self.tmp / "20261201-000000"; old.mkdir()
        (old / "mcp.json").write_text("{}", encoding="utf-8")

        got = {b["id"]: b for b in hub.list_backups()}
        self.assertEqual(set(got), {"20261220-000001", "20261201-000000"})
        self.assertFalse(got["20261220-000001"]["legacy"])
        self.assertTrue(got["20261201-000000"]["legacy"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
