# -*- coding: utf-8 -*-
"""挂载策略适配器（Mount Strategy Adapters）。

把「某个 Agent 应该看到哪些 skill」翻译成各 Agent 自己支持的落地方式。
所有 Agent 共用同一套接口，不为单个 Agent 写特例分支。

策略（strategy）：
  per_skill_junction  逐个目录联接：缺的补链接、多的删链接（只删链接本身）
  copy_mount          只能实体复制（COPY_MOUNT_AGENTS，如 Antigravity）
  whole_dir_link      skills 目录整体指向中心库（无法按技能排除，只能整体切换）
  none                没有 skills 目录

可见性过滤（config_filter，可选叠加在任一物理策略上）：
  原生配置清单/开关，不动物理目录：
  - antigravity_manifest  Antigravity  skills.json：entries[].include_only / exclude
  - codex_toml            Codex        config.toml  [[skills.config]] enabled=false
  - claude_settings       Claude Code  settings.json skillOverrides[name]="off"
  - copilot_settings      Copilot CLI  settings.json disabledSkills[]
  - opencode_json         OpenCode     opencode.json permission.skill[name]="deny"

所有写操作：
  - 默认 dry_run=True，只返回计划，不动磁盘；
  - 真正执行（confirm=True）前先备份原文件 / 原链接目标到 backup/<ts>/；
  - 严禁对整目录 junction 遍历删除内部子项（只 safe_remove_link 目录本身）。
"""
from __future__ import annotations

import datetime
import json
import os
import re
import shutil
from pathlib import Path

import hub

# ---------------------------------------------------------------- 方言定义

FILTER_DIALECTS = {
    "antigravity_manifest": {
        "label": "Antigravity skills.json（entries[].include_only / exclude）",
        "agent": "antigravity",
        "kind": "allow_deny",          # 同时支持白名单与黑名单
        "project_level": True,         # 支持项目级 .agents/skills.json
    },
    "codex_toml": {
        "label": "Codex config.toml（[[skills.config]] enabled=false）",
        "agent": "codex",
        "kind": "deny",
        "project_level": False,
    },
    "claude_settings": {
        "label": "Claude Code settings.json（skillOverrides[name]=off）",
        "agent": "claude",
        "kind": "deny",
        "project_level": True,
    },
    "copilot_settings": {
        "label": "Copilot CLI settings.json（disabledSkills[]）",
        "agent": "copilot",
        "kind": "deny",
        "project_level": False,
    },
    "opencode_json": {
        "label": "OpenCode opencode.json（permission.skill）",
        "agent": "opencode",
        "kind": "deny",
        "project_level": True,
    },
}
_AGENT_TO_DIALECT = {v["agent"]: k for k, v in FILTER_DIALECTS.items()}

MANAGED_BLOCK_START = "# >>> skills-manager managed: skills.config (do not edit inside)"
MANAGED_BLOCK_END = "# <<< skills-manager managed"
_STATE_FILE = hub.TMP_DIR / "managed_filters.json"


# ---------------------------------------------------------------- 基础工具

def _ts() -> str:
    return datetime.datetime.now().strftime("%Y%m%d-%H%M%S")


