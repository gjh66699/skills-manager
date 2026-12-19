#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""检查各执行框架的技能加载行为（只读，不启动任何模型）。

回答四个问题：
1. 每个 Agent 的 skills 目录实际能看到多少技能、怎么挂的
   （逐个 junction / 实体复制 / 整目录链接 dir-link / 无）；
2. 该 Agent 走哪种挂载策略（mount_strategies），是否支持原生 config_filter 与项目级配置；
3. 除主 skills 目录外还有哪些技能来源（辅助目录 / 配置文件 / 插件 / 共享目录）；
4. Project Skill Profile 在这个 Agent 上能不能落地、怎么落地。

不启动模型、不读会话内容、不改任何文件。
用法：
    python check_agent_loading.py                # 全部已发现 Agent
    python check_agent_loading.py codex antigravity
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hub  # noqa: E402
import mount_strategies as ms  # noqa: E402

# 框架配置文件里可能出现的「技能加载」相关键。只做字面匹配，不解释语义。
SKILL_KEYS = ("skill", "skills", "skill_dir", "skills_dir", "skill_path", "enabled_skills",
              "include_only", "exclude", "disabledskills", "skilloverrides", "permission")


def _config_skill_lines(path: Path) -> list[str]:
    if not path.is_file():
        return []
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    out = []
    for line in text.splitlines():
        low = line.lower()
        if any(k in low for k in SKILL_KEYS):
            out.append(line.strip()[:140])
    return out


def inspect(aid: str) -> dict:
    a = next((x for x in hub.discover_agents() if x["id"] == aid), None)
    if a is None:
        return {"agent": aid, "found": False}
    sd = a.get("skills_dir")
    p = Path(sd) if sd else None
    strategy = ms.detect_strategy(a)
    vis = ms.list_visible(a)
    eff = ms.effective_visible(a)
    fs = ms.read_filter_state(a)
    row = {"agent": aid, "found": True, "label": a.get("label"),
           "root": a.get("root"), "skills_dir": sd,
           "enabled": hub.is_enabled(aid, hub.load_agents_cfg()),
           "strategy": strategy}

    if not p or not p.is_dir():
        row["error"] = "skills 目录不存在"
        row["visible_skills"] = 0
        row["link_kinds"] = {}
        row["whole_dir_linked"] = False
    else:
        # 复用 hub.link_kind，但整目录链接按 dir-link 口径统计（内部每一项都是中心库本体，不是副本）
        row.update({
            "visible_skills": len(vis["names"]),
            "link_kinds": vis["kinds"],           # whole-dir 时为 {"dir-link": N}
            "whole_dir_linked": vis["whole_dir_linked"],
        })

    row["effective_visible"] = len(eff["names"])
    row["config_filter"] = {
        "dialect": fs.get("dialect"),
        "kind": fs.get("kind"),
        "path": fs.get("path"),
        "active": bool(eff.get("config_filter")),
        "include_only": len(fs.get("include_only") or []),
        "exclude": len(fs.get("exclude") or []),
    }
    row["project_level"] = bool(ms.FILTER_DIALECTS[fs["dialect"]]["project_level"]) if fs.get("dialect") else False
    row["aux_skill_dirs"] = a.get("aux_skill_dirs") or []
    row["skill_configs"] = a.get("skill_configs") or []
    row["shared_skill_dirs"] = a.get("shared_skill_dirs") or []
    row["plugins_dir"] = a.get("plugins_dir")
    row["mcp_files"] = [f for f, _ in (a.get("mcp_files") or [])]

    cfg_lines = []
    for fp in row["skill_configs"] + [f for f, _ in (a.get("mcp_files") or [])]:
        cfg_lines += _config_skill_lines(Path(fp))
    for extra in (Path(a["root"]) / "settings.yaml", Path(a["root"]) / "config.toml",
                  Path(a["root"]) / "skills.json"):
        if extra.is_file() and str(extra) not in row["skill_configs"]:
            cfg_lines += _config_skill_lines(extra)
    row["config_skill_lines"] = cfg_lines[:10]

    # profile 在这个 agent 上能不能落地
    can_filter = bool(fs.get("dialect"))
    if strategy == "whole_dir_link" and not can_filter:
        row["profile_enforceable"] = False
        row["profile_note"] = ("整目录链接且无原生过滤：需切换为「真实目录 + 逐技能 junction」"
                               "（mount_strategies.plan_for_agent 可 dry-run 预览）")
    elif strategy == "whole_dir_link":
        row["profile_enforceable"] = True
        row["profile_note"] = f"整目录链接 + 原生过滤（{fs['dialect']}）：保留链接，用配置白名单/开关收敛"
    elif strategy == "copy_mount":
        row["profile_enforceable"] = True
        row["profile_note"] = "实体复制：按目标集合增删受管副本（移除前备份到 backup/<ts>/）"
    elif strategy == "per_skill_junction":
        row["profile_enforceable"] = True
        row["profile_note"] = "逐个 junction：按目标集合增删链接（只删链接本身）"
    else:
        row["profile_enforceable"] = False
        row["profile_note"] = "没有 skills 目录，无法挂载"
    return row


def main(argv: list[str]) -> int:
    targets = [a for a in argv[1:] if not a.startswith("-")]
    if not targets:
        targets = [a["id"] for a in hub.discover_agents()]
    rows = [inspect(a) for a in targets]
    whole = [r["agent"] for r in rows if r.get("whole_dir_linked")]
    core = None
    try:
        import profiles
        g = profiles.global_core()
        core = {"name": g["name"], "skills": len(g["skills"]), "legacy_candidates": list(g["legacy_candidates"])}
    except Exception:
        pass
    out = {
        "checked": targets,
        "agents": rows,
        "conclusion": {
            "profile_mechanism": "per-agent mount strategies（可执行，默认 dry-run 预览）",
            "explanation": "每个 Agent 按挂载策略适配器执行：逐个 junction 的按目标集合增删链接；"
                           "整目录链接的优先用原生 config_filter（如 Antigravity skills.json include_only），"
                           "没有过滤方言的需切换为真实目录 + 逐技能 junction；只能实体复制的用受管副本。"
                           "不在全局基线里的技能仍可通过 skills-manager-readonly MCP 的 L1/L2/L3 按需读取。",
            "whole_dir_linked_agents": whole,
            "core_global_profile": core,
        },
        "limits": [
            "只做静态检查：看目录内容、挂载方式、配置文件与清单。",
            "没有启动任何模型，因此不能证明框架运行时是否把全部 SKILL.md 注入上下文；"
            "常驻预算估算见 budget.py（同样为估算区间）。",
            "要确认运行时行为，需要在对应框架里实测一次 token 用量或上下文内容。",
        ],
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
