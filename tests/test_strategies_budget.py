# -*- coding: utf-8 -*-
"""挂载策略适配器 / 全局分层 / 预算审计 / 校验增强 的回归测试。

覆盖：
- per_skill_junction 计划与执行（只删链接、dry-run 不动盘、中心库不受影响）
- copy_mount：act_skill_set_agent 修复（补副本 / 链接换实体 / 受管副本移备份 / 自定义目录保留）
- Antigravity skills.json 读写、include_only、备份与回滚
- deny 型方言（Codex TOML / Claude / Copilot / OpenCode）计划与解析
- whole_dir_link 口径（dir-link）、切换为逐技能 junction、回滚
- 上下文预算估算（技能 / 插件 / 阈值 / simulate）
- validate_skill：BOM、description > 200、冗余多语言字段、名称不一致汇总
- profiles：Core Global Profile 排除 project-only、默认 dry-run、项目导出计划
"""
import json
import shutil
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import budget  # noqa: E402
import catalog  # noqa: E402
import check_agent_loading  # noqa: E402
import hub  # noqa: E402
import mount_strategies as ms  # noqa: E402
import profiles  # noqa: E402


def _mk_skill(central: Path, name: str, desc: str = "demo skill for tests", extra_fm: str = "") -> Path:
    d = central / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: {desc}\n{extra_fm}---\n\n# {name}\nbody\n",
        encoding="utf-8")
    return d


def _is_link_kind(kind, expected):
    # POSIX 上没有 junction：symlink 就是链接挂载的等价形态（CI 在 Linux 上跑）
    return kind == expected or (expected == "junction" and kind == "symlink")