def _load_state() -> dict:
    try:
        if _STATE_FILE.is_file():
            d = json.loads(_STATE_FILE.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                return d
    except Exception:
        pass
    return {}


def _save_state(state: dict) -> None:
    try:
        _STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        _STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


def _norm(p) -> str:
    try:
        return str(Path(p).resolve()).lower()
    except OSError:
        return str(p).lower()


def _read_json_tolerant(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return {}
    try:
        return json.loads(text)
    except Exception:
        try:
            return json.loads(hub._strip_jsonc(text))
        except Exception:
            return {}


def central_names() -> list[str]:
    cen = hub.central_skills_dir()
    try:
        return sorted(e.name for e in cen.iterdir()
                      if e.is_dir() and not e.name.startswith("."))
    except OSError:
        return []


# ---------------------------------------------------------------- 方言：读写

def dialect_for(agent) -> str | None:
    """这个 agent 是否有原生配置过滤方言。"""
    return _AGENT_TO_DIALECT.get(agent.get("id"))


def manifest_path(agent) -> Path | None:
    """Antigravity 全局清单路径。"""
    if dialect_for(agent) == "antigravity_manifest":
        return Path(agent["root"]).parent / "config" / "skills.json"
    return None


def config_path(agent) -> Path | None:
    """非 Antigravity 方言的配置文件路径。"""
    d = dialect_for(agent)
    root = Path(agent["root"])
    if d == "codex_toml":
        return root / "config.toml"
    if d == "claude_settings":
        return root / "settings.json"
    if d == "copilot_settings":
        return root / "settings.json"
    if d == "opencode_json":
        return root / "opencode.json"
    return None


def read_filter_state(agent) -> dict:
    """读取该 agent 当前的原生过滤配置（只读）。

    返回 {"dialect", "path", "include_only": [...], "exclude": [...], "raw": ...}
    include_only 为空表示未限制；exclude 为明确排除的名字。
    """
    d = dialect_for(agent)
    out = {"dialect": d, "path": None, "include_only": [], "exclude": [], "kind": None}
    if not d:
        return out
    out["kind"] = FILTER_DIALECTS[d]["kind"]
    if d == "antigravity_manifest":
        mp = manifest_path(agent)
        out["path"] = str(mp) if mp else None
        data = _read_json_tolerant(mp) if mp else {}
        cen = _norm(hub.central_skills_dir())
        top_excl = [str(x) for x in (data.get("exclude") or [])]
        for ent in (data.get("entries") or []):
            if not isinstance(ent, dict):
                continue
            p = ent.get("path")
            if not p:
                continue
            cand = Path(os.path.expandvars(os.path.expanduser(str(p))))
            if not cand.is_absolute():
                cand = (mp.parent / cand) if mp else cand
            if _norm(cand) in (cen, _norm(hub.central_skills_dir())) or _norm(cand) == cen:
                inc = ent.get("include_only")
                if isinstance(inc, list):
                    out["include_only"] = [str(x) for x in inc]
                if isinstance(ent.get("exclude"), list):
                    out["exclude"] = [str(x) for x in ent["exclude"]]
                break
        out["exclude"] = sorted(set(out["exclude"]) | set(top_excl))
        return out
    cp = config_path(agent)
    out["path"] = str(cp) if cp else None
    if not cp or not cp.is_file():
        return out
    if d == "codex_toml":
        try:
            text = cp.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return out
        out["exclude"] = _parse_codex_disabled(text)
    elif d == "claude_settings":
        data = _read_json_tolerant(cp)
        ov = data.get("skillOverrides") or {}
        if isinstance(ov, dict):
            out["exclude"] = sorted(k for k, v in ov.items() if v == "off")
    elif d == "copilot_settings":
        data = _read_json_tolerant(cp)
        ds = data.get("disabledSkills") or []
        if isinstance(ds, list):
            out["exclude"] = sorted(str(x) for x in ds)
    elif d == "opencode_json":
        data = _read_json_tolerant(cp)
        perm = ((data.get("permission") or {}).get("skill") or {})
        if isinstance(perm, dict):
            out["exclude"] = sorted(k for k, v in perm.items() if v == "deny" and k != "*")
    return out


def _parse_codex_disabled(text: str) -> list[str]:
    names = []
    try:
        import tomllib
        d = tomllib.loads(text)
        for item in ((d.get("skills") or {}).get("config") or []):
            if isinstance(item, dict) and item.get("enabled") is False and item.get("name"):
                names.append(str(item["name"]))
    except Exception:
        for m in re.finditer(r'\[\[skills\.config\]\]([^\[]*)', text):
            blk = m.group(1)
            nm = re.search(r'name\s*=\s*"([^"]+)"', blk)
            en = re.search(r'enabled\s*=\s*(true|false)', blk)
            if nm and en and en.group(1) == "false":
                names.append(nm.group(1))
    return sorted(set(names))


def _filter_plan_antigravity(agent, desired: list[str], cen: list[str]) -> dict:
    """生成 Antigravity skills.json 的 include_only 变更计划。"""
    mp = manifest_path(agent)
    data = _read_json_tolerant(mp) if mp else {}
    if not isinstance(data, dict):
        data = {}
    new = json.loads(json.dumps(data))  # deep copy
    entries = new.get("entries")
    if not isinstance(entries, list):
        entries = []
        new["entries"] = entries
    cen_res = _norm(hub.central_skills_dir())
    target = None
    for ent in entries:
        if not isinstance(ent, dict) or not ent.get("path"):
            continue
        cand = Path(os.path.expandvars(os.path.expanduser(str(ent["path"]))))
        if not cand.is_absolute():
            cand = (mp.parent / cand) if mp else cand
        if _norm(cand) == cen_res:
            target = ent
            break
    if target is None:
        # 兼容：清单指向的是 agent 自己的 skills 目录（若它本身是中心库的链接）
        sd = agent.get("skills_dir")
        for ent in entries:
            if not isinstance(ent, dict) or not ent.get("path"):
                continue
            cand = Path(os.path.expandvars(os.path.expanduser(str(ent["path"]))))
            if not cand.is_absolute():
                cand = (mp.parent / cand) if mp else cand
            if sd and _norm(cand) == _norm(sd):
                target = ent
                break
    created_entry = False
    if target is None:
        target = {"path": str(hub.central_skills_dir())}
        entries.append(target)
        created_entry = True
    want = [n for n in sorted(set(desired)) if n in set(cen)]
    target["include_only"] = want
    target.pop("exclude", None)
    # 自动扫描的辅助技能目录（~/.gemini/config/skills）不受条目 include_only 约束：
    # 不在 desired 里的同名技能用顶层 exclude 隐藏（保留用户已有的 exclude）。
    aux_names = []
    for aux in agent.get("aux_skill_dirs") or []:
        ap = Path(aux)
        if not ap.is_dir():
            continue
        try:
            for e in ap.iterdir():
                if e.is_dir() and not e.name.startswith(".") and hub.find_skill_md(e) is not None:
                    aux_names.append(e.name)
        except OSError:
            pass
    aux_extra = sorted(set(aux_names) - set(want))
    old_excl = [str(x) for x in (data.get("exclude") or [])]
    # 曾经为辅助目录写的 exclude，若该技能已回到 desired（如恢复进基线），必须从 exclude 移除，
    # 否则 exclude 会压过 include_only 把它重新隐藏。
    merged_excl = sorted((set(old_excl) | set(aux_extra)) - set(want))
    if merged_excl:
        new["exclude"] = merged_excl
    else:
        new.pop("exclude", None)
    return {
        "op": "write_manifest", "dialect": "antigravity_manifest",
        "file": str(mp), "before": data, "after": new,
        "created_entry": created_entry,
        "summary": f"skills.json entries 中指向中心库的条目设置 include_only={len(want)} 项"
                   + (f"，顶层 exclude {len(aux_extra)} 个辅助目录技能" if aux_extra else ""),
    }


def antigravity_toggle_exclude(agent, add=(), remove=()) -> dict | None:
    """构造 Antigravity skills.json 顶层 exclude 的增量变更计划（op: write_manifest）。

    Antigravity 除自己的 skills 目录外还会扫描 ~/.agents/skills 等共享根目录：
    取消挂载单个技能时仅摘掉自己的链接不够（同名技能仍会从共享目录被发现），
    顶层 exclude 才是对某个技能「Antigravity 不可见」的开关。
    只改顶层 exclude，entries 与其余字段原样保留；无需变更时返回 None。
    """
    if dialect_for(agent) != "antigravity_manifest":
        return None
    mp = manifest_path(agent)
    if not mp:
        return None
    data = _read_json_tolerant(mp)
    if not isinstance(data, dict):
        data = {}
    old_excl = {str(x) for x in (data.get("exclude") or [])}
    add_set = {str(x) for x in add if x}
    rem_set = {str(x) for x in remove if x}
    new_excl = (old_excl | add_set) - rem_set
    if new_excl == old_excl:
        return None
    new = json.loads(json.dumps(data))
    if new_excl:
        new["exclude"] = sorted(new_excl)
    else:
        new.pop("exclude", None)
    added = sorted(new_excl - old_excl)
    removed = sorted(old_excl - new_excl)
    parts = []
    if added:
        parts.append("新增 exclude " + (f"{len(added)} 个" if len(added) > 3 else str(added)))
    if removed:
        parts.append("移除 exclude " + (f"{len(removed)} 个" if len(removed) > 3 else str(removed)))
    return {
        "op": "write_manifest", "dialect": "antigravity_manifest",
        "file": str(mp), "before": data, "after": new,
        "summary": "Antigravity 顶层 exclude：" + "，".join(parts),
    }


def apply_antigravity_exclude(agent, add=(), remove=()) -> dict | None:
    """立即把顶层 exclude 增量写入 skills.json（写前自动备份）。无变更时返回 None。"""
    op = antigravity_toggle_exclude(agent, add=add, remove=remove)
    if op is None:
        return None
    return apply_plan(agent, {"agent": agent.get("id"), "ops": [op], "requires_confirm": False},
                      dry_run=False, confirm=True)


def _filter_plan_deny(agent, desired: list[str], cen: list[str]) -> dict:
    """生成 deny 型方言的过滤计划（把不在 desired 里的技能关掉）。"""
    d = dialect_for(agent)
    cp = config_path(agent)
    disable = sorted(set(cen) - set(desired))
    if d == "codex_toml":
        old = cp.read_text(encoding="utf-8", errors="replace") if cp and cp.is_file() else ""
        new = _codex_toml_with_disabled(old, disable)
        return {"op": "write_codex_toml", "dialect": d, "file": str(cp),
                "before_text": old, "after_text": new,
                "summary": f"config.toml [[skills.config]] 写入 {len(disable)} 条 enabled=false"}
    data = _read_json_tolerant(cp) if cp else {}
    if not isinstance(data, dict):
        data = {}
    new = json.loads(json.dumps(data))
    want_set = set(desired)
    if d == "claude_settings":
        ov = dict(new.get("skillOverrides")) if isinstance(new.get("skillOverrides"), dict) else {}
        for k in list(ov.keys()):
            if k in want_set and ov[k] == "off":
                ov.pop(k, None)   # 重新勾选：去掉旧的 off 覆盖，恢复默认开启
        for n in disable:
            ov[n] = "off"
        new["skillOverrides"] = ov
        summary = f"settings.json skillOverrides 写入 {len(disable)} 条 off"
    elif d == "copilot_settings":
        cur = {str(x) for x in (new.get("disabledSkills") or [])}
        cur -= want_set
        cur.update(disable)
        new["disabledSkills"] = sorted(cur)
        summary = f"settings.json disabledSkills 写入 {len(disable)} 条"
    elif d == "opencode_json":
        perm = new.get("permission") if isinstance(new.get("permission"), dict) else {}
        sk = perm.get("skill") if isinstance(perm.get("skill"), dict) else {}
        sk = dict(sk)
        sk.setdefault("*", "allow")
        for k in list(sk.keys()):
            if k != "*" and k in want_set and sk[k] == "deny":
                sk.pop(k, None)   # 重新勾选：去掉 deny，回落到 * = allow
        for n in disable:
            sk[n] = "deny"
        perm["skill"] = sk
        new["permission"] = perm
        summary = f"opencode.json permission.skill 写入 {len(disable)} 条 deny"
    else:
        raise ValueError(f"未知方言: {d}")
    return {"op": "write_config", "dialect": d, "file": str(cp),
            "before": data, "after": new, "summary": summary}


def _codex_toml_with_disabled(text: str, disable: list[str]) -> str:
    """替换/追加受管块。受管块以外的内容原样保留。"""
    lines = text.splitlines()
    out, skip = [], False
    for ln in lines:
        if ln.strip() == MANAGED_BLOCK_START:
            skip = True
            continue
        if skip:
            if ln.strip() == MANAGED_BLOCK_END:
                skip = False
            continue
        out.append(ln)
    while out and not out[-1].strip():
        out.pop()
    if disable:
        out.append("")
        out.append(MANAGED_BLOCK_START)
        for n in disable:
            out.append("[[skills.config]]")
            out.append(f'name = "{n}"')
            out.append("enabled = false")
        out.append(MANAGED_BLOCK_END)
    return "\n".join(out).rstrip("\n") + "\n"


# ---------------------------------------------------------------- 策略识别

def is_whole_dir_linked(agent) -> bool:
    sd = agent.get("skills_dir")
    if not sd:
        return False
    try:
        return hub._is_whole_linked(Path(sd))
    except Exception:
        return False


def detect_strategy(agent) -> str:
    sd = agent.get("skills_dir")
    if not sd:
        return "none"
    if is_whole_dir_linked(agent):
        return "whole_dir_link"
    if agent.get("id") in hub.COPY_MOUNT_AGENTS:
        return "copy_mount"
    return "per_skill_junction"


def list_visible(agent) -> dict:
    """该 agent 当前物理可见的技能集合（不含原生过滤后的裁剪）。"""
    sd = agent.get("skills_dir")
    out = {"names": [], "kinds": {}, "whole_dir_linked": False}
    if not sd:
        return out
    p = Path(sd)
    if not p.is_dir():
        return out
    whole = is_whole_dir_linked(agent)
    out["whole_dir_linked"] = whole
    names = []
    for e in sorted(p.iterdir(), key=lambda x: x.name):
        if e.name.startswith(".") or e.name in ("cache", "node_modules"):
            continue
        k, _ = hub.link_kind(e)
        if k == "missing":
            continue
        if whole:
            k = "dir-link"
        if k == "copy" and not e.is_dir():
            continue
        names.append(e.name)
        out["kinds"][k] = out["kinds"].get(k, 0) + 1
    out["names"] = names
    return out


def effective_visible(agent, cen: list[str] | None = None) -> dict:
    """考虑原生 config_filter 之后，该 agent 实际能看到的技能名。"""
    cen = cen if cen is not None else central_names()
    vis = list_visible(agent)
    fs = read_filter_state(agent)
    names = list(vis["names"])
    filtered = False
    if fs.get("include_only"):
        allow = set(fs["include_only"])
        names = [n for n in names if n in allow]
        filtered = True
    if fs.get("exclude"):
        ex = set(fs["exclude"])
        names = [n for n in names if n not in ex]
        filtered = True
    return {"names": names, "raw_names": vis["names"], "kinds": vis["kinds"],
            "whole_dir_linked": vis["whole_dir_linked"],
            "config_filter": fs if (fs.get("dialect") and (fs.get("include_only") or fs.get("exclude"))) else None,
            "filtered": filtered}


# ---------------------------------------------------------------- 计划生成

def _have_map(sd: Path) -> dict:
    have = {}
    try:
        entries = list(sd.iterdir())
    except OSError:
        return have
    for e in entries:
        if e.name.startswith(".") or e.name in ("cache", "node_modules"):
            continue
        k, _ = hub.link_kind(e)
        if k in ("junction", "symlink", "copy", "broken"):
            have[e.name] = k
    return have


def plan_for_agent(agent, desired: list[str], cen: list[str] | None = None) -> dict:
    """为单个 agent 生成「收敛到 desired 技能集合」的 dry-run 计划。

    返回 {"agent", "strategy", "desired_count", "ops": [...], "notes": [...],
          "requires_confirm": bool, "supported": bool}
    """
    cen = cen if cen is not None else central_names()
    cen_set = set(cen)
    desired_set = {n for n in desired if n in cen_set}
    unknown = sorted(set(desired) - cen_set)
    strategy = detect_strategy(agent)
    aid = agent.get("id")
    plan = {"agent": aid, "strategy": strategy, "desired_count": len(desired_set),
            "unknown": unknown, "ops": [], "notes": [], "requires_confirm": False,
            "supported": True, "visible_before": len(effective_visible(agent, cen)["names"]),
            "visible_after": len(desired_set)}

    if strategy == "none":
        plan["supported"] = False
        plan["notes"].append("没有 skills 目录，无法挂载")
        return plan

    if strategy == "whole_dir_link":
        d = dialect_for(agent)
        if d and FILTER_DIALECTS[d]["kind"] == "allow_deny":
            op = _filter_plan_antigravity(agent, sorted(desired_set), cen)
            if op["after"] != op["before"]:
                plan["ops"].append(op)
            plan["notes"].append("整目录链接保留不动，用原生 skills.json include_only 控制可见集合")
            return plan
        if d:
            op = _filter_plan_deny(agent, sorted(desired_set), cen)
            if "before_text" in op:
                changed = op.get("before_text") != op.get("after_text")
            else:
                changed = op.get("after") != op.get("before")
            if changed:
                plan["ops"].append(op)
            plan["notes"].append(f"整目录链接保留不动，用 {FILTER_DIALECTS[d]['label']} 关闭多余技能")
            return plan
        # 无原生过滤：只能把整目录链接拆成真实目录 + 逐技能 junction
        sd = Path(agent["skills_dir"])
        try:
            target = str(Path(os.path.realpath(str(sd))).resolve())
        except OSError:
            target = ""
        plan["requires_confirm"] = True
        plan["ops"].append({"op": "unlink_whole_dir", "path": str(sd), "target": target,
                            "note": "只删除目录链接本身，绝不动中心库"})
        plan["ops"].append({"op": "mkdir", "path": str(sd)})
        for n in sorted(desired_set):
            plan["ops"].append({"op": "link", "name": n, "link": str(sd / n),
                                "target": str(hub.central_skills_dir() / n)})
        plan["notes"].append("该 agent 无原生过滤：需把整目录链接替换为真实目录 + 逐技能 junction（需 confirm）")
        return plan

    sd = Path(agent["skills_dir"])
    if not sd.is_dir():
        plan["ops"].append({"op": "mkdir", "path": str(sd)})
    have = _have_map(sd) if sd.is_dir() else {}
    if strategy == "copy_mount":
        for n in sorted(desired_set):
            cur = have.get(n)
            if cur is None:
                plan["ops"].append({"op": "copy_add", "name": n, "dst": str(sd / n),
                                    "src": str(hub.central_skills_dir() / n)})
            elif cur == "copy":
                if _copy_differs(sd / n, hub.central_skills_dir() / n):
                    plan["ops"].append({"op": "copy_refresh", "name": n, "dst": str(sd / n),
                                        "src": str(hub.central_skills_dir() / n)})
            else:
                # 该 agent 不认链接：把现存链接换成实体
                plan["ops"].append({"op": "replace_link_with_copy", "name": n,
                                    "dst": str(sd / n), "src": str(hub.central_skills_dir() / n)})
        for n in sorted(set(have) - desired_set):
            if have[n] == "copy":
                if n in cen_set:
                    plan["ops"].append({"op": "copy_remove", "name": n, "dst": str(sd / n),
                                        "backup": True})
                else:
                    plan["notes"].append(f"自定义技能 {n} 不在中心库，保留不动")
            else:
                plan["ops"].append({"op": "unlink", "name": n, "link": str(sd / n)})
        if plan["ops"]:
            plan["requires_confirm"] = True
        return plan

    # per_skill_junction
    for n in sorted(desired_set):
        if n not in have:
            plan["ops"].append({"op": "link", "name": n, "link": str(sd / n),
                                "target": str(hub.central_skills_dir() / n)})
    for n in sorted(set(have) - desired_set):
        if have[n] == "copy":
            plan["notes"].append(f"实体目录 {n} 不在 desired 内，按安全约定不删除")
        else:
            plan["ops"].append({"op": "unlink", "name": n, "link": str(sd / n)})
    # Antigravity 还会从 ~/.agents/skills 等共享目录发现技能：把「不在 desired」的中心库技能
    # 写入 skills.json 顶层 exclude，desired 内的从 exclude 移除，保证可见集合精确等于 desired。
    if dialect_for(agent) == "antigravity_manifest":
        ex_op = antigravity_toggle_exclude(agent, add=sorted(cen_set - desired_set),
                                           remove=sorted(desired_set))
        if ex_op is not None:
            plan["ops"].append(ex_op)
            plan["notes"].append("同步维护 Antigravity skills.json 顶层 exclude（屏蔽共享目录 ~/.agents/skills 泄漏）")
    if plan["ops"]:
        plan["requires_confirm"] = True
    return plan


def _copy_differs(dst: Path, src: Path) -> bool:
    """粗判实体副本是否与中心库不一致（比 SKILL.md 的 mtime+size）。"""
    try:
        a = hub.find_skill_md(dst)
        b = hub.find_skill_md(src)
        if a is None or b is None:
            return True
        sa, sb = a.stat(), b.stat()
        return (sa.st_size != sb.st_size) or (int(sa.st_mtime) != int(sb.st_mtime))
    except OSError:
        return True


# ---------------------------------------------------------------- 执行

def _write_with_backup(path: Path, content: str, dry_run: bool, bak_note: str = "") -> dict:
    if dry_run:
        return {"file": str(path), "dry_run": True, "bytes": len(content.encode("utf-8"))}
    path.parent.mkdir(parents=True, exist_ok=True)
    backup = None
    if path.is_file():
        backup = str(hub.backup_path(path))
    tmp = path.with_suffix(path.suffix + ".sm-tmp")
    tmp.write_text(content, encoding="utf-8")
    os.replace(tmp, path)
    return {"file": str(path), "dry_run": False, "backup": backup, "note": bak_note}


def apply_plan(agent, plan: dict, dry_run: bool = True, confirm: bool = False) -> dict:
    """执行 plan_for_agent 生成的计划。默认 dry_run，不动任何文件。"""
    aid = plan.get("agent") or agent.get("id")
    if dry_run:
        return {"ok": True, "agent": aid, "dry_run": True,
                "would_apply": len(plan.get("ops") or []),
                "ops": plan.get("ops") or [], "notes": plan.get("notes") or []}
    if plan.get("requires_confirm") and not confirm:
        return {"ok": False, "agent": aid, "error": "该计划需要 confirm=True 才会执行",
                "ops": plan.get("ops") or []}
    results = []
    ts = _ts()
    bakdir = hub.BACKUP_DIR / ts
    removed_links = []
    removed_copies = []
    for op in plan.get("ops") or []:
        kind = op.get("op")
        try:
            if kind == "write_manifest":
                path = Path(op["file"])
                data = op["after"]
                r = _write_with_backup(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n", False)
                results.append({"op": kind, **r})
            elif kind == "write_codex_toml":
                path = Path(op["file"])
                new_text = op["after_text"]
                try:
                    import tomllib
                    tomllib.loads(new_text)
                except Exception as e:
                    results.append({"op": kind, "file": str(path), "error": f"TOML 校验失败: {e}"})
                    continue
                r = _write_with_backup(path, new_text, False)
                results.append({"op": kind, **r})
            elif kind == "write_config":
                path = Path(op["file"])
                r = _write_with_backup(path, json.dumps(op["after"], ensure_ascii=False, indent=2) + "\n", False)
                results.append({"op": kind, **r})
            elif kind == "link":
                dst = Path(op["link"])
                if os.path.lexists(dst):
                    results.append({"op": kind, "name": op.get("name"), "skip": "目标已存在"})
                    continue
                hub.make_junction(dst, Path(op["target"]))
                results.append({"op": kind, "name": op.get("name"), "done": True})
            elif kind == "unlink":
                dst = Path(op["link"])
                tgt = None
                try:
                    tgt = os.readlink(str(dst))
                except OSError:
                    pass
                if hub.safe_remove_link(dst):
                    removed_links.append({"path": str(dst), "target": tgt})
                    results.append({"op": kind, "name": op.get("name"), "done": True})
                else:
                    results.append({"op": kind, "name": op.get("name"), "error": "不是链接，未删除"})
            elif kind == "copy_add":
                dst = Path(op["dst"])
                if os.path.lexists(dst):
                    results.append({"op": kind, "name": op.get("name"), "skip": "目标已存在"})
                    continue
                hub.make_copy(Path(op["src"]), dst)
                results.append({"op": kind, "name": op.get("name"), "done": True})
            elif kind == "copy_refresh":
                dst = Path(op["dst"])
                bakdir.mkdir(parents=True, exist_ok=True)
                bak = bakdir / f"{aid}__{op.get('name')}"
                if os.path.lexists(bak):
                    bak = bakdir / f"{aid}__{op.get('name')}__{ts}"
                shutil.move(str(dst), str(bak))
                hub.make_copy(Path(op["src"]), dst)
                removed_copies.append({"path": str(dst), "backup": str(bak)})
                results.append({"op": kind, "name": op.get("name"), "done": True, "backup": str(bak)})
            elif kind == "copy_remove":
                dst = Path(op["dst"])
                bakdir.mkdir(parents=True, exist_ok=True)
                bak = bakdir / f"{aid}__{op.get('name')}"
                if os.path.lexists(bak):
                    bak = bakdir / f"{aid}__{op.get('name')}__{ts}"
                shutil.move(str(dst), str(bak))
                removed_copies.append({"path": str(dst), "backup": str(bak)})
                results.append({"op": kind, "name": op.get("name"), "done": True, "backup": str(bak)})
            elif kind == "replace_link_with_copy":
                dst = Path(op["dst"])
                tgt = None
                try:
                    tgt = os.readlink(str(dst))
                except OSError:
                    pass
                if not hub.safe_remove_link(dst):
                    results.append({"op": kind, "name": op.get("name"), "error": "无法移除旧链接"})
                    continue
                removed_links.append({"path": str(dst), "target": tgt})
                hub.make_copy(Path(op["src"]), dst)
                results.append({"op": kind, "name": op.get("name"), "done": True})
            elif kind == "unlink_whole_dir":
                sd = Path(op["path"])
                if not hub._is_whole_linked(sd):
                    results.append({"op": kind, "error": "skills 目录已不是整目录链接，拒绝执行"})
                    return {"ok": False, "agent": aid, "error": "整目录链接状态变化，已中止", "results": results}
                if not hub.safe_remove_link(sd):
                    results.append({"op": kind, "error": "移除整目录链接失败"})
                    return {"ok": False, "agent": aid, "error": "移除整目录链接失败", "results": results}
                removed_links.append({"path": str(sd), "target": op.get("target"), "whole_dir": True})
                results.append({"op": kind, "done": True})
            elif kind == "mkdir":
                Path(op["path"]).mkdir(parents=True, exist_ok=True)
                results.append({"op": kind, "done": True})
            else:
                results.append({"op": kind, "error": "未知操作"})
        except Exception as e:
            results.append({"op": kind, "error": f"{type(e).__name__}: {e}"})
    # 记录移除的链接 / 副本，便于回滚
    if removed_links or removed_copies:
        bakdir.mkdir(parents=True, exist_ok=True)
        rec = {"agent": aid, "time": hub.now_iso(), "removed_links": removed_links,
               "removed_copies": removed_copies}
        (bakdir / f"mount_{aid}.json").write_text(
            json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
    ok = not any(r.get("error") for r in results)
    return {"ok": ok, "agent": aid, "dry_run": False, "results": results,
            "backup_dir": str(bakdir) if (removed_links or removed_copies) else None}


def rollback_mount(agent_id: str, backup_dir: str) -> dict:
    """按 mount_<agent>.json 把移除的链接/副本放回去（用于回滚一次 apply）。"""
    rec_file = Path(backup_dir) / f"mount_{agent_id}.json"
    if not rec_file.is_file():
        return {"ok": False, "error": f"找不到回滚记录: {rec_file}"}
    rec = json.loads(rec_file.read_text(encoding="utf-8"))
    done = []
    for item in rec.get("removed_links") or []:
        p = Path(item["path"])
        if item.get("whole_dir"):
            if os.path.lexists(p):
                # 把新建的真实目录清掉（只含本次建的链接）
                try:
                    if p.is_dir() and not hub._is_link(p):
                        for e in p.iterdir():
                            hub.safe_remove_link(e)
                        p.rmdir()
                except OSError:
                    pass
            if item.get("target") and not os.path.lexists(p):
                hub.make_junction(p, Path(item["target"]))
                done.append(str(p))
        else:
            if not os.path.lexists(p) and item.get("target"):
                hub.make_junction(p, Path(item["target"]))
                done.append(str(p))
    for item in rec.get("removed_copies") or []:
        p = Path(item["path"]); b = Path(item["backup"])
        if b.exists() and not os.path.lexists(p):
            shutil.move(str(b), str(p))
            done.append(str(p))
    return {"ok": True, "restored": done}


# ---------------------------------------------------------------- 全 Agent 矩阵

def strategy_matrix(agents=None, acfg=None) -> list[dict]:
    agents = agents if agents is not None else hub.discover_agents()
    acfg = acfg if acfg is not None else hub.load_agents_cfg()
    cen = central_names()
    rows = []
    for a in agents:
        st = detect_strategy(a)
        ev = effective_visible(a, cen)
        d = dialect_for(a)
        rows.append({
            "agent": a["id"],
            "label": a.get("label") or a["id"],
            "enabled": hub.is_enabled(a["id"], acfg),
            "strategy": st,
            "skills_dir": a.get("skills_dir"),
            "visible_raw": len(ev["raw_names"]),
            "visible_effective": len(ev["names"]),
            "config_filter": d,
            "config_filter_kind": FILTER_DIALECTS[d]["kind"] if d else None,
            "config_filter_active": bool(ev.get("config_filter")),
            "project_level": bool(FILTER_DIALECTS[d]["project_level"]) if d else False,
            "whole_dir_linked": ev["whole_dir_linked"],
            "aux_skill_dirs": a.get("aux_skill_dirs") or [],
            "skill_configs": a.get("skill_configs") or [],
            "plugins_dir": a.get("plugins_dir"),
        })
    return rows


def _main(argv: list[str]) -> int:
    rows = strategy_matrix()
    if "--json" in argv:
        print(json.dumps({"agents": rows}, ensure_ascii=False, indent=2))
        return 0
    print(f"{'agent':14} {'en':>2} {'strategy':19} {'vis':>4} {'eff':>4} {'filter':22} {'proj':>4}")
    for r in rows:
        print(f"{r['agent']:14} {int(r['enabled']):2} {r['strategy']:19} {r['visible_raw']:4} "
              f"{r['visible_effective']:4} {str(r['config_filter'] or '-'):22} {int(r['project_level']):4}")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))
