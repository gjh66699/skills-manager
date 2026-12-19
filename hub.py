#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Skills Manager - 本机 AI 工具的 skills / MCP / plugins 统一管理器

只做三件事：
  1. 扫描：把散落在各 agent 目录下的 skills、MCP 配置、插件汇总成一张表
  2. 诊断：找出实体副本、失效链接、配置漂移、重复下载风险
  3. 修复：把副本改成链接、删掉多余配置、把配置同步过去（每步都先备份）

启动:  python hub.py [--port 8899]
"""
import os
import re
import sys
import json
import hashlib
import shutil
import subprocess
import datetime
import argparse
import ctypes
import traceback
import stat as statmod
import time
import threading
from pathlib import Path

HOME = Path.home()
HUB_DIR = Path(__file__).resolve().parent
# Windows 下所有子进程都不弹控制台窗口
_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

ICON_DIR = HUB_DIR / "icons"
BACKUP_DIR = HUB_DIR / "backup"
LOG_DIR = HUB_DIR / "logs"
UI_FILE = HUB_DIR / "ui" / "index.html"
AGENTS_CFG = HUB_DIR / "agents.json"
ICONS_DIR = HUB_DIR / "icons"

REPARSE_JUNCTION = 0xA0000003
REPARSE_SYMLINK = 0xA000000C
FILE_ATTRIBUTE_REPARSE = 0x400

# 已知 agent 的友好名（自动发现时用来美化显示）
PRETTY = {
    "workbuddy": "WorkBuddy", "codebuddy": "CodeBuddy", "codebuddycn": "CodeBuddy CN",
    "codex": "Codex", "claude": "Claude Code", "cursor": "Cursor", "gemini": "Gemini CLI",
    "qoder": "Qoder", "qoderwork": "Qoder Work", "qoder-cn": "Qoder CN",
    "trae": "Trae", "trae-cn": "Trae CN", "qwen": "Qwen Code", "factory": "Factory Droid",
    "stepcode": "StepCode", "copilot": "Copilot", "mavis": "Mavis", "junie": "Junie",
    "zcode": "ZCode", "agents": ".agents 通用", "marvis": "Marvis", "opencli": "OpenCLI",
    "catpaw": "CatPaw", "meituan-catpaw": "Meituan CatPaw", "mux": "Mux",
}
# 这些不是 agent，扫描时跳过
SKIP_DIRS = {
    "config", "cache", "local", "ssh", "gnupg", "vscode", "vscode-shared", "npm", "bun",
    "cargo", "rustup", "conda", "anaconda", "m2", "gradle", "docker", "kube", "aws",
    "azure", "pki", "thumbnails", "templates", "scripts", "recent", "sendto", "links",
    "favorites", "printHood".lower(), "netHood".lower(), "matplotlib", "oracle_jre_usage",
    "python_history", "lesshst", "bash_history", "gitconfig", "npmrc", "condarc",
}


# ---------------------------------------------------------------- 基础工具

def now_iso():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _clean_link(t):
    if not t:
        return None
    t = str(t)
    if t.startswith("\\\\?\\"):
        t = t[4:]
    return t


def link_kind(p: Path):
    """
    返回 (kind, target)
      kind: junction / symlink / copy / broken / missing
      broken = 是链接，但指向的目标已经不存在（最常见的坑）
    """
    try:
        st = os.lstat(p)
    except OSError:
        return "missing", None
    tag = getattr(st, "st_reparse_tag", 0) or 0
    attrs = getattr(st, "st_file_attributes", 0) or 0
    is_reparse = (bool(attrs & FILE_ATTRIBUTE_REPARSE) or tag in (REPARSE_JUNCTION, REPARSE_SYMLINK)
                  or p.is_symlink())   # POSIX 下 symlink 没有 Windows 的 reparse 标记
    if not is_reparse:
        return ("copy" if os.path.isdir(p) else "missing"), None

    tgt = None
    try:
        tgt = _clean_link(os.readlink(str(p)))
    except OSError:
        pass
    if tag == REPARSE_SYMLINK or p.is_symlink():
        base = "symlink"
    else:
        base = "junction"

    # 目标是否还活着
    alive = False
    if tgt:
        try:
            alive = os.path.isdir(tgt)
        except OSError:
            alive = False
    return (base if alive else "broken"), tgt


def dir_size(path: Path, cap=4000):
    """粗略目录大小，最多数 cap 个文件，避免卡死"""
    total, n = 0, 0
    for root, dirs, files in os.walk(path, onerror=lambda e: None):
        for f in files:
            n += 1
            if n > cap:
                return total, True
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total, False


def human(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def which(exe):
    return shutil.which(exe)


# ---------------------------------------------------------------- 中心库

_CENTRAL_OVERRIDE = None


def set_central_dir(path):
    """命令行 --central 或环境变量 SKILL_MANAGER_CENTRAL 指定中心库位置"""
    global _CENTRAL_OVERRIDE
    _CENTRAL_OVERRIDE = Path(str(path)).expanduser() if path else None


def central_skills_dir() -> Path:
    """中心 skill 库。
       优先级：--central 参数 > 环境变量 SKILL_MANAGER_CENTRAL > ~/.agent-skills/skills > ~/.agent-skills
    """
    if _CENTRAL_OVERRIDE:
        return Path(os.path.realpath(str(_CENTRAL_OVERRIDE)))
    env = os.environ.get("SKILL_MANAGER_CENTRAL")
    if env:
        return Path(os.path.realpath(str(Path(env).expanduser())))
    base = HOME / ".agent-skills"
    cand = base / "skills"
    if cand.is_dir():
        return Path(os.path.realpath(str(cand)))
    return Path(os.path.realpath(str(base)))


def _has_skill_md(d: Path) -> bool:
    """目录里是否有 SKILL.md（大小写不敏感）"""
    try:
        for f in d.iterdir():
            if f.is_file() and f.name.lower() == "skill.md":
                return True
    except OSError:
        pass
    return False


def find_skill_md(d: Path):
    """返回目录里实际的 SKILL.md 路径（大小写不敏感），找不到返回 None"""
    try:
        for f in d.iterdir():
            if f.is_file() and f.name.lower() == "skill.md":
                return f
    except OSError:
        pass
    return None


def list_central():
    d = central_skills_dir()
    out = []
    if not d.is_dir():
        return out, d
    for e in sorted(d.iterdir()):
        if not e.is_dir() or e.name.startswith("."):
            continue
        md = find_skill_md(e)
        desc = ""
        if md is not None:
            try:
                raw = md.read_bytes()[:6000]
                txt = ""
                for enc in ("utf-8-sig", "utf-8", "gbk", "gb18030"):
                    try:
                        txt = raw.decode(enc)
                        break
                    except UnicodeDecodeError:
                        continue
                if not txt:
                    txt = raw.decode("utf-8", "replace")
                for line in txt.splitlines():
                    s = line.strip()
                    if s.startswith("description:"):
                        desc = s.split(":", 1)[1].strip().strip('"\'')
                        break
                # YAML 多行写法：description: > 或 |
                if desc in (">", "|", ">-", "|-", ">+", "|+", ""):
                    lines = txt.splitlines()
                    for i, line in enumerate(lines):
                        if line.strip().startswith("description:"):
                            v = line.split(":", 1)[1].strip()
                            if v in (">", "|", ">-", "|-", ">+", "|+"):
                                buf = []
                                for nxt in lines[i + 1:]:
                                    if not nxt.strip():
                                        if buf:
                                            break
                                        continue
                                    if not nxt.startswith((" ", "\t")):
                                        break
                                    buf.append(nxt.strip())
                                if buf:
                                    desc = " ".join(buf)
                            break
                if not desc or desc in (">", "|"):
                    for line in txt.splitlines():
                        s = line.strip()
                        if s and not s.startswith(("#", "-", "*", "---", "name:", "```", "description")):
                            desc = s[:120]
                            break
            except OSError:
                pass
        out.append({
            "name": e.name,
            "path": str(e),
            "description": desc[:160],
            # 中心库里可能出现还没有 SKILL.md 的半成品目录（如正在装的技能），不能因此崩扫描
            "has_md": bool(md and md.is_file()),
        })
    return out, d


# ---------------------------------------------------------------- agent 发现

def load_agents_cfg():
    """{"enabled": ["workbuddy", ...]} ；enabled 为 None 表示全部启用"""
    if AGENTS_CFG.is_file():
        try:
            d = json.loads(AGENTS_CFG.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                return d
        except Exception:
            pass
    return {"enabled": None}


def save_agents_cfg(cfg):
    AGENTS_CFG.parent.mkdir(parents=True, exist_ok=True)
    AGENTS_CFG.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def is_enabled(aid, cfg):
    en = cfg.get("enabled")
    return True if en is None else (aid in en)


# 不同 agent 用的顶层键名不统一，这里全部认
MCP_TOP_KEYS = ("mcpServers", "mcp_servers", "mcp", "context_servers", "servers", "mcp_clients")
# server 条目里至少要有其中之一，才判定为真配置
MCP_ENTRY_KEYS = ("command", "url", "type", "transport", "endpoint", "serverUrl")
# 文件名里出现这些词才值得读一下（避免遍历几百个无关文件）
MCP_NAME_HINTS = ("mcp", "config", "setting", "claude", "opencode", "agent", "tool")


def _strip_jsonc(text: str) -> str:
    """去掉 JSONC 的行注释与块注释（跳过字符串内部）"""
    out, i, n = [], 0, len(text)
    in_str, quote, esc = False, "", False
    while i < n:
        c = text[i]
        if in_str:
            out.append(c)
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == quote:
                in_str = False
            i += 1
            continue
        if c in "\"'":
            in_str, quote = True, c
            out.append(c)
            i += 1
            continue
        if text.startswith("//", i):
            while i < n and text[i] != "\n":
                i += 1
            continue
        if text.startswith("/*", i):
            i += 2
            while i < n and not text.startswith("*/", i):
                i += 1
            i += 2
            continue
        out.append(c)
        i += 1
    return "".join(out)


def load_json_any(p: Path):
    """读取 JSON 或 JSONC，自动去注释与尾逗号"""
    raw = p.read_text(encoding="utf-8-sig", errors="ignore")
    try:
        return json.loads(raw)
    except Exception:
        cleaned = _strip_jsonc(raw)
        cleaned = re.sub(r",\s*([}\]])", r"\1", cleaned)   # 去尾逗号
        return json.loads(cleaned)


def _json_has_mcp(p: Path) -> bool:
    try:
        raw = p.read_text(encoding="utf-8", errors="ignore")
        if len(raw) > 4_000_000:          # 超大文件跳过
            return False
        d = load_json_any(p)
    except Exception:
        return False
    if not isinstance(d, dict):
        return False
    for k in MCP_TOP_KEYS:
        v = d.get(k)
        if not isinstance(v, dict) or not v:
            continue
        # 值是 {名字: {command/url/...}} 才算
        for name, cfg in list(v.items())[:4]:
            if isinstance(cfg, dict) and any(x in cfg for x in MCP_ENTRY_KEYS):
                return True
            # 嵌套一层（如 mcp -> servers -> {...}）
            if isinstance(cfg, dict):
                for _, c2 in list(cfg.items())[:3]:
                    if isinstance(c2, dict) and any(x in c2 for x in MCP_ENTRY_KEYS):
                        return True
    return False


def _toml_has_mcp(p: Path) -> bool:
    try:
        txt = p.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return False
    return "mcp_servers" in txt or "[mcp." in txt or "mcpServers" in txt


def _yaml_has_mcp(p: Path) -> bool:
    try:
        txt = p.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return False
    for line in txt.splitlines():
        st = line.strip()
        if st in ("mcpServers:", "mcp_servers:", "mcp:", "extensions:", "context_servers:"):
            return True
    return False


# 已被 known_locations 明确认领的文件，其它 agent 不再重复识别
_CLAIMED_MCP = {
    str((HOME / ".gemini" / "config" / "mcp_config.json").resolve()).lower(),
}


def detect_mcp_files(root: Path):
    """返回 [(路径, 格式)]。路径可能是相对 root 的，也可能是绝对路径。
       不依赖固定文件名 —— 按内容判断，所以任何 agent 的命名风格都能认出来。"""
    hits = []
    seen = set()

    def add(path: Path, fmt: str):
        key = str(path)
        if key in seen:
            return
        try:
            if str(Path(key).resolve()).lower() in _CLAIMED_MCP:
                return
        except OSError:
            pass
        seen.add(key)
        hits.append((key if path.is_absolute() else path.name, fmt))

    def scan_dir(d: Path, depth: int = 0):
        try:
            entries = sorted(d.iterdir())
        except (OSError, PermissionError):
            return
        for e in entries:
            if len(hits) >= 6:
                return
            if e.is_file():
                name = e.name.lower()
                suf = e.suffix.lower()
                if suf in (".json", ".jsonc") and any(h in name for h in MCP_NAME_HINTS):
                    if _json_has_mcp(e):
                        add(e, "json")
                elif suf == ".toml" and any(h in name for h in MCP_NAME_HINTS):
                    if _toml_has_mcp(e):
                        add(e, "toml")
                elif suf in (".yaml", ".yml") and any(h in name for h in MCP_NAME_HINTS):
                    if _yaml_has_mcp(e):
                        add(e, "yaml")
            elif e.is_dir() and depth == 0 and e.name.lower() in ("mcp", "config", "settings"):
                scan_dir(e, depth + 1)

    scan_dir(root)

    # Claude Code 的配置在家目录根，不在 .claude/ 里面
    if root.name == ".claude":
        p = HOME / ".claude.json"
        if p.is_file() and _json_has_mcp(p):
            add(p, "json")

    return hits


def mcp_file_path(root: str, fn: str) -> Path:
    """把 detect_mcp_files 返回的路径解析成绝对路径（兼容绝对路径与相对路径）"""
    p = Path(fn)
    return p if p.is_absolute() else Path(root) / fn


CUSTOM_AGENTS = HUB_DIR / "custom_agents.json"


def load_custom_agents():
    if CUSTOM_AGENTS.is_file():
        try:
            d = json.loads(CUSTOM_AGENTS.read_text(encoding="utf-8"))
            return d if isinstance(d, list) else []
        except Exception:
            return []
    return []


def save_custom_agents(items):
    CUSTOM_AGENTS.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")


def _looks_like_skills_dir(p: Path):
    """判断一个目录是不是 skill 容器：子目录里有 SKILL.md，或自己就有 SKILL.md"""
    if _has_skill_md(p):
        return False          # 这是单个 skill，不是容器
    try:
        for e in p.iterdir():
            if e.is_dir() and not e.name.startswith(".") and _has_skill_md(e):
                return True
    except OSError:
        return False
    return False


def build_custom_agent(label, root_str, aid=None):
    root = Path(str(root_str)).expanduser()
    if not root.is_dir():
        return None, f"目录不存在：{root}"
    aid = aid or re.sub(r"[^\w\-]", "", label.lower().replace(" ", "-")) or "custom"
    sd = None
    if (root / "skills").is_dir():
        sd = root / "skills"
    elif _looks_like_skills_dir(root):
        sd = root
    return {
        "id": aid,
        "label": label,
        "root": str(root),
        "skills_dir": str(sd) if sd else None,
        "mcp_files": detect_mcp_files(root),
        "plugins_dir": str(root / "plugins") if (root / "plugins").is_dir() else None,
    }, None


def act_agent_add(payload):
    label = (payload.get("label") or "").strip()
    root = (payload.get("root") or "").strip()
    if not label:
        return False, "请填名称"
    if not root:
        return False, "请填目录路径"
    item, err = build_custom_agent(label, root, payload.get("id"))
    if err:
        return False, err

    items = load_custom_agents()
    if any(x["id"] == item["id"] for x in items):
        return False, f"已经有 id 为 {item['id']} 的自定义 agent，换个名字"
    # 跟自动探测的重名则拒绝
    for a in discover_agents():
        if a["id"] == item["id"] and not a.get("custom"):
            return False, f"{item['id']} 已被自动探测到，不需要手动加"

    items.append(item)
    save_custom_agents(items)
    log(f"agent_add {item['id']} root={item['root']} skills={item['skills_dir']}")
    msg = f"已添加 {label}"
    msg += f"，skills 目录：{item['skills_dir']}" if item["skills_dir"] else "（没找到 skills 目录，只能管理 MCP 配置）"
    return True, msg


def act_agent_remove(payload):
    # 兼容两种写法：前端/MCP 用 agent，手写调用常写 id
    aid = (payload.get("agent") or payload.get("id") or "").strip()
    items = load_custom_agents()
    kept = [x for x in items if x["id"] != aid]
    if len(kept) == len(items):
        return False, f"没有自定义 agent：{aid}"
    save_custom_agents(kept)
    log(f"agent_remove {aid}")
    return True, f"已从列表移除 {aid}（只移除配置，磁盘上的文件没动）"


def act_agent_probe(payload):
    """探测一个目录，返回它像不像 agent 目录，供添加前预览"""
    root = Path(str(payload.get("root") or "")).expanduser()
    if not root.is_dir():
        return False, f"目录不存在：{root}"
    sd = root / "skills" if (root / "skills").is_dir() else (root if _looks_like_skills_dir(root) else None)
    n_skill = 0
    if sd:
        try:
            n_skill = sum(1 for e in sd.iterdir()
                          if e.is_dir() and not e.name.startswith(".")
                          and _has_skill_md(e))
        except OSError:
            pass
    return True, json.dumps({
        "ok": True, "root": str(root),
        "skills_dir": str(sd) if sd else None,
        "skill_count": n_skill,
        "mcp_files": detect_mcp_files(root),
        "has_plugins": (root / "plugins").is_dir(),
    }, ensure_ascii=False)


# 不在 ~/.xxx 布局下的 agent，配置散落在各处，这里显式登记
def _known_locations():
    """返回 [(id, label, root, 自定义 mcp 文件或 None)]"""
    appdata = os.environ.get("APPDATA", "")
    localapp = os.environ.get("LOCALAPPDATA", "")
    items = [
        # Claude 桌面版
        ("claude-desktop", "Claude Desktop",
         Path(appdata) / "Claude" if appdata else None,
         "claude_desktop_config.json"),
        # Google Antigravity —— 复用 ~/.gemini 作为配置根
        #   skills: ~/.gemini/antigravity/skills
        #   mcp   : ~/.gemini/config/mcp_config.json（在上一级，用 .. 表达）
        ("antigravity", "Antigravity", HOME / ".gemini" / "antigravity",
         "../config/mcp_config.json"),
        # Windsurf（原 Codeium）
        ("windsurf", "Windsurf", HOME / ".codeium" / "windsurf", "mcp_config.json"),
        ("windsurf2", "Windsurf", HOME / ".windsurf", None),
        # VS Code 的 Cline / Roo Code —— 存在扩展的 globalStorage 里
        ("cline", "Cline",
         Path(appdata) / "Code" / "User" / "globalStorage" / "saoudrizwan.claude-dev"
         if appdata else None, "settings/cline_mcp_settings.json"),
        ("roo", "Roo Code",
         Path(appdata) / "Code" / "User" / "globalStorage" / "rooveterinaryinc.roo-cline"
         if appdata else None, "settings/mcp_settings.json"),
        # Continue.dev
        ("continue", "Continue", HOME / ".continue", "config.json"),
        # Zed
        ("zed", "Zed", HOME / ".config" / "zed", "settings.json"),
        # OpenCode
        ("opencode", "OpenCode", HOME / ".config" / "opencode", "opencode.json"),
        # Goose
        ("goose", "Goose", HOME / ".config" / "goose", "config.yaml"),
        # Amp
        ("amp", "Amp", HOME / ".config" / "amp", "settings.json"),
        # Kiro
        ("kiro", "Kiro", HOME / ".kiro" / "settings", "mcp.json"),
        # VS Code 工作区级（放在项目里，不作为 agent 登记）
    ]
    return [(i, l, r, f) for i, l, r, f in items if r is not None and Path(r).exists()]



# ---------------------------------------------------------------- 图标提取

class _ICONINFO(ctypes.Structure):
    _fields_ = [("fIcon", ctypes.c_void_p), ("xHotspot", ctypes.c_ulong),
                ("yHotspot", ctypes.c_ulong), ("hbmMask", ctypes.c_void_p),
                ("hbmColor", ctypes.c_void_p)]


class _BMIH(ctypes.Structure):
    _fields_ = [("biSize", ctypes.c_ulong), ("biWidth", ctypes.c_long),
                ("biHeight", ctypes.c_long), ("biPlanes", ctypes.c_ushort),
                ("biBitCount", ctypes.c_ushort), ("biCompression", ctypes.c_ulong),
                ("biSizeImage", ctypes.c_ulong), ("biXPelsPerMeter", ctypes.c_long),
                ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", ctypes.c_ulong),
                ("biClrImportant", ctypes.c_ulong)]


class _BMI(ctypes.Structure):
    _fields_ = [("bmiHeader", _BMIH), ("bmiColors", ctypes.c_ulong * 3)]


def extract_exe_icon(exe, size=128, dest_name=None):
    """从 exe 提取图标存成 PNG，返回是否成功。仅 Windows 有效。
       dest_name 传 agent id，保证文件名规范且不重复。"""
    if os.name != "nt":
        return False
    exe = Path(exe)
    if not exe.is_file():
        return False
    stem = (dest_name or exe.stem).lower().replace(" ", "-")
    dest = ICON_DIR / f"{stem}.png"
    if dest.is_file():
        return True
    try:
        u32, g32 = ctypes.windll.user32, ctypes.windll.gdi32
        u32.PrivateExtractIconsW.restype = ctypes.c_uint
        u32.PrivateExtractIconsW.argtypes = [
            ctypes.c_wchar_p, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_uint),
            ctypes.c_uint, ctypes.c_uint]
        u32.GetIconInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(_ICONINFO)]
        u32.GetDC.restype = ctypes.c_void_p
        u32.GetDC.argtypes = [ctypes.c_void_p]
        u32.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        g32.GetDIBits.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint,
                                  ctypes.c_uint, ctypes.c_void_p,
                                  ctypes.POINTER(_BMI), ctypes.c_uint]
        g32.DeleteObject.argtypes = [ctypes.c_void_p]
        u32.DestroyIcon.argtypes = [ctypes.c_void_p]

        for sz in (256, 128, 64, 48, 32):
            ph = (ctypes.c_void_p * 1)()
            pi = (ctypes.c_uint * 1)()
            n = u32.PrivateExtractIconsW(str(exe), 0, sz, sz, ph, pi, 1, 0)
            if not n or not ph[0]:
                continue
            hicon = ph[0]
            ii = _ICONINFO()
            if not u32.GetIconInfo(hicon, ctypes.byref(ii)):
                u32.DestroyIcon(hicon)
                continue
            try:
                hdc = u32.GetDC(None)
                bi = _BMI()
                bi.bmiHeader.biSize = ctypes.sizeof(_BMIH)
                bi.bmiHeader.biWidth = sz
                bi.bmiHeader.biHeight = -sz
                bi.bmiHeader.biPlanes = 1
                bi.bmiHeader.biBitCount = 32
                bi.bmiHeader.biCompression = 0
                buf = ctypes.create_string_buffer(sz * sz * 4)
                got = g32.GetDIBits(hdc, ii.hbmColor, 0, sz, buf,
                                    ctypes.byref(bi), 0)
                u32.ReleaseDC(None, hdc)
                if not got:
                    continue
                from PIL import Image
                img = Image.frombuffer("RGBA", (sz, sz), buf.raw, "raw", "BGRA", 0, 1)
                if img.getextrema()[3][1] == 0:
                    img = img.convert("RGB").convert("RGBA")
                if img.size != (128, 128):
                    img = img.resize((128, 128), Image.LANCZOS)
                img.save(dest, "PNG")
                return True
            finally:
                if ii.hbmColor:
                    g32.DeleteObject(ii.hbmColor)
                if ii.hbmMask:
                    g32.DeleteObject(ii.hbmMask)
                u32.DestroyIcon(hicon)
    except Exception:
        return False
    return False


# ---------------------------------------------------------------- 本机扫描

# 已知 AI 工具：目录名/进程名关键词 -> (id, 显示名)
KNOWN_APPS = {
    "antigravity": ("antigravity", "Antigravity"),
    "cursor": ("cursor", "Cursor"),
    "windsurf": ("windsurf", "Windsurf"),
    "codeium": ("windsurf", "Windsurf"),
    "zed": ("zed", "Zed"),
    "trae": ("trae", "Trae"),
    "kiro": ("kiro", "Kiro"),
    "cline": ("cline", "Cline"),
    "continue": ("continue", "Continue"),
    "aider": ("aider", "Aider"),
    "goose": ("goose", "Goose"),
    "opencode": ("opencode", "OpenCode"),
    "amp": ("amp", "Amp"),
    "copilot": ("copilot", "Copilot"),
    "codex": ("codex", "Codex"),
    "trae-cn": ("trae-cn", "Trae CN"),
    "junie": ("junie", "Junie"),
    "qoder": ("qoder", "Qoder"),
    "workbuddy": ("workbuddy", "WorkBuddy"),
    "codebuddy": ("codebuddy", "CodeBuddy"),
    "claude": ("claude", "Claude"),
    "warp": ("warp", "Warp"),
}


def _scan_bases():
    """可能装 AI 工具的目录。Programs 优先 —— 那里是真正的安装位置，
       外层目录里的 *-updater 只有安装器，认错了会拿到 installer.exe。"""
    bases = []
    for env in ("LOCALAPPDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "APPDATA"):
        key = "PROGRAMFILES(X86)" if "(X86)" in env else env
        v = os.environ.get(key) or os.environ.get(env)
        if v and Path(v).is_dir():
            bases.append(Path(v))
    ordered = []
    for b in bases:
        prog = b / "Programs"
        if prog.is_dir():
            ordered.append(prog)          # 先扫 Programs
    ordered.extend(bases)
    return list(dict.fromkeys(ordered))


def _find_app_exe(folder: Path):
    """在应用目录里找主 exe：优先与目录同名的，其次最大的 exe"""
    if not folder.is_dir():
        return None
    exes = []
    try:
        for e in folder.iterdir():
            if e.is_file() and e.suffix.lower() == ".exe":
                exes.append(e)
    except (OSError, PermissionError):
        return None
    if not exes:
        return None
    # 过滤掉安装器、卸载器、崩溃上报这类辅助程序
    BAD = ("unins", "installer", "setup", "update", "crash", "helper", "report")
    real = [e for e in exes if not any(b in e.stem.lower() for b in BAD)]
    if not real:
        real = exes
    named = [e for e in real if e.stem.lower() == folder.name.lower()]
    if named:
        return named[0]
    real.sort(key=lambda e: e.stat().st_size, reverse=True)
    return real[0]


def scan_installed():
    """扫描本机已安装的 AI 工具，返回 {已装, 已纳管}"""
    managed = {a["id"] for a in discover_agents()}
    found = {}
    for base in _scan_bases():
        try:
            subs = list(base.iterdir())
        except (OSError, PermissionError):
            continue
        for d in subs:
            if not d.is_dir():
                continue
            key = d.name.lower().replace(" ", "-")
            if any(x in key for x in ("updater", "installer", "setup", "-switch")):
                continue
            hit = None
            for kw in sorted(KNOWN_APPS, key=len, reverse=True):
                if kw in key:
                    hit = KNOWN_APPS[kw]
                    break
            if not hit:
                continue
            aid, label = hit
            if aid in found:
                continue
            exe = _find_app_exe(d)
            if not exe:
                continue
            icon_ok = extract_exe_icon(exe, dest_name=aid)
            found[aid] = {
                "id": aid, "label": label, "exe": str(exe),
                "dir": str(d), "icon": icon_ok,
                "managed": aid in managed,
            }
    return sorted(found.values(), key=lambda x: (x["managed"], x["id"]))


def _enrich_agent_sources(a: dict) -> None:
    """补充主 skills 目录之外的技能来源：辅助目录 / 清单与配置文件 / 插件目录 / 共享目录。

    全部 Agent 走同一套逻辑：主目录 + 同级的 config/ 约定（如 Antigravity）+ 已知的
    开关配置文件（存在才算）+ ~/.agents/skills 共享目录。
    """
    aid = a["id"]
    root = Path(a["root"])
    aux, cfgs = [], []
    plugins = a.get("plugins_dir")
    cfgdir = root.parent / "config"
    if aid == "antigravity" and cfgdir.is_dir():
        if (cfgdir / "skills").is_dir():
            aux.append(str(cfgdir / "skills"))
        if (cfgdir / "skills.json").is_file():
            cfgs.append(str(cfgdir / "skills.json"))
        if (cfgdir / "plugins").is_dir():
            plugins = str(cfgdir / "plugins")
    for fn in {"codex": ("config.toml",), "claude": ("settings.json",),
               "copilot": ("settings.json",), "opencode": ("opencode.json",)}.get(aid, ()):
        fp = root / fn
        if fp.is_file() and str(fp) not in cfgs:
            cfgs.append(str(fp))
    a["aux_skill_dirs"] = aux
    a["skill_configs"] = cfgs
    if plugins:
        a["plugins_dir"] = plugins
    shared = HOME / ".agents" / "skills"
    a["shared_skill_dirs"] = [str(shared)] if shared.is_dir() else []


def project_only_names() -> list[str]:
    """catalog.json 里 scope=project-only 的技能名（只读；不 import catalog 避免循环依赖）。"""
    try:
        mod = sys.modules.get("catalog")
        if mod is not None and hasattr(mod, "load"):
            d = mod.load()
        else:
            d = json.loads((HUB_DIR / "catalog.json").read_text(encoding="utf-8"))
        sk = d.get("skills") or {}
        return sorted(k for k, v in sk.items() if isinstance(v, dict) and v.get("scope") == "project-only")
    except Exception:
        return []


def discover_agents():
    agents = []
    try:
        entries = sorted(HOME.iterdir())
    except OSError:
        return agents
    for d in entries:
        if not d.is_dir() or not d.name.startswith("."):
            continue
        key = d.name.lstrip(".")
        if ".migrated-old" in d.name or d.name.endswith("-old"):
            continue
        if key in SKIP_DIRS or key.split(".")[0] in SKIP_DIRS:
            continue
        if key in ("agent-skills", "skills-manager"):
            continue
        skills_dir = d / "skills"
        mcp_files = detect_mcp_files(d)
        plugins_dir = d / "plugins"
        has_plugins = plugins_dir.is_dir()
        if not (skills_dir.is_dir() or mcp_files or has_plugins):
            continue
        agents.append({
            "id": key,
            "label": PRETTY.get(key, key),
            "root": str(d),
            "skills_dir": str(skills_dir) if skills_dir.is_dir() else None,
            "mcp_files": mcp_files,
            "plugins_dir": str(plugins_dir) if has_plugins else None,
        })

    # 追加已知位置（非 ~/.xxx 布局的 agent）
    seen = {a["id"] for a in agents}
    for kid, label, kroot, kfile in _known_locations():
        if kid in seen or kid in SKIP_DIRS:
            continue
        root = Path(kroot)
        if not root.is_dir():
            continue
        mf = []
        if kfile:
            fpath = (root / kfile).resolve()
            if fpath.is_file():
                fmt = "toml" if fpath.suffix.lower() == ".toml" else \
                      "yaml" if fpath.suffix.lower() in (".yaml", ".yml") else "json"
                mf.append((str(fpath), fmt))
        if not mf:
            mf = detect_mcp_files(root)
        if not mf:
            continue
        ksd = root / "skills" if (root / "skills").is_dir() else None
        if ksd is None and _looks_like_skills_dir(root):
            ksd = root
        agents.append({
            "id": kid, "label": label, "root": str(root),
            "skills_dir": str(ksd) if ksd else None, "mcp_files": mf,
            "plugins_dir": str(root / "plugins") if (root / "plugins").is_dir() else None,
        })
        seen.add(kid)

    # 追加手动添加的
    for c in load_custom_agents():
        if c.get("id") in seen:
            continue
        try:
            item, err = build_custom_agent(c.get("label") or c["id"], c.get("root"), c.get("id"))
        except Exception:
            continue
        if err or not item:
            continue
        item["custom"] = True
        agents.append(item)
        seen.add(item["id"])

    for a in agents:
        try:
            _enrich_agent_sources(a)
        except Exception:
            pass
    agents.sort(key=lambda a: a["id"])
    return agents


# ---------------------------------------------------------------- MCP 读取

def norm_server_cfg(cfg):
    """把不同 agent 的 mcp 配置规范成统一结构，便于比对"""
    if not isinstance(cfg, dict):
        return {}
    out = {}
    cmd = cfg.get("command")
    args = cfg.get("args") or cfg.get("arguments") or []
    # OpenCode 把参数塞进 command 数组里：["node", "cli.js"]
    if isinstance(cmd, list):
        full = [str(x) for x in cmd]
        cmd = full[0] if full else None
        args = full[1:] + (list(args) if isinstance(args, list) else [])
    url = cfg.get("url") or cfg.get("endpoint") or cfg.get("serverUrl")
    t = cfg.get("type") or cfg.get("transport")
    TYPE_MAP = {"local": "stdio", "remote": "http", "sse": "http", "streamable-http": "http"}
    if isinstance(t, str):
        t = TYPE_MAP.get(t.lower(), t)
    if url:
        out["type"] = t or "http"
        out["url"] = url
    elif cmd:
        out["type"] = t or "stdio"
        out["command"] = str(cmd)
        out["args"] = [str(a) for a in args] if isinstance(args, list) else [str(args)]
    env = cfg.get("env") or cfg.get("envs") or cfg.get("environment")
    if isinstance(env, dict) and env:
        out["env"] = {k: ("***" if any(s in k.upper() for s in ("KEY", "TOKEN", "SECRET", "PASSWORD")) else str(v))
                      for k, v in env.items()}
    if cfg.get("disabled") is True or cfg.get("enabled") is False:
        out["disabled"] = True
    elif cfg.get("enabled") is True:
        out["disabled"] = False
    return out


def cfg_fingerprint(ncfg, agent_id=""):
    """去掉 env 值、归一化路径写法后的指纹，判断两个配置是否真等价。

    agent_id：若某个参数恰好等于当前 agent 的 id（例如 workbuddy_bridge 末尾传
    自己的名字），视为「按 agent 的固定参数」，统一替换成 {agent} 再比较，
    避免把按设计不同的参数误报成配置漂移。
    """
    c = dict(ncfg)
    c.pop("env", None)
    c.pop("disabled", None)
    c.pop("type", None)
    # 只按"怎么启动"判断，env / transport 写法差异不算漂移
    if "url" in c:
        c["kind"] = "remote"
    elif "command" in c:
        c["kind"] = "local"
    for k in ("command", "url"):
        if k in c:
            v = str(c[k]).replace("\\\\", "/").replace("\\", "/")
            if k == "command":
                v = v.replace("//", "/")
                # 不同 agent 用各自的 node 二进制，这属于环境适配而非配置漂移
                if v.lower().endswith(".exe") or "/node" in v.lower():
                    v = v.split("/")[-1]
            c[k] = v.lower()
    if "args" in c and isinstance(c["args"], list):
        norm = []
        aid = str(agent_id or "").strip().lower()
        for a in c["args"]:
            a = str(a).replace("\\\\", "/").replace("\\", "/")
            a = a.replace("//", "/")
            if aid and a.strip().lower() == aid:
                a = "{agent}"
            # 内嵌 node 路径差异不影响语义，归一化
            elif a.lower().endswith(".exe") or "/node" in a.lower() or a.lower().endswith("cli.js"):
                a = a.split("/")[-1]
            norm.append(a)
        c["args"] = norm
    return json.dumps(c, sort_keys=True, ensure_ascii=False)


def _pick_raw(d: dict):
    """从各种顶层键名里挑出 server 字典"""
    for k in MCP_TOP_KEYS:
        v = d.get(k)
        if isinstance(v, dict) and v:
            # 再嵌一层的情况：mcp -> servers -> {...}
            if "servers" in v and isinstance(v["servers"], dict) and v["servers"]:
                return v["servers"]
            return v
    return {}


def read_mcp(root: Path, fn: str, fmt: str):
    """返回 {name: normalized_cfg}，失败返回 ({}, err)"""
    p = mcp_file_path(str(root), fn)
    try:
        if fmt == "json":
            d = load_json_any(p)
            if not isinstance(d, dict):
                return {}, "格式不是对象"
            raw = _pick_raw(d)
            if not isinstance(raw, dict):
                return {}, "mcpServers 不是对象"
            return {k: norm_server_cfg(v) for k, v in raw.items()
                    if isinstance(v, dict) and norm_server_cfg(v)}, None
        if fmt == "toml":
            import tomllib
            d = tomllib.loads(p.read_text(encoding="utf-8", errors="ignore"))
            raw = _pick_raw(d)
            return {k: norm_server_cfg(v) for k, v in raw.items()
                    if isinstance(v, dict) and norm_server_cfg(v)}, None
        if fmt == "yaml":
            txt = p.read_text(encoding="utf-8", errors="ignore")
            return _parse_yaml_mcp(txt), None
        return {}, f"不支持的格式 {fmt}"
    except Exception as e:
        return {}, f"{type(e).__name__}: {e}"


def _parse_yaml_mcp(text: str):
    """轻量 YAML 解析：只抠出 mcpServers 下的 {name: {k: v}} 两层。
       不追求通用性，够读 Goose / 自定义 YAML 配置即可。"""
    out, cur, in_mcp = {}, None, False
    base = None
    for raw in text.splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip())
        st = raw.strip()
        if not in_mcp:
            if st.rstrip(":") in ("mcpServers", "mcp_servers", "mcp"):
                in_mcp, base = True, indent
            continue
        if base is not None and indent <= base and not st.startswith("-"):
            break
        if st.endswith(":") and (base is None or indent == base + 2):
            cur = st[:-1].strip()
            out[cur] = {}
        elif cur and ":" in st:
            k, v = st.split(":", 1)
            v = v.strip().strip('"\'').strip("[]")
            out[cur][k.strip()] = v
    return {k: norm_server_cfg(v) for k, v in out.items()
            if isinstance(v, dict) and norm_server_cfg(v)}


def read_plugins(agent):
    """读插件清单"""
    out = []
    pd = agent.get("plugins_dir")
    if not pd:
        return out
    p = Path(pd)
    inst = p / "installed_plugins.json"
    if inst.is_file():
        try:
            d = json.loads(inst.read_text(encoding="utf-8-sig", errors="ignore"))
            pl = d.get("plugins") if isinstance(d, dict) else None
            if isinstance(pl, dict):
                for key, arr in pl.items():
                    ver = ""
                    if isinstance(arr, list) and arr:
                        ver = arr[0].get("version", "") if isinstance(arr[0], dict) else ""
                    out.append({"id": key, "name": key.split("@")[0], "source": key.split("@")[1] if "@" in key else "",
                                "version": ver})
                return out
        except Exception:
            pass
    # 退化为目录列表
    for e in sorted(p.iterdir()):
        if e.is_dir() and e.name not in ("cache", "marketplaces", "data", "local"):
            out.append({"id": e.name, "name": e.name, "source": "", "version": ""})
    return out


# ---------------------------------------------------------------- 扫描主流程

def scan():
    central, cdir = list_central()
    central_names = {c["name"] for c in central}
    agents = discover_agents()
    acfg = load_agents_cfg()

    mounts = []      # 所有 agent 侧的 skill 挂载
    mcp_matrix = {}  # server -> {agent_id: [ {file, cfg} ]}
    plugins = {}
    agent_meta = []

    for a in agents:
        ainfo = dict(a, skill_count=0, link_count=0, copy_count=0, broken_count=0,
                     mcp_count=0, plugin_count=0, issues=0,
                     strategy="unknown", config_filter=None,
                     enabled=is_enabled(a["id"], acfg),
                     icon=next((f.suffix.lstrip(".") for f in
                                [ICONS_DIR / f"{a['id']}.{e}" for e in ("png", "svg", "ico", "jpg")]
                                if f.is_file()), None))
        # ---- 挂载策略（适配器识别，失败不影响扫描）
        try:
            import mount_strategies as _ms
            ainfo["strategy"] = _ms.detect_strategy(a)
            ainfo["config_filter"] = _ms.read_filter_state(a) if _ms.dialect_for(a) else None
        except Exception:
            pass
        # ---- skills
        if a["skills_dir"]:
            sd = Path(a["skills_dir"])
            # 有些 agent 是「整个 skills 目录」直接指向中心库，比逐个挂载更彻底。
            # 这种情况下面看到的每一项都是中心库的真实目录，不能算副本。
            try:
                whole_link = Path(os.path.realpath(str(sd))).resolve() == central_skills_dir().resolve()
            except Exception:
                whole_link = False
            ainfo["whole_link"] = whole_link
            try:
                names = sorted(os.listdir(sd))
            except OSError:
                names = []
            for nm in names:
                if nm.startswith(".") or nm in ("cache", "node_modules"):
                    continue
                sp = sd / nm
                kind, target = link_kind(sp)
                if kind == "missing":
                    continue
                if kind == "copy" and not sp.is_dir():
                    continue
                is_broken = kind == "broken"
                in_central = False
                if target:
                    try:
                        in_central = Path(target).resolve().is_relative_to(central_skills_dir().resolve())
                    except Exception:
                        in_central = False
                rec = {
                    "agent": a["id"], "name": nm, "path": str(sp),
                    "kind": "broken" if is_broken else ("link" if (kind in ("junction", "symlink") or whole_link) else "copy"),
                    "link_type": ("dir-link" if whole_link and kind == "copy" else kind),
                    "target": target or (str(sd) if whole_link else None),
                    "in_central": True if whole_link else in_central,
                    "in_library": nm in central_names,
                }
                if rec["kind"] == "broken":
                    ainfo["broken_count"] += 1
                elif rec["kind"] == "link":
                    ainfo["link_count"] += 1
                    ainfo["skill_count"] += 1
                else:
                    ainfo["copy_count"] += 1
                    ainfo["skill_count"] += 1
                    # 实体副本：算下大小
                    sz, truncated = dir_size(sp)
                    rec["size"] = sz
                    rec["size_text"] = human(sz) + ("+" if truncated else "")
                mounts.append(rec)
        # ---- mcp
        for fn, fmt in a["mcp_files"]:
            root = Path(a["root"])
            servers, err = read_mcp(root, fn, fmt)
            if err:
                ainfo.setdefault("errors", []).append(f"{fn}: {err}")
                continue
            ainfo["mcp_count"] += len(servers)
            for sname, cfg in servers.items():
                mcp_matrix.setdefault(sname, {}).setdefault(a["id"], []).append({
                    "file": fn, "format": fmt, "cfg": cfg,
                    "fp": cfg_fingerprint(cfg, a["id"]),
                })
        # ---- plugins
        plist = read_plugins(a)
        ainfo["plugin_count"] = len(plist)
        if plist:
            plugins[a["id"]] = plist
        agent_meta.append(ainfo)

    # ---- 诊断
    issues = []

    # 1) 实体副本 —— 按 agent 聚合，避免一个根因刷出上百条
    copy_by_agent = {}
    for m in mounts:
        if m["kind"] == "copy":
            copy_by_agent.setdefault(m["agent"], []).append(m)
    for aid, ms in sorted(copy_by_agent.items()):
        if not is_enabled(aid, acfg):
            continue
        # 这些 agent 只能加载实体目录，副本就是正常状态，不能建议改链接。
        if aid in COPY_MOUNT_AGENTS:
            continue
        lib = [m for m in ms if m["name"] in central_names]
        local = [m for m in ms if m["name"] not in central_names]
        label = PRETTY.get(aid, aid)
        if lib:
            total_b = sum(m.get("size", 0) for m in lib)
            issues.append({
                "id": f"copyagent::{aid}", "level": "warn", "kind": "skill-copy-agent",
                "title": f"{label} 有 {len(lib)} 个 skill 存的是实体副本，占 {human(total_b)}",
                "detail": ("中心库里都有同名源。副本不会跟随统一更新，改一份别处不变。"
                           "全部转成链接后只维护中心库一份，还能把这块空间省出来。"),
                "agent": aid, "names": sorted(m["name"] for m in lib),
                "fix": {"action": "skill_link_agent", "payload": {"agent": aid}},
                "fix_label": "全部转为链接",
            })
        if local:
            total_b = sum(m.get("size", 0) for m in local)
            issues.append({
                "id": f"localagent::{aid}", "level": "warn", "kind": "skill-new",
                "title": f"{label} 里有 {len(local)} 个 skill 不在中心库",
                "detail": (f"这些是 agent 自己装进去的（占 {human(total_b)}），没归入统一管理，"
                           "其它 agent 拿不到。收编后会移进中心库、原位置改回链接，内容不变。"),
                "agent": aid, "names": sorted(m["name"] for m in local),
                "fix": {"action": "skill_adopt_agent", "payload": {"agent": aid}},
                "fix_label": "全部收编",
            })

    # 2) 死链 —— 聚合成一条，避免刷屏
    broken = [m for m in mounts if m["kind"] == "broken" and is_enabled(m["agent"], acfg)]
    if broken:
        per_agent = {}
        for m in broken:
            per_agent.setdefault(m["agent"], []).append(m["name"])
        missing_names = sorted({m["name"] for m in broken})
        issues.append({
            "id": "skill-broken::all", "level": "error", "kind": "skill-broken",
            "title": f"{len(missing_names)} 个 skill 的源已丢失，波及 {len(per_agent)} 个 agent（{len(broken)} 个挂载点）",
            "detail": (f"这些挂载点仍指向 {cdir} 下已不存在的目录。"
                       "注意：链接本身没坏，源一旦补回来会自动恢复生效，所以不建议急着删。"),
            "names": missing_names,
            "agents": sorted(per_agent.keys()),
            "per_agent": {k: len(v) for k, v in sorted(per_agent.items())},
            "fix": {"action": "skill_purge_broken", "payload": {}},
            "fix_label": "清除全部死链",
        })

    # 3) MCP 配置漂移（真正会导致行为不一致的，才报）
    notes = []
    dup_servers = {}
    runner_servers = {}
    for sname, per_agent_all in mcp_matrix.items():
        per_agent = {k: v for k, v in per_agent_all.items() if is_enabled(k, acfg)}
        if not per_agent:
            continue
        fps = {aid: entries[0]["fp"] for aid, entries in per_agent.items()}
        uniq = set(fps.values())
        n = len(per_agent)
        if n > 1 and len(uniq) == 1:
            dup_servers[sname] = n
        elif n > 1 and len(uniq) > 1:
            groups = {}
            for aid, fp in fps.items():
                groups.setdefault(fp, []).append(aid)
            issues.append({
                "id": f"mcp-drift::{sname}", "level": "error", "kind": "mcp-drift",
                "title": f"{sname} 在各 agent 之间配置不一致",
                "detail": "分成了 " + "、".join(f"{','.join(v)}" for v in groups.values()) +
                          " 等不同写法，实际跑起来行为会不一样，属于最难排查的一类问题。",
                "name": sname, "agents": sorted(per_agent.keys()),
            })
        for aid, entries in per_agent.items():
            cfg = entries[0]["cfg"]
            blob = " ".join([str(cfg.get("command", ""))] + [str(x) for x in cfg.get("args", [])])
            if "npx" in blob or "uvx" in blob:
                runner_servers.setdefault(sname, set()).add(aid)

    # 这两类属于架构必然，不算待办：汇总成说明，不进诊断
    if dup_servers:
        total = sum(dup_servers.values())
        notes.append({
            "kind": "mcp-arch",
            "title": f"{len(dup_servers)} 个 MCP server 在多个 agent 各存一份配置（共 {total} 份）",
            "detail": ("每个 agent 是独立进程，只读自己目录下的配置，没有全局注册表，所以这一层无法合并。"
                       "改动时记得同步所有副本 —— 面板 MCP 页的矩阵可以一眼看出哪几处要一起改。"),
            "items": sorted(dup_servers.items(), key=lambda x: -x[1]),
        })
    if runner_servers:
        notes.append({
            "kind": "mcp-runner",
            "title": f"{len(runner_servers)} 个 MCP server 通过 npx / uvx 启动",
            "detail": ("包会命中本地缓存，不会重复下载；代价是每次启动多一层包解析，比直指 cli.js 慢一些。"
                       "属于正常启动方式，不影响使用。"),
            "items": [(k, len(v)) for k, v in sorted(runner_servers.items())],
        })

    # 4) 全 Agent 路径与挂载策略检查（覆盖所有已发现 Agent，不针对单个 Agent）
    po_names = set(project_only_names())
    enabled_ids = {x["id"] for x in agent_meta if x["enabled"]}
    all_cen_names = [c["name"] for c in central]

    def _filtered(cf, names):
        """按原生 config_filter 计算生效可见集合（include_only / exclude）。"""
        out = list(names)
        if not isinstance(cf, dict):
            return out
        inc = cf.get("include_only") or []
        exc = set(cf.get("exclude") or [])
        if inc:
            inc_set = set(inc)
            out = [n for n in out if n in inc_set]
        if exc:
            out = [n for n in out if n not in exc]
        return out

    eff_sets = {}
    for a in agent_meta:
        cf = a.get("config_filter")
        if isinstance(cf, dict) and (cf.get("include_only") or cf.get("exclude")):
            eff_sets[a["id"]] = set(_filtered(cf, all_cen_names))

    # 4a) 启用中且整目录链接中心库的 Agent
    for a in agent_meta:
        if not a.get("whole_link") or not a["enabled"]:
            continue
        aid = a["id"]
        label = PRETTY.get(aid, aid)
        cf = a.get("config_filter") or {}
        eff_n = len(eff_sets[aid]) if aid in eff_sets else a.get("skill_count", 0)
        if aid in eff_sets and eff_n < a.get("skill_count", 0):
            issues.append({
                "id": f"whole-dir::{aid}", "level": "info", "kind": "whole-dir-link",
                "title": (f"{label} 整目录链接中心库，原生过滤已生效：生效可见 {eff_n} / 原始 "
                          f"{a.get('skill_count', 0)}"),
                "detail": (f"由 {cf.get('dialect')} 的 include_only/exclude 控制可见集合，"
                           "整目录链接保留不动，无需拆链。"),
                "agent": aid,
            })
            continue
        if cf.get("dialect") == "antigravity_manifest":
            detail = ("skills 目录整体指向中心库，可见全部技能（含 project-only）。该 Agent 支持 "
                      "skills.json 的 include_only：可保留整目录链接，用原生配置白名单收敛，"
                      "不需要复制或拆链。")
        elif cf.get("dialect"):
            detail = (f"skills 目录整体指向中心库。可用原生开关（{cf.get('dialect')}）"
                      "关闭不在基线内的技能，无需拆链。")
        else:
            detail = ("skills 目录整体指向中心库，无法按技能排除。可先 dry-run 预览切换为"
                      "「真实目录 + 逐技能 junction」（只删目录链接本身，绝不触碰中心库），再应用基线。")
        issues.append({
            "id": f"whole-dir::{aid}", "level": "warn", "kind": "whole-dir-link",
            "title": f"{label} 整目录链接中心库，可见全部 {a.get('skill_count', 0)} 个技能",
            "detail": detail, "agent": aid,
            "fix": {"action": "apply_profile",
                    "payload": {"profile": "core-global", "agents": [aid], "dry_run": True}},
            "fix_label": "预览收敛方案",
        })

    # 4b) project-only 技能被全局挂载（原生过滤隐藏掉的不算）
    po_mounted = {}
    for m in mounts:
        if m["agent"] not in enabled_ids or m["name"] not in po_names or m["kind"] == "broken":
            continue
        if m["agent"] in eff_sets and m["name"] not in eff_sets[m["agent"]]:
            continue
        po_mounted.setdefault(m["agent"], set()).add(m["name"])
    if po_mounted:
        all_names = sorted({n for v in po_mounted.values() for n in v})
        issues.append({
            "id": "scope-global::project-only", "level": "warn", "kind": "project-only-global",
            "title": f"{len(all_names)} 个 project-only 技能被全局挂载到 {len(po_mounted)} 个启用中的 Agent",
            "detail": ("scope=project-only 的技能应只在对应项目 Profile 里启用；它们当前出现在这些 Agent "
                       "的全局 skills 目录里。可用全局基线（apply_profile，默认 dry-run）收敛。"),
            "names": all_names[:30], "agents": sorted(po_mounted),
            "per_agent": {k: len(v) for k, v in sorted(po_mounted.items())},
            "fix": {"action": "apply_profile",
                    "payload": {"profile": "core-global", "dry_run": True}},
            "fix_label": "预览全局基线方案",
        })

    # 4c) 辅助技能目录与主目录/中心库同名重叠
    for a in agent_meta:
        for aux in a.get("aux_skill_dirs") or []:
            ap = Path(aux)
            if not ap.is_dir():
                continue
            try:
                names = sorted(e.name for e in ap.iterdir()
                               if e.is_dir() and not e.name.startswith(".") and find_skill_md(e) is not None)
            except OSError:
                continue
            overlap = sorted(set(names) & central_names)
            if overlap:
                issues.append({
                    "id": f"aux-overlap::{a['id']}", "level": "info", "kind": "aux-skill-dir",
                    "title": f"{PRETTY.get(a['id'], a['id'])} 的辅助技能目录有 {len(overlap)} 个与中心库同名的技能",
                    "detail": (f"辅助目录 {aux} 与主目录/中心库存在同名技能（双目录重叠）。"
                               "原生 include_only 只过滤清单条目，不会隐藏这些自动扫描目录里的同名技能；"
                               "可用 skills.json 顶层 exclude 隐藏（见 apply_profile）。"),
                    "agent": a["id"], "names": overlap, "aux_dir": aux,
                })

    # 4d) 残留的旧第三方桌面版管理工具痕迹
    traces = []
    for cand in (central_skills_dir().parent / "skills-manager.db",
                 central_skills_dir() / ".skills-manager",
                 central_skills_dir().parent / ".skills-manager"):
        try:
            if cand.exists():
                traces.append(str(cand))
        except OSError:
            pass
    if traces:
        issues.append({
            "id": "stale-manager::all", "level": "info", "kind": "stale-manager",
            "title": f"发现旧第三方桌面版 Skills Manager 的残留 {len(traces)} 处",
            "detail": "这些不是 D:////devtool-hub 的文件；确认无用后可手工归档/清理，本工具不自动删除。",
            "paths": traces,
        })

    # 4e) MCP 工具体积 / 不可达（来自 mcp_audit 的探测缓存，只读；无缓存则跳过）
    try:
        import mcp_audit as _ma
        ma = _ma.summary({"mcp": mcp_matrix})
        for row in ma.get("servers") or []:
            if row.get("ok") and row.get("level") == "heavy":
                issues.append({
                    "id": f"mcp-heavy::{row['server']}", "level": "info", "kind": "mcp-heavy",
                    "title": (f"MCP {row['server']} 工具体积偏大：{row['tools']} 个工具 / "
                              f"{row['schema_bytes'] / 1024:.1f} KB schema"),
                    "detail": (f"分布在 {row['agent_count']} 个 Agent 上，每次启动都会注入全部工具 schema，"
                               f"估算常驻 {row.get('token_est_low')}~{row.get('token_est_high')} tokens。"
                               "建议按需启用或换用精简 server（仅建议，不改配置）。"),
                    "server": row["server"], "tools": row["tools"],
                    "schema_bytes": row["schema_bytes"], "agents": row["agents"],
                })
            elif row.get("probed") and not row.get("ok") and not row.get("disabled"):
                issues.append({
                    "id": f"mcp-unreachable::{row['server']}", "level": "warn", "kind": "mcp-unreachable",
                    "title": f"MCP {row['server']} 探测不可达",
                    "detail": (f"最近一次探测失败：{row.get('error')}；仍配置在 {row['agent_count']} 个 Agent 上，"
                               "可能每次启动都在等待/重试。"),
                    "server": row["server"], "agents": row["agents"],
                })
    except Exception:
        pass

    order = {"error": 0, "warn": 1, "info": 2}
    issues.sort(key=lambda x: (order.get(x["level"], 9), x["kind"], x["title"]))

    # ---- 汇总统计
    total_copy_bytes = sum(m.get("size", 0) for m in mounts if m["kind"] == "copy")
    dup_mcp = 0
    mcp_cfg_enabled = 0
    for sname, per_agent in mcp_matrix.items():
        act = [a for a in per_agent if is_enabled(a, acfg)]
        mcp_cfg_enabled += len(act)
        if len(act) > 1:
            dup_mcp += len(act) - 1

    all_plugin_ids = {}
    for aid, plist in plugins.items():
        for p in plist:
            all_plugin_ids.setdefault(p["name"], []).append(aid)

    return {
        "generated": now_iso(),
        "hub": {"dir": str(HUB_DIR), "backup": str(BACKUP_DIR), "logs": str(LOG_DIR),
                "python": sys.executable,
                "server": str(HUB_DIR / "mcp_server.py")},
        "central": {"dir": str(cdir), "count": len(central), "skills": central},
        "agents": [{k: v for k, v in a.items()} for a in agent_meta],
        "mounts": mounts,
        "mcp": {k: {aid: v for aid, v in per.items()} for k, per in mcp_matrix.items()},
        "plugins": plugins,
        "issues": issues,
        "notes": notes,
        "backups": list_backups(),
        "stats": {
            "central_skills": len(central),
            "agents": len(agent_meta),
            "agents_enabled": sum(1 for a in agent_meta if a["enabled"]),
            "mounts": len(mounts),
            "copies": sum(1 for m in mounts if m["kind"] == "copy"),
            "broken": sum(1 for m in mounts if m["kind"] == "broken"),
            "copy_bytes": total_copy_bytes,
            "copy_bytes_text": human(total_copy_bytes),
            "mcp_servers": len(mcp_matrix),
            "mcp_configs": sum(len(v) for v in mcp_matrix.values()),
            "mcp_configs_enabled": mcp_cfg_enabled,
            "mcp_redundant": dup_mcp,
            "plugins": len(all_plugin_ids),
            "plugin_installs": sum(len(v) for v in plugins.values()),
            "issues_error": sum(1 for i in issues if i["level"] == "error"),
            "issues_warn": sum(1 for i in issues if i["level"] == "warn"),
            "issues_info": sum(1 for i in issues if i["level"] == "info"),
        },
    }


# ---------------------------------------------------------------- 操作

def backup_path(p: Path):
    """备份单个文件，并用 manifest.json 记录原始路径。
       文件名用路径哈希，避免不同 agent 的 mcp.json 互相覆盖；
       同一秒内同一文件被多次备份时另开快照目录（加 -2/-3 后缀），避免覆盖上一份备份。"""
    try:
        orig = str(Path(p).resolve())
    except OSError:
        orig = str(p)
    key = hashlib.sha1(orig.encode("utf-8")).hexdigest()[:12]
    ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    day = BACKUP_DIR / ts
    n = 1
    while day.exists():
        mf0 = day / "manifest.json"
        try:
            d0 = json.loads(mf0.read_text(encoding="utf-8")) if mf0.is_file() else {}
        except Exception:
            d0 = {}
        if key not in (d0.get("files") or {}):
            break
        n += 1
        day = BACKUP_DIR / f"{ts}-{n}"
    day.mkdir(parents=True, exist_ok=True)
    dest = day / f"{key}{Path(p).suffix}"
    if Path(p).is_file():
        try:
            shutil.copy2(p, dest)
        except OSError:
            return dest

    # 记录映射，恢复时才知道该放回哪
    mf = day / "manifest.json"
    data = {}
    if mf.is_file():
        try:
            data = json.loads(mf.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    files = data.get("files") or {}
    files[key] = {
        "origin": orig,
        "name": Path(p).name,
        "stored": dest.name,
        "size": dest.stat().st_size if dest.is_file() else 0,
        "time": now_iso(),
    }
    data["files"] = files
    data.setdefault("created", now_iso())
    try:
        mf.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass
    return dest


def list_backups():
    """列出所有备份快照（新的在前）。

    只列真正的配置快照目录：
    - 跳过 backup/catalog（catalog.json 自己的快照库，由 catalog.py 管理）
    - 有 manifest.json 但里面没有 files 字典的目录（如技能安装归档）不是配置快照，跳过
    - 没有 manifest.json 的旧目录按 legacy 列出（文件在，但没记录原路径）
    """
    out = []
    if not BACKUP_DIR.is_dir():
        return out
    for d in sorted(BACKUP_DIR.iterdir(), reverse=True):
        if not d.is_dir() or d.name == "catalog":
            continue
        mf = d / "manifest.json"
        files = []
        legacy = False
        if mf.is_file():
            try:
                data = json.loads(mf.read_text(encoding="utf-8"))
                fmap = data.get("files") if isinstance(data, dict) else None
                if not isinstance(fmap, dict):
                    continue  # 非配置快照目录（例如安装归档），不展示
                for k, v in fmap.items():
                    files.append({
                        "key": k, "origin": v.get("origin", ""),
                        "name": v.get("name", ""), "stored": v.get("stored", ""),
                        "size": v.get("size", 0), "time": v.get("time", ""),
                        "exists": (d / v.get("stored", "")).is_file(),
                    })
            except Exception:
                files = []
        if not files:
            legacy = True
            entries = [f for f in sorted(d.iterdir())
                       if f.is_file() and f.name != "manifest.json"]
            # 只含挂载回滚记录（mount_<agent>.json）的目录不是配置快照，不展示
            if entries and all(re.fullmatch(r"mount_[A-Za-z0-9._-]+\.json", f.name) for f in entries):
                continue
            for f in entries:
                files.append({
                    "key": "", "origin": "", "name": f.name,
                    "stored": f.name, "size": f.stat().st_size,
                    "time": d.name, "exists": True,
                })
        total = sum(f["size"] for f in files)
        out.append({
            "id": d.name, "files": files, "count": len(files),
            "bytes": total, "bytes_text": human(total),
            "legacy": legacy,
        })
    return out


def act_restore_backup(payload):
    """把某个快照里的文件恢复到原始位置（恢复前再备份一次当前内容）"""
    bid = str(payload.get("id") or "").strip()
    keys = payload.get("keys") or []
    if not bid:
        return False, "缺少快照 id"
    # 只允许 BACKUP_DIR 下的单层目录名，挡住 ../ 或绝对路径
    if not re.fullmatch(r"[A-Za-z0-9._-]+", bid) or bid in (".", ".."):
        return False, f"非法的快照 id：{bid}"
    day = BACKUP_DIR / bid
    try:
        if day.resolve().parent != BACKUP_DIR.resolve():
            return False, f"非法的快照 id：{bid}"
    except OSError:
        return False, f"非法的快照 id：{bid}"
    if not day.is_dir():
        return False, f"没有这个快照：{bid}"
    mf = day / "manifest.json"
    if not mf.is_file():
        return False, ("这个快照是旧版本生成的，没记录原始路径，无法自动恢复。"
                       "文件在 " + str(day))
    data = json.loads(mf.read_text(encoding="utf-8"))
    files = data.get("files") or {}
    if keys:
        files = {k: v for k, v in files.items() if k in keys}
    if not files:
        return False, "没有选中要恢复的文件"

    done, failed = [], []
    for k, v in files.items():
        stored = str(v.get("stored") or "")
        origin = str(v.get("origin") or "").strip()
        dest = Path(origin) if origin else None
        if (not stored or "/" in stored or "\\" in stored or stored in (".", "..")
                or dest is None or not dest.is_absolute()
                or not (day / stored).is_file() or not dest.parent.is_dir()):
            failed.append(f"{v.get('name')}: 源或目标不存在/非法")
            continue
        src = day / stored
        try:
            if dest.is_file():
                backup_path(dest)          # 覆盖前先备份当前内容
            shutil.copy2(src, dest)
            done.append(v.get("name"))
        except Exception as e:
            failed.append(f"{v.get('name')}: {e}")

    if not done:
        return False, "恢复失败：" + "；".join(failed[:5])
    msg = f"已恢复 {len(done)} 个文件：{', '.join(done)}"
    if failed:
        msg += f"；{len(failed)} 个失败"
    log(f"restore_backup {bid}: {done}")
    return True, msg


def log(line: str):
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    f = LOG_DIR / f"{datetime.date.today():%Y-%m}.log"
    with f.open("a", encoding="utf-8") as fh:
        fh.write(f"[{now_iso()}] {line}\n")


def get_agent(aid):
    for a in discover_agents():
        if a["id"] == aid:
            return a
    raise ValueError(f"未识别到 agent: {aid}")


# 这些 agent 的 skill 加载器用 Node 的 Dirent.isDirectory() 过滤目录，
# 而 junction/symlink 在那里 isSymbolicLink()=true、isDirectory()=false，
# 会被直接跳过。对它们只能用实体复制。
COPY_MOUNT_AGENTS = {"antigravity", "antigravity-cli"}


def make_copy(src: Path, dst: Path):
    """实体复制一个 skill 目录（成本是占空间，且中心库更新后需重新同步）"""
    if dst.exists() or dst.is_symlink():
        raise ValueError(f"目标位置已存在: {dst}")
    shutil.copytree(src, dst, symlinks=False)


def _is_link(p: Path) -> bool:
    """判断是否 junction / symlink（两者都不能用 rmtree 递归删除）"""
    if p.is_symlink():
        return True
    if os.name == "nt" and p.exists():
        try:
            import stat as _st
            return bool(os.lstat(p).st_file_attributes & _st.FILE_ATTRIBUTE_REPARSE_POINT)
        except (OSError, AttributeError):
            return False
    return False


def safe_rm_mount(p: Path):
    """删除挂载点：链接只删链接本身，实体目录才递归"""
    if _is_link(p):
        p.rmdir()
    else:
        shutil.rmtree(p)


def make_junction(link: Path, target: Path):
    """用 mklink /J 建目录联接（不需要管理员）"""
    if link.exists() or link.is_symlink():
        raise ValueError(f"目标位置已存在: {link}")
    if os.name == "nt":
        r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)],
                           capture_output=True, creationflags=_NO_WINDOW)
        if r.returncode != 0:
            err = r.stderr.decode("gbk", "ignore") or r.stdout.decode("gbk", "ignore")
            raise RuntimeError(f"mklink 失败: {err.strip()}")
    else:
        os.symlink(target, link, target_is_directory=True)


def safe_remove_link(p: Path):
    """只删链接本身，绝不动目标。悬空链接同样能删。"""
    try:
        st = os.lstat(p)
    except OSError:
        return False
    tag = getattr(st, "st_reparse_tag", 0) or 0
    attrs = getattr(st, "st_file_attributes", 0) or 0
    try:
        if tag == REPARSE_JUNCTION or (attrs & FILE_ATTRIBUTE_REPARSE and not p.is_symlink()):
            os.rmdir(str(p))
            return True
        if tag == REPARSE_SYMLINK or p.is_symlink():
            os.unlink(str(p))
            return True
    except OSError:
        return False
    return False


def act_skill_link(payload):
    aid, name = payload["agent"], payload["name"]
    a = get_agent(aid)
    src = Path(a["skills_dir"]) / name
    target = central_skills_dir() / name
    if not target.is_dir():
        return False, f"中心库没有 {name}，无法转为链接"
    kind, _ = link_kind(src)
    if kind != "copy":
        return False, f"{name} 已经是 {kind}，无需处理"
    # 备份原副本
    ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    bak = BACKUP_DIR / ts / f"{aid}__{name}"
    bak.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(bak))
    try:
        make_junction(src, target)
    except Exception as e:
        shutil.move(str(bak), str(src))
        return False, f"创建链接失败，已回滚: {e}"
    log(f"skill_link {aid}/{name} copy -> junction({target}); 原副本备份到 {bak}")
    return True, f"{name} 已转为链接，原副本备份在 backup/{ts}/"


def act_skill_unlink(payload):
    aid, name = payload["agent"], payload["name"]
    a = get_agent(aid)
    p = Path(a["skills_dir"]) / name
    if not p.exists() and not p.is_symlink():
        return False, "路径不存在"
    if not safe_remove_link(p):
        return False, "这是实体目录，不是链接，为避免误删已拒绝"
    log(f"skill_unlink {aid}/{name}")
    return True, f"已清除 {aid}/{name} 的死链"


def act_skill_mount(payload):
    aid, name = payload["agent"], payload["name"]
    a = get_agent(aid)
    if not a["skills_dir"]:
        return False, f"{aid} 没有 skills 目录"
    target = central_skills_dir() / name
    if not target.is_dir():
        return False, f"中心库没有 {name}"
    dest = Path(a["skills_dir"]) / name
    if dest.exists() or dest.is_symlink():
        return False, f"{dest} 已存在"
    make_junction(dest, target)
    log(f"skill_mount {aid}/{name} -> {target}")
    return True, f"已把 {name} 挂到 {aid}"


def act_skill_adopt(payload):
    aid, name = payload["agent"], payload["name"]
    a = get_agent(aid)
    src = Path(a["skills_dir"]) / name
    if not src.is_dir():
        return False, "源目录不存在"
    dst = central_skills_dir() / name
    if dst.exists():
        return False, f"中心库已有同名 {name}"
    shutil.copytree(src, dst)
    # 原位置改成链接
    ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    bak = BACKUP_DIR / ts / f"{aid}__{name}"
    bak.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(bak))
    try:
        make_junction(src, dst)
    except Exception as e:
        shutil.move(str(bak), str(src))
        shutil.rmtree(dst, ignore_errors=True)
        return False, f"创建链接失败，已回滚: {e}"
    log(f"skill_adopt {name}: {aid} -> central; 备份 {bak}")
    return True, f"{name} 已收编进中心库并改回链接"


def remove_mcp_from_json(path: Path, server: str):
    raw = path.read_text(encoding="utf-8-sig")
    d = json.loads(raw)
    removed = False
    for key in ("mcpServers", "mcp", "servers"):
        if isinstance(d.get(key), dict) and server in d[key]:
            del d[key][server]
            removed = True
    if not removed:
        return False
    indent = 2
    path.write_text(json.dumps(d, ensure_ascii=False, indent=indent) + "\n", encoding="utf-8")
    return True


def remove_mcp_from_toml(path: Path, server: str):
    """文本级删除 [mcp_servers.NAME*] 段，保留其余内容"""
    lines = path.read_text(encoding="utf-8", errors="ignore").splitlines(keepends=True)
    out, skipping, hit = [], False, False
    hdr = re_compile(r"^\s*\[\s*mcp_servers\s*\.\s*[\"']?([A-Za-z0-9_\-]+)[\"']?(\.[^\]]*)?\s*\]\s*$")
    for ln in lines:
        m = hdr.match(ln)
        if m:
            skipping = (m.group(1) == server)
            if skipping:
                hit = True
                continue
        else:
            if skipping and ln.lstrip().startswith("["):
                skipping = False
        if not skipping:
            out.append(ln)
    if not hit:
        return False
    path.write_text("".join(out), encoding="utf-8")
    return True


def re_compile(pattern):
    import re
    return re.compile(pattern)


def act_mcp_dedup(payload):
    """清理 MCP 重复配置里真正冗余的部分。
       只清理停用 agent 的配置 —— 停用的 agent 不会运行，它的配置是纯冗余。
       启用的 agent 各需一份，架构上无法合并。"""
    server = (payload.get("server") or "").strip() or None
    acfg = load_agents_cfg()
    removed, kept = [], []
    for a in discover_agents():
        if is_enabled(a["id"], acfg):
            continue                      # 启用的不动
        if not a["mcp_files"]:
            continue
        for fn, fmt in a["mcp_files"]:
            if fmt != "json":
                continue
            p = mcp_file_path(a["root"], fn)
            if not p.is_file():
                continue
            try:
                d = json.loads(p.read_text(encoding="utf-8-sig"))
            except Exception:
                continue
            key = "mcpServers" if "mcpServers" in d else ("mcp" if "mcp" in d else None)
            if not key or not isinstance(d.get(key), dict):
                continue
            names = [server] if server else list(d[key].keys())
            hit = [n for n in names if n in d[key]]
            if not hit:
                continue
            backup_path(p)
            for n in hit:
                del d[key][n]
            try:
                text = json.dumps(d, ensure_ascii=False, indent=2) + "\n"
                json.loads(text)          # 写前校验
                p.write_text(text, encoding="utf-8")
                removed.append(f"{a['id']}:{','.join(hit)}")
            except Exception as e:
                kept.append(f"{a['id']}: 写入失败 {e}")

    if not removed:
        return False, ("没有可清理的冗余配置。启用的 agent 各需一份 MCP 配置，"
                       "这是架构必然，无法合并")
    total_cfgs = sum(r.count(",") + 1 for r in removed)
    log(f"mcp_dedup 清理 {len(removed)} 个 agent / {total_cfgs} 条配置: {','.join(removed[:8])}")
    msg = f"已清理 {len(removed)} 个停用 agent 的 {total_cfgs} 条配置"
    if kept:
        msg += f"；{len(kept)} 个失败"
    return True, msg


def act_mcp_remove(payload):
    aid, server = payload["agent"], payload["server"]
    a = get_agent(aid)
    done, detail = False, []
    for fn, fmt in a["mcp_files"]:
        p = mcp_file_path(a["root"], fn)
        backup_path(p)
        try:
            if fmt == "json":
                ok = remove_mcp_from_json(p, server)
            else:
                ok = remove_mcp_from_toml(p, server)
        except Exception as e:
            detail.append(f"{fn}: {e}")
            continue
        if ok:
            done = True
            detail.append(f"{fn}: 已删除")
    if not done:
        return False, "没找到该 server 的配置" + ("；" + "；".join(detail) if detail else "")
    log(f"mcp_remove {server} @ {aid}")
    return True, f"已从 {aid} 移除 {server}（原文件已备份）"


def _toml_str(v):
    """TOML 双引号字符串：反斜杠和双引号都要转义"""
    return '"' + str(v).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _toml_block(server, cfg):
    """生成一段 [mcp_servers.x] 表定义"""
    lines = [f"[mcp_servers.{server}]"]
    cmd = cfg.get("command")
    args = cfg.get("args") or []
    url = cfg.get("url")
    if url:
        lines.append(f"url = {_toml_str(url)}")
    if isinstance(cmd, str) and cmd:
        lines.append(f"command = {_toml_str(cmd)}")
    if isinstance(args, list) and args:
        lines.append("args = [" + ", ".join(_toml_str(a) for a in args) + "]")
    env = cfg.get("env")
    if isinstance(env, dict) and env:
        lines.append("")
        lines.append(f"[mcp_servers.{server}.env]")
        for k, v in env.items():
            # 先取出来再拼：f-string 里嵌套同为双引号的表达式是 3.12+ 语法（PEP 701），
            # 3.11 会直接 SyntaxError，整个模块都导入不了。
            key_toml = _toml_str(k).strip('"')
            lines.append(f"{key_toml} = {_toml_str(v)}")
    return "\n".join(lines)


def _json_entry_for(path: Path, server: str, base: dict):
    """按目标文件已有条目的风格生成新条目。
       Copilot 用 type: local + 必填 tools；标准 JSON 用 type: stdio。"""
    try:
        d = load_json_any(path)
    except Exception:
        d = {}
    existing = {}
    for k in MCP_TOP_KEYS:
        v = d.get(k)
        if isinstance(v, dict) and v:
            existing = v
            break
    style_local = False
    style_tools = False
    for name, cfg0 in list(existing.items())[:3]:
        if isinstance(cfg0, dict):
            if str(cfg0.get("type", "")).lower() in ("local", "remote"):
                style_local = True
            if "tools" in cfg0:
                style_tools = True
    entry = dict(base)
    if style_local:
        entry["type"] = "local" if base.get("type") != "http" else "http"
    elif base.get("url"):
        entry["type"] = "http"
    else:
        entry["type"] = "stdio"
    if style_tools:
        entry["tools"] = ["*"]
    return entry



# ---------------------------------------------------------------- 配置有效性

def _resolve_cmd(cmd: str):
    """判断 command 是否可用：绝对路径看存在，裸命令看 PATH"""
    if not cmd:
        return None
    c = str(cmd).strip().strip('"')
    if c.startswith(("http://", "https://")):
        return None                       # url 类型的 server，没有 command
    p = Path(c)
    if p.is_absolute():
        return p if p.exists() else False
    found = shutil.which(c)
    return Path(found) if found else False


def verify_mcp_configs():
    """逐条检查 MCP 配置里的路径是否真实存在。
       换机器 / 换 Python 环境后最容易失效的就是这些绝对路径。"""
    state = scan()
    broken, ok_count = [], 0
    for server, per in state["mcp"].items():
        for aid, entries in per.items():
            cfg = entries[0]["cfg"]
            problems = []

            cmd = cfg.get("command")
            if cmd:
                r = _resolve_cmd(str(cmd))
                if r is False:
                    problems.append(f"命令找不到：{cmd}")

            for a in (cfg.get("args") or []):
                a = str(a)
                low = a.lower()
                # 只检查看起来像脚本/程序的参数
                if low.endswith((".py", ".js", ".mjs", ".cjs", ".exe", ".bat", ".cmd")):
                    if not Path(a).is_file():
                        problems.append(f"文件不存在：{a}")

            if problems:
                broken.append({
                    "server": server, "agent": aid,
                    "file": entries[0].get("file"),
                    "problems": problems,
                })
            else:
                ok_count += 1

    return {"ok": ok_count, "broken": broken, "total": ok_count + len(broken)}


def act_verify_mcp(payload):
    r = verify_mcp_configs()
    if not r["broken"]:
        return True, f"全部 {r['total']} 条 MCP 配置的路径都有效"
    lines = [f"{len(r['broken'])}/{r['total']} 条配置有问题："]
    for b in r["broken"][:10]:
        lines.append(f"  {b['server']} @ {b['agent']}：" + "；".join(b["problems"]))
    return False, "\n".join(lines)


def act_mcp_sync(payload):
    """把某 server 的配置复制到其它 agent。
       支持 JSON / JSONC / TOML；YAML 结构差异大，跳过并提示手改。"""
    server = payload["server"]
    targets = payload.get("targets") or []
    state = scan()
    per = state["mcp"].get(server) or {}
    if not per:
        return False, f"没有找到 {server} 的配置"
    src_agent = max(per.keys(), key=lambda a: len(per[a]))
    src_cfg = per[src_agent][0]["cfg"]
    raw = {k: v for k, v in src_cfg.items() if k in ("command", "args", "url", "type", "env")}

    added, had, skipped, failed = [], [], [], []
    for aid in targets:
        a = get_agent(aid)
        if not a:
            failed.append(f"{aid}: 不存在")
            continue
        json_f = next(((fn, f) for fn, f in a["mcp_files"] if f == "json"), None)
        toml_f = next(((fn, f) for fn, f in a["mcp_files"] if f == "toml"), None)

        # ---------- JSON / JSONC ----------
        if json_f:
            p = mcp_file_path(a["root"], json_f[0])
            backup_path(p)
            try:
                d = load_json_any(p)
                key = None
                for k in MCP_TOP_KEYS:
                    if isinstance(d.get(k), dict):
                        key = k
                        break
                key = key or "mcpServers"
                d.setdefault(key, {})
                if server in d[key]:
                    had.append(aid)
                    continue
                d[key][server] = _json_entry_for(p, server, raw)
                text = json.dumps(d, ensure_ascii=False, indent=2) + "\n"
                json.loads(text)                    # 写前校验
                p.write_text(text, encoding="utf-8")
                added.append(aid)
            except Exception as e:
                failed.append(f"{aid}: {e}")
            continue

        # ---------- TOML ----------
        if toml_f:
            p = mcp_file_path(a["root"], toml_f[0])
            backup_path(p)
            try:
                import tomllib
                txt = p.read_text(encoding="utf-8", errors="ignore")
                parsed = tomllib.loads(txt)
                existing = parsed.get("mcp_servers") or {}
                if server in existing:
                    had.append(aid)
                    continue
                block = _toml_block(server, raw)
                # 追加到文件末尾，前面留空行
                new_txt = txt.rstrip("\n")
                if new_txt and not new_txt.endswith("\n\n"):
                    new_txt += "\n\n"
                else:
                    new_txt += "\n"
                new_txt += block + "\n"
                tomllib.loads(new_txt)              # 写前校验整个文件
                p.write_text(new_txt, encoding="utf-8")
                added.append(aid)
            except Exception as e:
                failed.append(f"{aid}: {e}")
            continue

        skipped.append(aid)

    parts = []
    if added:
        parts.append(f"已写入 {len(added)} 个：{', '.join(added)}")
    if had:
        parts.append(f"{len(had)} 个已有此项：{', '.join(had)}")
    if skipped:
        parts.append(f"{len(skipped)} 个格式不支持自动写（{', '.join(skipped)}），需手改")
    if failed:
        parts.append("失败：" + "；".join(failed))
    ok = bool(added)
    if ok:
        log(f"mcp_sync {server} -> {added}")
    return ok, "。".join(parts) or "没有可写入的目标"


def _is_whole_linked(sd: Path) -> bool:
    """skills 目录本身是否就是中心库的链接。
       这种情况绝对不能逐个搬动里面的项——那等于直接搬中心库本体。"""
    try:
        return Path(os.path.realpath(str(sd))).resolve() == central_skills_dir().resolve()
    except Exception:
        return False


def _bulk_link(aid, only_lib=True):
    """把某 agent 下中心库有源的实体副本批量转成链接"""
    a = get_agent(aid)
    if not a["skills_dir"]:
        return [], [], 0, "该 agent 没有 skills 目录"
    sd = Path(a["skills_dir"])
    if _is_whole_linked(sd):
        return [], [], 0, f"{aid} 的 skills 目录已整体指向中心库，无需处理"
    if aid in COPY_MOUNT_AGENTS:
        return [], [], 0, f"{aid} 只能使用实体副本，不能转为链接"
    cen = central_skills_dir()
    ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    done, fail, skip = [], [], 0
    for e in sorted(os.listdir(sd)):
        if e.startswith(".") or e in ("cache", "node_modules"):
            continue
        sp = sd / e
        kind, _ = link_kind(sp)
        if kind != "copy":
            continue
        tgt = cen / e
        if not tgt.is_dir():
            skip += 1
            continue
        bak = BACKUP_DIR / ts / f"{aid}__{e}"
        try:
            bak.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(sp), str(bak))
            try:
                make_junction(sp, tgt)
                done.append(e)
            except Exception as ex:
                shutil.move(str(bak), str(sp))
                fail.append(f"{e}: {ex}")
        except Exception as ex:
            fail.append(f"{e}: {ex}")
    return done, fail, skip, None


def act_skill_link_agent(payload):
    aid = payload["agent"]
    done, fail, skip, err = _bulk_link(aid)
    if err:
        return False, err
    log(f"skill_link_agent {aid}: 转链 {len(done)} 个，跳过 {skip}，失败 {len(fail)}")
    msg = f"{aid}: {len(done)} 个副本已转为链接"
    if skip:
        msg += f"，{skip} 个中心库无源已跳过"
    if fail:
        msg += f"，{len(fail)} 个失败（{fail[0]}）"
    return len(done) > 0, msg


TMP_DIR = HUB_DIR / "tmp"


def _safe_extract_zip(zip_path: Path, dest: Path):
    """解压 zip，挡掉路径穿越，返回解压出的条目数"""
    import zipfile
    dest.mkdir(parents=True, exist_ok=True)
    n = 0
    with zipfile.ZipFile(zip_path) as z:
        for m in z.infolist():
            try:
                target = (dest / m.filename).resolve()
            except Exception:
                continue
            if not str(target).startswith(str(dest.resolve())):
                continue
            if m.is_dir():
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(m) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)
            n += 1
    return n


def scan_skills_under(root, max_depth=3, limit=300):
    """扫描任意目录（或 zip 包），找出所有含 SKILL.md 的目录，标注是否已在中心库。"""
    try:
        root = Path(str(root)).expanduser()
    except Exception:
        return None, "路径格式不对"

    tmp_root = None
    if root.is_file() and root.suffix.lower() == ".zip":
        tmp_root = TMP_DIR / f"zip-{datetime.datetime.now():%Y%m%d-%H%M%S}"
        try:
            cnt = _safe_extract_zip(root, tmp_root)
            if cnt == 0:
                return None, "压缩包里没有文件"
        except Exception as e:
            return None, f"解压失败：{e}"
        scan_root = tmp_root
    elif root.is_dir():
        scan_root = root
    else:
        return None, f"路径不存在：{root}"

    cen = central_skills_dir()
    try:
        cen_names = {e for e in os.listdir(cen)
                     if (cen / e).is_dir() and not e.startswith(".")}
    except OSError:
        cen_names = set()

    agent_dirs = {}
    for a in discover_agents():
        if a["skills_dir"]:
            try:
                agent_dirs[str(Path(a["skills_dir"]).resolve()).lower()] = a["id"]
            except OSError:
                pass

    found = []
    base_depth = len(Path(os.path.abspath(scan_root)).parts)
    skip = {"node_modules", ".git", "__pycache__", "dist", "build", ".venv", "venv", ".cache"}
    for dirpath, dirnames, filenames in os.walk(scan_root, onerror=lambda e: None):
        cur = Path(dirpath)
        if len(cur.parts) - base_depth > max_depth:
            dirnames[:] = []
            continue
        dirnames[:] = [d for d in dirnames if d not in skip]
        # 大小写不敏感，兼容 skill.md / Skill.md
        if any(f.lower() == "skill.md" for f in filenames):
            name = cur.name
            try:
                files = [f for f in cur.rglob("*") if f.is_file()]
                size = sum(f.stat().st_size for f in files)
            except OSError:
                files, size = [], 0
            try:
                parent_key = str(cur.parent.resolve()).lower()
            except OSError:
                parent_key = ""
            found.append({
                "name": name,
                "path": str(cur),
                "in_central": name in cen_names,
                "files": len(files),
                "size": size,
                "size_text": human(size),
                "agent": agent_dirs.get(parent_key),
                "from_zip": bool(tmp_root),
            })
            dirnames[:] = []
        if len(found) >= limit:
            break
    return found, None


def cleanup_tmp(max_age_hours=6):
    """清理扫描 zip 时留下的临时目录

    只清理自己创建的 zip-* 条目：tmp/ 下还有锁文件、手工放进去的
    调研缓存等，无条件按时间清扫会误删别人的东西，也可能在启动时
    因为批量删除失败把服务带崩。
    """
    if not TMP_DIR.is_dir():
        return
    cutoff = datetime.datetime.now().timestamp() - max_age_hours * 3600
    for p in TMP_DIR.iterdir():
        if not p.name.startswith("zip-"):
            continue
        try:
            if p.stat().st_mtime < cutoff:
                if p.is_dir() and not _is_link(p):
                    shutil.rmtree(p, ignore_errors=True)
                else:
                    p.unlink(missing_ok=True)
        except OSError:
            pass


def act_skill_import(payload):
    """把扫描到的 skill 导入中心库。
       - 源在 agent 的 skills 目录里：导入后原位置改链接
       - 源是 zip 解压出的临时目录：导入后清掉临时目录"""
    items = payload.get("items") or []
    cen = central_skills_dir()
    done, skip, fail = [], [], []
    tmps = set()
    ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    for it in items:
        name = (it.get("name") or "").strip()
        src = Path(it.get("path") or "")
        if not name or not src.is_dir():
            fail.append(f"{name or '?'}: 源目录不存在")
            continue
        dst = cen / name
        if dst.exists():
            skip.append(name)
            continue
        try:
            shutil.copytree(src, dst)
        except Exception as e:
            fail.append(f"{name}: 复制失败 {e}")
            continue
        if it.get("agent"):
            bak = BACKUP_DIR / ts / f"{it['agent']}__{name}"
            try:
                bak.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(src), str(bak))
                make_junction(src, dst)
            except Exception as e:
                shutil.rmtree(dst, ignore_errors=True)
                if bak.exists():
                    shutil.move(str(bak), str(src))
                fail.append(f"{name}: 改链接失败已回滚 {e}")
                continue
        else:
            try:
                if str(src).startswith(str(TMP_DIR)):
                    for p in src.parents:
                        if p.parent == TMP_DIR:
                            tmps.add(p)
                            break
            except Exception:
                pass
        done.append(name)

    for t in tmps:
        shutil.rmtree(t, ignore_errors=True)

    log(f"skill_import 导入 {len(done)} 个: {','.join(done[:10])}")
    msg = f"导入 {len(done)} 个 skill 到中心库"
    if skip:
        msg += f"；{len(skip)} 个已存在跳过"
    if fail:
        msg += f"；{len(fail)} 个失败（{fail[0]}）"
    return len(done) > 0, msg


def act_skill_distribute(payload):
    """把中心库里所有 skill 补齐到指定 agent（不传 targets 则全部启用）。
       缺哪个补哪个，实体目录和已有链接都不动。"""
    targets = set(payload.get("targets") or [])
    cen = central_skills_dir()
    try:
        names = sorted(e for e in os.listdir(cen)
                       if (cen / e).is_dir() and not e.startswith("."))
    except OSError:
        return False, "读不到中心库"
    acfg = load_agents_cfg()
    total, touched, fail = 0, [], []
    for a in discover_agents():
        if not is_enabled(a["id"], acfg):
            continue
        if targets and a["id"] not in targets:
            continue
        sd = a["skills_dir"]
        if not sd:
            continue
        p = Path(sd)
        need_copy = a["id"] in COPY_MOUNT_AGENTS
        # 整目录已指向中心库时，里面就是中心库本体，绝不能逐个改写。
        if _is_whole_linked(p):
            continue
        added = 0
        swapped = 0
        for n in names:
            dst = p / n
            try:
                if os.path.lexists(dst):
                    # 对不认链接的 agent：把旧的 junction 换成实体目录
                    if need_copy and _is_link(dst):
                        safe_rm_mount(dst)
                        make_copy(cen / n, dst)
                        added += 1
                        swapped += 1
                    continue
                if need_copy:
                    make_copy(cen / n, dst)
                else:
                    make_junction(dst, cen / n)
                added += 1
            except Exception as e:
                fail.append(f"{a['id']}/{n}: {e}")
        if added:
            touched.append(f"{a['id']}(+{added}{',换实体' + str(swapped) if swapped else ''})")
        total += added
    log(f"skill_distribute 补 {total} 个挂载点: {','.join(touched[:8])}")
    if total == 0:
        return False, "所有启用的 agent 都已经是全量，无需补齐"
    msg = f"补齐 {total} 个挂载点"
    if touched:
        msg += "：" + "、".join(touched[:6])
    if fail:
        msg += f"；{len(fail)} 个失败"
    return True, msg


def act_skill_adopt_agent(payload):
    aid = payload["agent"]
    a = get_agent(aid)
    sd = Path(a["skills_dir"])
    if _is_whole_linked(sd):
        return False, f"{aid} 的 skills 目录已整体指向中心库，无需收编"
    cen = central_skills_dir()
    done, fail = [], []
    for e in sorted(os.listdir(sd)):
        if e.startswith("."):
            continue
        sp = sd / e
        kind, _ = link_kind(sp)
        if kind != "copy":
            continue
        if (cen / e).exists():
            continue
        try:
            shutil.copytree(sp, cen / e)
            ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
            bak = BACKUP_DIR / ts / f"{aid}__{e}"
            bak.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(sp), str(bak))
            try:
                make_junction(sp, cen / e)
            except Exception:
                shutil.move(str(bak), str(sp))
                shutil.rmtree(cen / e, ignore_errors=True)
                raise
            done.append(e)
        except Exception as ex:
            fail.append(f"{e}: {ex}")
    log(f"skill_adopt_agent {aid}: 收编 {len(done)} 个，失败 {len(fail)}")
    msg = f"{aid}: {len(done)} 个 skill 已收编进中心库"
    if fail:
        msg += f"，{len(fail)} 个失败（{fail[0]}）"
    return len(done) > 0, msg


def act_skill_set_agent(payload):
    """设置某个 agent 应该挂载哪几个 skill：缺的补挂载，多的移除。

    - 普通 Agent：只处理链接，实体目录不碰；
    - COPY_MOUNT_AGENTS（只能实体复制）：缺的复制、链接换实体；移除时只移走「中心库有源」的
      受管副本（移到 backup/<ts>/ 可回滚），自定义实体目录保持不动。
    """
    aid = payload.get("agent")
    want = payload.get("names")
    if not isinstance(want, list):
        return False, "参数格式不对"
    a = get_agent(aid)
    if not a["skills_dir"]:
        return False, f"{aid} 没有 skills 目录"
    sd = Path(a["skills_dir"])
    if _is_whole_linked(sd):
        return False, f"{aid} 的 skills 目录整体指向中心库，不支持逐个调整（相当于全选）"
    cen = central_skills_dir()
    want = {str(x) for x in want}
    need_copy = aid in COPY_MOUNT_AGENTS

    have = {}
    for e in os.listdir(sd):
        if e.startswith("."):
            continue
        k, _ = link_kind(sd / e)
        if k in ("junction", "symlink", "copy", "broken"):
            have[e] = k

    added, swapped, removed, skipped, fail = [], [], [], [], []
    for n in sorted(want):
        src = cen / n
        if not src.is_dir():
            fail.append(f"{n}: 中心库没有")
            continue
        cur = have.get(n)
        if cur is not None:
            # 只能复制的 Agent：现存链接换成实体副本
            if need_copy and cur in ("junction", "symlink", "broken"):
                try:
                    safe_rm_mount(sd / n)
                    make_copy(src, sd / n)
                    swapped.append(n)
                except Exception as e:
                    fail.append(f"{n}: {e}")
            continue
        try:
            if need_copy:
                make_copy(src, sd / n)
            else:
                make_junction(sd / n, src)
            added.append(n)
        except Exception as e:
            fail.append(f"{n}: {e}")

    ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    for n in sorted(set(have) - want):
        if have[n] == "copy":
            if need_copy and (cen / n).is_dir():
                # 受管副本（中心库有同名源）：移到备份区，可回滚
                bak = BACKUP_DIR / ts / f"{aid}__{n}"
                try:
                    bak.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(sd / n), str(bak))
                    removed.append(n)
                except Exception as e:
                    fail.append(f"{n}: 移除副本失败 {e}")
            else:
                skipped.append(n)
            continue
        if safe_remove_link(sd / n):
            removed.append(n)
        else:
            fail.append(f"{n}: 删除链接失败")

    log(f"skill_set_agent {aid}: +{len(added)} swap={len(swapped)} -{len(removed)} skip={len(skipped)}")
    parts = []
    if added:
        parts.append(f"新增 {len(added)}")
    if swapped:
        parts.append(f"链接换实体 {len(swapped)}")
    if removed:
        parts.append(f"移除 {len(removed)}")
    if skipped:
        parts.append(f"{len(skipped)} 个实体目录未动")
    if fail:
        parts.append(f"{len(fail)} 个失败（{fail[0]}）")
    return True, f"{aid}：" + ("，".join(parts) if parts else "没有变化")


def act_skill_remove(payload):
    """从中心库移除一个 skill：移到回收区（同盘瞬时），并清理所有 agent 的挂载链接。
       不直接删除，留后悔药。"""
    name = (payload.get("name") or "").strip()
    if not name or "/" in name or "\\" in name:
        return False, "skill 名字不合法"
    cen = central_skills_dir()
    src = cen / name
    if not src.is_dir():
        return False, f"中心库里没有 {name}"

    try:
        size = sum(f.stat().st_size for f in src.rglob("*") if f.is_file())
    except OSError:
        size = 0

    ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    trash = cen.parent.parent.parent / "_trash" / f"{name}-{ts}"
    try:
        trash.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(trash))
    except Exception as e:
        return False, f"移动失败：{e}"

    removed, keep = [], []
    for a in discover_agents():
        sd = a["skills_dir"]
        if not sd:
            continue
        p = Path(sd) / name
        if not os.path.lexists(p):
            continue
        if _is_whole_linked(Path(sd)):
            keep.append(a["id"])
            continue
        k, _ = link_kind(p)
        if k in ("junction", "symlink", "broken"):
            if safe_remove_link(p):
                removed.append(a["id"])
        else:
            keep.append(f"{a['id']}(实体目录未动)")

    # 本地提交，方便回溯；不自动推
    try:
        git_run(["add", "-A"])
        git_run(["commit", "-m", f"chore: 移除 skill {name}"])
    except Exception:
        pass

    log(f"skill_remove {name} ({size/1024/1024:.1f}MB) -> {trash}, 清理 {len(removed)} 个链接")
    msg = f"已移除 {name}（{human(size)}），清理 {len(removed)} 个 agent 的挂载"
    if keep:
        msg += f"；{len(keep)} 个无需处理"
    msg += f"。原目录在 {trash}"
    return True, msg


def act_skill_purge_broken(payload):
    """一次清掉所有悬空链接。只删链接，不碰任何实体目录。"""
    state = scan()
    broken = [m for m in state["mounts"] if m["kind"] == "broken"]
    ok, fail, skipped = 0, [], 0
    for m in broken:
        p = Path(m["path"])
        try:
            if safe_remove_link(p):
                ok += 1
            else:
                skipped += 1
        except Exception as e:
            fail.append(f"{m['agent']}/{m['name']}: {e}")
    log(f"skill_purge_broken 删除 {ok} 个悬空链接，跳过 {skipped}，失败 {len(fail)}")
    msg = f"已清除 {ok} 个悬空链接"
    if skipped:
        msg += f"，{skipped} 个不是链接已跳过"
    if fail:
        msg += f"，{len(fail)} 个失败"
    return True, msg


# ---------------------------------------------------------------- Git 备份

GITIGNORE = """# 大模型权重与媒体/可执行文件，不纳入版本控制
**/*.th
**/*.pt
**/*.pth
**/*.onnx
**/*.ckpt
**/*.safetensors
**/*.wav
**/*.mp3
**/*.mp4
**/*.mov
**/*.avi
**/*.zip
**/*.tar
**/*.gz
**/*.7z
**/*.rar
**/*.exe
**/*.dll
**/*.so
**/*.dylib
**/*.bin

# 依赖与构建产物
**/node_modules/
**/dist/
**/build/
**/target/
**/.venv/
**/venv/
**/__pycache__/
**/*.pyc

# 嵌套仓库与工具状态
**/.git/
.git.broken-*/
.skills-manager/

