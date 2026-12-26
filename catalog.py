#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Skills Manager 逻辑元数据层（catalog）

中心库只管「物理存储 + 链接关系」，这一层管「逻辑视图」：
分类、标签、依赖、上游来源、版本、兼容性、项目技能配置。

设计约束：
- 零第三方依赖，只用标准库。
- 不改中心库任何物理目录，不搬动、不复制 skill。
- 不读写中心库里的 skills-manager.db —— 那是另一个桌面程序的私有库。
- 元数据存 D:\\devtool-hub\\catalog.json，原子写入，可进 git。

渐进式加载（Progressive Disclosure）三层的实现就在这里：
  L1  discover  -> skill_index / search_skills   只给 name + 简短描述 + 分类标签
  L2  load      -> skill_instructions            按需读 SKILL.md 正文
  L3  resources -> list_resources / read_resource 按需读 references/ scripts/ 等
"""
from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import hub

CATALOG_FILE = hub.HUB_DIR / "catalog.json"
CATALOG_VERSION = 1

# Agent Skills 规范对 frontmatter 的硬性要求
SPEC_NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
SPEC_NAME_MAX = 64
SPEC_DESC_MAX = 1024
SPEC_DESC_MIN = 20

# L1 描述裁剪长度：发现阶段只需要判断「要不要用」，不需要全文
L1_DESC_MAX = 200
L2_DEFAULT_CHARS = 8000
L3_DEFAULT_CHARS = 12000

# 这些只是分发渠道/来源类别，不是能定位到具体来源的 upstream.ref
_CHANNEL_REFS = frozenset({"", "marketplace", "skillhub", "local", "unknown"})

RESOURCE_DIRS = ("references", "scripts", "examples", "assets", "templates", "agents")

# ---------------------------------------------------------------- 分类体系

CATEGORIES = {
    "core-orchestration":   {"label": "Core / Orchestration",   "zh": "核心与编排"},
    "software-engineering": {"label": "Software Engineering",   "zh": "软件工程"},
    "architecture":         {"label": "Architecture",           "zh": "架构"},
    "debugging":            {"label": "Debugging",              "zh": "调试排障"},
    "testing":              {"label": "Testing",                "zh": "测试"},
    "security":             {"label": "Security",               "zh": "安全"},
    "scientific-research":  {"label": "Scientific Research",    "zh": "科学研究"},
    "ai-ml":                {"label": "AI / Machine Learning",  "zh": "AI 与机器学习"},
    "computer-vision":      {"label": "Computer Vision",        "zh": "计算机视觉"},
    "mathematics":          {"label": "Mathematics",            "zh": "数学"},
    "frontend":             {"label": "Frontend",               "zh": "前端"},
    "3d-rendering":         {"label": "3D Rendering",           "zh": "三维渲染"},
    "project-specific":     {"label": "Project-Specific",       "zh": "项目专用"},
}

# 自动分类用的关键词，两档：
#   strong —— 命中一个就足以判定（高置信、歧义小）
#   weak   —— 至少命中两个才计入，避免 "安全""测试" 这类通用词误伤
# 结果写进 catalog 时标记 categories_auto=true，人工覆盖后不再改写。
_CATEGORY_KEYWORDS = {
    "core-orchestration": {
        "strong": ["orchestrat", "编排", "multi-agent", "多智能体", "worker dispatch",
                   "协调者", "task dispatch", "orchestration skill"],
        "weak":   ["调度", "worker", "协调", "dispatch", "orca", "并行任务"],
    },
    "software-engineering": {
        "strong": ["全栈", "full-stack", "refactor", "重构", "code review", "代码审查",
                   "代码库", "codebase", "后端开发", "backend development"],
        "weak":   ["编程", "工程", "implement", "开发", "backend", "后端", "api", "sdk"],
    },
    "architecture": {
        "strong": ["architect", "架构设计", "system design", "设计系统", "design system",
                   "ui library", "组件库"],
        "weak":   ["架构", "模块划分", "技术选型"],
    },
    "debugging": {
        "strong": ["debug", "调试", "排障", "troubleshoot", "根因", "root cause",
                   "bug 修复", "故障排查"],
        "weak":   ["bug", "修复", "报错", "异常"],
    },
    "testing": {
        "strong": ["unit test", "单元测试", "tdd", "e2e", "端到端测试", "测试用例",
                   "test suite", "playwright", "self-test", "自检"],
        "weak":   ["test", "测试", "验收", "验证"],
    },
    "security": {
        "strong": ["security", "安全审计", "security audit", "vulnerab", "漏洞",
                   "渗透", "penetration", "威胁建模", "权限闸门"],
        "weak":   ["安全", "audit", "审计", "permission", "权限"],
    },
    "scientific-research": {
        "strong": ["research", "科研", "论文", "paper", "数据集", "dataset",
                   "reproducib", "可复现", "实验设计", "benchmark"],
        "weak":   ["研究", "experiment", "实验", "证据", "evidence"],
    },
    "ai-ml": {
        "strong": ["machine learning", "机器学习", "pytorch", "tensorflow", "深度学习",
                   "deep learning", "模型训练", "大模型", "llm", "神经网络"],
        "weak":   ["模型", "训练", "推理", "agent skill"],
    },
    "computer-vision": {
        "strong": ["computer vision", "计算机视觉", "opencv", "camera calibration",
                   "相机标定", "摄像机标定", "3d reconstruction", "三维重建",
                   "单目", "monocular", "object tracking", "目标追踪"],
        "weak":   ["图像", "image", "视频", "video", "追踪", "tracking", "几何"],
    },
    "mathematics": {
        "strong": ["linear algebra", "线性代数", "calculus", "微积分", "概率论",
                   "空间几何", "projective geometry", "射影几何", "数学公式"],
        "weak":   ["math", "数学", "几何", "geometry", "formula", "公式", "矩阵"],
    },
    "frontend": {
        "strong": ["frontend", "前端", "react", "vue", "next.js", "nextjs", "tailwind",
                   "three.js", "threejs", "webgl", "css 动画", "gsap"],
        "weak":   ["css", "animation", "动效", "ui", "html", "界面", "组件"],
    },
    "3d-rendering": {
        "strong": ["3d printing", "3d 打印", "三维打印", "blender", "meshy", "slicer",
                   "glb", "fbx", "obj", "3d model", "三维模型", "渲染", "render"],
        "weak":   ["3d", "三维", "建模", "print", "打印", "贴图", "网格"],
    },
    "project-specific": {
        "strong": ["project-only", "项目专用", "saot", "offside", "越位", "足球"],
        "weak":   ["比赛", "match", "球场"],
    },
}

# 关键词表判不准的，人工指定。键是中心库目录名。
_CATEGORY_OVERRIDES = {
    "orchestration":          ["core-orchestration"],
    "orca-cli":               ["core-orchestration"],
    "orca-computer-use":      ["core-orchestration"],
    "orca-team-local":        ["core-orchestration"],
    "toolhub":                ["core-orchestration", "software-engineering"],
    "workbuddy-bridge":       ["core-orchestration"],
    "find-skills":            ["core-orchestration"],
    "create-skill":           ["core-orchestration", "ai-ml"],
    "plugin-creator":         ["software-engineering"],
    "delivery-no-pseudoblock": ["software-engineering", "testing"],
    "dev-god":                ["software-engineering", "debugging", "architecture"],
    "senior-developer":       ["software-engineering", "architecture"],
    "modern-web-guidance":    ["frontend", "software-engineering"],
    "nextjs-apple-landing":   ["frontend"],
    "apple-design":           ["frontend", "architecture"],
    "astryx":                 ["frontend", "architecture"],
    "oil-ui":                 ["frontend"],
    "unslop":                 ["frontend"],
    "hallmark":               ["frontend"],
    "claude-design":          ["frontend"],
    "motion-lab":             ["frontend"],
    "rive":                   ["frontend"],
    "gsap-core":              ["frontend"],
    "gsap-timeline":          ["frontend"],
    "gsap-react":             ["frontend"],
    "gsap-frameworks":        ["frontend"],
    "gsap-plugins":           ["frontend"],
    "gsap-performance":       ["frontend"],
    "gsap-scrolltrigger":     ["frontend"],
    "gsap-utils":             ["frontend"],
    "gsap-animation-assistant": ["frontend"],
    "meshy-3d-generation":    ["3d-rendering"],
    "meshy-3d-printing":      ["3d-rendering"],
    "meshy-dcc":              ["3d-rendering"],
    "video-screen-chromakey": ["3d-rendering", "computer-vision"],
    "sensenova-image":        ["ai-ml"],
    "agnes-image":            ["ai-ml"],
    "agnes-video":            ["ai-ml"],
    "ai-music-video-clip-maker": ["ai-ml"],
    "saot-research-preflight": ["scientific-research", "computer-vision", "mathematics",
                                "project-specific"],
    "grill-me":               ["core-orchestration"],
    "computer-operator":      ["software-engineering"],
    "computer-use":           ["software-engineering"],
    "computer-use-windows":   ["software-engineering"],
    "magic-hand-windows":     ["software-engineering"],
    "agent-browser":          ["testing", "frontend"],
    "browser-skill":          ["testing", "frontend"],
    "ego-browser":            ["testing", "frontend"],
    "autoglm-browser-agent":  ["testing", "frontend"],
    "web-access":             ["software-engineering"],
    "agent-reach":            ["software-engineering"],
    "audio-downloader":       ["software-engineering"],
    "av-downloader":          ["software-engineering"],
    "douyin-open-cli":        ["software-engineering"],
    "openmotion":             ["software-engineering"],
    "vm-error-recovery":      ["debugging"],
    "install-skill-dependency": ["debugging", "software-engineering"],
    "qoderwork-guidance":     ["software-engineering"],
    "chrome-extensions":      ["software-engineering", "frontend"],
    "docx":                   ["software-engineering"],
    "pptx":                   ["software-engineering"],
    "xlsx":                   ["software-engineering"],
    "pdf":                    ["software-engineering"],
    "ppt-master":             ["software-engineering"],
    # 2026-12-22 从 workbuddy 收编的逆向工程技能
    "apkseep":                ["security"],
    "client-license-validation-bypass": ["security"],
    "ida-reverse":            ["security"],
    "softseep":               ["security"],  # 逆向领域自己的总控入口，不是通用 Worker 编排器
    "zerox-core":             ["core-orchestration"],
}

# 搜索用的中英同义词扩展。
# 中心库大部分 skill 的 description 是英文，但用户和协调者常按中文提问
# （"三维渲染""越位""浏览器自动化"）。查询词先展开成同义集合再去匹配，
# 否则中文查询会漏掉几乎全部英文描述的技能。
_SYNONYMS = {
    "三维": ["3d", "three-dimensional"],
    "渲染": ["render", "rendering"],
    "建模": ["model", "modeling", "mesh"],
    "打印": ["print", "printing", "slicer"],
    "足球": ["football", "soccer", "match"],
    "越位": ["offside"],
    "标定": ["calibration", "calibrate"],
    "相机": ["camera"],
    "摄像机": ["camera"],
    "重建": ["reconstruction"],
    "单目": ["monocular"],
    "追踪": ["tracking", "tracker"],
    "视觉": ["vision", "visual"],
    "计算机视觉": ["computer vision", "opencv"],
    "浏览器": ["browser", "chromium", "playwright"],
    "自动化": ["automation", "automate"],
    "测试": ["test", "testing", "e2e"],
    "调试": ["debug", "debugging", "troubleshoot"],
    "排障": ["troubleshoot", "debug"],
    "安全": ["security", "audit"],
    "审计": ["audit", "security"],
    "编排": ["orchestration", "orchestrate"],
    "调度": ["dispatch", "scheduling"],
    "协调": ["coordinate", "coordinator"],
    "多智能体": ["multi-agent", "worker"],
    "前端": ["frontend", "front-end", "ui"],
    "后端": ["backend", "back-end"],
    "动画": ["animation", "animate"],
    "动效": ["animation", "motion"],
    "文档": ["document", "docx", "word"],
    "表格": ["spreadsheet", "xlsx", "excel"],
    "幻灯片": ["pptx", "powerpoint", "slide"],
    "演示": ["pptx", "presentation", "slide"],
    "图像": ["image"],
    "图片": ["image", "picture"],
    "视频": ["视频", "video"],
    "生成": ["generate", "generation"],
    "下载": ["download"],
    "音频": ["audio"],
    "音乐": ["music", "audio"],
    "设计": ["design"],
    "架构": ["architecture", "architect"],
    "研究": ["research"],
    "科研": ["research", "scientific"],
    "数据集": ["dataset"],
    "实验": ["experiment"],
    "论文": ["paper"],
    "数学": ["math", "mathematics"],
    "几何": ["geometry", "geometric"],
    "机器学习": ["machine learning", "ml"],
    "深度学习": ["deep learning"],
    "大模型": ["llm"],
    "训练": ["train", "training"],
    "推理": ["inference"],
    "技能": ["skill"],
    "插件": ["plugin", "extension"],
    "扩展": ["extension", "plugin"],
    "版本": ["version"],
    "备份": ["backup"],
    "部署": ["deploy", "deployment"],
    "仓库": ["repository", "repo", "git"],
    "终端": ["terminal", "shell", "cli"],
    "命令行": ["cli", "command line"],
    "截图": ["screenshot"],
    "网页": ["web", "webpage", "html"],
    "搜索": ["search"],
    "抓取": ["scrape", "fetch", "crawl"],
    "电脑": ["computer", "desktop"],
    "桌面": ["desktop", "gui"],
    "操作": ["operate", "operation"],
    "微信": ["wechat"],
    "小程序": ["miniprogram", "mini program"],
    "印刷": ["print"],
    "界面": ["interface", "ui"],
    "组件": ["component"],
    # 三维 / 图形
    "材质": ["material", "materials", "pbr", "texture"],
    "着色器": ["shader", "shaders", "glsl"],
    "场景": ["scene"],
    "光照": ["lighting", "light"],
    "灯光": ["lighting", "light"],
    "纹理": ["texture"],
    "性能": ["performance", "optimization", "profiling"],
    "性能优化": ["performance", "optimization"],
    "物理": ["physics"],
    "粒子": ["particles", "particle"],
    "后处理": ["postprocessing", "post-processing"],
    "交互": ["interaction", "interactive"],
    "无障碍": ["accessibility", "a11y"],
    "网格": ["mesh", "geometry"],
    "渲染器": ["renderer", "render"],
    "三维重建": ["3d reconstruction", "reconstruction", "slam"],
    # 工程 / 科研
    "状态管理": ["state", "state management"],
    "数据库": ["database", "sql"],
    "接口": ["api", "interface"],
    "接口设计": ["api", "interface"],
    "规范": ["spec", "specification", "convention"],
    "重构": ["refactor", "refactoring", "simplif"],
    "代码审查": ["code review", "review"],
    "验证": ["verification", "verify"],
    "需求": ["requirement", "spec"],
    "任务分解": ["planning", "task breakdown", "decomposition"],
    "上下文": ["context"],
    "上下文管理": ["context", "context engineering"],
    "威胁建模": ["threat model", "threat modeling"],
    "供应链": ["supply chain", "dependency"],
    "显存": ["gpu memory", "vram", "memory"],
    "可视化": ["visualization", "plot", "chart"],
    "统计分析": ["statistical", "statistics"],
    "不确定度": ["uncertainty", "error propagation"],
}

# 展开后的词在字段里命中时按原权重打折，避免同义词压过精确匹配
_SYNONYM_WEIGHT = 0.7


def _expand_token(tok: str) -> list[str]:
    """返回 (词, 是否同义词) 列表，原词排第一。"""
    out = [(tok, False)]
    for s in _SYNONYMS.get(tok, []):
        if s and s != tok:
            out.append((s, True))
    return out


_CJK = re.compile(r"[\u4e00-\u9fff]")
# 复合词整体命中时的权重高于二元碎片
_BIGRAM_WEIGHT = 0.8


def _split_query(query: str) -> tuple[list[str], list[str]]:
    """把查询拆成 (整词列表, 自动生成的二元碎片列表)。

    整词即使只有两个汉字（如「材质」「标定」）也按整词处理，享有同义词展开；
    只有从更长中文串里切出来的二元碎片才降权为补充召回。
    """
    q = (query or "").strip().lower()
    if not q:
        return [], []
    primary: list[str] = []
    bigrams: list[str] = []
    for part in re.split(r"[\s,，、;；]+", q):
        if not part:
            continue
        if part not in primary:
            primary.append(part)
        for run in re.findall(r"[\u4e00-\u9fff]{2,}", part):
            for i in range(len(run) - 1):
                bg = run[i:i + 2]
                if bg != part and bg not in primary and bg not in bigrams:
                    bigrams.append(bg)
    return primary, bigrams


def _tokenize(query: str) -> list[str]:
    """切查询词（整词 + 二元碎片，去重）。"""
    primary, bigrams = _split_query(query)
    out: list[str] = []
    for t in primary + bigrams:
        if t not in out:
            out.append(t)
    return out


def _is_bigram(tok: str) -> bool:
    return len(tok) == 2 and bool(_CJK.match(tok[0])) and bool(_CJK.match(tok[1]))


# 项目推荐用的信号：文件名/依赖关键字 -> 分类
_PROJECT_SIGNALS = {
    "package.json":   {"react": "frontend", "next": "frontend", "vue": "frontend", "three": "frontend",
                       "typescript": "software-engineering", "jest": "testing", "vitest": "testing",
                       "playwright": "testing", "express": "software-engineering", "gsap": "frontend"},
    "requirements.txt": {"torch": "ai-ml", "tensorflow": "ai-ml", "opencv": "computer-vision",
                         "numpy": "mathematics", "scipy": "mathematics", "pytest": "testing"},
    "pyproject.toml": {"torch": "ai-ml", "opencv": "computer-vision", "numpy": "mathematics", "pytest": "testing"},
}


# ---------------------------------------------------------------- 存储

CATALOG_BACKUP_DIR = hub.HUB_DIR / "backup" / "catalog"
CATALOG_HISTORY_FILE = CATALOG_BACKUP_DIR / "history.json"
CATALOG_BACKUP_KEEP = 60


class CatalogConflict(RuntimeError):
    """catalog.json 被其他进程改过（revision 不匹配），本次写入已中止。"""


def _now() -> str:
    import datetime
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _read_disk_revision() -> int:
    if not CATALOG_FILE.is_file():
        return 0
    try:
        d = json.loads(CATALOG_FILE.read_text(encoding="utf-8-sig"))
        return int(d.get("revision", 0)) if isinstance(d, dict) else 0
    except (OSError, json.JSONDecodeError, ValueError, TypeError):
        return 0


def _empty() -> dict:
    return {"version": CATALOG_VERSION, "revision": 0, "skills": {}, "projects": {}}


def load() -> dict:
    if not CATALOG_FILE.is_file():
        return _empty()
    try:
        data = json.loads(CATALOG_FILE.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return _empty()
    if not isinstance(data, dict):
        return _empty()
    data.setdefault("version", CATALOG_VERSION)
    data.setdefault("revision", 0)
    data.setdefault("skills", {})
    data.setdefault("projects", {})
    return data


def _history() -> list:
    if not CATALOG_HISTORY_FILE.is_file():
        return []
    try:
        d = json.loads(CATALOG_HISTORY_FILE.read_text(encoding="utf-8-sig"))
        return d if isinstance(d, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def _write_history(items: list) -> None:
    CATALOG_BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    tmp = CATALOG_HISTORY_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(items[-CATALOG_BACKUP_KEEP:], ensure_ascii=False, indent=2),
                   encoding="utf-8")
    os.replace(tmp, CATALOG_HISTORY_FILE)


def _snapshot(reason: str, rev: int) -> str | None:
    """把当前 catalog.json 存一份带 sha256 的快照到独立备份目录。返回快照 id。"""
    if not CATALOG_FILE.is_file():
        return None
    try:
        raw = CATALOG_FILE.read_bytes()
    except OSError:
        return None
    CATALOG_BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    ts = _now().replace(" ", "_").replace(":", "")
    bid = f"r{rev:04d}-{ts}"
    n = 1
    while (CATALOG_BACKUP_DIR / f"{bid}.json").exists():
        n += 1
        bid = f"r{rev:04d}-{ts}-{n}"
    (CATALOG_BACKUP_DIR / f"{bid}.json").write_bytes(raw)
    items = _history()
    items.append({
        "id": bid, "time": _now(), "revision": rev, "reason": reason,
        "sha256": _sha256_bytes(raw), "bytes": len(raw), "file": f"{bid}.json",
    })
    _write_history(items)
    # 清理超出保留数的旧快照
    for old in items[:-CATALOG_BACKUP_KEEP]:
        try:
            p = CATALOG_BACKUP_DIR / old.get("file", "")
            if p.is_file():
                p.unlink()
        except OSError:
            pass
    return bid


def save(data: dict, expected_revision: int | None = None) -> None:
    """原子写入 + 并发冲突检测 + 写前独立备份。

    - 用跨进程文件锁串行化读-改-写；
    - 期望 revision（默认取 data["revision"]）与磁盘不一致时抛 CatalogConflict，不覆盖别人的修改；
    - 覆盖前把旧版本快照到 backup/catalog/ 并记录 sha256。
    """
    with hub.file_lock("catalog"):
        disk_rev = _read_disk_revision() if CATALOG_FILE.is_file() else 0
        expected = data.get("revision", 0) if expected_revision is None else expected_revision
        if expected != disk_rev:
            raise CatalogConflict(
                f"catalog.json 已被其他进程修改（期望 revision={expected}，磁盘为 {disk_rev}），"
                "请重新加载后再试")
        if CATALOG_FILE.is_file():
            _snapshot("save", disk_rev)
        data["version"] = CATALOG_VERSION
        data["revision"] = disk_rev + 1
        data["updated"] = _now()
        CATALOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = CATALOG_FILE.with_suffix(".json.tmp")
        payload = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True)
        tmp.write_text(payload, encoding="utf-8")
        os.replace(tmp, CATALOG_FILE)


# ---------------------------------------------------------------- 备份与回滚

def list_catalog_backups(limit: int = 20) -> dict:
    items = _history()
    out = []
    for it in reversed(items[-max(1, int(limit)):]):
        p = CATALOG_BACKUP_DIR / it.get("file", "")
        out.append({**it, "exists": p.is_file()})
    return {"revision": _read_disk_revision(), "count": len(items),
            "backups": out, "dir": str(CATALOG_BACKUP_DIR)}


def verify_catalog_backup(bid: str) -> dict:
    """重算快照文件的 sha256，与记录值比对。"""
    it = next((x for x in _history() if x.get("id") == bid), None)
    if it is None:
        return {"ok": False, "error": f"没有这个备份: {bid}"}
    p = CATALOG_BACKUP_DIR / it.get("file", "")
    if not p.is_file():
        return {"ok": False, "error": f"备份文件不存在: {p}", "id": bid}
    actual = _sha256_bytes(p.read_bytes())
    ok = actual == it.get("sha256")
    return {"ok": ok, "id": bid, "expected": it.get("sha256"), "actual": actual,
            "revision": it.get("revision"), "time": it.get("time")}


def rollback_catalog(bid: str, verify: bool = True) -> dict:
    """把 catalog.json 回滚到某个快照。先校验 sha256，再恢复；恢复前再快照当前版本。"""
    with hub.file_lock("catalog"):
        it = next((x for x in _history() if x.get("id") == bid), None)
        if it is None:
            return {"ok": False, "error": f"没有这个备份: {bid}"}
        p = CATALOG_BACKUP_DIR / it.get("file", "")
        if not p.is_file():
            return {"ok": False, "error": f"备份文件不存在: {p}"}
        raw = p.read_bytes()
        if verify:
            actual = _sha256_bytes(raw)
            if actual != it.get("sha256"):
                return {"ok": False, "error": "备份文件校验失败（sha256 不一致），拒绝回滚",
                        "expected": it.get("sha256"), "actual": actual}
        try:
            restored = json.loads(raw.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            return {"ok": False, "error": f"备份内容不是合法 JSON: {e}"}
        if not isinstance(restored, dict):
            return {"ok": False, "error": "备份内容不是 JSON 对象"}
        disk_rev = _read_disk_revision() if CATALOG_FILE.is_file() else 0
        if CATALOG_FILE.is_file():
            _snapshot("pre-rollback", disk_rev)
        restored["version"] = CATALOG_VERSION
        restored["revision"] = disk_rev + 1
        restored["updated"] = _now()
        payload = json.dumps(restored, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8")
        tmp = CATALOG_FILE.with_suffix(".json.tmp")
        tmp.write_bytes(payload)
        os.replace(tmp, CATALOG_FILE)
        return {"ok": True, "rolled_back_to": bid, "new_revision": disk_rev + 1,
                "sha256": _sha256_bytes(payload),
                "skills": len(restored.get("skills") or {}),
                "projects": len(restored.get("projects") or {})}


def _entry(name: str, data: dict | None = None) -> dict:
    """取某个 skill 的 catalog 条目，不存在则建一个空的（不落盘）。"""
    data = data if data is not None else load()
    return data["skills"].setdefault(name, {})


# ---------------------------------------------------------------- frontmatter

def _scalar(v: str) -> str:
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        return v[1:-1]
    # 未加引号时，' #' 之后是行内注释
    cut = v.find(" #")
    if cut > 0:
        v = v[:cut].rstrip()
    return v


def _split_inline_list(inner: str) -> list[str]:
    out, buf, quote = [], "", ""
    for ch in inner:
        if quote:
            if ch == quote:
                quote = ""
            else:
                buf += ch
            continue
        if ch in "\"'":
            quote = ch
            continue
        if ch == ",":
            out.append(buf)
            buf = ""
            continue
        buf += ch
    if buf.strip():
        out.append(buf)
    return [_scalar(x) for x in out if _scalar(x)]


_RE_YAML_KEY = re.compile(r"^[A-Za-z_][\w.-]*\s*:")


def _indent_of(line: str) -> int:
    return len(line) - len(line.lstrip())


def _parse_yaml_block(lines: list[str], indent: int = 0) -> dict:
    """YAML 子集解析：够用即可，不追求完整实现。

    支持：key: value / 引号 / 行内注释 / [a, b] 行内列表 /
          key: 换行后 - item 列表 / key: 换行后缩进子块 / > 和 | 块标量。
    """
    out: dict = {}
    i = 0
    while i < len(lines):
        raw = lines[i]
        if not raw.strip() or raw.lstrip().startswith("#"):
            i += 1
            continue
        cur = _indent_of(raw)
        if cur < indent:
            break
        body = raw.lstrip()
        if body.startswith("- "):
            i += 1
            continue
        if ":" not in body:
            i += 1
            continue
        key, _, val = body.partition(":")
        key = _scalar(key)
        val = val.strip()

        # 块标量：description: > 或 |
        if val in (">", "|", ">-", "|-", ">+", "|+"):
            buf: list[str] = []
            j = i + 1
            while j < len(lines):
                nxt = lines[j]
                if not nxt.strip():
                    if buf:
                        buf.append("")
                    j += 1
                    continue
                if _indent_of(nxt) <= cur:
                    break
                buf.append(nxt.strip())
                j += 1
            joiner = " " if val[0] == ">" else "\n"
            out[key] = joiner.join(x for x in buf if x).strip()
            i = j
            continue

        # 空值：下面可能是列表，也可能是缩进子块
        if not val:
            j = i + 1
            sub: list[str] = []
            while j < len(lines):
                nxt = lines[j]
                if not nxt.strip():
                    j += 1
                    continue
                if _indent_of(nxt) <= cur:
                    break
                sub.append(nxt)
                j += 1
            if sub and sub[0].lstrip().startswith("- "):
                items: list[str] = []
                for s in sub:
                    t = s.lstrip()
                    if t.startswith("- "):
                        items.append(_scalar(t[2:]))
                    elif items:
                        items[-1] = f"{items[-1]} {_scalar(t)}".strip()
                out[key] = [x for x in items if x]
            elif sub:
                # 缩进块：可能是嵌套映射，也可能是跨行的纯文本标量（如 description: 换行后写正文）
                if any(_RE_YAML_KEY.match(s.lstrip()) for s in sub):
                    out[key] = _parse_yaml_block(sub, indent=cur + 1)
                else:
                    out[key] = " ".join(s.strip() for s in sub if s.strip())
            else:
                out[key] = ""
            i = j
            continue

        if val.startswith("[") and val.endswith("]"):
            out[key] = _split_inline_list(val[1:-1])
            i += 1
            continue

        out[key] = _scalar(val)
        i += 1
        # 跨行纯文本值：后续缩进行若不是列表/映射，按 YAML 规则算同一标量的续行
        if isinstance(out[key], str):
            cont: list[str] = []
            while i < len(lines):
                nxt = lines[i]
                if not nxt.strip() or _indent_of(nxt) <= cur:
                    break
                t = nxt.strip()
                if t.startswith("- ") or _RE_YAML_KEY.match(t):
                    break
                cont.append(t)
                i += 1
            if cont:
                out[key] = (out[key] + " " + " ".join(cont)).strip()
    return out


def parse_frontmatter(text: str) -> tuple[dict, str]:
    """返回 (frontmatter 字典, 正文)。没有 frontmatter 时返回 ({}, 全文)。"""
    if text.startswith("\ufeff"):
        text = text[1:]
    lines = text.splitlines()
    i = 0
    while i < len(lines) and not lines[i].strip():
        i += 1
    if i >= len(lines) or lines[i].strip() != "---":
        return {}, text
    start = i + 1
    end = None
    for j in range(start, len(lines)):
        s = lines[j].strip()
        if s in ("---", "..."):
            end = j
            break
    if end is None:
        return {}, text
    fm = _parse_yaml_block(lines[start:end])
    body = "\n".join(lines[end + 1:])
    return fm, body


def _as_list(v) -> list[str]:
    if v is None or v == "":
        return []
    if isinstance(v, list):
        return [str(x).strip() for x in v if str(x).strip()]
    if isinstance(v, str):
        return [x.strip() for x in re.split(r"[,;，；]", v) if x.strip()]
    return [str(v)]


def _read_text(p: Path) -> str:
    raw = p.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "gbk", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


# ---------------------------------------------------------------- 目录索引缓存
# 每次搜索都要对 65 个技能做 skill_dir()（含 realpath）和 find_skill_md()（iterdir），
# profile 显示目录索引占了大头。按中心库目录 mtime 缓存，目录变动即失效。
_dir_index_cache: dict[str, tuple[float, dict]] = {}


def _dir_index() -> dict:
    """{目录名: SKILL.md 路径}，按中心库 mtime 缓存。"""
    root = hub.central_skills_dir()
    try:
        st = root.stat()
        key = str(root)
    except OSError:
        return {}
    hit = _dir_index_cache.get(key)
    if hit and hit[0] == st.st_mtime:
        return hit[1]
    idx: dict[str, Path] = {}
    try:
        for e in root.iterdir():
            if not e.is_dir() or e.name.startswith("."):
                continue
            md = hub.find_skill_md(e)
            if md is not None:
                idx[e.name] = md
    except OSError:
        return {}
    _dir_index_cache[key] = (st.st_mtime, idx)
    return idx


def skill_dir(name: str) -> Path | None:
    """按目录名定位 skill；大小写不敏感匹配 SKILL.md 所在目录。"""
    idx = _dir_index()
    if name in idx:
        return idx[name].parent
    low = name.lower()
    for nm, md in idx.items():
        if nm.lower() == low:
            return md.parent
    return None


def all_skill_names() -> list[str]:
    return sorted(_dir_index().keys())


# ---------------------------------------------------------------- 元数据合并

def _skillhub_meta(d: Path) -> dict:
    for fn in ("_skillhub_meta.json", "_meta.json"):
        f = d / fn
        if f.is_file():
            try:
                m = json.loads(_read_text(f))
                if isinstance(m, dict):
                    return m
            except (OSError, json.JSONDecodeError):
                continue
    return {}


# frontmatter 解析缓存：(路径, mtime, size) -> (fm, body)
_fm_cache: dict[str, tuple[float, int, dict, str]] = {}


def _frontmatter_cached(md: Path) -> tuple[dict, str]:
    try:
        st = md.stat()
    except OSError:
        return {}, ""
    key = str(md)
    hit = _fm_cache.get(key)
    if hit and hit[0] == st.st_mtime and hit[1] == st.st_size:
        return hit[2], hit[3]
    try:
        fm, body = parse_frontmatter(_read_text(md))
    except OSError:
        fm, body = {}, ""
    _fm_cache[key] = (st.st_mtime, st.st_size, fm, body)
    return fm, body


def skill_meta(name: str, data: dict | None = None) -> dict | None:
    """合并三处来源：SKILL.md frontmatter + 目录内 meta 文件 + catalog 覆盖项。"""
    d = skill_dir(name)
    if d is None:
        return None
    data = data if data is not None else load()
    cat = data["skills"].get(d.name, {})

    md = hub.find_skill_md(d)
    fm: dict = {}
    body = ""
    if md is not None:
        fm, body = _frontmatter_cached(md)
    nested = fm.get("metadata") if isinstance(fm.get("metadata"), dict) else {}
    side = _skillhub_meta(d)

    def pick(*vals):
        for v in vals:
            if v not in (None, "", [], {}):
                return v
        return None

    desc = pick(fm.get("description"), fm.get("description_zh"),
                fm.get("description_en"), fm.get("summary")) or ""
    desc = str(desc).strip()

    version = pick(fm.get("version"), nested.get("version"), side.get("version"), cat.get("version"))
    tags = _as_list(pick(fm.get("tags"), nested.get("tags"), side.get("tags"))) or _as_list(cat.get("tags"))
    cats = _as_list(cat.get("categories"))

    # upstream.ref 必须是「能定位到具体来源」的值。
    # side["source"] 只是分发渠道（skillhub / marketplace），几十个技能都相同，
    # 拿它当 ref 会让去重把所有同渠道技能误报成一组；catalog 里历史遗留的
    # 渠道名（ref == marketplace/skillhub）同样不算具体来源，按未知处理。
    upstream = cat.get("upstream")
    channel_hint = ""
    if isinstance(upstream, dict):
        _ref = str(upstream.get("ref") or "").strip()
        _specific = any(str(upstream.get(k) or "").strip() for k in ("repo", "commit", "path"))
        if _ref.lower() in _CHANNEL_REFS and not _specific:
            channel_hint = _ref or str(upstream.get("type") or "")
            upstream = None
    if not upstream:
        # 来源字段可能写在顶层（github/homepage），也可能写在 metadata 里
        # （homepage / official_repository / repository）——都是技能自己声明的，可核实。
        ref = pick(fm.get("github"), fm.get("homepage"),
                   nested.get("homepage"), nested.get("official_repository"),
                   nested.get("repository"), side.get("canonicalName"))
        channel = side.get("source") or side.get("namespace") or channel_hint
        if ref:
            ref_s = str(ref)
            kind = str(side.get("source") or "").strip()
            if kind.lower() in _CHANNEL_REFS:
                low = ref_s.lower()
                kind = "git" if ("github.com/" in low or "gitlab.com/" in low) else "homepage"
            upstream = {"type": kind, "ref": ref_s}
        elif channel:
            upstream = {"type": str(side.get("source") or "unknown"), "ref": "",
                        "channel": str(channel)}

    return {
        "name": d.name,
        "path": str(d),
        "title": pick(fm.get("displayName"), fm.get("display_name"), fm.get("name")) or d.name,
        "description": desc,
        "summary": pick(fm.get("summary"), nested.get("summary")),
        "version": str(version) if version else None,
        "license": pick(fm.get("license"), nested.get("license"), side.get("license"), cat.get("license")),
        "license_verified": bool(cat.get("license")),
        "tags": tags,
        "categories": cats,
        "categories_auto": bool(cat.get("categories_auto")),
        "scope": pick(nested.get("scope"), fm.get("scope"), cat.get("scope")),
        "compatibility": pick(fm.get("compatibility"), nested.get("compatibility"), cat.get("compatibility")),
        "allowed_tools": _as_list(pick(fm.get("allowed-tools"), fm.get("allowed_tools"))),
        "depends_on": _as_list(cat.get("depends_on")),
        "upstream": upstream,
        "notes": cat.get("notes") or "",
        "frontmatter_keys": sorted(fm.keys()),
        "has_frontmatter": bool(fm),
        "body_chars": len(body),
        "skill_md_bytes": md.stat().st_size if md is not None else 0,
        # 各字段的来源，批量补全和审计时用。查不到就写 unknown，不猜。
        "sources": {
            "version": ("frontmatter" if fm.get("version") else
                        "metadata" if nested.get("version") else
                        "sidecar" if side.get("version") else "unknown"),
            "license": ("frontmatter" if fm.get("license") else
                        "metadata" if nested.get("license") else
                        "sidecar" if side.get("license") else
                        "catalog" if cat.get("license") else "unknown"),
            "upstream": ("catalog" if (isinstance(cat.get("upstream"), dict)
                                       and str((cat.get("upstream") or {}).get("ref") or "").strip().lower() not in _CHANNEL_REFS) else
                         "frontmatter" if (fm.get("github") or fm.get("homepage")) else
                         "metadata" if (nested.get("homepage") or nested.get("official_repository")
                                        or nested.get("repository")) else
                         "sidecar" if side.get("canonicalName") else
                         "channel" if (side.get("source") or side.get("namespace")) else "unknown"),
            "tags": ("frontmatter" if fm.get("tags") else
                     "metadata" if nested.get("tags") else
                     "sidecar" if side.get("tags") else
                     "catalog" if cat.get("tags") else "unknown"),
            "depends_on": "catalog" if cat.get("depends_on") else "unknown",
        },
    }


def _index_row(m: dict, full_desc: bool = False) -> dict:
    """L1 行：只保留发现阶段需要的字段，描述裁剪。"""
    desc = m["description"]
    if not full_desc and len(desc) > L1_DESC_MAX:
        desc = desc[:L1_DESC_MAX].rstrip() + "…"
    row = {"name": m["name"], "description": desc}
    if m["categories"]:
        row["categories"] = m["categories"]
    if m["tags"]:
        row["tags"] = m["tags"][:8]
    if m["version"]:
        row["version"] = m["version"]
    if m["scope"] and m["scope"] != "global":
        row["scope"] = m["scope"]
    return row


# ---------------------------------------------------------------- L1 发现

def skill_index(category: str = "", tag: str = "", limit: int = 20, offset: int = 0,
                full_desc: bool = False) -> dict:
    """L1：技能发现。默认分页，一次最多 20 条，不含 SKILL.md 正文。"""
    data = load()
    rows, total = [], 0
    cat_q, tag_q = (category or "").strip().lower(), (tag or "").strip().lower()
    for nm in all_skill_names():
        m = skill_meta(nm, data)
        if m is None:
            continue
        if cat_q and cat_q not in [c.lower() for c in m["categories"]]:
            continue
        if tag_q and tag_q not in [t.lower() for t in m["tags"]]:
            continue
        total += 1
        if total <= offset:
            continue
        if len(rows) < max(1, limit):
            rows.append(_index_row(m, full_desc))
    return {"total": total, "offset": offset, "limit": limit, "count": len(rows),
            "skills": rows,
            "next_offset": offset + len(rows) if offset + len(rows) < total else None}


def _field_score(word: str, fields: dict[str, str]) -> float:
    """一个词在各个字段里的最高得分。"""
    s = 0.0
    if word in fields["name"]:
        s = max(s, 3.0)
    if word in fields["title"]:
        s = max(s, 2.5)
    if word in fields["tags"]:
        s = max(s, 2.0)
    if word in fields["cats"]:
        s = max(s, 2.0)
    if word in fields["desc"]:
        s = max(s, 1.0)
    # 正文只做补充召回：权重最低，且只扫前段，避免长正文把无关技能顶上来
    if word in fields["body"]:
        s = max(s, _BODY_WEIGHT)
    return s


# 正文索引：很多 skill 的 frontmatter 是英文，正文却是中文
# （如 saot-research-preflight 的「标定」「单目」只出现在正文）。
# 只取正文前段做索引，兼顾召回和噪声。
_BODY_INDEX_CHARS = 4000
_BODY_WEIGHT = 0.6

# (path, mtime, size) -> 正文小写片段。搜索是只读操作，缓存安全。
_body_cache: dict[str, tuple[float, int, str]] = {}


def _body_snippet(d: Path) -> str:
    md = hub.find_skill_md(d)
    if md is None:
        return ""
    try:
        st = md.stat()
    except OSError:
        return ""
    key = str(md)
    hit = _body_cache.get(key)
    if hit and hit[0] == st.st_mtime and hit[1] == st.st_size:
        return hit[2]
    try:
        _, body = parse_frontmatter(_read_text(md))
    except OSError:
        return ""
    snip = body[:_BODY_INDEX_CHARS].lower()
    _body_cache[key] = (st.st_mtime, st.st_size, snip)
    return snip


def search_skills(query: str, category: str = "", limit: int = 10, offset: int = 0) -> dict:
    """L1 搜索。

    权重：name > 标题/标签/分类 > 描述 > 正文片段。
    - 中文查询经同义词表展开，命中英文描述；
    - 复合中文词再按二元切分补充召回；
    - 正文前段参与索引，覆盖「描述英文、正文中文」的技能；
    - 多词查询只命中一部分时降权，避免无关技能排第一。
    """
    q = (query or "").strip().lower()
    if not q:
        return {"error": "query 不能为空", "total": 0, "skills": []}
    primary, bigrams = _split_query(q)
    data = load()
    cat_q = (category or "").strip().lower()
    scored = []
    for nm in all_skill_names():
        m = skill_meta(nm, data)
        if m is None:
            continue
        if cat_q and cat_q not in [c.lower() for c in m["categories"]]:
            continue
        fields = {
            "name": m["name"].lower(),
            "title": str(m["title"] or "").lower(),
            "tags": " ".join(m["tags"]).lower(),
            "cats": " ".join(m["categories"]).lower(),
            "desc": (m["description"] + " " + str(m["summary"] or "")).lower(),
            "body": _body_snippet(Path(m["path"])),
        }
        score, matched = 0.0, 0
        for t in primary:
            best = 0.0
            for word, is_syn in _expand_token(t):
                s = _field_score(word, fields)
                if is_syn:
                    s *= _SYNONYM_WEIGHT
                best = max(best, s)
            if best > 0:
                matched += 1
                score += best
        # 二元碎片只做补充召回：按覆盖率计分，覆盖得越全分越高，
        # 这样「单目三维重建」里覆盖更多的技能会排在只蹭到一个碎片的前面。
        if bigrams:
            hits = sum(1 for b in bigrams if _field_score(b, fields) > 0)
            if hits:
                coverage = hits / len(bigrams)
                score += coverage * _BIGRAM_WEIGHT * len(bigrams) * 0.5
                if not matched:
                    matched = 1
        if q in fields["name"]:
            score += 2.0
        if len(primary) > 1:
            score *= 1.0 if matched >= len(primary) else 0.4
            if matched >= len(primary):
                score += matched * 1.0
        if score <= 0:
            continue
        scored.append((score, m))
    scored.sort(key=lambda x: (-x[0], x[1]["name"]))
    total = len(scored)
    page = scored[offset:offset + max(1, limit)]
    return {"query": query, "total": total, "offset": offset, "limit": limit,
            "count": len(page),
            "skills": [dict(_index_row(m), score=round(s, 1)) for s, m in page],
            "next_offset": offset + len(page) if offset + len(page) < total else None}


def categories_overview() -> dict:
    data = load()
    buckets: dict[str, list[str]] = {k: [] for k in CATEGORIES}
    untagged = []
    for nm in all_skill_names():
        m = skill_meta(nm, data)
        if m is None:
            continue
        if not m["categories"]:
            untagged.append(nm)
            continue
        for c in m["categories"]:
            buckets.setdefault(c, []).append(nm)
    return {
        "categories": [{"id": k, "label": v["label"], "zh": v["zh"],
                        "count": len(buckets.get(k, [])), "skills": buckets.get(k, [])}
                       for k, v in CATEGORIES.items()],
        "unknown_categories": sorted(k for k in buckets if k not in CATEGORIES),
        "uncategorized": untagged,
        "total_skills": sum(1 for _ in all_skill_names()),
    }


# ---------------------------------------------------------------- L2 指令

def skill_instructions(name: str, max_chars: int = L2_DEFAULT_CHARS, offset: int = 0) -> dict:
    """L2：读 SKILL.md 正文（去掉 frontmatter）。超长时截断并给出续读偏移。"""
    d = skill_dir(name)
    if d is None:
        return {"ok": False, "error": f"中心库没有这个 skill: {name}"}
    md = hub.find_skill_md(d)
    if md is None:
        return {"ok": False, "error": f"{name} 没有 SKILL.md"}
    fm, body = parse_frontmatter(_read_text(md))
    total = len(body)
    max_chars = max(500, int(max_chars))
    chunk = body[offset:offset + max_chars]
    truncated = offset + len(chunk) < total
    return {
        "ok": True, "name": d.name, "file": md.name,
        "frontmatter": {k: fm.get(k) for k in ("name", "description", "version", "license",
                                               "compatibility", "allowed-tools") if k in fm},
        "body_chars": total, "offset": offset, "returned_chars": len(chunk),
        "truncated": truncated,
        "next_offset": offset + len(chunk) if truncated else None,
        "instructions": chunk,
    }


# ---------------------------------------------------------------- L3 资源

def list_resources(name: str) -> dict:
    """L3 索引：只列资源和大小，不读内容。"""
    d = skill_dir(name)
    if d is None:
        return {"ok": False, "error": f"中心库没有这个 skill: {name}"}
    items, dirs = [], []
    for e in sorted(d.iterdir()):
        if e.name.startswith(".") or e.name in ("__pycache__", "node_modules"):
            continue
        if e.is_dir():
            n = sum(1 for f in e.rglob("*") if f.is_file())
            if n:
                dirs.append({"dir": e.name, "files": n})
            continue
        if e.name.lower() == "skill.md":
            continue
        try:
            items.append({"path": e.name, "bytes": e.stat().st_size})
        except OSError:
            continue
    md = hub.find_skill_md(d)
    return {"ok": True, "name": d.name,
            "skill_md": {"path": md.name, "bytes": md.stat().st_size} if md else None,
            "dirs": dirs, "files": items}


def read_resource(name: str, relpath: str, max_chars: int = L3_DEFAULT_CHARS,
                  offset: int = 0) -> dict:
    """L3：按需读一个资源文件。路径必须落在 skill 目录内。"""
    d = skill_dir(name)
    if d is None:
        return {"ok": False, "error": f"中心库没有这个 skill: {name}"}
    if not relpath:
        return {"ok": False, "error": "relpath 不能为空"}
    root = d.resolve()
    try:
        target = (d / relpath).resolve()
        target.relative_to(root)
    except (ValueError, OSError):
        return {"ok": False, "error": "路径越界：只能读该 skill 目录内的文件"}
    if not target.is_file():
        return {"ok": False, "error": f"文件不存在: {relpath}"}
    try:
        text = _read_text(target)
    except OSError as e:
        return {"ok": False, "error": f"读取失败: {e}"}
    total = len(text)
    max_chars = max(500, int(max_chars))
    chunk = text[offset:offset + max_chars]
    truncated = offset + len(chunk) < total
    return {"ok": True, "name": d.name, "path": relpath, "chars": total,
            "offset": offset, "returned_chars": len(chunk), "truncated": truncated,
            "next_offset": offset + len(chunk) if truncated else None,
            "content": chunk}


# ---------------------------------------------------------------- 校验

_MD_LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")


def validate_skill(name: str) -> dict:
    """按 Agent Skills 规范校验一个 skill。返回 errors / warnings / info。"""
    d = skill_dir(name)
    if d is None:
        return {"ok": False, "name": name, "errors": [f"中心库没有这个 skill: {name}"]}
    errors, warns, info = [], [], []
    md = hub.find_skill_md(d)
    if md is None:
        return {"ok": False, "name": d.name, "errors": ["缺少 SKILL.md"]}

    try:
        raw = md.read_bytes()
    except OSError as e:
        return {"ok": False, "name": d.name, "errors": [f"SKILL.md 读取失败: {e}"]}
    has_bom = raw.startswith(b"\xef\xbb\xbf")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            text = _read_text(md)
        except OSError as e:
            return {"ok": False, "name": d.name, "errors": [f"SKILL.md 读取失败: {e}"]}
    if has_bom:
        warns.append("SKILL.md 带 UTF-8 BOM（\\ufeff）：部分加载器会把 frontmatter 开头解析坏，建议去掉 BOM")
    fm, body = parse_frontmatter(text)

    if not fm:
        errors.append("SKILL.md 缺少 frontmatter（开头应为 --- 包裹的键值区）")
    else:
        if not fm.get("name"):
            errors.append("frontmatter 缺 name")
        else:
            nm = str(fm["name"])
            if nm != d.name:
                warns.append(f"frontmatter name「{nm}」与目录名「{d.name}」不一致，"
                             "发现阶段会按目录名索引")
            if not SPEC_NAME_RE.match(nm):
                warns.append("name 不符合规范格式（只允许小写字母、数字和连字符）")
            if len(nm) > SPEC_NAME_MAX:
                warns.append(f"name 超过 {SPEC_NAME_MAX} 字符")
        desc = str(fm.get("description") or "").strip()
        if not desc:
            errors.append("frontmatter 缺 description")
        else:
            if len(desc) < SPEC_DESC_MIN:
                warns.append(f"description 仅 {len(desc)} 字符，模型难以判断何时该用")
            if len(desc) > SPEC_DESC_MAX:
                warns.append(f"description {len(desc)} 字符，超过规范建议的 {SPEC_DESC_MAX}")
            if len(desc) > L1_DESC_MAX:
                warns.append(f"description {len(desc)} 字符，超过建议精简阈值 {L1_DESC_MAX}"
                             "（每个 Agent 每次启动都会常驻注入，越短越省上下文；不自动改写）")
        for extra in ("description_zh", "description_en"):
            if extra in fm:
                warns.append(f"存在冗余多语言字段 {extra}（{len(str(fm.get(extra) or ''))} 字符）："
                             "多数 Agent 只注入 description，这些字段不生效反而占体积（需人工确认后再清理）")
        if "metadata" in fm and not isinstance(fm["metadata"], dict):
            warns.append("metadata 应为键值对象")

    # 正文里的相对链接必须能解析到真实文件
    missing, outside = [], []
    for link in _MD_LINK.findall(body):
        if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", link) or link.startswith("#"):
            continue
        clean = link.split("#", 1)[0].split("?", 1)[0]
        if not clean:
            continue
        try:
            tgt = (d / clean).resolve()
            tgt.relative_to(d.resolve())
        except (ValueError, OSError):
            outside.append(clean)
            continue
        if not tgt.exists():
            missing.append(clean)
    if missing:
        warns.append(f"正文引用了不存在的文件: {sorted(set(missing))[:8]}")
    if outside:
        warns.append(f"正文引用了 skill 目录之外的路径: {sorted(set(outside))[:8]}")

    for sub in RESOURCE_DIRS:
        p = d / sub
        if p.is_dir() and not any(f.is_file() for f in p.rglob("*")):
            warns.append(f"{sub}/ 是空目录")

    meta = skill_meta(d.name)
    if meta and meta["scope"] == "project-only":
        info.append("scope=project-only：应只在对应项目启用，不建议全局挂载")

    return {"ok": not errors, "name": d.name, "errors": errors, "warnings": warns, "info": info,
            "body_chars": len(body)}


def validate_all(limit: int = 100) -> dict:
    rows, bad, mismatches = [], 0, []
    names = all_skill_names()
    for nm in names[:limit]:
        r = validate_skill(nm)
        if r.get("errors") or r.get("warnings"):
            bad += 1
            rows.append({"name": nm, "errors": r.get("errors", []),
                         "warnings": r.get("warnings", [])})
        if any(w.startswith("frontmatter name") for w in r.get("warnings", [])):
            mismatches.append(nm)
    return {"checked": min(len(names), limit), "with_findings": bad, "findings": rows,
            "name_mismatches": mismatches}


# ---------------------------------------------------------------- 去重

def _norm_desc(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\u4e00-\u9fff]+", " ", s.lower())).strip()


def detect_duplicates(threshold: float = 0.82) -> dict:
    """三类重复：SKILL.md 完全相同 / 描述高度相似 / 同一上游别名。"""
    names = all_skill_names()
    metas = {nm: skill_meta(nm) for nm in names}
    metas = {k: v for k, v in metas.items() if v}

    by_hash: dict[str, list[str]] = {}
    for nm, m in metas.items():
        md = hub.find_skill_md(Path(m["path"]))
        if md is None:
            continue
        try:
            h = hashlib.sha256(md.read_bytes()).hexdigest()
        except OSError:
            continue
        by_hash.setdefault(h, []).append(nm)
    exact = [{"skills": sorted(v), "reason": "SKILL.md 内容完全相同"}
             for v in by_hash.values() if len(v) > 1]

    keys = sorted(metas)
    similar = []
    for i, a in enumerate(keys):
        da = _norm_desc(metas[a]["description"])
        if len(da) < 30:
            continue
        for b in keys[i + 1:]:
            db = _norm_desc(metas[b]["description"])
            if len(db) < 30:
                continue
            if abs(len(da) - len(db)) > max(len(da), len(db)) * 0.5:
                continue
            r = difflib.SequenceMatcher(None, da, db).ratio()
            if r >= threshold:
                similar.append({"skills": [a, b], "similarity": round(r, 3),
                                "reason": "描述高度相似，功能可能重叠"})

    # 只有能定位到具体来源的 ref 才参与分组。
    # 分发渠道（skillhub/marketplace）和空值不算 —— 那会让整批技能被误报成一组。
    _GENERIC_REF = {"unknown", "local", "skillhub", "marketplace", "import", "none"}
    by_upstream: dict[str, list[str]] = {}
    for nm, m in metas.items():
        up = m.get("upstream") or {}
        ref = str(up.get("ref") or "").strip().lower()
        if ref and ref not in _GENERIC_REF:
            by_upstream.setdefault(ref, []).append(nm)
    alias = [{"skills": sorted(v), "ref": ref,
              "reason": "上游来源相同，可能是同一技能的不同命名"}
             for ref, v in sorted(by_upstream.items()) if len(v) > 1]

    return {"exact": exact, "similar": similar, "same_upstream": alias,
            "total": len(exact) + len(similar) + len(alias)}


# ---------------------------------------------------------------- 冲突检测

# 只识别「有明确依据」的冲突，不做自然语言语义推断。
# 每条规则都要求可复核的证据（声明字段、分类、正文原句）。
#
# 编排判定用两级，避免误报：
#   - 强信号：技能自己说「我负责调度/派发 worker」，或 name/title 直接是编排器；
#   - 光是描述里出现 "service worker""subagent" 这类词不算（chrome-extensions 就是这样被误报的）。
_DISPATCH_STRONG_RE = re.compile(
    r"(orchestrat\w*\s+(?:skill|agent|worker)s?"
    r"|(?:dispatch|spawn|manage|coordinate|run)\w*\s+(?:orca\s+)?(?:worker|sub-?agent)s?"
    r"|worker\s+(?:dispatch|agents?)"
    r"|编排\s*(?:技能|agent|工作者)?"
    r"|(?:调度|派发)\s*(?:worker|工作者|子\s*agent))",
    re.I,
)
_DISPATCH_WEAK_RE = re.compile(
    r"\b(dispatch\w*|orchestrat\w*|sub-?agents?|workers?)\b|(编排|调度|派发)",
    re.I,
)
# 协议/规范类技能是给编排器用的约定，本身不调度 worker
_PROTOCOL_HINT_RE = re.compile(r"\b(protocol|convention|specification|guideline|规范|协议)\b", re.I)
# 正文里明确禁止某类行为的句子
_EXCLUDE_RE = re.compile(
    r"(do not (?:enable|use|install|load)[^.\n]{0,80}"
    r"|never (?:enable|use|install)[^.\n]{0,80}"
    r"|不要(?:启用|使用|安装|加载)[^。\n]{0,60}"
    r"|不(?:得|要)同时[^。\n]{0,60})",
    re.I,
)
_ORCHESTRATION_CATS = {"core-orchestration"}


def _dispatch_claims(m: dict) -> list[str]:
    """这个技能是否声称自己负责调度/编排。返回命中的原词（空表示不是）。"""
    name_title = f"{m['name']} {m.get('title') or ''}"
    desc = m["description"]
    strong = [x.group(0).lower() for x in _DISPATCH_STRONG_RE.finditer(name_title + " " + desc)]
    if strong:
        return sorted(set(strong))
    # 只有弱信号时，要求：分类是编排类，且描述里没有「这是协议/规范」的限定
    if "core-orchestration" in m["categories"] and not _PROTOCOL_HINT_RE.search(desc):
        weak = [x.group(0).lower() for x in _DISPATCH_WEAK_RE.finditer(desc)]
        if weak:
            return sorted(set(weak))
    return []


def _exclusion_lines(d: Path) -> list[str]:
    """正文里明确的「不要用/不要启用」原句。"""
    md = hub.find_skill_md(d)
    if md is None:
        return []
    _, body = _frontmatter_cached(md)
    out = []
    for line in body.splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if _EXCLUDE_RE.search(s):
            out.append(s[:160])
    return out[:6]


def detect_conflicts() -> dict:
    """轻量冲突检测：只报有明确依据的三类冲突。

    1. 重复编排机制 —— 多个技能同时声称自己负责调度/派发 Worker；
    2. 互斥声明 —— 技能正文明确写了「不要启用/使用 X」而 X 也在中心库；
    3. project-only 越界 —— 声明只用于某项目，却全局挂载到了多个 agent。

    不做的事：不对任意两个技能的指令做语义矛盾判断。这类判断没有可靠依据，
    误报会让人忽略真正的问题。
    """
    names = all_skill_names()
    metas = {nm: skill_meta(nm) for nm in names}
    metas = {k: v for k, v in metas.items() if v}

    # 1) 重复编排机制
    orchestrators = []
    for nm, m in metas.items():
        claims = _dispatch_claims(m)
        if claims:
            orchestrators.append({
                "name": nm,
                "categories": m["categories"],
                "claims": claims,
                "scope": m.get("scope"),
                # 协议类技能是「怎么交接」的约定，不是「谁来调度」的竞争者
                "is_protocol": bool(_PROTOCOL_HINT_RE.search(m["description"])),
            })
    orchestrators.sort(key=lambda x: (x["scope"] != "project-only", x["name"]))
    dup_orchestration = None
    if len(orchestrators) > 1:
        # project-only 的编排技能只在自己的项目里生效；协议类技能不自己调度 worker。
        # 两者都不算与全局编排机制重复。
        global_orch = [o for o in orchestrators
                       if o.get("scope") != "project-only" and not o["is_protocol"]]
        if len(global_orch) > 1:
            dup_orchestration = {
                "skills": [o["name"] for o in global_orch],
                "evidence": {o["name"]: o["claims"] for o in global_orch},
                "reason": "多个技能都声称自己负责调度/派发 Worker；同时加载会争夺控制权。"
                          "应只保留一个主编排（当前约定是 Orca 官方 orchestration）。",
            }

    # 2) 互斥声明：正文点名了中心库里的另一个技能
    known = set(names)
    exclusions = []
    for nm, m in metas.items():
        for line in _exclusion_lines(Path(m["path"])):
            for other in known:
                if other == nm:
                    continue
                if re.search(rf"(?<![\w-]){re.escape(other)}(?![\w-])", line):
                    exclusions.append({
                        "skill": nm, "excludes": other, "evidence": line,
                        "reason": f"{nm} 的正文明确写了不要启用/使用 {other}",
                    })

    # 3) project-only 越界：只统计「逐个挂载」到 agent 的情况。
    # 整目录链接的 agent 按设计可见全部技能（Project Profile 是发现/推荐资源集合，
    # 不是能力白名单），因此不算冲突。
    try:
        agents = hub.discover_agents()
    except Exception:
        agents = []
    scope_violations = []
    for nm, m in metas.items():
        if m.get("scope") != "project-only":
            continue
        mounted = []
        for a in agents:
            sd = a.get("skills_dir")
            if not sd:
                continue
            p = Path(sd)
            if not p.is_dir():
                continue
            if hub._is_whole_linked(p):
                continue  # 整目录链接：可见全部技能属挂载机制，不计为冲突
            if (p / nm).exists() or (p / nm).is_symlink():
                mounted.append(a["id"])
        if mounted:
            scope_violations.append({
                "skill": nm, "mounted_on": sorted(mounted),
                "reason": f"{nm} 声明 scope=project-only，却被逐个挂载到 {len(mounted)} 个 agent。",
            })

    total = (1 if dup_orchestration else 0) + len(exclusions) + len(scope_violations)
    return {
        "duplicate_orchestration": dup_orchestration,
        "mutual_exclusions": exclusions,
        "scope_violations": scope_violations,
        "total": total,
        "limitations": "只识别有明确依据的冲突（声明字段、分类、正文原句）。"
                       "不对任意两个技能的指令做语义矛盾判断 —— 那类判断没有可靠依据，"
                       "误报会淹没真正的问题。整目录链接的 agent 可见全部技能属挂载机制，"
                       "Project Profile 不是能力白名单，均不计为冲突。",
    }


# ---------------------------------------------------------------- 依赖

_RELATED_HEADING = re.compile(r"(?im)^#{1,4}\s*related\s+skills?\b.*$")
_RELATED_INLINE = re.compile(r"(?i)\*\*related\s+skills?:?\*\*")


def _related_skills(d: Path, known: set[str]) -> list[str]:
    """从正文显式标注的 Related skills 段落/句子提取相关技能（软关系，不是硬依赖）。

    只认技能自己写出的 "Related skills" 标注，并且只保留中心库里真实存在的名字。
    """
    md = hub.find_skill_md(d)
    if md is None:
        return []
    try:
        text = _read_text(md)
    except OSError:
        return []
    segments: list[str] = []
    for m in _RELATED_HEADING.finditer(text):
        tail = text[m.end():m.end() + 1200]
        nxt = re.search(r"(?m)^#{1,4}\s", tail)
        segments.append(tail[:nxt.start()] if nxt else tail)
    for m in _RELATED_INLINE.finditer(text):
        tail = text[m.end():m.end() + 700]
        stop = tail.find("\n\n")
        segments.append(tail[:stop] if stop >= 0 else tail)
    found: list[str] = []
    for seg in segments:
        for other in known:
            if other == d.name or len(other) < 4 or other in found:
                continue
            if re.search(rf"(?<![\w-]){re.escape(other)}(?![\w-])", seg):
                found.append(other)
    return sorted(found)


def check_dependencies(name: str, resolve: bool = True) -> dict:
    """显式依赖（catalog 记录）+ 隐式依赖（正文跨目录链接）+ 相关技能（软关系）。"""
    d = skill_dir(name)
    if d is None:
        return {"ok": False, "error": f"中心库没有这个 skill: {name}"}
    meta = skill_meta(d.name)
    declared = meta["depends_on"] if meta else []
    known = set(all_skill_names())
    missing = [x for x in declared if x not in known]

    implied = []
    md = hub.find_skill_md(d)
    if md is not None:
        try:
            _, body = parse_frontmatter(_read_text(md))
        except OSError:
            body = ""
        for link in _MD_LINK.findall(body):
            if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", link):
                continue
            clean = link.split("#", 1)[0].split("?", 1)[0]
            if not clean.startswith("../"):
                continue
            parts = [p for p in clean.replace("\\", "/").split("/") if p not in ("", ".", "..")]
            if parts and parts[0] in known and parts[0] != d.name:
                implied.append(parts[0])

    result = {"ok": not missing, "name": d.name, "declared": declared,
              "missing": missing, "implied": sorted(set(implied)),
              "related": _related_skills(d, known),
              "available": bool(known)}
    if resolve and declared:
        result["load_order"] = _topo_order(d.name, declared, known)
    return result


def _topo_order(root: str, deps: list[str], known: set[str], depth: int = 0) -> list[str]:
    """依赖闭包，先依赖后自身。带深度上限，防止循环依赖把栈打爆。"""
    if depth > 8:
        return []
    out, seen = [], set()

    def walk(nm: str, level: int):
        if nm in seen or level > 8:
            return
        seen.add(nm)
        if nm not in known:
            return
        m = skill_meta(nm)
        for dep in (m["depends_on"] if m else []):
            walk(dep, level + 1)
        if nm != root:
            out.append(nm)

    for dep in deps:
        walk(dep, 0)
    return out


# ---------------------------------------------------------------- 兼容性

_RUNTIME_EXT = {
    ".py": "python", ".ps1": "powershell", ".sh": "bash", ".js": "node",
    ".mjs": "node", ".ts": "node", ".bat": "cmd", ".exe": "windows",
}


def check_compatibility(name: str, agent: str = "") -> dict:
    """报告一个 skill 的运行前提和挂载情况。不做运行时探测，只做静态判断。"""
    d = skill_dir(name)
    if d is None:
        return {"ok": False, "error": f"中心库没有这个 skill: {name}"}
    meta = skill_meta(d.name)
    if meta is None:
        return {"ok": False, "error": f"读取元数据失败: {name}"}

    runtimes: dict[str, int] = {}
    for f in d.rglob("*"):
        if not f.is_file() or "__pycache__" in f.parts or "node_modules" in f.parts:
            continue
        rt = _RUNTIME_EXT.get(f.suffix.lower())
        if rt:
            runtimes[rt] = runtimes.get(rt, 0) + 1

    notes, warns = [], []
    if meta["compatibility"]:
        notes.append(str(meta["compatibility"]))
    if meta["allowed_tools"]:
        notes.append("allowed-tools: " + ", ".join(meta["allowed_tools"]))
    if runtimes:
        notes.append("bundled runtimes: " + ", ".join(f"{k}×{v}" for k, v in sorted(runtimes.items())))
    if meta["scope"] == "project-only":
        warns.append("声明为 project-only，不应全局挂载到所有 agent")

    mounted_on = []
    try:
        for a in hub.discover_agents():
            sd = a.get("skills_dir")
            if not sd:
                continue
            p = Path(sd)
            if not p.is_dir():
                continue
            if hub._is_whole_linked(p):
                mounted_on.append(a["id"])
            elif (p / d.name).exists():
                mounted_on.append(a["id"])
    except Exception as e:  # agent 发现失败不该让兼容性检查整体失败
        warns.append(f"agent 挂载探测失败: {type(e).__name__}")

    if agent and agent not in mounted_on:
        warns.append(f"未挂载到 {agent}")

    return {"ok": True, "name": d.name, "version": meta["version"], "license": meta["license"],
            "scope": meta["scope"], "notes": notes, "warnings": warns,
            "mounted_on": sorted(mounted_on), "agent": agent or None}


# ---------------------------------------------------------------- 项目技能配置

def _proj_key(pid: str) -> str:
    return re.sub(r"[^a-z0-9_-]+", "-", (pid or "").strip().lower()).strip("-") or "default"


def list_projects() -> dict:
    data = load()
    known = set(all_skill_names())
    rows = []
    for pid, p in sorted(data["projects"].items()):
        skills = _as_list(p.get("skills"))
        rows.append({
            "id": pid, "name": p.get("name") or pid, "path": p.get("path") or "",
            "skill_count": len(skills),
            "missing": [s for s in skills if s not in known],
            "disabled": _as_list(p.get("disabled")),
            "notes": p.get("notes") or "",
        })
    return {"total": len(rows), "projects": rows}


def get_project(pid: str, resolve: bool = True) -> dict:
    data = load()
    key = _proj_key(pid)
    p = data["projects"].get(key)
    if p is None:
        return {"ok": False, "error": f"没有这个项目配置: {pid}",
                "available": sorted(data["projects"].keys())}
    out = {"ok": True, "id": key, "name": p.get("name") or key, "path": p.get("path") or "",
           "notes": p.get("notes") or ""}
    if resolve:
        out.update(resolve_project(key))
    else:
        out["skills"] = _as_list(p.get("skills"))
        out["disabled"] = _as_list(p.get("disabled"))
    return out


def resolve_project(pid: str) -> dict:
    """算出项目实际启用集合：声明项 - 禁用项 + 依赖闭包，并报告缺失。"""
    data = load()
    key = _proj_key(pid)
    p = data["projects"].get(key)
    if p is None:
        return {"ok": False, "error": f"没有这个项目配置: {pid}"}
    known = set(all_skill_names())
    declared = _as_list(p.get("skills"))
    disabled = set(_as_list(p.get("disabled")))
    missing = [s for s in declared if s not in known]

    enabled, pulled = [], []
    for s in declared:
        if s in disabled or s not in known:
            continue
        enabled.append(s)
        for dep in _topo_order(s, skill_meta(s, data)["depends_on"], known):
            if dep not in enabled and dep not in disabled:
                enabled.append(dep)
                pulled.append(dep)

    return {"ok": True, "id": key,
            "declared": declared, "disabled": sorted(disabled),
            "enabled": enabled, "pulled_by_dependencies": pulled,
            "missing": missing,
            "recommend": _as_list(p.get("recommend"))}


def verify_project_effect(pid: str, agent: str = "") -> dict:
    """报告项目技能配置与各 Agent 可见技能范围的差异（只读诊断）。

    Project Skill Profile 的定位是「按需发现与推荐技能的资源集合」，
    不是 Agent 的能力白名单：它不限制 Agent 可访问的技能范围，也不改动
    任何 agent 的 skills 目录。本函数只如实报告可见范围与 profile 的差异，
    帮助协调者了解环境现状，不构成对 Profile 的强制要求。
    """
    r = resolve_project(pid)
    if not r.get("ok"):
        return r
    enabled = set(r["enabled"])
    try:
        agents = hub.discover_agents()
    except Exception as e:
        return {"ok": False, "error": f"agent 发现失败: {type(e).__name__}: {e}"}

    targets = [a for a in agents if not agent or a["id"] == agent]
    rows = []
    for a in targets:
        sd = a.get("skills_dir")
        if not sd:
            continue
        p = Path(sd)
        if not p.is_dir():
            continue
        try:
            visible = {e.name for e in p.iterdir()
                       if not e.name.startswith(".") and e.is_dir()}
        except OSError:
            continue
        whole = False
        try:
            whole = hub._is_whole_linked(p)
        except Exception:
            pass
        outside = sorted(visible - enabled)
        rows.append({
            "agent": a["id"],
            "skills_dir": str(p),
            "whole_dir_linked": whole,
            "visible_count": len(visible),
            "profile_enabled": len(enabled),
            "outside_profile": len(outside),
            "outside_sample": outside[:12],
            "enforced": len(outside) == 0,
            "note": ("整目录链接：该 Agent 可见全部中心库技能（Profile 只是发现/推荐资源集合，不限制可见范围）"
                     if whole else
                     "逐个 junction：可见范围由该 Agent 的挂载决定（Profile 不改变挂载）"),
        })

    enforced = [x for x in rows if x["enforced"]]
    return {
        "ok": True,
        "project": r["id"],
        "profile_enabled": sorted(enabled),
        "positioning": "discovery-and-recommendation-resource-set",
        "mechanism": "logical-only",
        "explanation": "Project Skill Profile 是按需发现与推荐技能的资源集合，不是 Agent 能力白名单："
                       "它不限制 Agent 可访问的技能范围，也不改动任何 agent 的 skills 目录。"
                       "enforced_on / not_enforced_on 仅描述可见范围与 profile 是否一致，"
                       "不代表需要强制隔离。",
        "agents": rows,
        "enforced_on": [x["agent"] for x in enforced],
        "not_enforced_on": [x["agent"] for x in rows if not x["enforced"]],
        "how_to_enforce": "Profile 不需要也不承担可见范围隔离。各 Agent 实际可见哪些技能，"
                          "由该 Agent 自己的挂载管理决定（set_agent_skills 等挂载操作属于环境维护，"
                          "不是 Profile 生效）。",
    }


def set_project(pid: str, name: str = "", path: str = "", skills: list | None = None,
                disabled: list | None = None, recommend: list | None = None,
                notes: str | None = None) -> dict:
    """写入项目配置。传 None 的字段保持原值。读-改-写在 catalog 锁内完成。

    Profile 是按需发现与推荐技能的资源集合，不是能力白名单；这里只维护
    catalog.json 里的声明，不触碰任何 agent 的 skills 目录。
    """
    with hub.file_lock("catalog"):
        data = load()
        key = _proj_key(pid)
        p = data["projects"].setdefault(key, {})
        if name:
            p["name"] = name
        if path:
            p["path"] = path
        if skills is not None:
            p["skills"] = sorted({str(x).strip() for x in skills if str(x).strip()})
        if disabled is not None:
            p["disabled"] = sorted({str(x).strip() for x in disabled if str(x).strip()})
        if recommend is not None:
            p["recommend"] = sorted({str(x).strip() for x in recommend if str(x).strip()})
        if notes is not None:
            p["notes"] = notes
        try:
            save(data)
        except CatalogConflict as e:
            return {"ok": False, "error": str(e)}
    return get_project(key)


def remove_project(pid: str) -> dict:
    with hub.file_lock("catalog"):
        data = load()
        key = _proj_key(pid)
        if key not in data["projects"]:
            return {"ok": False, "error": f"没有这个项目配置: {pid}"}
        data["projects"].pop(key)
        try:
            save(data)
        except CatalogConflict as e:
            return {"ok": False, "error": str(e)}
    return {"ok": True, "removed": key}


def export_project(pid: str) -> dict:
    """导出成可移植 JSON：只带 skill 名字，导入方按自己的中心库解析。"""
    r = get_project(pid, resolve=False)
    if not r.get("ok"):
        return r
    return {"ok": True, "format": "skills-manager/project-profile@1", "profile": {
        "id": r["id"], "name": r["name"], "path": r["path"],
        "skills": r["skills"], "disabled": r["disabled"], "notes": r["notes"]}}


def import_project(payload: dict, overwrite: bool = False) -> dict:
    if not isinstance(payload, dict):
        return {"ok": False, "error": "payload 必须是对象"}
    prof = payload.get("profile") if "profile" in payload else payload
    if not isinstance(prof, dict) or not prof.get("id"):
        return {"ok": False, "error": "缺少 profile.id"}
    with hub.file_lock("catalog"):
        data = load()
        key = _proj_key(str(prof["id"]))
        if key in data["projects"] and not overwrite:
            return {"ok": False, "error": f"项目配置已存在: {key}（overwrite=true 才覆盖）"}
        known = set(all_skill_names())
        skills = _as_list(prof.get("skills"))
        r = set_project(key, name=str(prof.get("name") or key), path=str(prof.get("path") or ""),
                        skills=skills, disabled=_as_list(prof.get("disabled")),
                        notes=prof.get("notes") or "")
        if not r.get("ok"):
            return r
        return r | {"imported": key, "missing": [s for s in skills if s not in known]}


def recommend_for_path(path: str, limit: int = 15) -> dict:
    """按项目目录里的真实信号推荐技能：依赖清单 + 文件类型 + 已配置的 Project Profile。

    Profile 是开放式推荐资源集合：路径命中某个项目的 path（或其子目录）时，
    把该 Profile 的技能（含项目专用技能）作为强推荐；未命中时项目专用技能不推荐。
    """
    data = load()
    root = Path(path).expanduser()

    def _norm(p: Path) -> Path:
        try:
            return p.resolve()
        except OSError:
            return p

    target = _norm(root)
    matched = None
    for pid, prof in (data.get("projects") or {}).items():
        pp = str((prof or {}).get("path") or "").strip()
        if not pp:
            continue
        pn = _norm(Path(pp).expanduser())
        try:
            if target == pn or target.is_relative_to(pn):
                matched = pid
                break
        except Exception:
            continue
    if not root.is_dir() and not matched:
        return {"ok": False, "error": f"目录不存在: {path}"}

    signals: dict[str, str] = {}
    hits: list[str] = []
    exts: dict[str, int] = {}
    if root.is_dir():
        for fn, mapping in _PROJECT_SIGNALS.items():
            f = root / fn
            if not f.is_file():
                continue
            try:
                text = _read_text(f).lower()
            except OSError:
                continue
            for kw, cat in mapping.items():
                if kw in text:
                    signals.setdefault(cat, f"{fn}:{kw}")
                    hits.append(f"{fn}:{kw}")
        try:
            for f in root.rglob("*"):
                if not f.is_file() or any(p in f.parts for p in
                                          ("node_modules", ".git", "__pycache__", "venv", ".venv", "dist", "build")):
                    continue
                exts[f.suffix.lower()] = exts.get(f.suffix.lower(), 0) + 1
                if len(exts) > 40:
                    break
        except OSError:
            pass
    if exts.get(".tsx") or exts.get(".jsx"):
        signals.setdefault("frontend", "source:tsx/jsx")
    if exts.get(".py"):
        signals.setdefault("software-engineering", "source:py")
    if exts.get(".blend"):
        signals.setdefault("3d-rendering", "source:blend")

    prof_skills: set[str] = set()
    prof_recommend: set[str] = set()
    if matched:
        pr = resolve_project(matched)
        if pr.get("ok"):
            prof_skills = set(pr.get("enabled") or [])
            prof_recommend = set(pr.get("recommend") or [])

    # 弱信号（只有文件扩展名）不该和强信号（依赖清单里真的写了某个库）等权
    strong_cats = {c for c, src in signals.items() if not src.startswith("source:")}
    ranked = []
    for nm in all_skill_names():
        m = skill_meta(nm, data)
        if m is None:
            continue
        is_prof = nm in prof_skills
        # project-only 的技能：只有命中对应项目 Profile 时才推荐
        if m["scope"] == "project-only" and not is_prof:
            continue
        cats = set(m["categories"])
        score = 0.0
        for c in cats & set(signals):
            score += 3.0 if c in strong_cats else 1.0
        # 分类越集中的技能越相关：宽泛技能（沾多个分类）同分时排后面
        if cats:
            score *= 1.0 / (1.0 + 0.35 * (len(cats) - 1))
        hay = (m["name"] + " " + m["title"] + " " + m["description"]).lower()
        for h in hits:
            kw = h.split(":", 1)[1]
            if kw in hay:
                score += 2.0
            else:
                for syn in _SYNONYMS.get(kw, []):
                    if syn.lower() in hay:
                        score += 1.4
                        break
        if is_prof:
            score += 4.0
        elif nm in prof_recommend:
            score += 1.5
        if score > 0:
            ranked.append((score, m))
    ranked.sort(key=lambda x: (-x[0], x[1]["name"]))
    return {"ok": True, "path": str(root), "matched_project": matched,
            "profile_skills": len(prof_skills), "signals": signals,
            "total": len(ranked), "recommended": [dict(_index_row(m), score=round(s, 2))
                                                  for s, m in ranked[:limit]]}


# ---------------------------------------------------------------- 更新检测（本地漂移 / 上游）

_GITHUB_RE = re.compile(r"^https?://github\.com/([^/]+)/([^/#?]+)")


def _github_slug(url: str) -> str | None:
    m = _GITHUB_RE.match(str(url or "").strip())
    if not m:
        return None
    return f"{m.group(1)}/{m.group(2).removesuffix('.git')}"


def _gh_json(url: str, timeout: float = 8.0):
    req = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": "skills-manager",
    })
    tok = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if tok:
        req.add_header("Authorization", f"Bearer {tok}")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def check_updates(name: str = "") -> dict:
    """本地更新/漂移检查（只读、不联网）。

    把 catalog 记录的 content_hash 与当前技能目录哈希比对：
      unchanged — 与登记时一致
      modified  — 登记后目录内容被本地改动过
      unknown   — 没有记录哈希
    """
    data = load()
    names = all_skill_names()
    if name:
        hit = [n for n in names if n == name or n.lower() == name.lower()]
        if not hit:
            return {"ok": False, "error": f"中心库没有这个 skill: {name}"}
        names = hit
    summary = {"unchanged": 0, "modified": 0, "unknown": 0}
    modified, results = [], []
    for nm in names:
        d = skill_dir(nm)
        e = data["skills"].get(nm, {})
        rec = e.get("content_hash")
        cur = _dir_content_hash(d) if d is not None else None
        if not rec or not cur:
            st = "unknown"
        elif rec == cur:
            st = "unchanged"
        else:
            st = "modified"
        summary[st] += 1
        m = skill_meta(nm, data) or {}
        up = m.get("upstream") or {}
        row = {"name": nm, "status": st, "version": m.get("version"),
               "source_revision": e.get("source_revision") or up.get("commit"),
               "recorded_hash": rec[:12] if rec else None,
               "current_hash": cur[:12] if cur else None}
        if st == "modified":
            modified.append(row)
        if name:
            results.append(row)
    out = {"ok": True, "checked": len(names), "summary": summary, "modified": modified,
           "note": "本地漂移检查：比对登记时的 content_hash 与当前目录内容；不联网。"}
    if name:
        out["result"] = results[0] if results else None
    return out


def check_upstream_updates(name: str = "", timeout: float = 8.0) -> dict:
    """上游更新检测（只读，需联网查询 GitHub API）。

    只检查记录了 GitHub 仓库 + commit + 路径的技能：
      1. 先查仓库最新 commit；若等于记录 commit → up_to_date
      2. 否则按技能路径查最新 commit：等于记录 → up_to_date；否则 update_available
    没有可核实的 GitHub 上游信息时状态为 unknown（不猜测）。
    """
    data = load()
    names = all_skill_names()
    if name:
        hit = [n for n in names if n == name or n.lower() == name.lower()]
        if not hit:
            return {"ok": False, "error": f"中心库没有这个 skill: {name}"}
        names = hit

    results, targets_by_repo = [], {}
    for nm in names:
        m = skill_meta(nm, data) or {}
        up = m.get("upstream") or {}
        e = data["skills"].get(nm, {})
        slug = _github_slug(up.get("repo") or "") or _github_slug(up.get("ref") or "")
        commit = str(up.get("commit") or e.get("source_revision") or "").strip()
        path = str(up.get("path") or "").strip()
        base = {"name": nm, "repo": slug, "path": path,
                "recorded_commit": commit[:12] if commit else None}
        if not slug or not commit or not path:
            results.append(dict(base, status="unknown",
                                note="缺少可核实的 GitHub 仓库/commit/路径，无法检查上游"))
            continue
        targets_by_repo.setdefault(slug, []).append(dict(base, commit=commit, full_path=path))

    errors = {}
    for slug, items in targets_by_repo.items():
        try:
            head = _gh_json(f"https://api.github.com/repos/{slug}/commits?per_page=1", timeout)
            head_sha = (head[0] or {}).get("sha", "") if isinstance(head, list) and head else ""
            if not head_sha:
                raise RuntimeError("GitHub 返回为空")
        except Exception as ex:
            msg = f"{type(ex).__name__}: {str(ex)[:120]}"
            errors[slug] = msg
            for it in items:
                results.append({k: it[k] for k in ("name", "repo", "path", "recorded_commit")} |
                               {"status": "error", "error": msg})
            continue
        for it in items:
            row = {k: it[k] for k in ("name", "repo", "path", "recorded_commit")}
            if head_sha == it["commit"]:
                results.append(dict(row, status="up_to_date", latest_commit=head_sha[:12]))
                continue
            try:
                q = urllib.parse.urlencode({"path": it["full_path"], "per_page": 1})
                commits = _gh_json(f"https://api.github.com/repos/{slug}/commits?{q}", timeout)
                latest = (commits[0] or {}).get("sha", "") if isinstance(commits, list) and commits else ""
                if not latest:
                    results.append(dict(row, status="update_available", latest_commit=head_sha[:12],
                                        note="仓库有新提交，且按原路径未查到 commit（技能路径可能已变化）"))
                elif latest == it["commit"]:
                    results.append(dict(row, status="up_to_date", latest_commit=latest[:12]))
                else:
                    results.append(dict(row, status="update_available", latest_commit=latest[:12]))
            except Exception as ex:
                msg = f"{type(ex).__name__}: {str(ex)[:120]}"
                errors[it["name"]] = msg
                results.append(dict(row, status="error", error=msg))

    summary = {"up_to_date": 0, "update_available": 0, "unknown": 0, "error": 0}
    for r in results:
        summary[r["status"]] = summary.get(r["status"], 0) + 1
    out = {"ok": True, "checked": len(results), "summary": summary,
           "updates": [r for r in results if r["status"] == "update_available"],
           "errors": errors,
           "note": "只读查询 GitHub API；未设置 GITHUB_TOKEN 时受匿名限流（60 次/小时）。"}
    if name:
        out["result"] = results[0] if results else None
    return out


# ---------------------------------------------------------------- 元数据补全

def _license_from_file(d: Path) -> str | None:
    """从技能目录内的 LICENSE / COPYING 原文识别许可证类型（只认明确的抬头，不猜）。"""
    if d is None or not d.is_dir():
        return None
    cands = []
    try:
        for f in sorted(d.iterdir()):
            if f.is_file() and f.name.upper().startswith(("LICENSE", "LICENCE", "COPYING")):
                cands.append(f)
    except OSError:
        return None
    for f in cands:
        try:
            head = f.read_text(encoding="utf-8", errors="replace")[:4000].lower()
        except OSError:
            continue
        if "mit license" in head or "permission is hereby granted, free of charge" in head:
            return "MIT"
        if "apache license" in head and "version 2.0" in head:
            return "Apache-2.0"
        if "gnu general public license" in head:
            return "GPL-3.0" if "version 3" in head else "GPL"
        if "bsd 3-clause" in head or "neither the name of" in head:
            return "BSD-3-Clause"
        if "bsd 2-clause" in head:
            return "BSD-2-Clause"
        if "mozilla public license" in head:
            return "MPL-2.0"
        if "isc license" in head:
            return "ISC"
        if "creative commons" in head:
            return "CC"
    return None


def _version_from_manifest(d: Path) -> str | None:
    """从技能目录顶层 package.json / pyproject.toml 读取版本（仅当 name 与技能目录同名才算，避免误用子工具版本）。"""
    if d is None or not d.is_dir():
        return None
    pj = d / "package.json"
    if pj.is_file():
        try:
            j = json.loads(pj.read_text(encoding="utf-8-sig"))
            if isinstance(j, dict) and str(j.get("name") or "") == d.name and j.get("version"):
                return str(j["version"]).strip()
        except Exception:
            pass
    pp = d / "pyproject.toml"
    if pp.is_file():
        try:
            import tomllib
            j = tomllib.loads(pp.read_text(encoding="utf-8-sig"))
            proj = j.get("project") if isinstance(j, dict) else None
            if isinstance(proj, dict) and str(proj.get("name") or "") == d.name and proj.get("version"):
                return str(proj["version"]).strip()
        except Exception:
            pass
    return None


# 外部管理器记账标记 / 运行时凭据缓存：增删或更新不代表技能本身变化
HASH_IGNORED_FILES = (".magpie-library", "cookies.txt")


def _dir_content_hash(d: Path) -> str | None:
    """技能目录内容哈希：SKILL.md + 资源文件名与大小。用于和安装记录比对。

    排除 .git / __pycache__ / node_modules 及外部管理器标记文件（如 magpie 的
    .magpie-library）：这些是工具记账文件，增删不代表技能内容变化。
    """
    md = hub.find_skill_md(d)
    if md is None:
        return None
    h = hashlib.sha256()
    try:
        h.update(md.read_bytes())
    except OSError:
        return None
    try:
        for f in sorted(d.rglob("*")):
            if not f.is_file():
                continue
            rel_p = f.relative_to(d)
            if ("__pycache__" in rel_p.parts or "node_modules" in rel_p.parts
                    or ".git" in rel_p.parts or f.name in HASH_IGNORED_FILES):
                continue
            rel = rel_p.as_posix()
            h.update(rel.encode("utf-8"))
            try:
                h.update(str(f.stat().st_size).encode("ascii"))
            except OSError:
                continue
    except OSError:
        pass
    return h.hexdigest()


def backfill_metadata(dry_run: bool = True) -> dict:
    """批量补全元数据，只写**能验证**的字段。

    来源优先级（都必须是可复核的记录，不推测）：
      1. SKILL.md frontmatter（version / license / github / homepage / tags）
      2. 技能目录内的 _skillhub_meta.json / _meta.json（安装记录）
      3. 技能目录内的 LICENSE / COPYING 原文（许可证类型）
      4. 技能目录顶层的 package.json / pyproject.toml（name 同名时的 version）

    查不到就保持 unknown，绝不编造版本、来源或依赖。
    已有的人工值不会被覆盖。
    """
    data = load()
    filled: dict[str, dict] = {}
    skipped_unknown: dict[str, list[str]] = {}

    for nm in sorted(all_skill_names()):
        m = skill_meta(nm, data)
        if m is None:
            continue
        e = data["skills"].setdefault(nm, {})
        changes: dict = {}

        # version：frontmatter / sidecar 已在 skill_meta 里合并，这里只落盘留痕；
        # 缺失时再看技能目录顶层 package.json / pyproject.toml（name 同名才算）
        if m["version"] and not e.get("version"):
            changes["version"] = m["version"]
            changes["version_source"] = m["sources"]["version"]
        elif not e.get("version"):
            d0 = skill_dir(nm)
            vf = _version_from_manifest(d0) if d0 is not None else None
            if vf:
                changes["version"] = vf
                changes["version_source"] = "package.json"

        # license：frontmatter / sidecar 优先，其次目录内 LICENSE 文件（可复核的原文）
        if m["license"] and not e.get("license"):
            changes["license"] = m["license"]
            changes["license_source"] = m["sources"]["license"]
        elif not e.get("license"):
            d0 = skill_dir(nm)
            lf = _license_from_file(d0) if d0 is not None else None
            if lf:
                changes["license"] = lf
                changes["license_source"] = "file"

        # upstream：只有能定位到具体来源的 ref 才写
        up = m.get("upstream") or {}
        if up.get("ref") and not e.get("upstream"):
            changes["upstream"] = {"type": up.get("type") or "unknown", "ref": up["ref"]}
            changes["upstream_source"] = m["sources"]["upstream"]

        # content hash：让「版本是否一致」变成可验证的事
        d = skill_dir(nm)
        if d is not None and not e.get("content_hash"):
            ch = _dir_content_hash(d)
            if ch:
                changes["content_hash"] = ch

        if changes:
            filled[nm] = changes
        unknown = [k for k, v in m["sources"].items() if v == "unknown"]
        if unknown:
            skipped_unknown[nm] = unknown

    if not dry_run and filled:
        with hub.file_lock("catalog"):
            fresh = load()
            for nm, changes in filled.items():
                e = fresh["skills"].setdefault(nm, {})
                for k, v in changes.items():
                    e.setdefault(k, v)
            try:
                save(fresh)
            except CatalogConflict as e:
                return {"ok": False, "error": str(e)}

    return {
        "ok": True,
        "dry_run": dry_run,
        "filled": filled,
        "filled_count": len(filled),
        "unknown_fields": skipped_unknown,
        "note": "只写能验证的字段；查不到的一律保持 unknown。已有值不覆盖。",
    }


def metadata_coverage() -> dict:
    """元数据覆盖度统计：哪些字段有多少技能是已知的。"""
    names = all_skill_names()
    data = load()
    fields = {"version": 0, "license": 0, "upstream_ref": 0, "tags": 0,
              "depends_on": 0, "categories": 0, "content_hash": 0}
    rows = []
    for nm in names:
        m = skill_meta(nm, data)
        if m is None:
            continue
        e = data["skills"].get(nm, {})
        up = m.get("upstream") or {}
        got = {
            "version": bool(m["version"]),
            "license": bool(m["license"]),
            "upstream_ref": bool(up.get("ref")),
            "tags": bool(m["tags"]),
            "depends_on": bool(m["depends_on"]),
            "categories": bool(m["categories"]),
            "content_hash": bool(e.get("content_hash")),
        }
        for k, v in got.items():
            fields[k] += 1 if v else 0
        rows.append({"name": nm, **got})
    total = max(1, len(names))
    return {
        "total": len(names),
        "coverage": {k: {"known": v, "unknown": len(names) - v,
                         "percent": round(100 * v / total, 1)}
                     for k, v in fields.items()},
        "skills": rows,
        "note": "unknown = 技能本身未声明该字段或没有可核实来源（如上游 SKILL.md 不写 version），不是缺陷；本工具只记录可核实来源，不自动编造。",
    }


# ---------------------------------------------------------------- 自动分类

def suggest_categories(name: str) -> list[str]:
    """给一个 skill 建议分类。

    优先级：人工覆盖表 > 关键词（strong 命中即算，weak 至少两个）。
    """
    m = skill_meta(name)
    if m is None:
        return []
    if m["name"] in _CATEGORY_OVERRIDES:
        return list(_CATEGORY_OVERRIDES[m["name"]])
    hay = " ".join([m["name"], m["title"], m["description"], " ".join(m["tags"])]).lower()
    out = []
    for cid, rule in _CATEGORY_KEYWORDS.items():
        strong = sum(1 for k in rule.get("strong", []) if k.lower() in hay)
        weak = sum(1 for k in rule.get("weak", []) if k.lower() in hay)
        if strong >= 1 or weak >= 2:
            out.append(cid)
    return out


def seed_catalog(overwrite: bool = False) -> dict:
    """把 frontmatter 里已有的 tags/version/upstream 落进 catalog，并补上分类。

    自动分类标记 categories_auto=true；人工覆盖表里的条目标记 categories_auto=false，
    后续再跑 seed 也不会改写。
    """
    with hub.file_lock("catalog"):
        data = load()
        known = set(all_skill_names())
        auto = manual = uncategorized = 0
        for nm in sorted(known):
            m = skill_meta(nm, data)
            if m is None:
                continue
            e = data["skills"].setdefault(nm, {})
            if not e.get("tags") and m["tags"]:
                e["tags"] = m["tags"]
            if not e.get("upstream") and m["upstream"]:
                e["upstream"] = m["upstream"]
            if e.get("categories") and not e.get("categories_auto") and not overwrite:
                manual += 1
                continue  # 人工分类，不动
            sug = suggest_categories(nm)
            if sug:
                e["categories"] = sug
                e["categories_auto"] = nm not in _CATEGORY_OVERRIDES
                if e["categories_auto"]:
                    auto += 1
                else:
                    manual += 1
            elif not e.get("categories"):
                uncategorized += 1
        try:
            save(data)
        except CatalogConflict as e:
            return {"ok": False, "error": str(e)}
    return {"ok": True, "skills": len(known), "auto_categorized": auto,
            "manual": manual, "uncategorized": uncategorized, "file": str(CATALOG_FILE)}


def set_skill_meta(name: str, categories: list | None = None, tags: list | None = None,
                   depends_on: list | None = None, upstream: dict | None = None,
                   notes: str | None = None) -> dict:
    """人工覆盖元数据。传了 categories 就视为人工分类，取消 auto 标记。"""
    d = skill_dir(name)
    if d is None:
        return {"ok": False, "error": f"中心库没有这个 skill: {name}"}
    with hub.file_lock("catalog"):
        data = load()
        e = _entry(d.name, data)
        if categories is not None:
            e["categories"] = sorted({str(x).strip() for x in categories if str(x).strip()})
            e["categories_auto"] = False
        if tags is not None:
            e["tags"] = sorted({str(x).strip() for x in tags if str(x).strip()})
        if depends_on is not None:
            e["depends_on"] = sorted({str(x).strip() for x in depends_on if str(x).strip()})
        if upstream is not None:
            e["upstream"] = upstream
        if notes is not None:
            e["notes"] = notes
        try:
            save(data)
        except CatalogConflict as e:
            return {"ok": False, "error": str(e)}
    m = skill_meta(d.name, data)
    return {"ok": True, "skill": _index_row(m, full_desc=True) if m else None}


if __name__ == "__main__":
    import sys
    cmd = sys.argv[1] if len(sys.argv) > 1 else "seed"
    if cmd == "seed":
        print(json.dumps(seed_catalog(), ensure_ascii=False, indent=2))
    elif cmd == "categories":
        print(json.dumps(categories_overview(), ensure_ascii=False, indent=2))
    elif cmd == "validate":
        print(json.dumps(validate_all(), ensure_ascii=False, indent=2))
    elif cmd == "duplicates":
        print(json.dumps(detect_duplicates(), ensure_ascii=False, indent=2))
    elif cmd == "backups":
        print(json.dumps(list_catalog_backups(), ensure_ascii=False, indent=2))
    elif cmd == "verify":
        print(json.dumps(verify_catalog_backup(sys.argv[2] if len(sys.argv) > 2 else ""),
                         ensure_ascii=False, indent=2))
    elif cmd == "rollback":
        print(json.dumps(rollback_catalog(sys.argv[2] if len(sys.argv) > 2 else ""),
                         ensure_ascii=False, indent=2))
    elif cmd == "updates":
        print(json.dumps(check_updates(sys.argv[2] if len(sys.argv) > 2 else ""),
                         ensure_ascii=False, indent=2))
    elif cmd == "upstream":
        print(json.dumps(check_upstream_updates(sys.argv[2] if len(sys.argv) > 2 else ""),
                         ensure_ascii=False, indent=2))
    else:
        print("用法: python catalog.py [seed|categories|validate|duplicates|backups|verify <id>|rollback <id>|updates [name]|upstream [name]]",
              file=sys.stderr)
        sys.exit(2)
