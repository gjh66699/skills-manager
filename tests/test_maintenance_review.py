# -*- coding: utf-8 -*-
"""长期维护前功能审查的回归测试。

覆盖：搜索排序、related 软关系、冲突检测口径、Profile 推荐、本地漂移、
上游更新检测（mock 网络）、git 推送确认、备份恢复路径校验。
"""
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import catalog  # noqa: E402
import hub  # noqa: E402
import mcp_server  # noqa: E402


def _has_skill(*names):
    """本机中心库里是否有这些技能；CI 干净环境没有就跳过依赖真实内容的用例。"""
    try:
        return all(catalog.skill_dir(n) is not None for n in names)
    except Exception:
        return False


class TestSearchQuality(unittest.TestCase):
    @unittest.skipUnless(_has_skill("threejs-materials"), "本机中心库无 threejs-materials")
    def test_threejs_material_query(self):
        r = catalog.search_skills("three.js 材质", limit=3)
        self.assertEqual(r["skills"][0]["name"], "threejs-materials")

    @unittest.skipUnless(_has_skill("threejs-shaders"), "本机中心库无 threejs-shaders")
    def test_threejs_shader_query(self):
        r = catalog.search_skills("three.js 着色器", limit=3)
        self.assertEqual(r["skills"][0]["name"], "threejs-shaders")

    def test_two_char_chinese_token_is_primary(self):
        primary, bigrams = catalog._split_query("three.js 材质")
        self.assertIn("材质", primary)
        self.assertEqual(bigrams, [])

    def test_long_chinese_still_splits_bigrams(self):
        primary, bigrams = catalog._split_query("单目三维重建")
        self.assertEqual(primary, ["单目三维重建"])
        self.assertIn("单目", bigrams)
        self.assertIn("三维", bigrams)


class TestRelatedRelations(unittest.TestCase):
    @unittest.skipUnless(_has_skill("experimental-design", "statistical-power", "statistical-analysis"),
                         "本机中心库无科研统计技能")
    def test_related_from_heading(self):
        r = catalog.check_dependencies("experimental-design")
        self.assertEqual(r["declared"], [])
        self.assertIn("statistical-power", r["related"])
        self.assertIn("statistical-analysis", r["related"])

    @unittest.skipUnless(_has_skill("gsap-core", "gsap-timeline", "gsap-scrolltrigger"),
                         "本机中心库无 gsap 技能")
    def test_inline_related(self):
        r = catalog.check_dependencies("gsap-core")
        self.assertIn("gsap-timeline", r["related"])
        self.assertIn("gsap-scrolltrigger", r["related"])

    @unittest.skipUnless(_has_skill("experimental-design", "statistical-power", "statistical-analysis"),
                         "本机中心库无科研统计技能")
    def test_related_is_not_hard_dependency(self):
        r = catalog.check_dependencies("experimental-design")
        self.assertEqual(r["implied"], [])
        self.assertNotIn("load_order", r)


class TestConflictScope(unittest.TestCase):
    def test_total_consistency_and_whole_linked_not_counted(self):
        c = catalog.detect_conflicts()
        expect = ((1 if c["duplicate_orchestration"] else 0)
                  + len(c["mutual_exclusions"]) + len(c["scope_violations"]))
        self.assertEqual(c["total"], expect)
        agents = {a["id"]: a for a in hub.discover_agents()}
        for v in c["scope_violations"]:
            for aid in v["mounted_on"]:
                p = Path(agents[aid]["skills_dir"])
                self.assertFalse(hub._is_whole_linked(p),
                                 f"{aid} 是整目录链接，不应算越界")


class TestRecommendProfile(unittest.TestCase):
    @unittest.skipUnless(_has_skill("saot-research-preflight", "threejs-web"),
                         "本机中心库无 saot profile 技能")
    def test_profile_path_matches_even_if_dir_missing(self):
        r = catalog.recommend_for_path("E:/AgentWorkspace/SAOT", limit=40)
        self.assertTrue(r["ok"])
        self.assertEqual(r["matched_project"], "saot")
        names = [x["name"] for x in r["recommended"]]
        self.assertIn("saot-research-preflight", names)
        self.assertIn("threejs-web", names)

    def test_unknown_dir_still_error(self):
        r = catalog.recommend_for_path("Z:/no/such/dir")
        self.assertFalse(r["ok"])


