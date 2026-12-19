# -*- coding: utf-8 -*-
"""全 Agent 原生上下文注入预算审计（估算区间，不是模型真实计费值）。

与 measure_loading.py 的区别：
- measure_loading 量的是「通过 skills-manager MCP 按需加载一次要多少 token」；
- 本模块量的是「各 Agent 启动时原生注入的常驻开销」：
    技能清单（name + path + description + 冗余多语言 frontmatter 字段）
  + 插件技能（plugins/*/skills/*/SKILL.md）
  + MCP 工具 schema（来自 mcp_audit 的探测缓存，未探测标 unknown）

估算规则（与 measure_loading 一致，只用于判断量级）：
  ASCII 约 4 字符/token（下界）~ 3 字符/token（上界）；中文 0.5~1.5 token/字。
本机没有 tokenizer，结果一律以区间报告。

用法：
    python budget.py                 # 所有启用 Agent 的对比表
    python budget.py --agent codex   # 单个 Agent
    python budget.py --all --json    # 含未启用，JSON
    python budget.py --plan          # 改造前 vs dry-run 方案（global core）对比
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import catalog  # noqa: E402
import hub  # noqa: E402
import mount_strategies as ms  # noqa: E402

DEFAULT_THRESHOLDS = {"warn": 15000, "high": 18000, "critical": 20000}
REDUNDANT_FIELDS = ("description_zh", "description_en")
_SHARED_READERS = ("codex", "antigravity")   # 会读 ~/.agents/skills 的 Agent（Codex 别名 / Antigravity 兜底）


def estimate(text: str) -> dict:
    chars = len(text)
    utf8 = len(text.encode("utf-8"))
    ascii_n = sum(1 for c in text if ord(c) < 128)
    cjk_n = sum(1 for c in text if "\u4e00" <= c <= "\u9fff")
    other = chars - ascii_n - cjk_n
    lo = max(1, ascii_n // 4 + cjk_n // 2 + other // 2) if chars else 0
    hi = max(lo, ascii_n // 3 + int(cjk_n * 1.5) + other) if chars else 0
    return {"chars": chars, "utf8_bytes": utf8, "lo": lo, "hi": hi}


def skill_injection(d: Path) -> dict:
    """单个技能被原生注入时的文本估算（name + path + description + 冗余字段）。"""
    name = d.name
    desc = ""
    extras = []
    md = hub.find_skill_md(d)
    if md is not None:
        try:
            text = md.read_text(encoding="utf-8-sig", errors="replace")
            fm, _ = catalog.parse_frontmatter(text)
        except OSError:
            fm = {}
        if fm:
            name = str(fm.get("name") or d.name)
            desc = str(fm.get("description") or "")
            for k in REDUNDANT_FIELDS:
                v = fm.get(k)
                if isinstance(v, str) and v.strip():
                    extras.append(k)
    injected = "\n".join([name, str(d), desc] + [str(fm.get(k, "")) for k in extras]) if md else ""
    est = estimate(injected)
    return {"name": name, "dir": d.name, "path": str(d), "desc_chars": len(desc),
            "redundant_fields": extras, "chars": est["chars"], "lo": est["lo"], "hi": est["hi"]}


def _dir_skill_names(d: Path) -> list[str]:
    out = []
    try:
        for e in sorted(d.iterdir(), key=lambda x: x.name):
            if e.is_dir() and not e.name.startswith(".") and hub.find_skill_md(e) is not None:
                out.append(e.name)
    except OSError:
        pass
    return out


def visible_skill_dirs(agent, cen: list[str] | None = None) -> dict:
    """该 Agent 原生可见的技能名 -> 目录（考虑 config_filter / 辅助目录 / 共享目录）。"""
    cen = cen if cen is not None else ms.central_names()
    fs = ms.read_filter_state(agent)
    excl = set(fs.get("exclude") or [])
    include = set(fs.get("include_only") or [])
    ev = ms.effective_visible(agent, cen)
    out: dict[str, Path] = {}
    cen_dir = hub.central_skills_dir()
    sources = {}
    # 1) 主 skills 目录（已应用 include_only / exclude）
    main = {n: (Path(agent["skills_dir"]) / n) for n in ev["names"]}
    for n, p in main.items():
        out[n] = cen_dir / n if (cen_dir / n).is_dir() else p
    sources["main"] = sorted(main)
    # 2) 辅助技能目录（如 ~/.gemini/config/skills）
    aux_names = []
    for aux in agent.get("aux_skill_dirs") or []:
        for n in _dir_skill_names(Path(aux)):
            if n in excl:
                continue
            aux_names.append(n)
            out.setdefault(n, Path(aux) / n)
    sources["aux"] = sorted(set(aux_names))
    # 3) 跨 Agent 共享目录 ~/.agents/skills（仅对会读它的 Agent 计入）
    shared_names = []
    shared = hub.HOME / ".agents" / "skills"
    if agent.get("id") in _SHARED_READERS and shared.is_dir():
        try:
            if _norm_dir(shared) != _norm_dir(Path(agent.get("skills_dir") or "")):
                for n in _dir_skill_names(shared):
                    if n in excl:
                        continue
                    shared_names.append(n)
                    out.setdefault(n, shared / n)
        except OSError:
            pass
    sources["shared"] = sorted(set(shared_names))
    # include_only 只作用于主目录清单；aux/shared 里的技能若在 include_only 名单外仍会被框架扫描到，
    # 但这里把它们算作可见，避免低估预算。
    return {"dirs": out, "sources": sources, "filter": fs if (fs.get("dialect") and (include or excl)) else None}


def _norm_dir(p) -> str:
    try:
        return str(Path(p).resolve()).lower()
    except OSError:
        return str(p).lower()


def plugin_skills(agent) -> list[dict]:
    """插件自带的技能（plugins/<plugin>/skills/<name>/SKILL.md）。"""
    pd = agent.get("plugins_dir")
    out = []
    if not pd:
        return out
    root = Path(pd)
    if not root.is_dir():
        return out
    try:
        for pdir in sorted(root.iterdir(), key=lambda x: x.name):
            if not pdir.is_dir() or pdir.name in ("cache", "marketplaces", "data", "local", "node_modules"):
                continue
            sdir = pdir / "skills"
            if not sdir.is_dir():
                continue
            for s in sorted(sdir.iterdir(), key=lambda x: x.name):
                if s.is_dir() and hub.find_skill_md(s) is not None:
                    row = skill_injection(s)
                    row["plugin"] = pdir.name
                    out.append(row)
    except OSError:
        pass
    return out


def _level(hi: int, thresholds: dict) -> str:
    if hi <= thresholds["warn"]:
        return "ok"
    if hi <= thresholds["high"]:
        return "warn"
    if hi <= thresholds["critical"]:
        return "high"
    return "critical"


def audit_agent(agent, cen: list[str] | None = None, thresholds: dict | None = None,
                mcp_by_agent: dict | None = None, simulate_names: list[str] | None = None,
                project_only: set[str] | None = None) -> dict:
    thresholds = dict(thresholds or DEFAULT_THRESHOLDS)
    cen = cen if cen is not None else ms.central_names()
    cen_dir = hub.central_skills_dir()
    project_only = project_only or set()

    if simulate_names is not None:
        dirs = {n: cen_dir / n for n in simulate_names if (cen_dir / n).is_dir()}
        sources = {"main": sorted(dirs), "aux": [], "shared": []}
        filt = None
    else:
        vis = visible_skill_dirs(agent, cen)
        dirs = vis["dirs"]
        sources = vis["sources"]
        filt = vis["filter"]

    rows = [skill_injection(d) for d in dirs.values()]
    s_lo = sum(r["lo"] for r in rows)
    s_hi = sum(r["hi"] for r in rows)
    redundant = [r["dir"] for r in rows if r["redundant_fields"]]
    long_desc = [r["dir"] for r in rows if r["desc_chars"] > catalog.L1_DESC_MAX]

    pl = plugin_skills(agent)
    p_lo = sum(r["lo"] for r in pl)
    p_hi = sum(r["hi"] for r in pl)

    mcp = None
    if mcp_by_agent is not None:
        b = mcp_by_agent.get(agent["id"])
        if b:
            mcp = {"servers": b.get("servers", 0), "tools": b.get("tools", 0),
                   "schema_bytes": b.get("schema_bytes", 0),
                   "lo": b.get("token_est_low", 0), "hi": b.get("token_est_high", 0),
                   "unreachable": b.get("unreachable") or [],
                   "unknown": b.get("unknown") or []}
        else:
            # 该 Agent 没有任何 MCP server 配置 → 常驻 0，不是 unknown
            mcp = {"servers": 0, "tools": 0, "schema_bytes": 0, "lo": 0, "hi": 0,
                   "unreachable": [], "unknown": [], "none": True}

    total_lo = s_lo + p_lo + (mcp["lo"] if mcp else 0)
    total_hi = s_hi + p_hi + (mcp["hi"] if mcp else 0)
    excluded_po = sorted(n for n in dirs if n in project_only)
    return {
        "agent": agent["id"],
        "enabled": hub.is_enabled(agent["id"], hub.load_agents_cfg()),
        "strategy": ms.detect_strategy(agent),
        "visible_count": len(dirs),
        "sources": {k: len(v) for k, v in sources.items()},
        "config_filter": filt,
        "skills": {"count": len(rows), "lo": s_lo, "hi": s_hi,
                   "long_desc": sorted(long_desc)[:20], "long_desc_count": len(long_desc),
                   "redundant_fields": sorted(redundant)[:20], "redundant_count": len(redundant)},
        "plugins": {"count": len(pl), "lo": p_lo, "hi": p_hi,
                    "names": [f"{r['plugin']}/{r['dir']}" for r in pl]},
        "mcp": mcp,
        "total_lo": total_lo, "total_hi": total_hi,
        "level": _level(total_hi, thresholds),
        "thresholds": thresholds,
        "project_only_visible": excluded_po,
        "notes": ["Token 为估算区间（ASCII 4~3 字符/token，中文 0.5~1.5 token/字），不是模型真实计费值",
                  "MCP 工具 schema 体积来自 mcp_audit 探测缓存；未探测的 server 未计入"],
    }


def audit(agent: str = "", include_disabled: bool = False, thresholds: dict | None = None,
          simulate: dict | None = None) -> dict:
    """全 Agent / 单 Agent 预算报告。simulate: {agent_id: [names]} 用于 dry-run 推演。"""
    cen = ms.central_names()
    project_only = set(hub.project_only_names())
    try:
        import mcp_audit
        mcp_by_agent = mcp_audit.summary().get("by_agent") or {}
    except Exception:
        mcp_by_agent = {}
    agents = hub.discover_agents()
    rows = []
    for a in agents:
        if agent and a["id"] != agent:
            continue
        if not agent and not include_disabled and not hub.is_enabled(a["id"], hub.load_agents_cfg()):
            continue
        sim = (simulate or {}).get(a["id"]) if simulate else None
        rows.append(audit_agent(a, cen, thresholds, mcp_by_agent, sim, project_only))
    rows.sort(key=lambda r: -r["total_hi"])
    return {
        "ok": True,
        "generated": hub.now_iso(),
        "thresholds": dict(thresholds or DEFAULT_THRESHOLDS),
        "agents": rows,
        "summary": {
            "count": len(rows),
            "over_warn": sum(1 for r in rows if r["level"] != "ok"),
            "levels": {lv: sum(1 for r in rows if r["level"] == lv)
                       for lv in ("ok", "warn", "high", "critical")},
            "max_agent": rows[0]["agent"] if rows else None,
            "max_total_hi": rows[0]["total_hi"] if rows else 0,
        },
        "note": "常驻上下文估算：技能 name+path+description（含冗余多语言字段）+ 插件技能 + MCP 工具 schema；"
                "区间估算，非真实计费值。",
    }


def compare(plan: dict) -> dict:
    """改造前 vs dry-run 方案（profiles.plan_global_core 的输出）对比。"""
    cen = ms.central_names()
    project_only = set(hub.project_only_names())
    simulate = {}
    for p in plan.get("plans") or []:
        if p.get("desired") is not None:
            simulate[p["agent"]] = p["desired"]
    before = audit()
    after = audit(simulate=simulate)
    bmap = {r["agent"]: r for r in before["agents"]}
    amap = {r["agent"]: r for r in after["agents"]}
    rows = []
    for aid in bmap:
        b, a = bmap[aid], amap.get(aid)
        if not a:
            continue
        removed = sorted(set(b.get("project_only_visible") or []) - set(a.get("project_only_visible") or []))
        rows.append({
            "agent": aid, "strategy": b["strategy"],
            "before": {"visible": b["visible_count"], "lo": b["total_lo"], "hi": b["total_hi"], "level": b["level"]},
            "after": {"visible": a["visible_count"], "lo": a["total_lo"], "hi": a["total_hi"], "level": a["level"]},
            "removed_count": b["visible_count"] - a["visible_count"],
            "project_only_excluded": removed,
            "plan_ops": (next((p.get("ops") for p in plan.get("plans") or [] if p["agent"] == aid), []) or []),
        })
    return {"ok": True, "before": before["summary"], "after": after["summary"],
            "rows": rows, "note": before["note"]}


def _fmt_row(r: dict) -> str:
    mcp = r["mcp"]
    mcp_s = f"{mcp['lo']}~{mcp['hi']}" if mcp else "unknown"
    return (f"  {r['agent']:14} {r['strategy']:19} vis={r['visible_count']:3} "
            f"skills={r['skills']['lo']:5}~{r['skills']['hi']:<5} "
            f"plugins={r['plugins']['count']:2} mcp={mcp_s:12} "
            f"TOTAL={r['total_lo']:5}~{r['total_hi']:<5} [{r['level']}]")


def main(argv: list[str]) -> int:
    as_json = "--json" in argv
    only = ""
    include_disabled = "--all" in argv
    if "--agent" in argv:
        only = argv[argv.index("--agent") + 1]
    thresholds = dict(DEFAULT_THRESHOLDS)
    if "--thresholds" in argv:
        parts = argv[argv.index("--thresholds") + 1].split(",")
        if len(parts) == 3:
            thresholds = {"warn": int(parts[0]), "high": int(parts[1]), "critical": int(parts[2])}
    if "--plan" in argv:
        import profiles
        plan = profiles.plan_global_core()
        cmp_ = compare(plan)
        if as_json:
            print(json.dumps({"plan": plan, "compare": cmp_}, ensure_ascii=False, indent=2))
            return 0
        print("改造前 vs dry-run 方案（Core Global Profile）：")
        for row in cmp_["rows"]:
            b, a = row["before"], row["after"]
            print(f"  {row['agent']:14} {b['visible']:3} -> {a['visible']:3} 技能 | "
                  f"{b['lo']}~{b['hi']} -> {a['lo']}~{a['hi']} tokens | "
                  f"{b['level']} -> {a['level']} | 排除 project-only {len(row['project_only_excluded'])} 个")
        return 0
    r = audit(agent=only, include_disabled=include_disabled, thresholds=thresholds)
    if as_json:
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return 0
    print(f"上下文常驻预算审计（估算区间，非真实计费值）  thresholds={r['thresholds']}")
    for row in r["agents"]:
        print(_fmt_row(row))
    s = r["summary"]
    print(f"\nsummary: agents={s['count']} levels={s['levels']} max={s['max_agent']}({s['max_total_hi']})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
