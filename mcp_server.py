#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Skills Manager MCP Server（零依赖，直接实现 MCP stdio 协议）

把 Skills Manager 的能力暴露成 MCP 工具，让 agent 直接管理本机的 skill / MCP / 插件。
不需要 Skills Manager 的 HTTP 服务在跑 —— 直接复用 hub.py 的函数。

配置示例（加到 agent 的 mcp 配置里）：
{
  "mcpServers": {
    "skills-manager": {
      "command": "python",
      "args": ["<本目录>/mcp_server.py"]
    }
  }
}

协议：JSON-RPC 2.0，一行一条消息，stdout 只输出协议消息，日志一律走 stderr。
"""
import io
import json
import sys
import traceback
from pathlib import Path

# Windows 下保证 stdout 是干净的 utf-8，且不被 print 污染
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", newline="\n")
sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace", newline="\n")

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hub  # noqa: E402
import catalog  # noqa: E402

# 工具 annotations 是 2025-06-18 引入的，声明旧版本会让客户端忽略它们
PROTOCOL = "2025-06-18"
SUPPORTED_PROTOCOLS = ("2025-06-18", "2024-11-05")
SERVER_INFO = {"name": "skills-manager", "version": "1.1.0"}


def log(msg):
    sys.stderr.write(f"[skills-manager-mcp] {msg}\n")
    sys.stderr.flush()


def T(name, desc, props=None, required=None):
    return {
        "name": name,
        "description": desc,
        "inputSchema": {"type": "object", "properties": props or {}, "required": required or []},
    }


TOOLS = [
    T("hub_overview",
      "查看本机 skill 管理总览：中心库有多少 skill、多少挂载点、多少个 agent、有没有问题。"
      "用户问『我的 skill 现在什么情况』『有没有问题』时先调这个。"),

    T("list_agents",
      "列出本机检测到的所有 agent（WorkBuddy / Codex / Cursor 等），含各自 skill 挂载数、"
      "MCP 配置数、是否启用。用户问『我装了哪些 agent』『哪个 agent 缺 skill』时用。",
      {"only_enabled": {"type": "boolean", "description": "只看已启用的，默认 false"}}),

    T("list_skills",
      "【L1 发现】列出中心库技能，默认分页（每页 20），只返回 name、简短描述、分类和版本，"
      "不含 SKILL.md 正文 —— 这是渐进式加载的第一层。翻页用 next_offset。"
      "要找特定技能请用 search_skills；确定要用某个技能后再用 get_skill_instructions 读正文。",
      {"filter": {"type": "string", "description": "按名字/描述做搜索，等价于 search_skills，可选"},
       "category": {"type": "string", "description": "按分类过滤，如 frontend / 3d-rendering / scientific-research"},
       "tag": {"type": "string", "description": "按标签过滤，可选"},
       "limit": {"type": "integer", "description": "每页条数，默认 20，最大 100"},
       "offset": {"type": "integer", "description": "分页偏移，默认 0"},
       "full_desc": {"type": "boolean", "description": "返回完整描述，默认 false（裁剪到 200 字符）"}}),

    # ---------- 渐进式加载 L1 / L2 / L3 ----------
    T("search_skills",
      "【L1 发现】按关键词搜索中心库技能，支持中文查询（会自动匹配英文描述）"
      "和分类过滤，按相关度排序、分页返回，只含元数据不含正文。"
      "任务开始时先用它找出该用哪些技能。",
      {"query": {"type": "string", "description": "关键词，如『三维 渲染』『相机标定』『react 测试』"},
       "category": {"type": "string", "description": "限定分类，可选"},
       "limit": {"type": "integer", "description": "每页条数，默认 10，最大 50"},
       "offset": {"type": "integer", "description": "分页偏移，默认 0"}},
      ["query"]),

    T("get_skill_metadata",
      "【L1 详情】取单个技能的完整元数据：版本、许可证、分类、标签、依赖、上游来源、"
      "兼容性声明、SKILL.md 体积和可用资源目录。不返回正文。"
      "决定要不要加载某技能前先看这个。",
      {"name": {"type": "string", "description": "技能名（中心库目录名）"}},
      ["name"]),

    T("get_skill_instructions",
      "【L2 加载】读取某个技能的 SKILL.md 正文指令。默认最多 8000 字符，"
      "超长时返回 truncated 和 next_offset，可分段续读。"
      "只在确定当前任务需要该技能时调用 —— 不要一次性读取多个技能。",
      {"name": {"type": "string", "description": "技能名"},
       "max_chars": {"type": "integer", "description": "本次最多返回字符数，默认 8000"},
       "offset": {"type": "integer", "description": "续读偏移，默认 0"}},
      ["name"]),

    T("list_skill_resources",
      "【L3 索引】列出某个技能附带哪些资源（references / scripts / examples / assets 等）"
      "及各自大小，只列清单不读内容。按需加载的第三层。",
      {"name": {"type": "string", "description": "技能名"}},
      ["name"]),

    T("read_skill_resource",
      "【L3 加载】读取某个技能下的一个资源文件（如 references/xxx.md、scripts/xxx.py）。"
      "只能读该技能目录内的文件，默认最多 12000 字符，超长可分段续读。"
      "详细技术资料、公式、代码示例应通过它按需读取，而不是全量塞进上下文。",
      {"name": {"type": "string", "description": "技能名"},
       "path": {"type": "string", "description": "技能目录内的相对路径，如 references/evidence.md"},
       "max_chars": {"type": "integer", "description": "本次最多返回字符数，默认 12000"},
       "offset": {"type": "integer", "description": "续读偏移，默认 0"}},
      ["name", "path"]),

    T("list_categories",
      "列出技能分类体系及每个分类下有哪些技能。用于了解中心库整体覆盖，"
      "或按分类挑选任务需要的技能。"),

    # ---------- 质量与治理 ----------
    T("validate_skill",
      "按 Agent Skills 规范校验技能：frontmatter 完整性、name/description 规范、"
      "正文引用的文件是否存在。导入新技能后或排查技能不生效时用。",
      {"name": {"type": "string", "description": "技能名；不填则校验全部（最多 100 个）"}}),

    T("detect_duplicates",
      "检测中心库里的重复技能：SKILL.md 内容完全相同、描述高度相似、"
      "或上游来源相同。用于清理冗余，避免上下文里出现功能重叠的技能。",
      {"threshold": {"type": "number", "description": "描述相似度阈值 0~1，默认 0.82"}}),

    T("check_dependencies",
      "检查技能依赖：catalog 里声明的硬依赖（depends_on）是否都在中心库、正文里跨目录链接到的技能，"
      "以及正文显式标注的相关技能（related，软关系，不算依赖）。返回加载顺序。",
      {"name": {"type": "string", "description": "技能名"}},
      ["name"]),

    T("check_compatibility",
      "检查技能兼容性：版本、许可证、声明的运行前提、附带的脚本运行时、"
      "以及当前挂载到了哪些 agent。",
      {"name": {"type": "string", "description": "技能名"},
       "agent": {"type": "string", "description": "检查是否挂载到指定 agent，可选"}},
      ["name"]),

    T("set_skill_metadata",
      "设置技能的人工元数据：分类、标签、依赖、上游来源、备注。"
      "标签决定技能能否被中文查询搜到 —— 英文描述的技能应补上中文标签。"
      "传了 categories 视为人工分类，之后不会被自动分类覆盖。",
      {"name": {"type": "string", "description": "技能名"},
       "categories": {"type": "array", "items": {"type": "string"},
                      "description": "分类 id 列表，可选"},
       "tags": {"type": "array", "items": {"type": "string"}, "description": "标签列表，可选"},
       "depends_on": {"type": "array", "items": {"type": "string"}, "description": "依赖的技能名，可选"},
       "upstream": {"type": "object", "description": "上游来源，如 {\"type\":\"git\",\"ref\":\"https://...\"}，可选"},
       "notes": {"type": "string", "description": "备注，可选"}},
      ["name"]),

    T("detect_conflicts",
      "轻量冲突检测，只报有明确依据的三类：多个技能同时声称自己负责调度 Worker、"
      "技能正文明确写了不要启用另一个技能、project-only 技能被逐个挂载到多个 agent。"
      "整目录链接的 agent 可见全部技能属于挂载机制，Project Profile 不是能力白名单，均不计为冲突。"
      "不做自然语言语义矛盾判断（那类判断没有可靠依据）。"),

    T("backfill_metadata",
      "批量补全技能元数据，只写能验证的字段（版本、许可证、上游来源、内容哈希）。"
      "来源：SKILL.md frontmatter、技能目录内的安装记录文件、安装记录库（只读）。"
      "查不到的保持 unknown，不编造；已有值不覆盖。默认 dry_run=true 只预览。",
      {"dry_run": {"type": "boolean", "description": "只预览不写入，默认 true"}}),

    T("metadata_coverage",
      "统计元数据覆盖度：版本、许可证、上游来源、标签、依赖、分类各有多少技能已知。"
      "用来判断哪些信息还是空白。"),

    T("verify_project_effect",
      "只读诊断：报告某个项目技能配置（Profile）与各 Agent 可见技能的差异。"
      "Profile 是按需发现与推荐技能的资源集合，不是能力白名单，不限制 Agent 可访问范围；"
      "返回的 enforced 字段仅描述可见范围是否与 Profile 一致，不代表要求强制隔离。",
      {"project": {"type": "string", "description": "项目 id"},
       "agent": {"type": "string", "description": "只看某个 agent，可选"}},
      ["project"]),

    T("check_updates",
      "本地更新/漂移检查（只读、不联网）：把 catalog 记录的 content_hash 与当前技能目录比对，"
      "报告哪些技能在登记后被本地改动（modified）、哪些一致（unchanged）、哪些无记录（unknown）。",
      {"name": {"type": "string", "description": "只看某个 skill，可选"}}),

    T("check_upstream_updates",
      "上游更新检测（只读，需联网查询 GitHub API）：对记录了 GitHub 仓库+commit+路径的技能，"
      "比对上游最新 commit 与记录 commit，返回 up_to_date / update_available / unknown / error。"
      "未设置 GITHUB_TOKEN 时受匿名限流（60 次/小时）。",
      {"name": {"type": "string", "description": "只看某个 skill，可选"}}),

    # ---------- 项目技能配置 ----------
    T("list_projects",
      "列出所有项目技能配置（Project Skill Profile）及各自启用、缺失的技能。"
      "不同项目可以有不同的技能集合，不需要复制技能文件。"),

    T("get_project_profile",
      "取某个项目的技能配置：声明的技能、被禁用的技能、依赖解析后的集合、"
      "以及中心库里缺失的技能。Profile 是按需发现与推荐技能的资源集合，"
      "不是能力白名单，不限制 Agent 可访问范围；派发任务时用它推荐该任务可加载哪些技能。",
      {"project": {"type": "string", "description": "项目 id，如 saot / web-app"}},
      ["project"]),

    T("set_project_profile",
      "创建或更新项目技能配置。skills 传技能名列表（引用中心库，不复制文件）。"
      "Profile 是按需发现与推荐技能的资源集合，不是能力白名单，不限制 Agent 可访问范围。"
      "disabled 里的技能即使被依赖解析拉到也会被排除。",
      {"project": {"type": "string", "description": "项目 id"},
       "name": {"type": "string", "description": "显示名，可选"},
       "path": {"type": "string", "description": "项目目录路径，可选"},
       "skills": {"type": "array", "items": {"type": "string"}, "description": "要启用的技能名列表，可选"},
       "disabled": {"type": "array", "items": {"type": "string"}, "description": "要禁用的技能名列表，可选"},
       "recommend": {"type": "array", "items": {"type": "string"}, "description": "备选技能名列表，可选"},
       "notes": {"type": "string", "description": "备注，可选"}},
      ["project"]),

    T("remove_project_profile",
      "【破坏性】删除一个项目技能配置。只删配置，中心库和任何 agent 目录都不动。",
      {"project": {"type": "string", "description": "项目 id"}},
      ["project"]),

    T("export_project_profile",
      "把项目技能配置导出成可移植 JSON（只含技能名），用于跨机器或跨 Agent 复用。",
      {"project": {"type": "string", "description": "项目 id"}},
      ["project"]),

    T("import_project_profile",
      "导入一份项目技能配置 JSON。导入方按自己的中心库解析技能名，"
      "中心库里没有的会在返回里列为 missing。",
      {"profile": {"type": "object", "description": "export_project_profile 返回的 JSON"},
       "overwrite": {"type": "boolean", "description": "同名配置已存在时是否覆盖，默认 false"}},
      ["profile"]),

    T("recommend_skills_for_project",
      "按项目目录里的真实信号（依赖清单、文件类型）推荐技能，按相关度排序。"
      "新建项目或不确定该启用哪些技能时用。",
      {"path": {"type": "string", "description": "项目目录的绝对路径"},
       "limit": {"type": "integer", "description": "返回条数，默认 15"}},
      ["path"]),

    # ---------- catalog.json 备份与回滚 ----------
    T("list_catalog_backups",
      "列出 catalog.json 的历史备份快照（含 revision、时间、sha256、大小）。"
      "逻辑元数据（分类/标签/项目配置）被改坏时，用它可以找回之前的版本。",
      {"limit": {"type": "integer", "description": "返回最近几条，默认 20"}}),

    T("verify_catalog_backup",
      "校验某个 catalog.json 备份快照：重算 sha256 并与记录比对，确认文件没被改动。",
      {"id": {"type": "string", "description": "备份快照 id，来自 list_catalog_backups"}},
      ["id"]),

    T("rollback_catalog",
      "【破坏性】把 catalog.json 回滚到某个已校验的备份快照。"
      "回滚前会自动把当前版本再存一份快照，校验不通过则拒绝回滚。",
      {"id": {"type": "string", "description": "要回滚到的备份快照 id"},
       "verify": {"type": "boolean", "description": "是否先校验 sha256，默认 true"}},
      ["id"]),

    T("agent_skills",
      "查看某个 agent 具体挂了哪些 skill。默认分页（每页 30），"
      "只要名字和类型（link / copy）。用户问『Codex 现在有哪些 skill』时用。",
      {"agent": {"type": "string", "description": "agent id，如 workbuddy / codex / cursor"},
       "filter": {"type": "string", "description": "按 skill 名过滤，可选"},
       "limit": {"type": "integer", "description": "每页条数，默认 30，最大 200"},
       "offset": {"type": "integer", "description": "分页偏移，默认 0"}},
      ["agent"]),

    T("diagnose",
      "跑一次完整体检，返回问题清单：死链、实体副本、agent 自己装的未收编 skill、MCP 配置漂移等。"
      "每条带级别和可执行的修复动作。",
      {"level": {"type": "string", "enum": ["all", "error", "warn"],
                 "description": "只看某个级别，默认 all"}}),

    T("scan_path",
      "扫描一个目录或 zip 包，找出里面的 skill（含 SKILL.md 的目录），并标出哪些还没进中心库。"
      "用户说『我下载了个 skill 帮我装上』时先调这个。",
      {"path": {"type": "string", "description": "目录路径，或 zip 文件路径"},
       "depth": {"type": "integer", "description": "扫描深度，默认 3"}},
      ["path"]),

    T("import_skill",
      "把 skill 导入中心库。传 scan_path 返回的 name 和 path。"
      "源在某个 agent 目录里时，导入后原位置会自动改成链接。",
      {"name": {"type": "string", "description": "skill 名字"},
       "path": {"type": "string", "description": "skill 目录的完整路径"},
       "agent": {"type": "string", "description": "如果是从某个 agent 目录导入的，填 agent id"}},
      ["name", "path"]),

    T("distribute_skills",
      "把中心库现有的所有 skill 补齐到所有启用的 agent（缺哪个补哪个，只建链接）。"
      "新导入 skill 之后必须调这个，否则其它 agent 用不到。"),

    T("link_agent_skills",
      "把某个 agent 目录下的实体副本批量转成指向中心库的链接（省磁盘、保证版本一致）。"
      "diagnose 报『X 有 N 个 skill 存的是实体副本』时用。",
      {"agent": {"type": "string", "description": "agent id"}}, ["agent"]),

    T("adopt_agent_skills",
      "把某个 agent 里中心库没有的 skill 收编进中心库（复制过去 + 原位改链接）。"
      "diagnose 报『X 里有 N 个 skill 不在中心库』时用。",
      {"agent": {"type": "string", "description": "agent id"}}, ["agent"]),

    T("purge_broken_links",
      "清除所有指向已不存在目录的死链。只删链接本身，不碰任何实体文件。"),

    T("set_agents",
      "设置哪些 agent 纳入管理。未启用的不再参与同步和诊断统计，但文件不会被动。",
      {"enabled": {"type": "array", "items": {"type": "string"},
                   "description": "要启用的 agent id 列表"}}, ["enabled"]),

    T("git_backup",
      "把中心库的改动提交并推送到 GitHub。只有在用户明确说『推到 github』『备份并推送』时才调用，"
      "并且必须传 confirm=true —— 推送远程需要用户明确确认。",
      {"message": {"type": "string", "description": "提交说明，可选"},
       "confirm": {"type": "boolean", "description": "必须为 true，表示用户已明确确认要推送到远程仓库"}},
      ["confirm"]),

    T("git_status",
      "查看备份状态：绑定的仓库、分支、最后一次提交、有没有未提交的改动。"),

    # ---------- 单项精细操作 ----------
    T("link_skill",
      "把某个 agent 下的一个实体副本 skill 转成指向中心库的链接。",
      {"agent": {"type": "string", "description": "agent id"},
       "name": {"type": "string", "description": "skill 名字"}},
      ["agent", "name"]),

    T("unlink_skill",
      "移除某个 agent 下的一个 skill 挂载（只删链接，不动中心库源）。",
      {"agent": {"type": "string", "description": "agent id"},
       "name": {"type": "string", "description": "skill 名字"}},
      ["agent", "name"]),

    T("mount_skill",
      "把中心库的某个 skill 单独挂到某个 agent（只建链接）。",
      {"agent": {"type": "string", "description": "agent id"},
       "name": {"type": "string", "description": "skill 名字"}},
      ["agent", "name"]),

    T("adopt_skill",
      "把某个 agent 里中心库没有的单个 skill 收编进中心库（复制过去 + 原位改链接）。",
      {"agent": {"type": "string", "description": "agent id"},
       "name": {"type": "string", "description": "skill 名字"}},
      ["agent", "name"]),

    T("remove_skill",
      "【破坏性】从中心库移除一个 skill：目录移到回收区（可恢复，路径见返回的 msg），"
      "同时清理所有 agent 的挂载链接避免死链，并自动本地提交。"
      "用于用户明确说『这个 skill 我不要了』。",
      {"name": {"type": "string", "description": "要移除的 skill 名字"}},
      ["name"]),

    T("set_agent_skills",
      "精确设置某个 agent 应该挂载哪些 skill：缺的补链接、多的删链接（实体目录不碰）。"
      "传全量名字列表即可，等价于 UI 里的全选/勾选后保存。",
      {"agent": {"type": "string", "description": "agent id"},
       "names": {"type": "array", "items": {"type": "string"},
                 "description": "要挂载的 skill 名字全量列表"}},
      ["agent", "names"]),

    # ---------- MCP 配置 ----------
    T("mcp_list",
      "列出所有 MCP server 及它们分布在哪些 agent、配置是否一致。"
      "用户问『MCP 配置有没有重复』『哪个 agent 缺某个 MCP』时用。"),

    T("mcp_sync",
      "把某个 MCP server 的配置同步到其它 agent（只处理 JSON 配置，TOML 的会跳过并说明）。",
      {"server": {"type": "string", "description": "MCP server 名字"},
       "targets": {"type": "array", "items": {"type": "string"},
                   "description": "目标 agent id 列表"}},
      ["server", "targets"]),

    T("mcp_remove",
      "【破坏性】从某个 agent 的配置里删除一个 MCP server（写前自动备份）。",
      {"agent": {"type": "string", "description": "agent id"},
       "server": {"type": "string", "description": "MCP server 名字"}},
      ["agent", "server"]),

    # ---------- Agent 管理 ----------
    T("agent_probe",
      "探测一个目录是否像 agent 目录，返回 skills 路径、skill 数量、MCP 配置、插件目录。"
      "添加自定义 agent 前先调这个确认。",
      {"root": {"type": "string", "description": "要探测的目录路径"}},
      ["root"]),

    T("agent_add",
      "手动添加一个自动探测不到的 agent（装在 ~ 之外，或目录名不以 . 开头）。",
      {"label": {"type": "string", "description": "显示名称"},
       "root": {"type": "string", "description": "agent 根目录路径"}},
      ["label", "root"]),

    T("agent_remove",
      "【破坏性】把手动添加的 agent 从列表移除（只删登记配置，磁盘文件不动）。",
      {"agent": {"type": "string", "description": "agent id"}},
      ["agent"]),

    T("agents_reset",
      "【破坏性】把 agent 启用状态重置为全部启用。"),

    T("agent_cleanup",
      "【破坏性】停用某个 agent 并清理它的 MCP 配置。谨慎使用。",
      {"agent": {"type": "string", "description": "agent id"}},
      ["agent"]),

    # ---------- Git ----------
    T("git_init",
      "把中心库初始化为 git 仓库并绑定远程地址。",
      {"remote": {"type": "string", "description": "GitHub 仓库地址（https 或 git@）"}},
      ["remote"]),

    T("git_set_remote",
      "更换中心库绑定的远程仓库地址。",
      {"remote": {"type": "string", "description": "新的远程地址"}},
      ["remote"]),

    T("git_pull",
      "从 GitHub 拉取最新改动到本地中心库。"),

    T("git_ignore_broken",
      "清理 git 里残留的死链记录（文件已不在磁盘上）。"),

    # ---------- 挂载策略 / 上下文预算 / Profile 落地 ----------
    T("mount_strategies",
      "查看所有 Agent 的挂载策略矩阵（只读）：逐个 junction / 实体复制 / 整目录链接 / 无，"
      "是否支持原生 config_filter（skills.json 等）与项目级配置，以及辅助技能目录与配置文件来源。"),

    T("context_budget",
      "审计各 Agent 原生上下文常驻注入预算（只读，估算区间）：可见技能清单（name+path+description）、"
      "插件技能、MCP 工具 schema 体积，按 15k/18k/20k 阈值分级。可按 agent 只看一个。",
      {"agent": {"type": "string", "description": "只看某个 agent，可选"}}),

    T("apply_profile",
      "把项目 Profile 或全局核心基线（core-global）收敛到指定 Agent。默认 dry_run=true 只返回计划、"
      "不动磁盘；dry_run=false 且 confirm=true 才执行（写前自动备份）。",
      {"profile": {"type": "string", "description": "core-global 或项目 id"},
       "agents": {"type": "array", "items": {"type": "string"},
                  "description": "目标 agent 列表，默认全部启用"},
       "dry_run": {"type": "boolean", "description": "默认 true，仅预览"},
       "confirm": {"type": "boolean", "description": "真实执行需 true"}}),

    T("sync_global_core",
      "把全局核心基线（core-global：通用高频技能，天然排除 project-only）同步到全部启用 Agent。"
      "默认 dry_run=true 预览；dry_run=false 且 confirm=true 才执行。",
      {"agents": {"type": "array", "items": {"type": "string"}},
       "dry_run": {"type": "boolean"}, "confirm": {"type": "boolean"}}),

    T("export_project_config",
      "从项目 Profile 生成各 Agent 支持的项目级配置（.agents/skills 目录联接、.agents/skills.json、"
      "项目 settings）。默认 dry_run=true 预览；confirm=true 才写盘（写前备份）。",
      {"project": {"type": "string", "description": "项目 id"},
       "dry_run": {"type": "boolean"}, "confirm": {"type": "boolean"}},
      ["project"]),
]

# ---------------------------------------------------------------- 工具行为标注
# MCP 规范要求工具声明 annotations，OpenAI 插件目录也强制要求
# readOnlyHint / destructiveHint / openWorldHint 显式取值。
# 关键作用：让调用方知道哪些工具会改磁盘、哪些只是查询 —— 破坏性操作不该被随手调用。
# 格式：name -> (readOnly, destructive, idempotent, openWorld)
_TOOL_ANN = {
    # ---- 纯查询：不改任何东西 ----
    "hub_overview":        (True,  False, True,  False),
    "list_agents":         (True,  False, True,  False),
    "list_skills":         (True,  False, True,  False),
    "agent_skills":        (True,  False, True,  False),
    "diagnose":            (True,  False, True,  False),
    "scan_path":           (True,  False, True,  False),
    "mcp_list":            (True,  False, True,  False),
    "agent_probe":         (True,  False, True,  False),
    "git_status":          (True,  False, True,  False),

    # ---- 渐进式加载 L1/L2/L3 与治理查询：全部只读 ----
    "search_skills":           (True, False, True, False),
    "get_skill_metadata":      (True, False, True, False),
    "get_skill_instructions":  (True, False, True, False),
    "list_skill_resources":    (True, False, True, False),
    "read_skill_resource":     (True, False, True, False),
    "list_categories":         (True, False, True, False),
    "validate_skill":          (True, False, True, False),
    "detect_duplicates":       (True, False, True, False),
    "check_dependencies":      (True, False, True, False),
    "check_compatibility":     (True, False, True, False),
    "list_projects":           (True, False, True, False),
    "get_project_profile":     (True, False, True, False),
    "export_project_profile":  (True, False, True, False),
    "recommend_skills_for_project": (True, False, True, False),
    "list_catalog_backups":    (True, False, True, False),
    "verify_catalog_backup":   (True, False, True, False),
    "detect_conflicts":        (True, False, True, False),
    "metadata_coverage":       (True, False, True, False),
    "verify_project_effect":   (True, False, True, False),
    "check_updates":           (True, False, True, False),
    "check_upstream_updates":  (True, False, True, True),
    "mount_strategies":        (True, False, True, False),
    "context_budget":          (True, False, True, False),

    # ---- 元数据写入：只改 D:\devtool-hub\catalog.json，不动技能文件 ----
    "set_skill_metadata":      (False, False, True, False),
    "backfill_metadata":       (False, False, False, False),
    "set_project_profile":     (False, False, True, False),
    "import_project_profile":  (False, False, False, False),

    # ---- 新增/补齐：只往空位放东西，幂等 ----
    "import_skill":        (False, False, False, False),
    "mount_skill":         (False, False, True,  False),
    "link_skill":          (False, False, True,  False),
    "distribute_skills":   (False, False, True,  False),
    "mcp_sync":            (False, False, True,  False),
    "agent_add":           (False, False, True,  False),

    # ---- 破坏性：删链接、删配置、改结构，执行前要确认 ----
    "unlink_skill":        (False, True,  True,  False),
    "link_agent_skills":   (False, True,  True,  False),
    "adopt_skill":         (False, True,  False, False),
    "adopt_agent_skills":  (False, True,  False, False),
    "purge_broken_links":  (False, True,  True,  False),
    "remove_skill":        (False, True,  True,  False),
    "set_agent_skills":    (False, True,  True,  False),
    "set_agents":          (False, True,  True,  False),
    "mcp_remove":          (False, True,  True,  False),
    "agent_remove":        (False, True,  True,  False),
    "agents_reset":        (False, True,  True,  False),
    "agent_cleanup":       (False, True,  True,  False),
    "git_ignore_broken":   (False, True,  True,  False),
    "remove_project_profile": (False, True, True, False),
    "rollback_catalog":    (False, True,  True,  False),
    "apply_profile":       (False, True,  False, False),
    "sync_global_core":    (False, True,  False, False),
    "export_project_config": (False, True, False, False),

    # ---- 涉及网络：会跟 GitHub 通信 ----
    "git_backup":          (False, False, False, True),
    "git_init":            (False, False, False, True),
    "git_set_remote":      (False, False, False, True),
    "git_pull":            (False, False, False, True),
}

for _t in TOOLS:
    _a = _TOOL_ANN.get(_t["name"])
    if _a:
        _ro, _de, _idem, _ow = _a
        _t["annotations"] = {
            "readOnlyHint": _ro,
            "destructiveHint": _de,
            "idempotentHint": _idem,
            "openWorldHint": _ow,
        }

# 会改动磁盘/配置的工具：跨进程串行加锁；成功后只对本次改动路径做自动本地提交。
# 默认不推送远程 —— 推送只在 hub.auto_push_enabled() 为真（用户显式授权）时发生。
# git_* 工具自己管理仓库状态，不参与这里的自动提交。
MCP_WRITE_TOOLS = frozenset({
    "import_skill", "distribute_skills", "link_agent_skills", "adopt_agent_skills",
    "purge_broken_links", "set_agents", "link_skill", "unlink_skill", "mount_skill",
    "adopt_skill", "remove_skill", "set_agent_skills", "mcp_sync", "mcp_remove",
    "agent_add", "agent_remove", "agents_reset", "agent_cleanup",
    "set_skill_metadata", "set_project_profile", "remove_project_profile",
    "import_project_profile", "rollback_catalog", "backfill_metadata",
    "apply_profile", "sync_global_core", "export_project_config",
})



# ---------------------------- 具体实现 ----------------------------

def do_overview(_):
    s = hub.scan()
    st = s["stats"]
    return {
        "中心库": {"路径": s["central"]["dir"], "skill 数": st["central_skills"]},
        "agent": {"检测到": st["agents"], "已启用": st.get("agents_enabled")},
        "挂载点": st["mounts"],
        "问题": {"错误": st["issues_error"], "警告": st["issues_warn"], "提示": st["issues_info"]},
        "其他": {"实体副本": st["copies"], "死链": st["broken"],
                 "MCP server": st["mcp_servers"], "插件": st["plugins"]},
        "说明": [n["title"] for n in s.get("notes", [])],
    }


def do_agents(a):
    s = hub.scan()
    rows = []
    for ag in s["agents"]:
        if a.get("only_enabled") and not ag["enabled"]:
            continue
        rows.append({"id": ag["id"], "名称": ag["label"], "启用": ag["enabled"],
                     "skill 数": ag["skill_count"], "MCP": ag["mcp_count"],
                     "插件": ag["plugin_count"], "路径": ag["root"]})
    rows.sort(key=lambda r: (-int(r["启用"]), -r["skill 数"]))
    return {"总数": len(rows), "agent": rows}


def do_skills(a):
    """L1 发现：默认分页，一次最多 20 条，只给 name + 简短描述 + 分类。

    保留原来的 filter 参数；新增 category / tag / offset。
    要精确找技能请用 search_skills。
    """
    if a.get("filter"):
        # filter 是子串匹配，交给 catalog 的索引统一处理，避免两套逻辑
        return catalog.search_skills(a["filter"],
                                     category=a.get("category") or "",
                                     limit=int(a.get("limit") or 20),
                                     offset=int(a.get("offset") or 0))
    return catalog.skill_index(category=a.get("category") or "",
                               tag=a.get("tag") or "",
                               limit=int(a.get("limit") or 20),
                               offset=int(a.get("offset") or 0),
                               full_desc=bool(a.get("full_desc")))


def do_agent_skills(a):
    aid = a["agent"]
    s = hub.scan()
    ms = [m for m in s["mounts"] if m["agent"] == aid]
    if not ms:
        return {"error": f"没有找到 agent: {aid}",
                "可用 agent": [x["id"] for x in s["agents"]]}
    f = (a.get("filter") or "").strip().lower()
    rows = sorted((m for m in ms if not f or f in m["name"].lower()),
                  key=lambda x: x["name"])
    total = len(rows)
    off = _clamp(a.get("offset"), 0, 0, 10 ** 6)
    lim = _clamp(a.get("limit"), 30, 1, 200)
    page = rows[off:off + lim]
    return {"agent": aid, "总数": total, "offset": off, "limit": lim, "数量": len(page),
            "next_offset": off + len(page) if off + len(page) < total else None,
            "skill": [{"name": m["name"], "类型": m["kind"]} for m in page]}


def do_diagnose(a):
    s = hub.scan()
    lv = a.get("level") or "all"
    items = [i for i in s["issues"] if lv == "all" or i["level"] == lv]
    out = []
    for i in items:
        d = {"级别": i["level"], "类型": i["kind"], "问题": i["title"], "说明": i["detail"]}
        if i.get("names"):
            d["涉及 skill"] = i["names"][:30]
        if i.get("agent"):
            d["agent"] = i["agent"]
        if i.get("fix"):
            d["可修复"] = i["fix"]["action"]
            d["修复参数"] = i["fix"]["payload"]
        out.append(d)
    return {"问题数": len(out), "问题": out,
            "说明": [{"标题": n["title"], "详情": n["detail"]} for n in s.get("notes", [])]}


def do_scan(a):
    found, err = hub.scan_skills_under(Path(a["path"]), max_depth=int(a.get("depth") or 3))
    if err:
        return {"ok": False, "error": err}
    return {"ok": True, "找到": len(found),
            "未收录": sum(1 for f in found if not f["in_central"]),
            "skill": [{"name": f["name"], "path": f["path"], "在中心库": f["in_central"],
                       "来源": f["agent"] or ("压缩包" if f["from_zip"] else "外部目录"),
                       "大小": f["size_text"]} for f in found]}


def do_import(a):
    item = {"name": a["name"], "path": a["path"], "agent": a.get("agent")}
    ok, msg = hub.act_skill_import({"items": [item]})
    return {"ok": ok, "msg": msg,
            "下一步": "调 distribute_skills 让所有 agent 都能用" if ok else None}


def do_distribute(_):
    ok, msg = hub.act_skill_distribute({})
    return {"ok": ok, "msg": msg}


def do_link(a):
    ok, msg = hub.act_skill_link_agent({"agent": a["agent"]})
    return {"ok": ok, "msg": msg}


def do_adopt(a):
    ok, msg = hub.act_skill_adopt_agent({"agent": a["agent"]})
    return {"ok": ok, "msg": msg}


def do_purge(_):
    ok, msg = hub.act_skill_purge_broken({})
    return {"ok": ok, "msg": msg}


def do_set_agents(a):
    ok, msg = hub.act_set_agents({"enabled": a["enabled"]})
    return {"ok": ok, "msg": msg}


def do_git_backup(a):
    # 推送远程需要用户明确授权：未传 confirm=true 时拒绝，不做任何提交或推送。
    if a.get("confirm") is not True:
        return {"ok": False,
                "error": "推送远程需要用户明确确认。先向用户确认，再用 confirm=true 重试。"}
    c_ok, c_msg = hub.act_git_commit({"message": a.get("message") or ""})
    p_ok, p_msg = hub.act_git_push({"confirm": True})
    return {"ok": bool(c_ok and p_ok),
            "提交": {"ok": c_ok, "msg": c_msg}, "推送": {"ok": p_ok, "msg": p_msg}}


def do_git_status(_):
    g = hub.git_state()
    return {"是否仓库": g["is_repo"], "远程": g["remote"], "分支": g["branch"],
            "提交数": g["commit_count"], "最后一次": g.get("last"),
            "待提交": len(g["dirty"]) + len(g["untracked"]) + len(g["staged"]),
            "变更": (g["dirty"] + g["untracked"] + g["staged"])[:20]}


def do_link_skill(a):
    ok, msg = hub.act_skill_link({"agent": a["agent"], "name": a["name"]})
    return {"ok": ok, "msg": msg}


def do_unlink_skill(a):
    ok, msg = hub.act_skill_unlink({"agent": a["agent"], "name": a["name"]})
    return {"ok": ok, "msg": msg}


def do_mount_skill(a):
    ok, msg = hub.act_skill_mount({"agent": a["agent"], "name": a["name"]})
    return {"ok": ok, "msg": msg}


def do_adopt_skill(a):
    ok, msg = hub.act_skill_adopt({"agent": a["agent"], "name": a["name"]})
    return {"ok": ok, "msg": msg}


def do_remove_skill(a):
    ok, msg = hub.act_skill_remove({"name": a["name"]})
    return {"ok": ok, "msg": msg,
            "提示": "目录在回收区，需要时可重新导入" if ok else None}


def do_set_agent_skills(a):
    ok, msg = hub.act_skill_set_agent({"agent": a["agent"], "names": a["names"]})
    return {"ok": ok, "msg": msg}


def do_mcp_list(_):
    s = hub.scan()
    try:
        import mcp_audit
        ma = mcp_audit.summary(s)
        audit_by_srv = {r["server"]: r for r in ma.get("servers") or []}
    except Exception:
        audit_by_srv, ma = {}, {}
    out = []
    for srv, per in sorted(s["mcp"].items(), key=lambda x: -len(x[1])):
        cfgs = {ag: e[0]["cfg"] for ag, e in per.items()}
        uniq = {json.dumps(c, sort_keys=True, ensure_ascii=False) for c in cfgs.values()}
        row = {"server": srv, "agent 数": len(per), "分布": sorted(per.keys()),
               "配置一致": len(uniq) == 1, "配置版本数": len(uniq)}
        ar = audit_by_srv.get(srv)
        if ar:
            sb = ar.get("schema_bytes")
            row.update({
                "工具数": ar.get("tools"),
                "schema_KB": round(sb / 1024, 1) if sb else None,
                "体积级别": ar.get("level"),
                "探测": "ok" if ar.get("ok") else (ar.get("error") or "未探测"),
                "估算tokens": ([ar.get("token_est_low"), ar.get("token_est_high")]
                             if ar.get("ok") else None),
            })
        out.append(row)
    return {"server 总数": len(out), "server": out,
            "schema_audit": {
                "cache_present": bool(ma.get("cache_present")),
                "generated": ma.get("generated"),
                "note": "工具数与 schema 体积来自 `python mcp_audit.py --probe` 的缓存；"
                        "本工具只读缓存，不启动子进程、不改任何 MCP 配置。",
            }}


def do_mount_strategies(_):
    import mount_strategies as ms
    rows = ms.strategy_matrix()
    return {"agents": rows, "count": len(rows),
            "note": "strategy: per_skill_junction / copy_mount / whole_dir_link / none；"
                    "config_filter 是可选的原生过滤方言；所有写操作默认 dry-run。"}


def do_context_budget(a):
    import budget
    return budget.audit(agent=a.get("agent") or "")


def do_apply_profile(a):
    import profiles
    return profiles.apply_profile(a)


def do_sync_global_core(a):
    import profiles
    payload = dict(a or {})
    payload["profile"] = "core-global"
    return profiles.apply_profile(payload)


def do_export_project_config(a):
    import profiles
    return profiles.export_project_config(a["project"], dry_run=a.get("dry_run", True),
                                          confirm=a.get("confirm") is True)


def do_mcp_sync(a):
    ok, msg = hub.act_mcp_sync({"server": a["server"], "targets": a["targets"]})
    return {"ok": ok, "msg": msg}


def do_mcp_remove(a):
    ok, msg = hub.act_mcp_remove({"agent": a["agent"], "server": a["server"]})
    return {"ok": ok, "msg": msg}


def do_agent_probe(a):
    ok, msg = hub.act_agent_probe({"root": a["root"]})
    return {"ok": ok, "探测结果": json.loads(msg) if ok else msg}


def do_agent_add(a):
    ok, msg = hub.act_agent_add({"label": a["label"], "root": a["root"]})
    return {"ok": ok, "msg": msg}


def do_agent_remove(a):
    ok, msg = hub.act_agent_remove({"agent": a["agent"]})
    return {"ok": ok, "msg": msg}


def do_agents_reset(_):
    ok, msg = hub.act_agents_reset({})
    return {"ok": ok, "msg": msg}


def do_agent_cleanup(a):
    ok, msg = hub.act_agent_cleanup({"agent": a["agent"]})
    return {"ok": ok, "msg": msg}


def do_git_init(a):
    ok, msg = hub.act_git_init({"remote": a["remote"]})
    return {"ok": ok, "msg": msg}


def do_git_set_remote(a):
    ok, msg = hub.act_git_set_remote({"remote": a["remote"]})
    return {"ok": ok, "msg": msg}


def do_git_pull(_):
    ok, msg = hub.act_git_pull({})
    return {"ok": ok, "msg": msg}


def do_git_ignore_broken(_):
    ok, msg = hub.act_git_ignore_broken({})
    return {"ok": ok, "msg": msg}


# ---------------- 渐进式加载 L1 / L2 / L3 ----------------

def _clamp(v, default, lo, hi):
    try:
        n = int(v)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, n))


def do_search(a):
    return catalog.search_skills(a["query"], category=a.get("category") or "",
                                 limit=_clamp(a.get("limit"), 10, 1, 50),
                                 offset=_clamp(a.get("offset"), 0, 0, 10 ** 6))


def do_meta(a):
    m = catalog.skill_meta(a["name"])
    if m is None:
        return {"ok": False, "error": f"中心库没有这个 skill: {a['name']}"}
    res = catalog.list_resources(m["name"])
    m["resources"] = {"dirs": res.get("dirs", []), "files": res.get("files", [])}
    m["skill_md_bytes"] = res.get("skill_md", {}).get("bytes", m["skill_md_bytes"])
    return {"ok": True, "skill": m}


def do_instructions(a):
    r = catalog.skill_instructions(a["name"],
                                   max_chars=_clamp(a.get("max_chars"), 8000, 500, 60000),
                                   offset=_clamp(a.get("offset"), 0, 0, 10 ** 7))
    if not r.get("ok"):
        r["ok"] = False
    return r


def do_res_list(a):
    r = catalog.list_resources(a["name"])
    if not r.get("ok"):
        r["ok"] = False
    return r


def do_res_read(a):
    r = catalog.read_resource(a["name"], a["path"],
                              max_chars=_clamp(a.get("max_chars"), 12000, 500, 80000),
                              offset=_clamp(a.get("offset"), 0, 0, 10 ** 7))
    if not r.get("ok"):
        r["ok"] = False
    return r


def do_categories(_):
    return catalog.categories_overview()


# ---------------- 质量与治理 ----------------

def do_validate(a):
    name = (a.get("name") or "").strip()
    if name:
        r = catalog.validate_skill(name)
        if not r.get("ok"):
            r["ok"] = False
        return r
    return catalog.validate_all(limit=100)


def do_dupes(a):
    try:
        th = float(a.get("threshold") or 0.82)
    except (TypeError, ValueError):
        th = 0.82
    return catalog.detect_duplicates(max(0.5, min(1.0, th)))


def do_deps(a):
    r = catalog.check_dependencies(a["name"])
    if not r.get("ok"):
        r["ok"] = False
    return r


def do_compat(a):
    r = catalog.check_compatibility(a["name"], agent=a.get("agent") or "")
    if not r.get("ok"):
        r["ok"] = False
    return r


def do_set_meta(a):
    r = catalog.set_skill_meta(
        a["name"],
        categories=a.get("categories"),
        tags=a.get("tags"),
        depends_on=a.get("depends_on"),
        upstream=a.get("upstream"),
        notes=a.get("notes"),
    )
    if not r.get("ok"):
        r["ok"] = False
    return r


# ---------------- 项目技能配置 ----------------

def do_projects(_):
    return catalog.list_projects()


def do_project_get(a):
    r = catalog.get_project(a["project"])
    if not r.get("ok"):
        r["ok"] = False
    return r


def do_project_set(a):
    r = catalog.set_project(a["project"], name=a.get("name") or "", path=a.get("path") or "",
                            skills=a.get("skills"), disabled=a.get("disabled"),
                            recommend=a.get("recommend"), notes=a.get("notes"))
    if not r.get("ok"):
        r["ok"] = False
    return r


def do_project_remove(a):
    r = catalog.remove_project(a["project"])
    if not r.get("ok"):
        r["ok"] = False
    return r


def do_project_export(a):
    r = catalog.export_project(a["project"])
    if not r.get("ok"):
        r["ok"] = False
    return r


def do_project_import(a):
    r = catalog.import_project(a["profile"], overwrite=bool(a.get("overwrite")))
    if not r.get("ok"):
        r["ok"] = False
    return r


def do_recommend(a):
    r = catalog.recommend_for_path(a["path"], limit=_clamp(a.get("limit"), 15, 1, 60))
    if not r.get("ok"):
        r["ok"] = False
    return r


# ---------------- catalog.json 备份与回滚 ----------------

def do_catalog_backups(a):
    return catalog.list_catalog_backups(limit=_clamp(a.get("limit"), 20, 1, 200))


def do_catalog_verify(a):
    r = catalog.verify_catalog_backup(a["id"])
    if not r.get("ok"):
        r["ok"] = False
    return r


def do_catalog_rollback(a):
    r = catalog.rollback_catalog(a["id"], verify=bool(a.get("verify", True)))
    if not r.get("ok"):
        r["ok"] = False
    return r


# ---------------- P1：冲突检测 / 元数据补全 / profile 生效验证 ----------------

def do_conflicts(_):
    return catalog.detect_conflicts()


def do_backfill(a):
    r = catalog.backfill_metadata(dry_run=bool(a.get("dry_run", True)))
    if not r.get("ok"):
        r["ok"] = False
    return r


def do_coverage(_):
    return catalog.metadata_coverage()


def do_verify_effect(a):
    r = catalog.verify_project_effect(a["project"], agent=a.get("agent") or "")
    if not r.get("ok"):
        r["ok"] = False
    return r


def do_check_updates(a):
    r = catalog.check_updates(a.get("name") or "")
    if not r.get("ok"):
        r["ok"] = False
    return r


def do_check_upstream(a):
    r = catalog.check_upstream_updates(a.get("name") or "")
    if not r.get("ok"):
        r["ok"] = False
    return r


HANDLERS = {
    "hub_overview": do_overview, "list_agents": do_agents, "list_skills": do_skills,
    "agent_skills": do_agent_skills, "diagnose": do_diagnose, "scan_path": do_scan,
    "import_skill": do_import, "distribute_skills": do_distribute,
    "link_agent_skills": do_link, "adopt_agent_skills": do_adopt,
    "purge_broken_links": do_purge, "set_agents": do_set_agents,
    "git_backup": do_git_backup, "git_status": do_git_status,
    # 渐进式加载
    "search_skills": do_search, "get_skill_metadata": do_meta,
    "get_skill_instructions": do_instructions,
    "list_skill_resources": do_res_list, "read_skill_resource": do_res_read,
    "list_categories": do_categories,
    # 治理
    "validate_skill": do_validate, "detect_duplicates": do_dupes,
    "check_dependencies": do_deps, "check_compatibility": do_compat,
    "set_skill_metadata": do_set_meta,
    "detect_conflicts": do_conflicts,
    "backfill_metadata": do_backfill,
    "metadata_coverage": do_coverage,
    "verify_project_effect": do_verify_effect,
    "check_updates": do_check_updates,
    "check_upstream_updates": do_check_upstream,
    # 项目技能配置
    "list_projects": do_projects, "get_project_profile": do_project_get,
    "set_project_profile": do_project_set, "remove_project_profile": do_project_remove,
    "export_project_profile": do_project_export, "import_project_profile": do_project_import,
    "recommend_skills_for_project": do_recommend,
    # catalog 备份与回滚
    "list_catalog_backups": do_catalog_backups,
    "verify_catalog_backup": do_catalog_verify,
    "rollback_catalog": do_catalog_rollback,
    # 单项精细操作
    "link_skill": do_link_skill, "unlink_skill": do_unlink_skill,
    "mount_skill": do_mount_skill, "adopt_skill": do_adopt_skill,
    "remove_skill": do_remove_skill, "set_agent_skills": do_set_agent_skills,
    # MCP 配置
    "mcp_list": do_mcp_list, "mcp_sync": do_mcp_sync, "mcp_remove": do_mcp_remove,
    # Agent 管理
    "agent_probe": do_agent_probe, "agent_add": do_agent_add,
    "agent_remove": do_agent_remove, "agents_reset": do_agents_reset,
    "agent_cleanup": do_agent_cleanup,
    # Git
    "git_init": do_git_init, "git_set_remote": do_git_set_remote,
    "git_pull": do_git_pull, "git_ignore_broken": do_git_ignore_broken,
    # 挂载策略 / 上下文预算 / Profile 落地
    "mount_strategies": do_mount_strategies,
    "context_budget": do_context_budget,
    "apply_profile": do_apply_profile,
    "sync_global_core": do_sync_global_core,
    "export_project_config": do_export_project_config,
}


# ---------------------------- 协议处理 ----------------------------

def handle(msg):
    method = msg.get("method")
    mid = msg.get("id")

    if method == "initialize":
        # 按 MCP 规范协商：客户端要的版本支持就用它，否则回落到我们支持的最高版本
        requested = (msg.get("params") or {}).get("protocolVersion")
        agreed = requested if requested in SUPPORTED_PROTOCOLS else PROTOCOL
        return {"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": agreed,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": SERVER_INFO,
        }}

    if method in ("notifications/initialized", "initialized"):
        return None

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}}

    if method == "tools/call":
        params = msg.get("params") or {}
        name = params.get("name")
        args = params.get("arguments") or {}
        fn = HANDLERS.get(name)
        if not fn:
            return {"jsonrpc": "2.0", "id": mid,
                    "error": {"code": -32601, "message": f"未知工具: {name}"}}
        try:
            # 写操作跨进程串行：多个 MCP 进程同时改中心库时避免读-改-写丢更新。
            # 只读工具不加锁，也不做任何自动备份 / git 操作。
            is_write = name in MCP_WRITE_TOOLS
            if is_write:
                with hub.file_lock("hub-write"):
                    before = hub._git_dirty_paths()
                    data = fn(args)
                    if isinstance(data, dict) and data.get("ok"):
                        changed = sorted(hub._git_dirty_paths() - before)
                        try:
                            hub.auto_backup(str(data.get("msg", ""))[:60], paths=changed)
                        except Exception:
                            pass
            else:
                data = fn(args)
            text = json.dumps(data, ensure_ascii=False, indent=2)
            return {"jsonrpc": "2.0", "id": mid, "result": {
                "content": [{"type": "text", "text": text}],
                "isError": bool(isinstance(data, dict) and data.get("ok") is False),
            }}
        except Exception as e:
            hub.log(f"MCP {name} 失败: {e}\n{traceback.format_exc()}")
            return {"jsonrpc": "2.0", "id": mid, "result": {
                "content": [{"type": "text",
                             "text": json.dumps({"ok": False, "error": f"{type(e).__name__}: {e}"},
                                                ensure_ascii=False)}],
                "isError": True,
            }}

    if method in ("ping",):
        return {"jsonrpc": "2.0", "id": mid, "result": {}}

    return {"jsonrpc": "2.0", "id": mid,
            "error": {"code": -32601, "message": f"未支持的方法: {method}"}}


def main():
    for d in (hub.BACKUP_DIR, hub.LOG_DIR, hub.TMP_DIR):
        d.mkdir(parents=True, exist_ok=True)
    log("已启动，等待请求")
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            log(f"收到非法 JSON: {line[:120]}")
            continue
        try:
            resp = handle(msg)
        except Exception as e:
            log(f"处理异常: {e}")
            resp = {"jsonrpc": "2.0", "id": msg.get("id"),
                    "error": {"code": -32603, "message": str(e)}}
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