# 单个 skill 自带的超大体量模型资产（MusicGen 本地模型约 178MB，且是嵌套仓库）
chord-flower-setup/assets/
"""


def git_run(args, cwd=None, timeout=180):
    cwd = str(cwd or central_skills_dir())
    if not Path(cwd).is_dir():
        # 中心库目录不存在（干净环境 / 新机器）时不该抛 NotADirectoryError
        return 128, "", f"目录不存在: {cwd}"
    try:
        r = subprocess.run(["git"] + list(args), cwd=cwd, capture_output=True,
                           timeout=timeout, creationflags=_NO_WINDOW)
    except subprocess.TimeoutExpired:
        return 124, "", "git 命令超时"
    except FileNotFoundError:
        return 127, "", "未找到 git，请先安装 Git for Windows"
    return (r.returncode,
            (r.stdout or b"").decode("utf-8", "replace").strip(),
            (r.stderr or b"").decode("utf-8", "replace").strip())


def git_state():
    repo = central_skills_dir()
    st = {
        "repo": str(repo), "is_repo": False, "remote": "", "branch": "",
        "last": None, "dirty": [], "untracked": [], "staged": [],
        "commit_count": 0, "ok": True, "error": "", "size_hint": "",
    }
    rc, out, err = git_run(["rev-parse", "--is-inside-work-tree"])
    if rc != 0 or out != "true":
        # 判断是不是残留的残缺 .git
        gd = repo / ".git"
        st["broken_git"] = gd.is_dir()
        st["error"] = "尚未初始化为 git 仓库"
        return st

    st["is_repo"] = True
    rc, out, _ = git_run(["remote", "get-url", "origin"])
    st["remote"] = out if rc == 0 else ""
    rc, out, _ = git_run(["rev-parse", "--abbrev-ref", "HEAD"])
    st["branch"] = out if rc == 0 else ""

    rc, out, _ = git_run(["log", "-1", "--pretty=%h|%s|%ad|%an", "--date=format:%Y-%m-%d %H:%M"])
    if rc == 0 and out:
        p = out.split("|")
        st["last"] = {"hash": p[0], "msg": p[1], "date": p[2], "author": p[3] if len(p) > 3 else ""}

    rc, out, _ = git_run(["rev-list", "--count", "HEAD"])
    st["commit_count"] = int(out) if rc == 0 and out.isdigit() else 0

    rc, out, _ = git_run(["status", "--porcelain=v1", "-z"])
    if rc == 0 and out:
        for item in out.split("\0"):
            if not item.strip():
                continue
            code, path = item[:2], item[3:] if len(item) > 3 else item[2:]
            if code.startswith("??"):
                st["untracked"].append(path)
            elif code[0] in "MADRC":
                st["staged"].append(path)
            else:
                st["dirty"].append(path)
    return st


def ensure_gitignore(repo: Path):
    gi = repo / ".gitignore"
    body = GITIGNORE
    if gi.is_file():
        old = gi.read_text(encoding="utf-8", errors="ignore")
        if "# 大模型权重" in old:
            return False
        gi.write_text(old.rstrip() + "\n\n" + body, encoding="utf-8")
    else:
        gi.write_text(body, encoding="utf-8")
    return True


def act_set_agents(payload):
    ids = payload.get("enabled")
    if not isinstance(ids, list):
        return False, "参数格式不对"
    all_ids = {a["id"] for a in discover_agents()}
    ids = [i for i in ids if i in all_ids]
    save_agents_cfg({"enabled": ids, "updated": now_iso()})
    log(f"set_agents enabled={len(ids)}: {','.join(sorted(ids))}")
    return True, f"已启用 {len(ids)} 个 agent，其它 agent 不再计入诊断和同步"


def act_agents_reset(payload):
    save_agents_cfg({"enabled": None, "updated": now_iso()})
    log("agents_reset 恢复为全部启用")
    return True, "已恢复为全部启用"


def act_agent_cleanup(payload):
    """停用某个 agent：断开它的 skill 链接、清空它的 MCP 配置。
       只动链接和配置文件，不碰中心库，也不碰 agent 本身。"""
    aid = payload["agent"]
    a = get_agent(aid)
    links, mcps = 0, []

    if a["skills_dir"]:
        sd = Path(a["skills_dir"])
        if _is_whole_linked(sd):
            if safe_remove_link(sd):
                sd.mkdir(parents=True, exist_ok=True)
                links += 1
        else:
            for e in os.listdir(sd):
                if e.startswith("."):
                    continue
                if safe_remove_link(sd / e):
                    links += 1

    for fn, fmt in a["mcp_files"]:
        p = mcp_file_path(a["root"], fn)
        if not p.is_file():
            continue
        backup_path(p)
        try:
            if fmt == "json":
                d = json.loads(p.read_text(encoding="utf-8-sig"))
                for k in ("mcpServers", "mcp"):
                    if isinstance(d.get(k), dict) and d[k]:
                        mcps.extend(d[k].keys())
                        d[k] = {}
                p.write_text(json.dumps(d, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            else:
                txt = p.read_text(encoding="utf-8", errors="ignore")
                import re as _re
                kept, skip = [], False
                for ln in txt.splitlines(keepends=True):
                    m = _re.match(r"^\s*\[\s*mcp_servers\s*\.", ln)
                    if m:
                        skip = True
                        mcps.append("(toml)")
                        continue
                    if skip and ln.lstrip().startswith("["):
                        skip = False
                    if not skip:
                        kept.append(ln)
                p.write_text("".join(kept), encoding="utf-8")
        except Exception as e:
            return False, f"{fn} 处理失败：{e}"

    log(f"agent_cleanup {aid}: 断开 {links} 个链接，清空 MCP {len(mcps)} 项")
    return True, f"{aid}：断开 {links} 处 skill 挂载，清空 {len(mcps)} 个 MCP 配置（原文件已备份）"


_push_lock = threading.Lock()


# ---------------------------------------------------------------- 跨进程文件锁
# 多 MCP 进程 / HTTP 服务可能同时改中心库或 catalog.json。
# 原子写入只能防「半个文件」，防不了「读-改-写」丢更新，这里加锁。
#
# 两层：
#   1. 进程内 threading.RLock —— 同进程多线程（ThreadingHTTPServer 的 handler）互斥，
#      且可重入；msvcrt.locking 对同进程不同句柄锁同一文件会直接失败。
#   2. 跨进程文件锁 —— msvcrt.locking / fcntl.flock，挡其它 MCP 进程。
# 只有拿到进程内锁的线程才去抢文件锁，避免同进程自己把自己堵死。

import contextlib

# 锁实现放在独立模块 sm_lock：hub.py 可能以 __main__ 运行，
# 而 catalog.py 里 `import hub` 会再加载一份 —— 同一进程两份 hub 实例。
# 锁状态若放在 hub 里，两份实例各有一把，同进程二次文件锁必然失败。
from sm_lock import file_lock  # noqa: E402


_last_push = {"ts": 0.0}
PUSH_INTERVAL = 300  # 5 分钟内不重复推送
SETTINGS_FILE = HUB_DIR / "settings.json"


def load_settings() -> dict:
    if SETTINGS_FILE.is_file():
        try:
            d = json.loads(SETTINGS_FILE.read_text(encoding="utf-8-sig"))
            if isinstance(d, dict):
                return d
        except (OSError, json.JSONDecodeError):
            pass
    return {}


def auto_push_enabled() -> bool:
    """自动后台推送默认关闭。只有用户显式授权才允许：
       settings.json 里 {"auto_push": true}，或环境变量 SKILL_MANAGER_AUTO_PUSH=1。"""
    if str(os.environ.get("SKILL_MANAGER_AUTO_PUSH", "")).strip().lower() in ("1", "true", "yes", "on"):
        return True
    return bool(load_settings().get("auto_push") is True)


def _git_dirty_paths():
    """当前工作区有改动的路径集合（相对仓库根，统一用 / 分隔）。

    直接调 subprocess 拿原始字节：git_run 会对输出做 strip，
    而 porcelain 第一行开头恰好是状态空格，strip 后会把路径切错。
    """
    paths = set()
    try:
        r = subprocess.run(["git", "status", "--porcelain=v1", "-z"],
                           cwd=str(central_skills_dir()), capture_output=True,
                           timeout=60, creationflags=_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return paths
    if r.returncode != 0 or not r.stdout:
        return paths
    raw = r.stdout.decode("utf-8", "replace")
    for item in raw.split("\0"):
        if not item:
            continue
        # porcelain v1: "XY path"（XY 两字符 + 一个空格）
        path = item[3:] if len(item) > 3 and item[2] == " " else item[2:].lstrip()
        if path:
            paths.add(path.replace("\\", "/"))
    return paths


def _bg_push():
    if not auto_push_enabled():
        log("auto push 已跳过：默认需要用户明确授权（settings.json auto_push=true）")
        return
    with _push_lock:
        now = time.time()
        if now - _last_push["ts"] < PUSH_INTERVAL:
            return
        rc, out, err = git_run(["push", "origin", "HEAD"], timeout=180)
        if rc == 0:
            _last_push["ts"] = now
            log("auto push ok")
        else:
            log(f"auto push 失败: {(err or out)[:120]}")


def auto_backup(reason="", paths=None):
    """写操作后自动提交（仅提交本次动作改动的路径）。

    - 不提交其他任务未完成的改动：只 add/commit paths 里明确列出的路径；
      paths 为空时不做任何提交（不退回 git add -A）。
    - 默认不推送到远程：只有用户显式授权（auto_push=true）才后台推送。
    任何异常都吞掉，绝不影响主操作。
    """
    try:
        repo = central_skills_dir()
        if not (repo / ".git").is_dir():
            return
        if not paths:
            return
        rels = sorted({str(p).replace("\\", "/").lstrip("/") for p in paths if p})
        if not rels:
            return
        git_run(["add", "--"] + rels)
        msg = f"auto: {reason}" if reason else "auto backup"
        rc, out, err = git_run(["commit", "-m", msg, "--"] + rels)
        if rc != 0:
            return  # 没有改动
        if auto_push_enabled():
            threading.Thread(target=_bg_push, daemon=True).start()
    except Exception:
        pass


# 哪些动作算写操作，成功后要自动备份
WRITE_ACTIONS = {
    "skill_link", "skill_link_agent", "skill_unlink", "skill_mount",
    "skill_adopt", "skill_adopt_agent", "skill_purge_broken",
    "skill_import", "skill_remove", "skill_set_agent", "skill_distribute",
    "agent_cleanup",
    # 挂载策略 / 全局分层（默认 dry-run，写盘需 confirm=true）
    "apply_profile", "sync_global_core", "export_project_config",
}


def act_git_init(payload):
    repo = central_skills_dir()
    remote = (payload.get("remote") or "").strip()
    gd = repo / ".git"
    moved = ""
    if gd.is_dir():
        rc, out, _ = git_run(["rev-parse", "--is-inside-work-tree"])
        if rc != 0 or out != "true":
            # 残缺仓库，挪走而不是删
            ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
            dst = repo / f".git.broken-{ts}"
            try:
                shutil.move(str(gd), str(dst))
                moved = dst.name
            except Exception as e:
                return False, f"残留下 .git 无法移走：{e}"

    rc, out, err = git_run(["init", "-b", "main"])
    if rc != 0:
        return False, f"git init 失败：{err or out}"

    ensure_gitignore(repo)

    git_run(["add", "-A"])
    rc, out, err = git_run(["commit", "-m", f"init: {len(list_central()[0])} 个 skill"])
    if rc != 0 and "nothing to commit" not in (out + err):
        return False, f"首次提交失败：{err or out}"

    msg = ""
    if remote:
        git_run(["remote", "remove", "origin"])
        rc, out, err = git_run(["remote", "add", "origin", remote])
        if rc != 0:
            return False, f"设置远程失败：{err or out}"
        msg = "，已绑定远程仓库"

    log(f"git_init {repo} remote={remote}")
    return True, f"仓库已初始化{msg}{f'，旧 .git 已改名为 {moved}' if moved else ''}"


def act_git_set_remote(payload):
    remote = (payload.get("remote") or "").strip()
    if not remote:
        return False, "仓库地址为空"
    git_run(["remote", "remove", "origin"])
    rc, out, err = git_run(["remote", "add", "origin", remote])
    if rc != 0:
        return False, f"设置失败：{err or out}"
    log(f"git_set_remote {remote}")
    return True, "远程地址已保存"


def act_git_commit(payload):
    msg = (payload.get("message") or "").strip()
    if not msg:
        msg = f"backup: {datetime.datetime.now():%Y-%m-%d %H:%M}"
    git_run(["add", "-A"])
    rc, out, err = git_run(["commit", "-m", msg])
    if rc != 0:
        if "nothing to commit" in (out + err):
            return False, "没有需要提交的改动"
        if "user.name" in (out + err) or "user.email" in (out + err):
            return False, "还没配 git 用户名/邮箱"
        return False, f"提交失败：{err or out}"
    log(f"git_commit {msg}")
    first = out.splitlines()[0] if out else "已提交"
    return True, first


def act_git_push(payload):
    # 推送远程属于外部写操作：必须显式 confirm=true（MCP 工具与 UI 都会先向用户确认）
    if not isinstance(payload, dict) or payload.get("confirm") is not True:
        return False, "推送远程需要用户明确确认（confirm=true）"
    rc, out, err = git_run(["push", "-u", "origin", "HEAD"], timeout=600)
    if rc != 0:
        blob = (err or out)
        if "could not read Username" in blob or "Authentication failed" in blob or "403" in blob:
            return False, "认证失败。Windows 上首次推送会弹出 GitHub 登录窗口，如果没有弹出，请检查凭据管理器"
        if "rejected" in blob or "non-fast-forward" in blob:
            return False, "远程有你本地没有的提交，先点「拉取」再推"
        if "not found" in blob or "does not appear to be a git repository" in blob:
            return False, "找不到远程仓库，检查地址与权限"
        return False, f"推送失败：{blob[:300]}"
    log("git_push ok")
    return True, "已推送到 GitHub"


def act_git_pull(payload):
    rc, out, err = git_run(["pull", "--rebase", "origin", "HEAD"], timeout=600)
    if rc != 0:
        return False, f"拉取失败：{(err or out)[:300]}"
    log("git_pull ok")
    return True, "已拉取远程更新"


def act_git_ignore_broken(payload):
    repo = central_skills_dir()
    moved = []
    for gd in repo.glob(".git.broken-*"):
        try:
            shutil.rmtree(gd, ignore_errors=True)
            moved.append(gd.name)
        except Exception:
            pass
    return (len(moved) > 0), f"清理了 {len(moved)} 个残余 .git 目录" if moved else "没有可清理的残余"


ACTIONS = {
    "skill_link": act_skill_link,
    "skill_link_agent": act_skill_link_agent,
    "skill_unlink": act_skill_unlink,
    "skill_mount": act_skill_mount,
    "skill_adopt": act_skill_adopt,
    "skill_adopt_agent": act_skill_adopt_agent,
    "skill_purge_broken": act_skill_purge_broken,
    "skill_import": act_skill_import,
    "skill_remove": act_skill_remove,
    "skill_set_agent": act_skill_set_agent,
    "skill_distribute": act_skill_distribute,
    "mcp_remove": act_mcp_remove,
    "mcp_dedup": act_mcp_dedup,
    "verify_mcp": act_verify_mcp,
    "restore_backup": act_restore_backup,
    "mcp_sync": act_mcp_sync,
    "set_agents": act_set_agents,
    "agent_add": act_agent_add,
    "agent_remove": act_agent_remove,
    "agent_probe": act_agent_probe,
    "scan_installed": lambda p: (True, json.dumps(scan_installed(), ensure_ascii=False)),
    "agents_reset": act_agents_reset,
    "agent_cleanup": act_agent_cleanup,
    "git_init": act_git_init,
    "git_set_remote": act_git_set_remote,
    "git_commit": act_git_commit,
    "git_push": act_git_push,
    "git_pull": act_git_pull,
    "git_ignore_broken": act_git_ignore_broken,
    "apply_profile": lambda p: __import__("profiles").act_apply_profile(p),
    "sync_global_core": lambda p: __import__("profiles").act_sync_global_core(p),
    "export_project_config": lambda p: __import__("profiles").act_export_project_config(p),
}


# ---------------------------------------------------------------- HTTP

def make_handler():
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import urllib.parse

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _send(self, code, body, ctype="application/json; charset=utf-8"):
            if isinstance(body, (dict, list)):
                body = json.dumps(body, ensure_ascii=False).encode("utf-8")
            elif isinstance(body, str):
                body = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = urllib.parse.urlparse(self.path).path
            if path in ("/", "/index.html"):
                if not UI_FILE.is_file():
                    return self._send(500, "ui/index.html 缺失", "text/plain; charset=utf-8")
                return self._send(200, UI_FILE.read_text(encoding="utf-8"), "text/html; charset=utf-8")
            if path == "/three.min.js":
                fp = UI_FILE.parent / "three.min.js"
                if fp.is_file():
                    return self._send(200, fp.read_bytes(), "application/javascript; charset=utf-8")
                return self._send(404, {"error": "three.min.js 缺失"})
            if path == "/api/state":
                try:
                    return self._send(200, scan())
                except Exception:
                    return self._send(500, {"error": traceback.format_exc()})
            if path.startswith("/docs/"):
                fn = path.split("/")[-1]
                fp = HUB_DIR / "docs" / fn
                try:
                    if fp.is_file() and fp.resolve().parent == (HUB_DIR / "docs").resolve():
                        data = fp.read_bytes()
                        self.send_response(200)
                        self.send_header("Content-Type", "text/markdown; charset=utf-8")
                        self.send_header("Content-Length", str(len(data)))
                        self.end_headers()
                        self.wfile.write(data)
                        return
                except Exception:
                    pass
                return self._send(404, {"error": "not found"})
            if path.startswith("/brand/"):
                # 品牌资产（logo/favicon/动效 SVG），支持子目录，限制在 brand/ 内
                rel = urllib.parse.unquote(path[len("/brand/"):])
                base = (ICONS_DIR.parent / "brand").resolve()
                fp = base / rel
                try:
                    if fp.is_file() and fp.resolve().is_relative_to(base):
                        ctype = {".png": "image/png", ".svg": "image/svg+xml",
                                 ".ico": "image/x-icon"}.get(fp.suffix.lower(), "application/octet-stream")
                        st = fp.stat()
                        etag = f'"br-{int(st.st_mtime)}-{st.st_size}"'
                        if self.headers.get("If-None-Match") == etag:
                            self.send_response(304)
                            self.send_header("ETag", etag)
                            self.send_header("Cache-Control", "no-cache")
                            self.end_headers()
                            return
                        data = fp.read_bytes()
                        self.send_response(200)
                        self.send_header("Content-Type", ctype)
                        self.send_header("Content-Length", str(len(data)))
                        self.send_header("ETag", etag)
                        self.send_header("Cache-Control", "no-cache")
                        self.end_headers()
                        self.wfile.write(data)
                        return
                except Exception:
                    pass
                return self._send(404, {"error": "brand asset not found"})
            if path.startswith("/icons/"):
                fn = path.split("/")[-1]
                fp = ICONS_DIR / fn
                try:
                    if fp.is_file() and fp.resolve().parent == ICONS_DIR.resolve():
                        ctype = {".png": "image/png", ".svg": "image/svg+xml",
                                 ".ico": "image/x-icon", ".jpg": "image/jpeg",
                                 ".jpeg": "image/jpeg"}.get(fp.suffix.lower(), "application/octet-stream")
                        # 图标会随项目更新而变化，用 mtime+size 做 ETag：
                        # 没变就 304（不重复传），变了立刻生效，不会像 max-age 那样卡住旧图
                        st = fp.stat()
                        etag = f'"ic-{int(st.st_mtime)}-{st.st_size}"'
                        if self.headers.get("If-None-Match") == etag:
                            self.send_response(304)
                            self.send_header("ETag", etag)
                            self.send_header("Cache-Control", "no-cache")
                            self.end_headers()
                            return
                        data = fp.read_bytes()
                        self.send_response(200)
                        self.send_header("Content-Type", ctype)
                        self.send_header("Content-Length", str(len(data)))
                        self.send_header("ETag", etag)
                        self.send_header("Cache-Control", "no-cache")
                        self.end_headers()
                        self.wfile.write(data)
                        return
                except Exception:
                    pass
                return self._send(404, {"error": "icon not found"})
            if path == "/api/git":
                try:
                    return self._send(200, git_state())
                except Exception:
                    return self._send(500, {"error": traceback.format_exc()})
            if path == "/api/scan-path":
                qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                target = (qs.get("path") or [""])[0]
                depth = int((qs.get("depth") or ["3"])[0] or 3)
                if not target:
                    return self._send(400, {"error": "缺少 path 参数"})
                try:
                    found, err = scan_skills_under(Path(target), max_depth=depth)
                    if err:
                        return self._send(200, {"ok": False, "error": err})
                    return self._send(200, {"ok": True, "root": target, "found": found,
                                            "total": len(found),
                                            "new": sum(1 for f in found if not f["in_central"])})
                except Exception:
                    return self._send(500, {"ok": False, "error": traceback.format_exc()})
            if path == "/api/git/log":
                try:
                    rc, out, _ = git_run(["log", "-15", "--pretty=%h|%s|%ad", "--date=format:%m-%d %H:%M"])
                    commits = []
                    if rc == 0 and out:
                        for line in out.splitlines():
                            p = line.split("|", 2)
                            if len(p) >= 2:
                                commits.append({"hash": p[0], "msg": p[1], "date": p[2] if len(p) > 2 else ""})
                    return self._send(200, {"commits": commits})
                except Exception:
                    return self._send(500, {"commits": []})
            if path == "/api/health":
                return self._send(200, {"ok": True, "time": now_iso()})
            # ---------- 逻辑层（catalog）只读端点 ----------
            if path == "/api/catalog":
                try:
                    import catalog
                    qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                    view = (qs.get("view") or ["overview"])[0]
                    if view == "categories":
                        return self._send(200, catalog.categories_overview())
                    if view == "skills":
                        return self._send(200, catalog.skill_index(
                            category=(qs.get("category") or [""])[0],
                            tag=(qs.get("tag") or [""])[0],
                            limit=min(200, int((qs.get("limit") or ["200"])[0] or 200)),
                            offset=int((qs.get("offset") or ["0"])[0] or 0),
                            full_desc=True))
                    if view == "detail":
                        nm = (qs.get("name") or [""])[0]
                        m = catalog.skill_meta(nm)
                        if m is None:
                            return self._send(404, {"ok": False, "error": f"没有这个 skill: {nm}"})
                        res = catalog.list_resources(m["name"])
                        m["resources"] = {"dirs": res.get("dirs", []), "files": res.get("files", [])}
                        return self._send(200, {"ok": True, "skill": m})
                    if view == "projects":
                        return self._send(200, catalog.list_projects())
                    if view == "project":
                        return self._send(200, catalog.get_project((qs.get("id") or [""])[0]))
                    if view == "conflicts":
                        return self._send(200, catalog.detect_conflicts())
                    if view == "coverage":
                        return self._send(200, catalog.metadata_coverage())
                    if view == "effect":
                        return self._send(200, catalog.verify_project_effect(
                            (qs.get("id") or [""])[0], agent=(qs.get("agent") or [""])[0]))
                    if view == "backups":
                        return self._send(200, catalog.list_catalog_backups(limit=30))
                    if view == "updates":
                        return self._send(200, catalog.check_updates((qs.get("name") or [""])[0]))
                    if view == "budget":
                        import budget as _budget
                        return self._send(200, _budget.audit(agent=(qs.get("agent") or [""])[0]))
                    if view == "strategies":
                        import mount_strategies as _ms
                        return self._send(200, {"agents": _ms.strategy_matrix()})
                    if view == "verify":
                        r = catalog.verify_catalog_backup((qs.get("id") or [""])[0])
                        return self._send(200 if r.get("ok") else 400, r)
                    return self._send(200, {
                        "revision": catalog.load().get("revision", 0),
                        "categories": catalog.CATEGORIES,
                        "file": str(catalog.CATALOG_FILE),
                    })
                except Exception:
                    return self._send(500, {"ok": False, "error": traceback.format_exc()})
            return self._send(404, {"error": "not found"})

        def do_POST(self):
            path = urllib.parse.urlparse(self.path).path
            n = int(self.headers.get("Content-Length") or 0)
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
            except Exception:
                body = {}
            if path == "/api/catalog-action":
                # 逻辑层写操作：只改 catalog.json，不动任何技能目录
                try:
                    import catalog
                    name = body.get("action")
                    p = body.get("payload") or {}
                    with file_lock("catalog"):
                        if name == "set_skill_metadata":
                            r = catalog.set_skill_meta(
                                p.get("name", ""),
                                categories=p.get("categories"),
                                tags=p.get("tags"),
                                depends_on=p.get("depends_on"),
                                upstream=p.get("upstream"),
                                notes=p.get("notes"))
                        elif name == "set_project_profile":
                            r = catalog.set_project(
                                p.get("project", ""), name=p.get("name") or "",
                                path=p.get("path") or "", skills=p.get("skills"),
                                disabled=p.get("disabled"), recommend=p.get("recommend"),
                                notes=p.get("notes"))
                        elif name == "remove_project_profile":
                            r = catalog.remove_project(p.get("project", ""))
                        elif name == "rollback_catalog":
                            r = catalog.rollback_catalog(p.get("id", ""),
                                                         verify=bool(p.get("verify", True)))
                        elif name == "backfill_metadata":
                            r = catalog.backfill_metadata(dry_run=bool(p.get("dry_run", True)))
                        else:
                            return self._send(400, {"ok": False, "msg": f"未知操作 {name}"})
                    return self._send(200, r if isinstance(r, dict) else {"ok": bool(r)})
                except Exception as e:
                    log(f"CATALOG ACTION FAIL {body.get('action')}: {e}\n{traceback.format_exc()}")
                    return self._send(200, {"ok": False, "msg": f"{type(e).__name__}: {e}"})
            if path == "/api/action":
                name = body.get("action")
                fn = ACTIONS.get(name)
                if not fn:
                    return self._send(400, {"ok": False, "msg": f"未知操作 {name}"})
                try:
                    if name in WRITE_ACTIONS:
                        with file_lock("hub-write"):
                            before = _git_dirty_paths()
                            ok, msg = fn(body.get("payload") or {})
                            if ok:
                                changed = sorted(_git_dirty_paths() - before)
                                auto_backup(msg[:60], paths=changed)
                    else:
                        ok, msg = fn(body.get("payload") or {})
                    return self._send(200, {"ok": ok, "msg": msg})
                except Exception as e:
                    log(f"ACTION FAIL {name}: {e}\n{traceback.format_exc()}")
                    return self._send(200, {"ok": False, "msg": f"{type(e).__name__}: {e}"})
            if path == "/api/scan":
                try:
                    return self._send(200, scan())
                except Exception:
                    return self._send(500, {"error": traceback.format_exc()})
            return self._send(404, {"error": "not found"})

        def log_message(self, fmt, *args):
            pass

    return H, ThreadingHTTPServer


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8899)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--open", action="store_true")
    ap.add_argument("--scan-only", action="store_true", help="打印扫描结果到 stdout 后退出")
    ap.add_argument("--central", default=None,
                    help="中心库路径（默认 ~/.agent-skills/skills）")
    args = ap.parse_args()

    if args.central:
        set_central_dir(args.central)

    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    cleanup_tmp()

    if args.scan_only:
        print(json.dumps(scan(), ensure_ascii=False, indent=2))
        return

    H, Srv = make_handler()
    port = args.port
    for attempt in range(12):
        try:
            srv = Srv((args.host, port), H)
            break
        except OSError:
            port += 1
    else:
        print("端口都被占用，放弃", file=sys.stderr)
        return
    url = f"http://{args.host}:{port}/"
    print(f"Skills Manager 已启动: {url}")
    print(f"  中心库: {central_skills_dir()}")
    print(f"  备份:   {BACKUP_DIR}")
    if args.open:
        import webbrowser
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")


if __name__ == "__main__":
    main()
