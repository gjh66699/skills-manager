# -*- coding: utf-8 -*-
"""全局分层（Core Global Profile）与项目 Profile 的可执行落地（全部默认 dry-run）。

- Core Global Profile：全局常驻基线白名单（通用高频技能，天然排除 scope=project-only）。
  不在基线里的技能仍可通过 skills-manager-readonly MCP 的 L1/L2/L3 按需读取。
- 项目 Profile：从 catalog.json 的项目配置（含依赖解析后的 enabled 列表）生成各 Agent
  支持的项目级配置（.agents/skills 目录联接 / .agents/skills.json / 项目 settings）。
- 对不支持项目级过滤的 Agent，在能力矩阵里标注「仅逻辑推荐（MCP 按需读取）」。

所有 apply/export 默认 dry_run=True；真正写盘需要显式 confirm=True，写前自动备份。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import catalog
import hub
import mount_strategies as ms

# ---------------------------------------------------------------- Core Global Profile
# 只放「跨项目通用、高频、与具体工具链无关」的工程工作流技能。
# 具体领域（threejs / gsap / 科研统计 / 3D / 音视频 / 图像模型）与 Orca 编排技能
# 由项目 Profile 或 MCP 按需加载提供；Orca 编排三件套（orca-cli / orca-team-local /
# orchestration）按 2026-12-20 要求恢复进全局基线。
GLOBAL_CORE_PROPOSAL = [
    # 多 Agent 协作与上下文
    "agent-context-protocol",
    "context-engineering",
    # Orca 编排（恢复进全局基线）
    "orca-cli",
    "orca-team-local",
    "orchestration",
    # 规划与规格
    "planning-and-task-breakdown",
    "spec-driven-development",
    # 开发闭环：调试 / 测试 / 审查 / 验证
    "systematic-debugging",
    "test-driven-development",
    "code-review-and-quality",
    "receiving-code-review",
    "verification-before-completion",
    "delivery-no-pseudoblock",
    "git-workflow-and-versioning",
    # 架构与设计
    "codebase-design",
    "domain-modeling",
    "api-and-interface-design",
    "documentation-and-adrs",
    # 质量与安全基线
    "security-best-practices",
    "security-and-hardening",
    "supply-chain-risk-auditor",
    "sharp-edges",
    "differential-review",
    "code-simplification",
    "performance-optimization",
    # 技能与工具管理（自举）
    "create-skill",
    "find-skills",
    "install-skill-dependency",
    "mcp-builder",
    "web-access",
]

# 已确认属于已卸载的第三方桌面版配套技能，建议归档/移除（不擅自删除）
LEGACY_CANDIDATES = {
    "manage-skills": "来源 xingkongliang/skills-manager，是已卸载的第三方桌面版 Skills Manager 的配套技能；"
                     "与 D:\\devtool-hub 的管理能力重叠。已于 2026-12-20 归档到 E:\\dev_cache\\_trash，"
                     "不再出现在中心库与 catalog。",
}

CORE_RATIONALE = {
    "agent-context-protocol": "跨 Agent 上下文协议（简报/账本/回传）",
    "context-engineering": "上下文预算与信息组织",
    "orca-cli": "Orca 命令行编排",
    "orca-team-local": "Orca 本地团队协作",
    "orchestration": "多 Agent 任务编排",
    "planning-and-task-breakdown": "任务拆解",
    "spec-driven-development": "先写规格再实现",
    "systematic-debugging": "系统化排障",
    "test-driven-development": "测试驱动",
    "code-review-and-quality": "代码审查",
    "receiving-code-review": "接收审查意见",
    "verification-before-completion": "完成前验证",
    "delivery-no-pseudoblock": "交付前真实执行校验",
    "git-workflow-and-versioning": "Git 工作流",
    "codebase-design": "代码库设计",
    "domain-modeling": "领域建模",
    "api-and-interface-design": "接口设计",
    "documentation-and-adrs": "文档与 ADR",
    "security-best-practices": "安全基线",
    "security-and-hardening": "安全加固",
    "supply-chain-risk-auditor": "供应链风险",
    "sharp-edges": "危险边界识别",
    "differential-review": "安全差分审查",
    "code-simplification": "简化代码",
    "performance-optimization": "性能优化",
    "create-skill": "创建新技能",
    "find-skills": "发现技能",
    "install-skill-dependency": "安装技能依赖",
    "mcp-builder": "构建 MCP server",
    "web-access": "联网访问规范",
}


def global_core(cen: list[str] | None = None) -> dict:
    cen = cen if cen is not None else ms.central_names()
    cen_set = set(cen)
    skills = [n for n in GLOBAL_CORE_PROPOSAL if n in cen_set]
    missing = [n for n in GLOBAL_CORE_PROPOSAL if n not in cen_set]
    project_only = sorted(set(hub.project_only_names()) & set(skills))
    return {
        "name": "core-global",
        "skills": skills,
        "missing": missing,
        "project_only_in_core": project_only,
        "rationale": {n: CORE_RATIONALE.get(n, "") for n in skills},
        "legacy_candidates": {k: v for k, v in LEGACY_CANDIDATES.items() if k in cen_set},
        "note": "全局常驻基线（白名单）。不在基线内的技能仍可通过 skills-manager-readonly MCP "
                "L1/L2/L3 按需读取，或加入项目 Profile。",
    }


def _target_agents(agent_ids=None, include_disabled=False) -> list[dict]:
    acfg = hub.load_agents_cfg()
    out = []
    for a in hub.discover_agents():
        if agent_ids and a["id"] not in agent_ids:
            continue
        if not agent_ids and not include_disabled and not hub.is_enabled(a["id"], acfg):
            continue
        out.append(a)
    return out


def _keep_extra(cfg: dict | None = None) -> dict:
    """agents.json 里的 keep_extra：{agent_id: [技能名]}，收敛基线时按 Agent 额外保留的挂载。"""
    cfg = cfg if cfg is not None else hub.load_agents_cfg()
    ke = cfg.get("keep_extra")
    if not isinstance(ke, dict):
        return {}
    return {str(k): [str(x) for x in v] for k, v in ke.items() if isinstance(v, list)}


def plan_global_core(agent_ids=None, include_disabled=False, core=None) -> dict:
    cen = ms.central_names()
    cen_set = set(cen)
    g = global_core(cen)
    base = sorted(core) if core is not None else g["skills"]
    keep_map = _keep_extra()
    plans = []
    for a in _target_agents(agent_ids, include_disabled):
        # 按 Agent 额外保留的挂载（如 workbuddy 的 av-downloader 与逆向技能）：不随基线收敛被摘掉
        extra = sorted(n for n in set(keep_map.get(a["id"]) or []) if n in cen_set and n not in base)
        desired = sorted(set(base) | set(extra))
        p = ms.plan_for_agent(a, desired, cen)
        p["desired"] = desired
        p["keep_extra"] = extra
        plans.append(p)
    return {
        "ok": True, "dry_run": True, "profile": "core-global",
        "core": base, "core_count": len(base),
        "project_only_excluded": sorted(set(hub.project_only_names())),
        "global_core_meta": g,
        "plans": plans,
        "summary": {
            "agents": len(plans),
            "needs_confirm": sum(1 for p in plans if p.get("requires_confirm")),
            "ops_total": sum(len(p.get("ops") or []) for p in plans),
            "keep_extra_total": sum(len(p.get("keep_extra") or []) for p in plans),
            "strategies": {p["strategy"]: sum(1 for q in plans if q["strategy"] == p["strategy"])
                           for p in plans},
        },
        "note": "dry-run：未改动任何目录或配置。确认后传 confirm=true 才执行；写前自动备份。"
                " agents.json 的 keep_extra 可按 Agent 额外保留不在基线里的挂载。",
    }


def apply_profile(payload: dict) -> dict:
    """dry_run 默认 True。payload: {profile, agents?, dry_run?, confirm?}"""
    payload = payload or {}
    dry_run = payload.get("dry_run", True)
    confirm = payload.get("confirm") is True
    agents = payload.get("agents") or None
    profile = payload.get("profile") or "core-global"

    if profile == "core-global":
        plan = plan_global_core(agent_ids=agents)
        if dry_run or not confirm:
            return {"ok": True, "dry_run": True, "plan": plan,
                    "note": "预览模式：未改动磁盘。要执行请传 dry_run=false 且 confirm=true。"}
        results = []
        for p in plan["plans"]:
            a = hub.get_agent(p["agent"])
            r = ms.apply_plan(a, p, dry_run=False, confirm=True)
            results.append(r)
        return {"ok": all(r.get("ok") for r in results), "dry_run": False,
                "profile": profile, "results": results}

    # 项目 Profile：等价于 export_project_config
    return export_project_config(profile, dry_run=dry_run or not confirm)


# ---------------------------------------------------------------- 项目级配置导出

def project_capabilities() -> dict:
    """每个 Agent 是否支持项目级落地。"""
    out = {}
    for row in ms.strategy_matrix():
        d = row["config_filter"]
        proj = bool(ms.FILTER_DIALECTS[d]["project_level"]) if d else False
        # 项目级 .agents/skills/ 目录是跨 Agent 通用约定（Codex / Antigravity / Cursor 等会扫描）
        proj_dir = row["agent"] not in ("antigravity",) or True
        out[row["agent"]] = {
            "project_config": proj,
            "project_skills_dir": proj_dir,
            "dialect": d,
            "label": ms.FILTER_DIALECTS[d]["label"] if d else None,
            "note": ("支持项目级配置（.agents/skills.json 或项目 settings）" if proj
                     else "仅逻辑推荐（MCP 按需读取）" + ("；可用项目 .agents/skills/ 目录" if proj_dir else "")),
        }
    return out


def _plan_agents_skills_dir(proj_dir: Path, desired: list[str], cen_dir: Path) -> dict:
    """项目级 .agents/skills/ 目录：为 desired 建 junction，多出的链接移除（实体目录不动）。"""
    sdir = proj_dir / ".agents" / "skills"
    ops = []
    have = {}
    if sdir.is_dir():
        for e in sorted(sdir.iterdir(), key=lambda x: x.name):
            if e.name.startswith("."):
                continue
            k, _ = hub.link_kind(e)
            if k in ("junction", "symlink", "copy", "broken"):
                have[e.name] = k
    if not sdir.is_dir():
        ops.append({"op": "mkdir", "path": str(sdir)})
    for n in sorted(desired):
        if n not in have:
            ops.append({"op": "link", "name": n, "link": str(sdir / n), "target": str(cen_dir / n)})
    for n in sorted(set(have) - set(desired)):
        if have[n] in ("junction", "symlink", "broken"):
            ops.append({"op": "unlink", "name": n, "link": str(sdir / n)})
    return {"kind": "project_agents_skills", "path": str(sdir), "ops": ops,
            "summary": f"项目 .agents/skills/ 目录：+{sum(1 for o in ops if o['op']=='link')} "
                       f"-{sum(1 for o in ops if o['op']=='unlink')}（链接引用中心库，不复制）"}


def _plan_project_manifest(proj_dir: Path, desired: list[str], cen_dir: Path) -> dict:
    """Antigravity 项目级 .agents/skills.json：entries 指向中心库 + include_only。"""
    p = proj_dir / ".agents" / "skills.json"
    data = ms._read_json_tolerant(p) if p.is_file() else {}
    if not isinstance(data, dict):
        data = {}
    new = json.loads(json.dumps(data))
    entries = new.get("entries")
    if not isinstance(entries, list):
        entries = []
        new["entries"] = entries
    target = None
    for ent in entries:
        if isinstance(ent, dict) and ent.get("path") and ms._norm(ent["path"]) == ms._norm(cen_dir):
            target = ent
            break
    if target is None:
        target = {"path": str(cen_dir)}
        entries.append(target)
    target["include_only"] = sorted(desired)
    target.pop("exclude", None)
    return {"kind": "project_skills_manifest", "file": str(p),
            "ops": [{"op": "write_manifest", "dialect": "antigravity_manifest", "file": str(p),
                     "before": data, "after": new,
                     "summary": f"项目 .agents/skills.json include_only={len(desired)} 项"}],
            "summary": "Antigravity 项目级 .agents/skills.json（工作区边界限制见文档）"}


def _plan_project_deny(agent, proj_dir: Path, desired: list[str], cen: list[str]) -> dict | None:
    d = ms.dialect_for(agent)
    if d == "claude_settings":
        p = proj_dir / ".claude" / "settings.json"
        data = ms._read_json_tolerant(p) if p.is_file() else {}
        if not isinstance(data, dict):
            data = {}
        new = json.loads(json.dumps(data))
        ov = new.get("skillOverrides") if isinstance(new.get("skillOverrides"), dict) else {}
        for n in sorted(set(cen) - set(desired)):
            ov[n] = "off"
        new["skillOverrides"] = ov
        return {"kind": "project_claude_settings", "file": str(p),
                "ops": [{"op": "write_config", "dialect": d, "file": str(p),
                         "before": data, "after": new,
                         "summary": f"项目 .claude/settings.json skillOverrides off × {len(set(cen)-set(desired))}"}],
                "summary": "Claude Code 项目级 settings.json skillOverrides"}
    if d == "opencode_json":
        p = proj_dir / "opencode.json"
        data = ms._read_json_tolerant(p) if p.is_file() else {}
        if not isinstance(data, dict):
            data = {}
        new = json.loads(json.dumps(data))
        perm = new.get("permission") if isinstance(new.get("permission"), dict) else {}
        sk = perm.get("skill") if isinstance(perm.get("skill"), dict) else {}
        sk.setdefault("*", "allow")
        for n in sorted(set(cen) - set(desired)):
            sk[n] = "deny"
        perm["skill"] = sk
        new["permission"] = perm
        return {"kind": "project_opencode_json", "file": str(p),
                "ops": [{"op": "write_config", "dialect": d, "file": str(p),
                         "before": data, "after": new,
                         "summary": f"项目 opencode.json permission.skill deny × {len(set(cen)-set(desired))}"}],
                "summary": "OpenCode 项目级 opencode.json permission.skill"}
    return None


def export_project_config(pid: str, dry_run: bool = True, confirm: bool = False) -> dict:
    """从项目 Profile 生成项目级配置（默认 dry-run）。"""
    r = catalog.get_project(pid)
    if not r.get("ok"):
        return {"ok": False, "error": r.get("error") or f"没有这个项目: {pid}"}
    proj = r.get("project") or r
    path = proj.get("path") or ""
    desired = list(proj.get("enabled") or [])
    cen = ms.central_names()
    cen_dir = hub.central_skills_dir()
    caps = project_capabilities()
    out = {"ok": True, "dry_run": bool(dry_run or not confirm), "project": pid, "path": path,
           "desired_count": len(desired), "desired": desired, "plans": [],
           "logical_only_agents": sorted(a for a, c in caps.items() if not c["project_config"]),
           "note": "项目 Profile 是发现/推荐资源集合，不是能力白名单；这里只生成各 Agent 支持的项目级配置。"}
    if not path:
        out["note"] = "项目没有配置 path，无法生成项目级配置。"
        return out
    proj_dir = Path(path)
    out["project_dir_exists"] = proj_dir.is_dir()
    out["plans"].append(_plan_agents_skills_dir(proj_dir, desired, cen_dir))
    out["plans"].append(_plan_project_manifest(proj_dir, desired, cen_dir))
    # 项目级配置的生成不依赖「本机是否发现了该 Agent」：方言已知就生成计划
    for d in ms.FILTER_DIALECTS.values():
        if not d.get("project_level") or d["agent"] not in ("claude", "opencode"):
            continue
        p = _plan_project_deny({"id": d["agent"]}, proj_dir, desired, cen)
        if p:
            out["plans"].append(p)
    out["ops_total"] = sum(len(p.get("ops") or []) for p in out["plans"])
    if out["dry_run"]:
        return out
    # 真实写入（confirm=true）
    results = []
    for pl in out["plans"]:
        for op in (pl.get("ops") or []):
            if op["op"] in ("write_manifest", "write_config", "write_codex_toml"):
                from pathlib import Path as _P
                content = (op.get("after_text") if op["op"] == "write_codex_toml"
                           else json.dumps(op["after"], ensure_ascii=False, indent=2) + "\n")
                res = ms._write_with_backup(_P(op["file"]), content, dry_run=False)
                results.append({"op": op["op"], **res})
            elif op["op"] in ("link", "unlink", "mkdir"):
                fake_plan = {"agent": f"project:{pid}", "ops": [op], "requires_confirm": True}
                res = ms.apply_plan({"id": f"project:{pid}"}, fake_plan, dry_run=False, confirm=True)
                results.append({"op": op["op"], "ok": res.get("ok"), "results": res.get("results")})
    return {"ok": True, "dry_run": False, "project": pid, "results": results}


# ---------------------------------------------------------------- hub action 包装

def _msg(obj) -> str:
    return json.dumps(obj, ensure_ascii=False)[:1200]


def act_apply_profile(payload: dict):
    payload = dict(payload or {})
    if "profile" not in payload:
        payload["profile"] = "core-global"
    r = apply_profile(payload)
    ok = bool(r.get("ok"))
    if r.get("dry_run"):
        plan = r.get("plan") or {}
        s = plan.get("summary") or {}
        msg = (f"dry-run 预览：{s.get('agents', 0)} 个 Agent，计划操作 {s.get('ops_total', 0)} 条"
               f"（需确认 {s.get('needs_confirm', 0)} 个）")
        return ok, msg
    return ok, _msg({"dry_run": False, "ok": ok, "results": r.get("results", r.get("plans"))})


def act_sync_global_core(payload: dict):
    payload = dict(payload or {})
    payload["profile"] = "core-global"
    return act_apply_profile(payload)


def act_export_project_config(payload: dict):
    payload = dict(payload or {})
    pid = payload.get("project") or payload.get("id") or ""
    r = export_project_config(pid, dry_run=payload.get("dry_run", True),
                              confirm=payload.get("confirm") is True)
    ok = bool(r.get("ok"))
    if not ok:
        return False, r.get("error", "导出失败")
    if r.get("dry_run"):
        return True, (f"dry-run：项目 {pid} 生成 {len(r.get('plans') or [])} 份项目级配置计划，"
                      f"共 {r.get('ops_total', 0)} 条操作（需 confirm=true 才写入）")
    return True, _msg({"project": pid, "written": r.get("results")})


def _main(argv: list[str]) -> int:
    import sys as _sys
    cmd = argv[0] if argv else "plan"
    if cmd == "core":
        print(json.dumps(global_core(), ensure_ascii=False, indent=2))
        return 0
    if cmd == "plan":
        agents = None
        if "--agents" in argv:
            agents = [x for x in argv[argv.index("--agents") + 1].split(",") if x]
        plan = plan_global_core(agent_ids=agents)
        if "--json" in argv:
            print(json.dumps(plan, ensure_ascii=False, indent=2))
        else:
            print(f"core-global: {plan['core_count']} 个技能；agents={plan['summary']['agents']} "
                  f"ops={plan['summary']['ops_total']} needs_confirm={plan['summary']['needs_confirm']}")
            for p in plan["plans"]:
                from collections import Counter
                kinds = dict(Counter(o["op"] for o in p["ops"]))
                print(f"  {p['agent']:14} {p['strategy']:19} {p['visible_before']:3} -> {p['visible_after']:3}  {kinds}")
        return 0
    if cmd == "export":
        pid = argv[1] if len(argv) > 1 else ""
        r = export_project_config(pid, dry_run="--confirm" not in argv, confirm="--confirm" in argv)
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return 0 if r.get("ok") else 1
    print("用法: python profiles.py [core|plan [--agents a,b] [--json]|export <project> [--confirm]]")
    return 2


if __name__ == "__main__":
    import sys as _sys
    raise SystemExit(_main(_sys.argv[1:]))
