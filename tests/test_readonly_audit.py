# -*- coding: utf-8 -*-
"""只读 MCP 工具调用链审计。

验证：只读工具调用不会改任何文件、不会触发 git 写操作、不会发起网络请求。

跑法：python -m unittest discover -s tests -v
"""
import hashlib
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import catalog  # noqa: E402
import hub  # noqa: E402
import mcp_server  # noqa: E402

# 只读工具的最小调用参数（覆盖 mcp_readonly 白名单里的全部读取工具）
READONLY_CALLS = {
    "hub_overview": {},
    "list_agents": {"only_enabled": True},
    "list_skills": {"limit": 5},
    "search_skills": {"query": "react", "limit": 3},
    "get_skill_metadata": {"name": "orca-team-local"},
    "get_skill_instructions": {"name": "orca-team-local", "max_chars": 600},
    "list_skill_resources": {"name": "saot-research-preflight"},
    "read_skill_resource": {"name": "saot-research-preflight",
                            "path": "references/evidence.md", "max_chars": 300},
    "list_categories": {},
    "validate_skill": {"name": "orca-team-local"},
    "detect_duplicates": {},
    "check_dependencies": {"name": "orca-team-local"},
    "check_compatibility": {"name": "orca-team-local"},
    "list_projects": {},
    "get_project_profile": {"project": "saot"},
    "export_project_profile": {"project": "saot"},
    "recommend_skills_for_project": {"path": str(hub.HUB_DIR), "limit": 3},
    "list_catalog_backups": {"limit": 3},
    "verify_catalog_backup": {"id": "no-such-backup"},
    "detect_conflicts": {},
    "metadata_coverage": {},
    "verify_project_effect": {"project": "saot"},
    "check_updates": {},
    "check_upstream_updates": {"name": "agent-e-storage"},
    "agent_skills": {"agent": "dsh", "limit": 5},
    "diagnose": {},
    "scan_path": {"path": str(hub.HUB_DIR / "docs")},
    "mcp_list": {},
    "mount_strategies": {},
    "context_budget": {},
    "agent_probe": {"root": str(hub.HOME / ".dsh")},
    "git_status": {},
}

# git 只读子命令（允许出现在只读工具调用期间）
READONLY_GIT = {"status", "rev-parse", "remote", "log", "rev-list", "config", "--version"}
FORBIDDEN_GIT = {"push", "commit", "add", "pull", "fetch", "checkout", "reset", "clean"}


def _sha(p: Path) -> str:
    try:
        return hashlib.sha256(p.read_bytes()).hexdigest()
    except OSError:
        return ""


def _snapshot():
    """中心库、catalog.json、catalog 备份目录、git 状态、git HEAD 的快照。"""
    central = hub.central_skills_dir()
    skills = {}
    if central.is_dir():
        for e in sorted(central.iterdir()):
            if e.name == ".git":
                # git 自身只读命令（status/rev-parse）可能刷新 .git/index 的 mtime；
                # git 状态单独用 git_head / git_dirty 校验。
                continue
            try:
                st = e.stat()
                skills[e.name] = (st.st_mtime_ns, st.st_size if e.is_file() else 0)
            except OSError:
                skills[e.name] = None
    cat_file = hub.HUB_DIR / "catalog.json"
    backup_dir = catalog.CATALOG_BACKUP_DIR
    backups = sorted(p.name for p in backup_dir.iterdir()) if backup_dir.is_dir() else []
    git_head = ""
    if (central / ".git").is_dir():
        rc, out, _ = hub.git_run(["rev-parse", "HEAD"])
        git_head = out if rc == 0 else ""
    return {
        "skills": skills,
        "catalog": (cat_file.stat().st_mtime_ns if cat_file.is_file() else 0, _sha(cat_file)),
        "backups": backups,
        "git_head": git_head,
        "git_dirty": sorted(hub._git_dirty_paths()) if (central / ".git").is_dir() else [],
    }


class TestReadonlyAudit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.before = _snapshot()
        cls.git_calls = []
        real_run = hub.subprocess.run

        def spy(*args, **kwargs):
            cmd = args[0] if args else kwargs.get("args")
            if isinstance(cmd, (list, tuple)) and cmd and str(cmd[0]).lower().endswith("git"):
                cls.git_calls.append(list(cmd[1:]))
            return real_run(*args, **kwargs)

        cls._patch = mock.patch.object(hub.subprocess, "run", side_effect=spy)
        cls._patch.start()
        cls.results = {}
        for name, args in READONLY_CALLS.items():
            fn = mcp_server.HANDLERS[name]
            cls.results[name] = fn(args)
        cls._patch.stop()
        cls.after = _snapshot()

    def test_all_readonly_tools_covered(self):
        """READONLY_CALLS 要覆盖所有 readOnlyHint 工具，防止漏审"""
        ro = {t["name"] for t in mcp_server.TOOLS
              if t.get("annotations", {}).get("readOnlyHint")}
        missing = ro - set(READONLY_CALLS)
        self.assertEqual(missing, set(), f"这些只读工具没被审计: {sorted(missing)}")

    def test_no_file_changes(self):
        self.assertEqual(self.before["skills"], self.after["skills"], "只读工具改动了中心库目录")
        self.assertEqual(self.before["catalog"], self.after["catalog"], "只读工具改动了 catalog.json")
        self.assertEqual(self.before["backups"], self.after["backups"], "只读工具生成了 catalog 备份")
        self.assertEqual(self.before["git_head"], self.after["git_head"], "只读工具改动了 git HEAD")
        self.assertEqual(self.before["git_dirty"], self.after["git_dirty"], "只读工具改动了工作区状态")

    def test_no_git_writes(self):
        bad = []
        for call in self.git_calls:
            sub = next((c for c in call if not c.startswith("-")), "")
            if sub in FORBIDDEN_GIT:
                bad.append(call)
            elif sub and sub not in READONLY_GIT and sub not in ("status",):
                # 其它未知子命令也记下来，避免漏掉写操作
                bad.append(call)
        self.assertEqual(bad, [], f"只读工具触发了 git 写/未知子命令: {bad}")

    def test_no_network(self):
        """只读工具调用链里不应出现 socket / urllib 连接"""
        import socket
        with mock.patch.object(socket, "create_connection", side_effect=AssertionError("network!")):
            for name in ("list_skills", "search_skills", "list_projects",
                         "list_catalog_backups", "hub_overview"):
                r = mcp_server.HANDLERS[name](READONLY_CALLS[name])
                self.assertNotIn("error", r if isinstance(r, dict) else {})

    def test_readonly_tools_not_in_write_set(self):
        for name in READONLY_CALLS:
            self.assertNotIn(name, mcp_server.MCP_WRITE_TOOLS, f"{name} 不应在写工具集合")


if __name__ == "__main__":
    unittest.main(verbosity=2)