class _Base(unittest.TestCase):
    """临时中心库 + 临时备份/临时目录。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="sm-strat-"))
        self.central = self.tmp / "central"
        self.central.mkdir()
        self.backup = self.tmp / "backup"
        self._orig = (hub.central_skills_dir, hub.BACKUP_DIR, hub.TMP_DIR,
                      hub.discover_agents, hub.load_agents_cfg, hub.AGENTS_CFG)
        hub.central_skills_dir = lambda: self.central
        hub.BACKUP_DIR = self.backup
        hub.TMP_DIR = self.tmp / "hubtmp"
        hub.TMP_DIR.mkdir(parents=True, exist_ok=True)
        # agents.json 指向临时目录，测试里 save_agents_cfg 绝不能写进真实仓库配置
        hub.AGENTS_CFG = self.tmp / "agents.json"
        hub.load_agents_cfg = lambda: {"enabled": None}
        catalog._dir_index_cache.clear()
        catalog._fm_cache.clear()
        catalog._body_cache.clear()

    def tearDown(self):
        (hub.central_skills_dir, hub.BACKUP_DIR, hub.TMP_DIR,
         hub.discover_agents, hub.load_agents_cfg, hub.AGENTS_CFG) = self._orig
        catalog._dir_index_cache.clear()
        catalog._fm_cache.clear()
        catalog._body_cache.clear()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def agent(self, aid="fake-agent", skills_dir=None, root=None):
        sd = skills_dir if skills_dir is not None else (self.tmp / f"{aid}-skills")
        sd.mkdir(parents=True, exist_ok=True)
        return {"id": aid, "label": aid, "root": str(root or (self.tmp / aid)),
                "skills_dir": str(sd), "mcp_files": [], "plugins_dir": None,
                "aux_skill_dirs": [], "skill_configs": [], "shared_skill_dirs": []}


class TestPerSkillJunction(_Base):
    def test_plan_and_apply_links_only(self):
        _mk_skill(self.central, "skill-a")
        _mk_skill(self.central, "skill-b")
        _mk_skill(self.central, "skill-c")
        a = self.agent()
        sd = Path(a["skills_dir"])
        # 先放一个实体目录（模拟用户自己的技能）：不该被删
        (sd / "my-own").mkdir()
        (sd / "my-own" / "SKILL.md").write_text("---\nname: my-own\ndescription: mine\n---\n", encoding="utf-8")
        hub.make_junction(sd / "skill-c", self.central / "skill-c")

        plan = ms.plan_for_agent(a, ["skill-a", "skill-b"])
        self.assertEqual(plan["strategy"], "per_skill_junction")
        kinds = sorted(o["op"] for o in plan["ops"])
        self.assertEqual(kinds.count("link"), 2)
        self.assertEqual(kinds.count("unlink"), 1)          # skill-c 不在 desired → 摘链接
        self.assertTrue(plan["requires_confirm"])
        self.assertTrue(any("my-own" in n for n in plan["notes"]))  # 实体目录保留

        # dry-run 不动盘
        r = ms.apply_plan(a, plan, dry_run=True)
        self.assertTrue(r["dry_run"])
        self.assertFalse(os_lexists(sd / "skill-a"))
        self.assertTrue(os_lexists(sd / "skill-c"))

        # 真正执行：只删链接本身，不碰实体目录和中心库
        r = ms.apply_plan(a, plan, dry_run=False, confirm=True)
        self.assertTrue(r["ok"], r)
        self.assertTrue(_is_link_kind(hub.link_kind(sd / "skill-a")[0], "junction"))
        self.assertTrue(_is_link_kind(hub.link_kind(sd / "skill-b")[0], "junction"))
        self.assertFalse(os_lexists(sd / "skill-c"))
        self.assertTrue((sd / "my-own" / "SKILL.md").is_file())
        # 中心库完好
        self.assertTrue((self.central / "skill-c" / "SKILL.md").is_file())
        # 移除的链接记录了回滚信息
        rec = Path(r["backup_dir"]) / f"mount_{a['id']}.json"
        self.assertTrue(rec.is_file())
        rb = ms.rollback_mount(a["id"], r["backup_dir"])
        self.assertTrue(rb["ok"])
        self.assertTrue(_is_link_kind(hub.link_kind(sd / "skill-c")[0], "junction"))

    def test_unknown_skill_not_linked(self):
        _mk_skill(self.central, "skill-a")
        a = self.agent()
        plan = ms.plan_for_agent(a, ["skill-a", "no-such-skill"])
        self.assertEqual(plan["unknown"], ["no-such-skill"])
        self.assertEqual([o["name"] for o in plan["ops"]], ["skill-a"])


class TestCopyMount(_Base):
    def test_act_skill_set_agent_copy_agent(self):
        _mk_skill(self.central, "skill-a")
        _mk_skill(self.central, "skill-b")
        a = self.agent(aid="fake-copy")
        sd = Path(a["skills_dir"])
        # 自定义实体目录（不在中心库）应保留
        (sd / "custom").mkdir()
        (sd / "custom" / "SKILL.md").write_text("---\nname: custom\ndescription: custom\n---\n", encoding="utf-8")
        hub.discover_agents = lambda: [a]

        with mock.patch.object(hub, "COPY_MOUNT_AGENTS", {"fake-copy"}):
            ok, msg = hub.act_skill_set_agent({"agent": "fake-copy", "names": ["skill-a"]})
            self.assertTrue(ok, msg)
            # 复制而不是 junction
            self.assertEqual(hub.link_kind(sd / "skill-a")[0], "copy")
            self.assertFalse(_is_link_kind(hub.link_kind(sd / "skill-a")[0], "junction"))
            self.assertIn("新增 1", msg)

            # 换成 skill-b：skill-a 是受管副本 → 移到备份；custom 保留
            ok, msg = hub.act_skill_set_agent({"agent": "fake-copy", "names": ["skill-b"]})
            self.assertTrue(ok, msg)
            self.assertFalse(os_lexists(sd / "skill-a"))
            self.assertEqual(hub.link_kind(sd / "skill-b")[0], "copy")
            self.assertTrue((sd / "custom" / "SKILL.md").is_file())
            baks = list(self.backup.glob("*/fake-copy__skill-a"))
            self.assertTrue(baks, "受管副本应移到 backup/<ts>/ 可回滚")

            # 已有 junction 的 copy agent：换成实体副本
            hub.make_junction(sd / "skill-a", self.central / "skill-a")
            ok, msg = hub.act_skill_set_agent({"agent": "fake-copy", "names": ["skill-a", "skill-b"]})
            self.assertTrue(ok, msg)
            self.assertEqual(hub.link_kind(sd / "skill-a")[0], "copy")
            self.assertIn("链接换实体 1", msg)

    def test_copy_plan_lists_ops(self):
        _mk_skill(self.central, "skill-a")
        _mk_skill(self.central, "skill-b")
        a = self.agent(aid="fake-copy")
        sd = Path(a["skills_dir"])
        hub.make_copy(self.central / "skill-a", sd / "skill-a")
        with mock.patch.object(hub, "COPY_MOUNT_AGENTS", {"fake-copy"}):
            plan = ms.plan_for_agent(a, ["skill-a", "skill-b"])
        self.assertEqual(plan["strategy"], "copy_mount")
        ops = sorted(o["op"] for o in plan["ops"])
        self.assertIn("copy_add", ops)
        self.assertTrue(plan["requires_confirm"])


class TestAntigravityManifest(_Base):
    def _antigravity(self):
        home = self.tmp / "home"
        root = home / ".gemini" / "antigravity"
        sd = root / "skills"
        sd.mkdir(parents=True)
        cfgdir = home / ".gemini" / "config"
        cfgdir.mkdir(parents=True)
        # 整目录 junction 指向中心库
        hub.make_junction(sd, self.central) if not sd.exists() else None
        return home, root, sd, cfgdir

    def test_read_write_and_rollback(self):
        _mk_skill(self.central, "skill-a")
        _mk_skill(self.central, "skill-b")
        _mk_skill(self.central, "skill-c")
        home, root, sd, cfgdir = self._antigravity()
        if not sd.is_symlink() and hub.link_kind(sd)[0] == "copy":
            # sd 先被 mkdir 建出来了：换成 junction
            shutil.rmtree(sd)
            hub.make_junction(sd, self.central)
        mf = cfgdir / "skills.json"
        original = {"entries": [{"path": str(sd)}]}
        mf.write_text(json.dumps(original, indent=2), encoding="utf-8")
        a = {"id": "antigravity", "label": "Antigravity", "root": str(root),
             "skills_dir": str(sd), "mcp_files": [], "plugins_dir": None,
             "aux_skill_dirs": [], "skill_configs": [str(mf)], "shared_skill_dirs": []}

        # 辅助自动扫描目录（如 ~/.gemini/config/skills）里的非目标技能 → 顶层 exclude
        aux = cfgdir / "skills"
        aux.mkdir()
        (aux / "aux-extra").mkdir()
        (aux / "aux-extra" / "SKILL.md").write_text(
            "---\nname: aux-extra\ndescription: aux skill\n---\n", encoding="utf-8")
        a["aux_skill_dirs"] = [str(aux)]

        self.assertEqual(ms.detect_strategy(a), "whole_dir_link")
        self.assertEqual(ms.read_filter_state(a)["include_only"], [])

        plan = ms.plan_for_agent(a, ["skill-a", "skill-c"])
        self.assertEqual(plan["strategy"], "whole_dir_link")
        self.assertEqual(len(plan["ops"]), 1)
        op = plan["ops"][0]
        self.assertEqual(op["op"], "write_manifest")
        self.assertEqual(op["after"]["entries"][0]["include_only"], ["skill-a", "skill-c"])
        self.assertEqual(op["after"]["exclude"], ["aux-extra"])
        self.assertFalse(plan["requires_confirm"])     # 配置过滤不需要拆链

        # dry-run：文件不动
        ms.apply_plan(a, plan, dry_run=True)
        self.assertEqual(json.loads(mf.read_text(encoding="utf-8")), original)

        # 执行：写入 include_only + 备份原文件
        r = ms.apply_plan(a, plan, dry_run=False, confirm=True)
        self.assertTrue(r["ok"], r)
        written = json.loads(mf.read_text(encoding="utf-8"))
        self.assertEqual(written["entries"][0]["include_only"], ["skill-a", "skill-c"])
        fs = ms.read_filter_state(a)
        self.assertEqual(sorted(fs["include_only"]), ["skill-a", "skill-c"])
        eff = ms.effective_visible(a)
        self.assertEqual(sorted(eff["names"]), ["skill-a", "skill-c"])
        bak = Path(r["results"][0]["backup"])
        self.assertTrue(bak.is_file())
        self.assertEqual(json.loads(bak.read_text(encoding="utf-8")), original)

        # 回滚：hub.act_restore_backup 恢复原清单
        bid = bak.parent.name
        ok, msg = hub.act_restore_backup({"id": bid})
        self.assertTrue(ok, msg)
        self.assertEqual(json.loads(mf.read_text(encoding="utf-8")), original)

    def test_exclude_drops_names_back_in_desired(self):
        # 曾因辅助目录写进顶层 exclude 的技能，重新回到 desired 后必须从 exclude 移除
        _mk_skill(self.central, "skill-a")
        _mk_skill(self.central, "skill-b")
        home, root, sd, cfgdir = self._antigravity()
        if not sd.is_symlink() and hub.link_kind(sd)[0] == "copy":
            shutil.rmtree(sd)
            hub.make_junction(sd, self.central)
        mf = cfgdir / "skills.json"
        mf.write_text(json.dumps({
            "entries": [{"path": str(sd), "include_only": ["skill-a"]}],
            "exclude": ["skill-a", "skill-b"],
        }, indent=2), encoding="utf-8")
        a = {"id": "antigravity", "label": "Antigravity", "root": str(root),
             "skills_dir": str(sd), "plugins_dir": None,
             "aux_skill_dirs": [], "skill_configs": [str(mf)], "shared_skill_dirs": []}
        plan = ms.plan_for_agent(a, ["skill-a"])
        op = [o for o in plan["ops"] if o["op"] == "write_manifest"][0]
        self.assertEqual(op["after"]["entries"][0]["include_only"], ["skill-a"])
        self.assertEqual(op["after"]["exclude"], ["skill-b"])


class TestBatchMount(_Base):
    """批量挂载 / 取消挂载：只动链接或原生过滤，绝不删中心库与实体目录。"""

    def _setup_agents(self):
        for n in ("alpha", "beta"):
            _mk_skill(self.central, n)
        a1 = self.agent(aid="agent-one")
        a2 = self.agent(aid="agent-two")
        root_c = self.tmp / "ag" / "antigravity-root"
        root_c.mkdir(parents=True, exist_ok=True)
        mp = ms.manifest_path({"id": "antigravity", "root": str(root_c / "antigravity")})
        mp.parent.mkdir(parents=True, exist_ok=True)
        sd_w = self.tmp / "ag" / "skills"
        hub.make_junction(sd_w, self.central)
        ag_ant = {"id": "antigravity", "label": "Antigravity", "root": str(root_c / "antigravity"),
                  "skills_dir": str(sd_w), "mcp_files": [], "plugins_dir": None,
                  "aux_skill_dirs": [], "skill_configs": [], "shared_skill_dirs": []}
        # antigravity 的 manifest_path 是 root.parent / config / skills.json
        ag_ant["root"] = str(self.tmp / "ag" / "antigravity")
        mp = ms.manifest_path(ag_ant)
        mp.parent.mkdir(parents=True, exist_ok=True)
        mp.write_text(json.dumps({"entries": [{"path": str(self.central), "include_only": ["beta"]}]}), encoding="utf-8")
        ags = [a1, a2, ag_ant]
        hub.discover_agents = lambda: ags
        hub.load_agents_cfg = lambda: {"enabled": ["agent-one", "antigravity"]}
        return a1, a2, ag_ant

    def test_mount_to_enabled_only_and_skip_existing(self):
        a1, a2, ag = self._setup_agents()
        hub.make_junction(Path(a1["skills_dir"]) / "alpha", self.central / "alpha")
        ok, msg = hub.act_skill_batch_mount({"name": "alpha", "mount": True, "agent_ids": "enabled"})
        self.assertTrue(ok, msg)
        # agent-one 本来就有 alpha → 跳过；antigravity 生效集合加上 alpha
        self.assertTrue(os_lexists(Path(a1["skills_dir"]) / "alpha"))
        fs = ms.read_filter_state(ag)
        self.assertEqual(fs["include_only"], ["alpha", "beta"])
        # 未启用的 agent-two 不被挂载
        self.assertFalse(os_lexists(Path(a2["skills_dir"]) / "alpha"))
        # 中心库不动
        self.assertTrue((self.central / "alpha" / "SKILL.md").is_file())

    def test_unmount_specific_agents_keeps_central_and_copies(self):
        a1, a2, ag = self._setup_agents()
        hub.make_junction(Path(a1["skills_dir"]) / "alpha", self.central / "alpha")
        hub.make_junction(Path(a2["skills_dir"]) / "alpha", self.central / "alpha")
        # agent-two 额外放一个本地实体目录 gamma
        (Path(a2["skills_dir"]) / "gamma").mkdir()
        (Path(a2["skills_dir"]) / "gamma" / "SKILL.md").write_text("---\nname: gamma\n---\n", encoding="utf-8")

        # 只对 agent-one 取消挂载
        ok, msg = hub.act_skill_batch_mount({"name": "alpha", "mount": False, "agent_ids": ["agent-one"]})
        self.assertTrue(ok, msg)
        self.assertFalse(os_lexists(Path(a1["skills_dir"]) / "alpha"))
        self.assertTrue(os_lexists(Path(a2["skills_dir"]) / "alpha"))  # agent-two 没被动
        self.assertTrue((self.central / "alpha" / "SKILL.md").is_file())      # 中心库源文件原封不动！

        # 全部取消挂载：agent-one 无、agent-two 摘链接、antigravity 从 include_only 去掉
        ok2, msg2 = hub.act_skill_batch_mount({"name": "alpha", "mount": False, "agent_ids": "all"})
        self.assertTrue(ok2, msg2)
        self.assertFalse(os_lexists(Path(a2["skills_dir"]) / "alpha"))
        fs = ms.read_filter_state(ag)
        self.assertNotIn("alpha", fs["include_only"])
        self.assertIn("beta", fs["include_only"])
        self.assertTrue((self.central / "alpha" / "SKILL.md").is_file())

    def test_unmount_never_deletes_local_entity_dir(self):
        a1, a2, ag = self._setup_agents()
        custom = Path(a1["skills_dir"]) / "alpha"
        custom.mkdir(parents=True, exist_ok=True)
        (custom / "SKILL.md").write_text("---\nname: alpha\n---\nmy local copy\n", encoding="utf-8")
        ok, msg = hub.act_skill_batch_mount({"name": "alpha", "mount": False, "agent_ids": ["agent-one"]})
        self.assertIn("实体目录", msg)
        self.assertTrue((custom / "SKILL.md").is_file())   # 实体副本完好无损
        self.assertTrue((self.central / "alpha").is_dir())


class TestAntigravityExclude(_Base):
    """Antigravity 逐技能 junction + 顶层 exclude 联动（~/.agents/skills 共享目录泄漏防护）。"""

    def _setup(self):
        for n in ("skill-a", "skill-b", "skill-c"):
            _mk_skill(self.central, n)
        root = self.tmp / "home" / ".gemini" / "antigravity"
        sd = root / "skills"
        sd.mkdir(parents=True)
        hub.make_junction(sd / "skill-a", self.central / "skill-a")
        a = {"id": "antigravity", "label": "Antigravity", "root": str(root),
             "skills_dir": str(sd), "mcp_files": [], "plugins_dir": None,
             "aux_skill_dirs": [], "skill_configs": [], "shared_skill_dirs": []}
        mp = ms.manifest_path(a)
        mp.parent.mkdir(parents=True, exist_ok=True)
        mp.write_text(json.dumps({"entries": [{"path": str(sd)}]}, indent=2), encoding="utf-8")
        hub.discover_agents = lambda: [a]
        hub.load_agents_cfg = lambda: {"enabled": ["antigravity"]}
        return a, sd, mp

    def test_batch_unmount_uses_and_mount_lifts_top_exclude(self):
        a, sd, mp = self._setup()
        ok, msg = hub.act_skill_batch_mount({"name": "skill-b", "mount": False, "agent_ids": ["antigravity"]})
        self.assertTrue(ok, msg)
        data = json.loads(mp.read_text(encoding="utf-8"))
        self.assertIn("skill-b", data["exclude"])
        self.assertNotIn("skill-a", data["exclude"])
        self.assertFalse(os_lexists(sd / "skill-b"))
        self.assertTrue((self.central / "skill-b" / "SKILL.md").is_file())   # 中心库不动

        ok, msg = hub.act_skill_batch_mount({"name": "skill-b", "mount": True, "agent_ids": ["antigravity"]})
        self.assertTrue(ok, msg)
        self.assertTrue(_is_link_kind(hub.link_kind(sd / "skill-b")[0], "junction"))
        data = json.loads(mp.read_text(encoding="utf-8"))
        self.assertNotIn("skill-b", data.get("exclude") or [])

    def test_set_agent_syncs_exclude_for_all_unselected(self):
        a, sd, mp = self._setup()
        ok, msg = hub.act_skill_set_agent({"agent": "antigravity", "names": ["skill-a"]})
        self.assertTrue(ok, msg)
        data = json.loads(mp.read_text(encoding="utf-8"))
        self.assertEqual(sorted(data.get("exclude") or []), ["skill-b", "skill-c"])
        self.assertTrue(_is_link_kind(hub.link_kind(sd / "skill-a")[0], "junction"))

        ok, msg = hub.act_skill_set_agent({"agent": "antigravity", "names": ["skill-a", "skill-b"]})
        self.assertTrue(ok, msg)
        data = json.loads(mp.read_text(encoding="utf-8"))
        self.assertEqual(sorted(data.get("exclude") or []), ["skill-c"])
        self.assertTrue(_is_link_kind(hub.link_kind(sd / "skill-b")[0], "junction"))

    def test_plan_uses_junction_not_copy_and_writes_exclude(self):
        a, sd, mp = self._setup()
        plan = ms.plan_for_agent(a, ["skill-a", "skill-b"])
        self.assertEqual(plan["strategy"], "per_skill_junction")
        kinds = [o["op"] for o in plan["ops"]]
        self.assertNotIn("replace_link_with_copy", kinds)
        self.assertNotIn("copy_add", kinds)
        self.assertIn("link", kinds)
        self.assertIn("write_manifest", kinds)
        r = ms.apply_plan(a, plan, dry_run=False, confirm=True)
        self.assertTrue(r.get("ok"), r)
        self.assertTrue(_is_link_kind(hub.link_kind(sd / "skill-b")[0], "junction"))
        data = json.loads(mp.read_text(encoding="utf-8"))
        self.assertEqual(sorted(data.get("exclude") or []), ["skill-c"])


class TestWholeLinkSetAgent(_Base):
    """整目录直连中心库的 Agent（Antigravity / Claude）：通过原生过滤逐个调整，不动中心库。"""

    def _whole_agent(self, aid):
        cen = self.central
        for n in ("skill-a", "skill-b", "skill-c"):
            _mk_skill(cen, n)
        sd = self.tmp / f"{aid}-skills"
        hub.make_junction(sd, cen)
        root = self.tmp / aid / f"{aid}-root"
        root.mkdir(parents=True, exist_ok=True)
        a = {"id": aid, "label": aid, "root": str(root), "skills_dir": str(sd),
             "mcp_files": [], "plugins_dir": None, "aux_skill_dirs": [],
             "skill_configs": [], "shared_skill_dirs": []}
        if aid == "claude":
            (root / "settings.json").write_text(json.dumps(
                {"skillOverrides": {"skill-a": "off"}}), encoding="utf-8")
            a["skill_configs"] = [str(root / "settings.json")]
        hub.discover_agents = lambda: [a]
        return a, sd

    def test_antigravity_whole_link_per_skill_filter(self):
        a, sd = self._whole_agent("antigravity")
        mp = ms.manifest_path(a)
        mp.parent.mkdir(parents=True, exist_ok=True)
        mp.write_text(json.dumps({
            "entries": [{"path": str(self.central), "include_only": ["skill-a", "skill-b"]}]
        }), encoding="utf-8")
        # Antigravity 的 manifest_path 若优先取 config 目录注册路径，这里直接验证执行结果
        ok, msg = hub.act_skill_set_agent({"agent": "antigravity", "names": ["skill-a"]})
        self.assertTrue(ok, msg)
        data = json.loads(mp.read_text(encoding="utf-8"))
        inc = next(e for e in data["entries"] if e.get("path") == str(self.central))["include_only"]
        self.assertEqual(inc, ["skill-a"])
        # 中心库 3 个技能目录完好、目录链接仍是链接
        self.assertTrue(hub._is_link(sd))
        for n in ("skill-a", "skill-b", "skill-c"):
            self.assertTrue((self.central / n / "SKILL.md").is_file())

    def test_claude_whole_link_filter_can_reenable(self):
        a, sd = self._whole_agent("claude")
        ok, msg = hub.act_skill_set_agent({"agent": "claude", "names": ["skill-a"]})
        self.assertTrue(ok, msg)
        ov = json.loads((Path(a["root"]) / "settings.json").read_text(encoding="utf-8"))["skillOverrides"]
        self.assertNotIn("skill-a", ov)          # 重新勾选后旧的 off 被清掉
        self.assertEqual(ov.get("skill-b"), "off")
        self.assertEqual(ov.get("skill-c"), "off")
        # 再勾选 skill-b
        ok2, _ = hub.act_skill_set_agent({"agent": "claude", "names": ["skill-a", "skill-b"]})
        self.assertTrue(ok2)
        ov2 = json.loads((Path(a["root"]) / "settings.json").read_text(encoding="utf-8"))["skillOverrides"]
        self.assertEqual(ov2, {"skill-c": "off"})
        self.assertTrue(hub._is_link(sd))

    def test_opencode_and_copilot_deny_reenable(self):
        for d, key in (("copilot_settings", "disabledSkills"), ("opencode_json", "skill")):
            a = self.agent(aid="x-" + d)
            Path(a["root"]).mkdir(parents=True, exist_ok=True)
            with mock.patch.object(ms, "dialect_for", return_value=d), \
                 mock.patch.object(ms, "config_path", return_value=Path(a["root"]) / ("f.json")):
                cp = Path(a["root"]) / "f.json"
                cp.write_text("{}", encoding="utf-8")
                op = ms._filter_plan_deny(a, ["skill-a"], ["skill-a", "skill-b"])
                if key == "disabledSkills":
                    self.assertEqual(op["after"]["disabledSkills"], ["skill-b"])
                else:
                    self.assertEqual(op["after"]["permission"]["skill"],
                                     {"*": "allow", "skill-b": "deny"})


class TestDenyDialects(_Base):
    def test_codex_toml_managed_block(self):
        _mk_skill(self.central, "skill-a")
        _mk_skill(self.central, "skill-b")
        root = self.tmp / "codex-home"
        root.mkdir()
        cfg = root / "config.toml"
        cfg.write_text('model = "gpt-5"\n\n[mcp_servers.foo]\ncommand = "echo"\n', encoding="utf-8")
        a = {"id": "codex", "label": "Codex", "root": str(root), "skills_dir": None,
             "mcp_files": [], "plugins_dir": None, "aux_skill_dirs": [],
             "skill_configs": [str(cfg)], "shared_skill_dirs": []}
        plan = ms.plan_for_agent(a, ["skill-a"])
        # 没有 skills_dir → strategy none；这里直接验证方言写配置逻辑
        op = ms._filter_plan_deny(a, ["skill-a"], ["skill-a", "skill-b"])
        text = op["after_text"]
        parsed = tomllib.loads(text)
        self.assertEqual(parsed["model"], "gpt-5")
        disabled = [c["name"] for c in parsed["skills"]["config"] if c.get("enabled") is False]
        self.assertEqual(disabled, ["skill-b"])
        # 幂等：再写一次不会重复堆叠
        text2 = ms._codex_toml_with_disabled(text, ["skill-b"])
        self.assertEqual(text2, text)
        # 清空受管块
        text3 = ms._codex_toml_with_disabled(text, [])
        self.assertNotIn("skills-manager managed", text3)
        self.assertIn('model = "gpt-5"', text3)
        # 写盘 + 读回过滤状态
        r = ms.apply_plan(a, {"agent": "codex", "ops": [op], "requires_confirm": False},
                          dry_run=False, confirm=True)
        self.assertTrue(r["ok"], r)
        self.assertEqual(ms.read_filter_state(a)["exclude"], ["skill-b"])

    def test_json_deny_dialects(self):
        _mk_skill(self.central, "skill-a")
        _mk_skill(self.central, "skill-b")
        for aid, fname, check in (
            ("claude", "settings.json", lambda d: d["skillOverrides"]["skill-b"] == "off"),
            ("copilot", "settings.json", lambda d: d["disabledSkills"] == ["skill-b"]),
            ("opencode", "opencode.json", lambda d: d["permission"]["skill"]["skill-b"] == "deny"),
        ):
            with self.subTest(agent=aid):
                root = self.tmp / f"{aid}-home"
                root.mkdir()
                (root / fname).write_text(json.dumps({"keep": 1}), encoding="utf-8")
                a = {"id": aid, "label": aid, "root": str(root), "skills_dir": None,
                     "mcp_files": [], "plugins_dir": None, "aux_skill_dirs": [],
                     "skill_configs": [], "shared_skill_dirs": []}
                op = ms._filter_plan_deny(a, ["skill-a"], ["skill-a", "skill-b"])
                self.assertTrue(check(op["after"]))
                self.assertEqual(op["after"]["keep"], 1)     # 其它键保留
                r = ms.apply_plan(a, {"agent": aid, "ops": [op], "requires_confirm": False},
                                  dry_run=False, confirm=True)
                self.assertTrue(r["ok"], r)
                self.assertIn("skill-b", ms.read_filter_state(a)["exclude"])

    def test_claude_whole_dir_plan_idempotent(self):
        # 整目录链接 + 原生过滤：配置已是最新时计划应为空，不重复生成 write_config
        _mk_skill(self.central, "skill-a")
        _mk_skill(self.central, "skill-b")
        sd = self.tmp / "claude-skills"
        hub.make_junction(sd, self.central)
        root = self.tmp / "claude-home"
        root.mkdir()
        cfg = root / "settings.json"
        cfg.write_text(json.dumps({"skillOverrides": {"skill-b": "off"}}), encoding="utf-8")
        a = {"id": "claude", "label": "Claude Code", "root": str(root), "skills_dir": str(sd),
             "mcp_files": [], "plugins_dir": None, "aux_skill_dirs": [],
             "skill_configs": [str(cfg)], "shared_skill_dirs": []}
        p1 = ms.plan_for_agent(a, ["skill-a"])
        self.assertEqual(p1["strategy"], "whole_dir_link")
        self.assertFalse(any(o["op"] == "write_config" for o in p1["ops"]))
        _mk_skill(self.central, "skill-c")
        p2 = ms.plan_for_agent(a, ["skill-a"])
        self.assertTrue(any(o["op"] == "write_config" for o in p2["ops"]))


class TestWholeDirLink(_Base):
    def test_dir_link_counts_and_switch(self):
        _mk_skill(self.central, "skill-a")
        _mk_skill(self.central, "skill-b")
        sd = self.tmp / "cursor-skills"
        hub.make_junction(sd, self.central)
        a = {"id": "cursor", "label": "Cursor", "root": str(self.tmp / "cursor"),
             "skills_dir": str(sd), "mcp_files": [], "plugins_dir": None,
             "aux_skill_dirs": [], "skill_configs": [], "shared_skill_dirs": []}
        hub.discover_agents = lambda: [a]

        self.assertEqual(ms.detect_strategy(a), "whole_dir_link")
        vis = ms.list_visible(a)
        self.assertEqual(vis["kinds"], {"dir-link": 2})
        self.assertTrue(vis["whole_dir_linked"])

        # check_agent_loading 复用 dir-link 口径，不再误报成 copy
        row = check_agent_loading.inspect("cursor")
        self.assertEqual(row["link_kinds"], {"dir-link": 2})
        self.assertEqual(row["strategy"], "whole_dir_link")
        self.assertFalse(row["profile_enforceable"])    # 无原生过滤 → 需切换

        plan = ms.plan_for_agent(a, ["skill-a"])
        self.assertTrue(plan["requires_confirm"])
        ops = [o["op"] for o in plan["ops"]]
        self.assertEqual(ops[0], "unlink_whole_dir")
        self.assertIn("mkdir", ops)
        self.assertEqual(ops.count("link"), 1)

        # dry-run 不动盘
        ms.apply_plan(a, plan, dry_run=True)
        self.assertTrue(ms.is_whole_dir_linked(a))

        # 没有 confirm 拒绝执行
        r = ms.apply_plan(a, plan, dry_run=False, confirm=False)
        self.assertFalse(r["ok"])
        self.assertTrue(ms.is_whole_dir_linked(a))

        # confirm 执行：换成真实目录 + 逐技能 junction；中心库完好
        r = ms.apply_plan(a, plan, dry_run=False, confirm=True)
        self.assertTrue(r["ok"], r)
        self.assertFalse(ms.is_whole_dir_linked(a))
        self.assertFalse(hub._is_link(sd))
        self.assertTrue(_is_link_kind(hub.link_kind(sd / "skill-a")[0], "junction"))
        self.assertFalse(os_lexists(sd / "skill-b"))
        self.assertTrue((self.central / "skill-b" / "SKILL.md").is_file())
        self.assertEqual(ms.detect_strategy(a), "per_skill_junction")

        # 回滚恢复整目录 junction
        rb = ms.rollback_mount("cursor", r["backup_dir"])
        self.assertTrue(rb["ok"], rb)
        self.assertTrue(ms.is_whole_dir_linked(a))


class TestBudget(_Base):
    def _setup_skills(self):
        _mk_skill(self.central, "skill-a", "short description for budget test")
        _mk_skill(self.central, "skill-b", "x" * 260 + " long description")
        _mk_skill(self.central, "skill-c", "has extra lang fields",
                  extra_fm="description_zh: 中文描述\n")
        a = self.agent(aid="fake-agent")
        sd = Path(a["skills_dir"])
        hub.make_junction(sd / "skill-a", self.central / "skill-a")
        hub.make_junction(sd / "skill-b", self.central / "skill-b")
        hub.make_junction(sd / "skill-c", self.central / "skill-c")
        hub.discover_agents = lambda: [a]
        return a

    def test_audit_and_simulate(self):
        a = self._setup_skills()
        r = budget.audit(agent="fake-agent")
        row = r["agents"][0]
        self.assertEqual(row["visible_count"], 3)
        self.assertGreater(row["skills"]["hi"], row["skills"]["lo"])
        self.assertGreater(row["skills"]["lo"], 0)
        self.assertNotIn("mcp", row)
        self.assertEqual(row["skills"]["long_desc_count"], 1)
        self.assertIn("skill-c", row["skills"]["redundant_fields"])
        self.assertEqual(row["level"], "ok")           # 3 个技能远低于 15k
        # 低阈值 → 级别上升
        r2 = budget.audit(agent="fake-agent", thresholds={"warn": 10, "high": 20, "critical": 30})
        self.assertNotEqual(r2["agents"][0]["level"], "ok")
        # simulate：只保留 1 个技能 → 预算下降
        r3 = budget.audit(agent="fake-agent", simulate={"fake-agent": ["skill-a"]})
        row3 = r3["agents"][0]
        self.assertEqual(row3["visible_count"], 1)
        self.assertLess(row3["skills"]["hi"], row["skills"]["hi"])

    def test_estimate_range(self):
        e = budget.estimate("hello world")
        self.assertLessEqual(e["lo"], e["hi"])
        e2 = budget.estimate("中文内容测试")
        self.assertGreater(e2["hi"], 0)


class TestValidationEnhancements(_Base):
    def setUp(self):
        super().setUp()
        self._cat = (catalog.CATALOG_FILE, catalog.CATALOG_BACKUP_DIR, catalog.CATALOG_HISTORY_FILE)
        catalog.CATALOG_FILE = self.tmp / "catalog.json"
        catalog.CATALOG_BACKUP_DIR = self.tmp / "backup" / "catalog"
        catalog.CATALOG_HISTORY_FILE = catalog.CATALOG_BACKUP_DIR / "history.json"

    def tearDown(self):
        catalog.CATALOG_FILE, catalog.CATALOG_BACKUP_DIR, catalog.CATALOG_HISTORY_FILE = self._cat
        super().tearDown()

    def test_bom_long_desc_redundant_fields_and_name_mismatch(self):
        d = self.central / "bom-skill"
        d.mkdir()
        (d / "SKILL.md").write_bytes(
            b"\xef\xbb\xbf---\nname: bom-skill\ndescription: " + b"y" * 230 +
            b"\ndescription_zh: \xe4\xb8\xad\xe6\x96\x87\n---\nbody\n")
        d2 = self.central / "dir-name"
        d2.mkdir()
        (d2 / "SKILL.md").write_text(
            "---\nname: other-name\ndescription: normal description here\n---\nbody\n", encoding="utf-8")
        catalog._dir_index_cache.clear(); catalog._fm_cache.clear(); catalog._body_cache.clear()

        r = catalog.validate_skill("bom-skill")
        joined = " | ".join(r["warnings"])
        self.assertIn("BOM", joined)
        self.assertIn("超过建议精简阈值", joined)
        self.assertIn("description_zh", joined)

        r2 = catalog.validate_skill("dir-name")
        self.assertTrue(any(w.startswith("frontmatter name") for w in r2["warnings"]))

        va = catalog.validate_all(limit=50)
        self.assertIn("dir-name", va["name_mismatches"])


class TestProfiles(_Base):
    def test_core_excludes_project_only_and_dry_run(self):
        _mk_skill(self.central, "agent-context-protocol")
        _mk_skill(self.central, "context-engineering")
        _mk_skill(self.central, "project-special")
        a = self.agent(aid="fake-agent")
        hub.discover_agents = lambda: [a]
        with mock.patch.object(hub, "project_only_names", return_value=["project-special"]):
            g = profiles.global_core()
            self.assertNotIn("project-special", g["skills"])
            self.assertEqual(g["project_only_in_core"], [])
            plan = profiles.plan_global_core()
            self.assertTrue(plan["dry_run"])
            self.assertEqual(plan["plans"][0]["desired"], ["agent-context-protocol", "context-engineering"])
            # 默认 dry_run：不落盘
            r = profiles.apply_profile({"profile": "core-global"})
            self.assertTrue(r["dry_run"])
            self.assertFalse(os_lexists(Path(a["skills_dir"]) / "agent-context-protocol"))

    def test_keep_extra_survives_core_sync(self):
        # agents.json 的 keep_extra：不在基线里的手动挂载，同步全局基线时不应被摘掉
        _mk_skill(self.central, "agent-context-protocol")
        _mk_skill(self.central, "extra-skill")
        a = self.agent(aid="fake-agent")
        sd = Path(a["skills_dir"])
        hub.make_junction(sd / "extra-skill", self.central / "extra-skill")
        hub.discover_agents = lambda: [a]
        hub.load_agents_cfg = lambda: {"enabled": None, "keep_extra": {"fake-agent": ["extra-skill"]}}
        plan = profiles.plan_global_core(agent_ids=["fake-agent"])
        p = plan["plans"][0]
        self.assertEqual(p["keep_extra"], ["extra-skill"])
        self.assertEqual(p["desired"], ["agent-context-protocol", "extra-skill"])
        self.assertFalse(any(o["op"] == "unlink" for o in p["ops"]))
        # 不在 keep_extra 里的非基线链接仍会被摘掉
        _mk_skill(self.central, "stray-skill")
        hub.make_junction(sd / "stray-skill", self.central / "stray-skill")
        plan2 = profiles.plan_global_core(agent_ids=["fake-agent"])
        ops2 = plan2["plans"][0]["ops"]
        self.assertTrue(any(o["op"] == "unlink" and o.get("name") == "stray-skill" for o in ops2))
        self.assertFalse(any(o["op"] == "unlink" and o.get("name") == "extra-skill" for o in ops2))

    def test_export_project_config_dry_run(self):
        _mk_skill(self.central, "skill-a")
        _mk_skill(self.central, "skill-b")
        proj = self.tmp / "demo-project"
        proj.mkdir()
        cat = self.tmp / "catalog.json"
        cat.write_text(json.dumps({
            "version": 1, "revision": 1, "skills": {},
            "projects": {"demo": {"name": "Demo", "path": str(proj),
                                  "skills": ["skill-a", "skill-b"]}},
        }), encoding="utf-8")
        orig_cat = catalog.CATALOG_FILE
        catalog.CATALOG_FILE = cat
        try:
            r = profiles.export_project_config("demo", dry_run=True)
            self.assertTrue(r.get("ok"), r)
            self.assertTrue(r["dry_run"])
            self.assertEqual(r["desired_count"], 2)
            kinds = [p["kind"] for p in r["plans"]]
            self.assertIn("project_agents_skills", kinds)
            self.assertIn("project_skills_manifest", kinds)
            self.assertIn("project_claude_settings", kinds)
            self.assertIn("project_opencode_json", kinds)
            self.assertIn("logical_only_agents", r)
            # dry-run 不写任何文件
            self.assertFalse((proj / ".agents").exists())
            self.assertFalse((proj / ".claude").exists())

            # confirm=true 才写盘：项目 .agents/skills 链接 + skills.json 等
            w = profiles.export_project_config("demo", dry_run=False, confirm=True)
            self.assertTrue(w.get("ok"), w)
            self.assertTrue(_is_link_kind(hub.link_kind(proj / ".agents" / "skills" / "skill-a")[0], "junction"))
            mf = json.loads((proj / ".agents" / "skills.json").read_text(encoding="utf-8"))
            self.assertEqual(sorted(mf["entries"][0]["include_only"]), ["skill-a", "skill-b"])
            # 中心库完好
            self.assertTrue((self.central / "skill-a" / "SKILL.md").is_file())
        finally:
            catalog.CATALOG_FILE = orig_cat


def os_lexists(p) -> bool:
    import os
    return os.path.lexists(str(p))


if __name__ == "__main__":
    unittest.main(verbosity=2)