class TestUpdateChecks(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="upd-"))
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

    def _skill(self, name):
        d = self.tmp / name
        d.mkdir(parents=True, exist_ok=True)
        (d / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: demo skill for update check tests\n---\nbody\n",
            encoding="utf-8")
        return d

    def _save(self, skills):
        data = catalog._empty()
        data["skills"] = skills
        catalog.save(data)

    def test_local_drift(self):
        d = self._skill("alpha")
        h = catalog._dir_content_hash(d)
        self._save({"alpha": {"content_hash": h}})
        r = catalog.check_updates()
        self.assertEqual(r["summary"], {"unchanged": 1, "modified": 0, "unknown": 0})
        (d / "extra.md").write_text("changed", encoding="utf-8")
        r2 = catalog.check_updates()
        self.assertEqual(r2["summary"]["modified"], 1)
        self.assertEqual(r2["modified"][0]["name"], "alpha")
        self.assertEqual(catalog.check_updates("alpha")["result"]["status"], "modified")
        self.assertFalse(catalog.check_updates("nope")["ok"])

    def test_content_hash_ignores_manager_markers(self):
        # 外部工具标记文件（.magpie-library）增删不算技能漂移；真实资源改动仍算漂移
        d = self._skill("marker-skill")
        (d / "ref.md").write_text("v1", encoding="utf-8")
        h0 = catalog._dir_content_hash(d)
        (d / ".magpie-library").write_text("copied by magpie\nhash abc\n", encoding="utf-8")
        (d / "cookies.txt").write_text("session-cookie", encoding="utf-8")
        self.assertEqual(catalog._dir_content_hash(d), h0)
        self._save({"marker-skill": {"content_hash": h0}})
        self.assertEqual(catalog.check_updates()["summary"],
                         {"unchanged": 1, "modified": 0, "unknown": 0})
        # content_hash 口径是 SKILL.md 内容 + 资源文件名与大小，改动大小应触发漂移
        (d / "ref.md").write_text("v2-changed-size", encoding="utf-8")
        self.assertEqual(catalog.check_updates()["summary"]["modified"], 1)

    def test_local_unknown_without_hash(self):
        self._skill("beta")
        self._save({"beta": {}})
        r = catalog.check_updates()
        self.assertEqual(r["summary"]["unknown"], 1)

    def test_upstream_mock(self):
        for n in ("s1", "s2", "s3", "s4"):
            self._skill(n)
        base = {"type": "git", "repo": "https://github.com/acme/repo",
                "commit": "a" * 40}
        self._save({
            "s1": {"upstream": dict(base, path="skills/s1")},
            "s2": {"upstream": dict(base, path="skills/s2")},
            "s3": {"upstream": dict(base, path="skills/s3")},
            "s4": {},
        })

        def fake(url, timeout=8.0):
            if "/commits?per_page=1" in url and "path=" not in url:
                return [{"sha": "b" * 40}]          # 仓库 HEAD 已前进
            if "path=skills%2Fs1" in url:
                return [{"sha": "a" * 40}]          # 路径未变 → up_to_date
            if "path=skills%2Fs2" in url:
                return [{"sha": "c" * 40}]          # 路径有更新 → update_available
            raise RuntimeError("boom")              # s3 → error

        with mock.patch.object(catalog, "_gh_json", side_effect=fake):
            r = catalog.check_upstream_updates()
        self.assertEqual(r["summary"], {"up_to_date": 1, "update_available": 1,
                                        "unknown": 1, "error": 1})
        self.assertEqual([u["name"] for u in r["updates"]], ["s2"])
        self.assertIn("s3", r["errors"])
        # 单查一个 unknown 技能不发网络请求
        with mock.patch.object(catalog, "_gh_json", side_effect=AssertionError("no network")):
            r1 = catalog.check_upstream_updates("s4")
        self.assertEqual(r1["result"]["status"], "unknown")


class TestSecurityHardening(unittest.TestCase):
    def test_git_push_requires_confirm(self):
        with mock.patch.object(hub, "git_run", side_effect=AssertionError("git should not run")):
            ok, msg = hub.act_git_push({})
        self.assertFalse(ok)
        self.assertIn("确认", msg)

    def test_git_push_with_confirm_runs(self):
        with mock.patch.object(hub, "git_run", return_value=(0, "ok", "")) as gr:
            ok, msg = hub.act_git_push({"confirm": True})
        self.assertTrue(ok)
        gr.assert_called_once()

    def test_restore_backup_rejects_traversal_id(self):
        for bad in ("../x", "..", ".", "a/b", "a\\b", ""):
            with self.subTest(bid=bad):
                ok, _ = hub.act_restore_backup({"id": bad})
                self.assertFalse(ok)

    def test_restore_backup_rejects_unsafe_manifest_paths(self):
        tmp = Path(tempfile.mkdtemp(prefix="rst-"))
        orig = hub.BACKUP_DIR
        hub.BACKUP_DIR = tmp
        try:
            d = tmp / "snap"
            d.mkdir()
            (d / "manifest.json").write_text(json.dumps({"files": {"k": {
                "stored": "../evil.json", "origin": str(tmp / "dest.json"), "name": "dest.json"}}}),
                encoding="utf-8")
            ok, _ = hub.act_restore_backup({"id": "snap"})
            self.assertFalse(ok)
        finally:
            hub.BACKUP_DIR = orig
            shutil.rmtree(tmp, ignore_errors=True)


class TestUpdateToolAnnotations(unittest.TestCase):
    def test_annotations(self):
        by = {t["name"]: t for t in mcp_server.TOOLS}
        self.assertTrue(by["check_updates"]["annotations"]["readOnlyHint"])
        self.assertFalse(by["check_updates"]["annotations"]["openWorldHint"])
        self.assertTrue(by["check_upstream_updates"]["annotations"]["readOnlyHint"])
        self.assertTrue(by["check_upstream_updates"]["annotations"]["openWorldHint"])


class TestTmpCleanup(unittest.TestCase):
    def test_only_old_zip_entries_removed(self):
        """cleanup_tmp 只该清理自己创建的旧 zip-* 临时目录，
        不能误删 tmp/ 下的锁文件、调研缓存等其它内容。"""
        tmp = Path(tempfile.mkdtemp(prefix="tmpc-"))
        orig = hub.TMP_DIR
        hub.TMP_DIR = tmp
        try:
            old = time.time() - 48 * 3600
            stale_zip = tmp / "zip-20260101-000000"
            stale_zip.mkdir()
            keep_dir = tmp / "skills-research"
            keep_dir.mkdir()
            keep_file = tmp / ".catalog.lock"
            keep_file.write_text("", encoding="utf-8")
            fresh_zip = tmp / "zip-20990101-000000"
            fresh_zip.mkdir()
            for p in (stale_zip, keep_dir, keep_file):
                os.utime(p, (old, old))
            hub.cleanup_tmp()
            self.assertFalse(stale_zip.exists())
            self.assertTrue(keep_dir.exists())
            self.assertTrue(keep_file.exists())
            self.assertTrue(fresh_zip.exists())
        finally:
            hub.TMP_DIR = orig
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
