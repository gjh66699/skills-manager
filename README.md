<div align="center">

# Skills Manager

**One skill library for every AI coding agent on your machine.**

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/)
[![Zero deps](https://img.shields.io/badge/dependencies-zero-success.svg)]()
[![MCP](https://img.shields.io/badge/MCP-61_tools-8b5cf6.svg)]()
[![test](https://github.com/gjh66699/skills-manager/actions/workflows/test.yml/badge.svg)](https://github.com/gjh66699/skills-manager/actions/workflows/test.yml)
[![Stars](https://img.shields.io/github/stars/gjh66699/skills-manager?style=social)](https://github.com/gjh66699/skills-manager/stargazers)

[English](#english) · [中文](#中文)

<img src="docs/dashboard.png" alt="Skills Manager dashboard" width="100%">

```bash
git clone https://github.com/gjh66699/skills-manager.git
cd skills-manager
python hub.py            # → http://127.0.0.1:8899
```

Python 3.11+ · zero dependencies · runs entirely on your machine

</div>

---

<a name="english"></a>

## The problem

You have WorkBuddy, Codex, Cursor, Claude Code, Qoder, Trae — whatever. Each one keeps its own `skills/` folder.

- Install a skill once → it's **not** available to the others
- Same skill copied 5 times → disk bloat, version drift
- Fix a typo → edit 5 folders
- New machine → everything gone

## The fix

Every agent's `skills/` directory becomes a **junction** pointing at one central library.

```
                    ┌──────────────────────┐
                    │  Central library     │
                    │  (git repo, backed up)│
                    └──────────┬───────────┘
              ┌───────────────┼───────────────┐
              ↓               ↓               ↓
        ~/.workbuddy      ~/.codex        ~/.cursor     … any agent
          /skills          /skills         /skills
```

Install once. Every agent sees it instantly.

## Features

**Web dashboard** — single-file frontend, no build step

- **Star map** — the hub radiating to every agent; node color = health; hover for details, click to drill down
- **3D skill galaxy** — every skill is a star in a three-arm galaxy; names sharing a prefix cluster together, search flies the match to screen centre, click a star to focus it
- **Per-agent view** — toggle switch per agent, expand to pick exactly which skills to mount, select all / none
- **Per-skill view** — 3D star map (default) or dense list; actions on hover
- **Scan any directory or zip** — finds skills that never made it to the library
- **Diagnostics** — dead links, physical copies, un-adopted skills — each with a one-click fix
- **Local machine scan** — finds installed AI tools by their exe and extracts icons from them
- **GitHub backup** — writes auto-commit, push happens in the background

| Skill cards | Per-agent view |
|---|---|
| <img src="docs/skills.png" width="100%"> | <img src="docs/agents.png" width="100%"> |

**MCP server — 61 tools**

Let your agent manage skills by itself. No dashboard needed, no HTTP service required — it imports `hub.py` directly. Skills Manager only serves its own MCP server for skill management; it does **not** read, sync or modify other agents' MCP configuration files.

> "which agents are missing skills?"
> "I downloaded a skill to D:\Downloads\xxx.zip, install it"
> "validate every skill in the library"
> "back up skills to github"

## Install

Python 3.11+. **Zero third-party dependencies** — the MCP server speaks the stdio protocol directly.

```bash
git clone https://github.com/gjh66699/skills-manager.git
cd skills-manager
python hub.py --port 8899
```

Open http://127.0.0.1:8899

Point the library somewhere else:

```bash
python hub.py --port 8899 --central "D:\my-skills"
```

## Connect via MCP

```json
{
  "mcpServers": {
    "skills-manager": {
      "command": "python",
      "args": ["<skills-manager-dir>/mcp_server.py"]
    }
  }
}
```

Every tool declares MCP `annotations` (`readOnlyHint` / `destructiveHint` / `idempotentHint` / `openWorldHint`),
so an agent can tell a query from an irreversible write before calling it:
**31 read-only · 17 destructive · 4 networked · 9 additive**.

```bash
python -m unittest discover -s tests -v    # self-check the tool schema
```

| Category | Tools |
|---|---|
| Query | `hub_overview` `list_agents` `list_skills` `agent_skills` `git_status` |
| Diagnose | `diagnose` `scan_path` `agent_probe` |
| Skills (bulk) | `import_skill` `distribute_skills` `link_agent_skills` `adopt_agent_skills` `purge_broken_links` `set_agent_skills` |
| Skills (single) | `mount_skill` `unlink_skill` `link_skill` `adopt_skill` `remove_skill` |
| Agents | `set_agents` `agent_add` `agent_remove` `agents_reset` `agent_cleanup` |
| Git | `git_init` `git_set_remote` `git_pull` `git_ignore_broken` `git_backup` |
| Progressive loading | `search_skills` `get_skill_metadata` `get_skill_instructions` `list_skill_resources` `read_skill_resource` `list_categories` |
| Governance | `validate_skill` `detect_duplicates` `check_dependencies` `check_compatibility` `set_skill_metadata` `detect_conflicts` `backfill_metadata` `metadata_coverage` `verify_project_effect` `check_updates` `check_upstream_updates` |
| Project profiles | `list_projects` `get_project_profile` `set_project_profile` `remove_project_profile` `export_project_profile` `import_project_profile` `recommend_skills_for_project` |
| Catalog backups | `list_catalog_backups` `verify_catalog_backup` `rollback_catalog` |
| Mount strategies & budget | `mount_strategies` `context_budget` |
| Global core & profile apply | `apply_profile` `sync_global_core` `export_project_config` |

Destructive tools say so in their description. Deleting a skill **moves it to a trash folder** — never `rm`.

### Run in Docker

```bash
docker build -t skills-manager .
docker run --rm -i skills-manager          # stdio MCP server on stdin/stdout
```

The image ships `mcp_server.py` (plus `hub.py`, `catalog.py`, `catalog.json`) on `python:3.12-slim`
with a one-skill demo library at `/data/skills`. Mount your own library at `/data/skills` to use real data;
the web dashboard (`hub.py`) is not part of the image.

## Progressive skill loading

Agents should not carry the whole library in context. Skills are served in three
levels, each a separate call:

| Level | Tool | Returns |
|---|---|---|
| L1 discover | `search_skills` / `list_skills` | name, short description, categories, version — paginated, no body |
| L1 detail | `get_skill_metadata` | version, license, dependencies, upstream, resource list |
| L2 instructions | `get_skill_instructions` | SKILL.md body, truncated with `next_offset` |
| L3 resources | `list_skill_resources` → `read_skill_resource` | one reference or script at a time |

Search understands Chinese queries against English descriptions, and indexes the
first part of each body, so a skill whose frontmatter is English and whose body
is Chinese is still findable. A full discover → load → read cycle costs about
13 KB; the library's SKILL.md files total roughly 1.3 MB.

Logical metadata — categories, tags, dependencies, upstream, versions — lives in
`catalog.json` next to `hub.py`. It never moves or copies a skill directory.

## Read-only adapter

`mcp_readonly.py` exposes 27 read-only tools for coordinators and workers that
must not modify the library. It refuses to start if any allowlisted tool is not
annotated `readOnlyHint`, so a later annotation change fails closed instead of
silently opening a write path.

```json
{
  "mcpServers": {
    "skills-manager-readonly": {
      "command": "python",
      "args": ["<skills-manager-dir>/mcp_readonly.py"]
    }
  }
}
```

## Mount strategies & context budget

Every agent gets its own way of limiting which skills it sees — one adapter, no per-agent special cases:

| Strategy | Agents | How it works |
|---|---|---|
| `per_skill_junction` | 15 enabled agents (Codex, WorkBuddy, CodeBuddy, …) | add/remove junctions only; never touches real directories or the central library |
| `copy_mount` | `COPY_MOUNT_AGENTS` (e.g. `antigravity-cli`) | managed copies; removals move to `backup/<ts>/` for rollback |
| `whole_dir_link` | agents whose `skills/` is a junction to the central library | reported as `dir-link`; can be narrowed by a native `config_filter` (e.g. Antigravity `skills.json` `include_only` / `exclude`) or switched to per-skill junctions after a `--dry-run` preview |
| `config_filter` (optional) | Antigravity manifest, Codex `[[skills.config]]`, Claude `skillOverrides`, Copilot `disabledSkills`, OpenCode `permission.skill` | native allow/deny configuration, no file moves |

> **Antigravity note:** it also discovers skills from shared roots like `~/.agents/skills`; unmounting a skill from Antigravity therefore also writes its name into the top-level `exclude` of `~/.gemini/config/skills.json` (mounting removes it). `per_skill_junction` is verified working on Antigravity 2.43.1.

```bash
python profiles.py plan                 # dry-run: converge all enabled agents to the Core Global Profile
python profiles.py export saot          # dry-run: generate project-level configs from a profile
python budget.py                        # per-agent resident-context estimate (skills + plugins)
```

`apply_profile` / `sync_global_core` / `export_project_config` default to `dry_run=true`;
real writes require `dry_run=false, confirm=true` and are backed up first.
`agents.json` can also carry `keep_extra: {"<agent>": ["skill", ...]}` — extra per-agent mounts that a
baseline sync will keep instead of unlinking. For agents that are intentionally left out of management,
`unmanaged: {"<agent>": "reason"}` records why (informational only; such agents stay disabled in `enabled`,
e.g. `stepcode` distributes skills through plugin directories and has no global skills folder).

## Project skill profiles

A project declares which skills it uses by name; nothing is copied. A profile
is a **discovery and recommendation resource set** for on-demand skill use —
not a capability allowlist. It never limits which skills an agent may access,
and it does not restrict the agent's own research, algorithm choice, tool
creation, or technical decisions.

```bash
python catalog.py seed        # populate categories from frontmatter
```

Profiles support per-project enable/disable, dependency resolution, export and
import as portable JSON, and skill recommendation from a project directory's
real signals (`package.json`, `requirements.txt`, file types).

## Supported agents

**Any agent — there is no fixed list.**

Detection looks for agent directories containing a `skills/` or `plugins/` folder — under `~`, in well-known
locations, or wherever you point it. MCP configuration files are **not** read or written.

Your agent missing from the list below? **Add Agent** takes any path — it probes the
directory, reports what it found, and starts managing it. No allowlist, no code change.

27 agents were auto-detected on the machine this was built on:

`WorkBuddy` `WorkBuddy AI` `CodeBuddy` `Cursor` `Claude Code` `Codex` `Qoder` `Qoder CN`
`Qoder Work` `Trae` `Trae CN` `Copilot` `Gemini CLI` `Qwen Code` `OpenCode` `Factory Droid`
`Junie` `Mavis` `Antigravity` `minimax` `StepCode` `ZCode` `dsh` `.agents` `qoderworkcn`
· plus Claude Desktop, Windsurf, Zed, Kiro, Cline, Roo, Continue, Goose, Amp

**MCP configuration is out of scope.** Skills Manager no longer manages, syncs or removes other agents' MCP server configs;
its only MCP surface is its own stdio server (`mcp_server.py` / `mcp_readonly.py`). If you want to connect that server to an
agent, configure it by hand — copy-paste snippets per agent are in [docs/MCP-SETUP.md](docs/MCP-SETUP.md).

> **One caveat:** older Electron-based agents used Node's `Dirent.isDirectory()`, which returns
> `false` for junctions — those legacy agents (`COPY_MOUNT_AGENTS`, e.g. `antigravity-cli`) get
> **real copies** instead of links. Antigravity 2.43.1's language server was re-verified to load
> per-skill junctions (`GetAllSkills`), so it uses zero-cost junctions again.

## Safety

- The local HTTP API only accepts same-origin POSTs (Origin / Sec-Fetch-Site checked)
- Every write is backed up to `backup/<timestamp>/` first
- Deletion moves to a trash folder, recoverable
- Only links are touched; physical directories are left alone unless you ask
- `.gitignore` excludes your `agents.json`, logs, backups, screenshots

## Limitations

- Context budget numbers are conservative estimates, not exact tokenizer counts
- Some agents link their whole `skills/` directory to the library — those can't be adjusted per skill
- A directory counts as a skill if it contains `SKILL.md` (case-insensitive)

---

<a name="中文"></a>

## 中文说明

**一句话**：让本机所有 AI agent 的 skill 指向同一个中心库，装一次全机通用。

### 解决什么问题

装了 WorkBuddy、Codex、Cursor、Claude Code、Qoder、Trae 等多个 agent，每个都有自己的 `skills/` 目录：

- 在一个 agent 里装了 skill，**其它 agent 拿不到**
- 同一个 skill 复制 5 份 → 磁盘翻倍、版本分叉
- 改一个错别字 → 要改 5 个目录
- 换机器 → 全丢

### 怎么解决

所有 agent 的 `skills/` 目录都改成**指向中心库的 junction**（目录链接）：

```
                    ┌──────────────────────┐
                    │   中心库 skills/      │
                    │  (git 仓库，可备份)   │
                    └──────────┬───────────┘
              ┌───────────────┼───────────────┐
              ↓               ↓               ↓
        ~/.workbuddy      ~/.codex        ~/.cursor    … 27 个 agent
          /skills          /skills         /skills
```

装一次，所有 agent 立刻能用。

### 功能

**Web 面板**（单文件前端，零构建）

- **星图总览** — 中心库向各 agent 辐射，节点颜色即健康状态，悬停看详情，点击下钻
- **3D 技能星图** — 每个 skill 一颗星，按三旋臂银河排布，名字首词相同的聚成一团
- **按 Agent 看** — 每个 agent 有独立开关，可展开逐个勾选挂载哪些 skill，全选/全不选
- **按 Skill 看** — 默认 3D 技能星图：每个 skill 一颗星，名字相近的聚成一团，搜索直接飞到屏幕中心，点击聚焦看名字，再点看详情；可切换紧凑列表
- **扫描任意目录或 zip** — 找出没进中心库的 skill，一键导入
- **体检诊断** — 死链、实体副本、漏收编，每条都能一键修复
- **本机扫描** — 按 exe 找出已安装的 AI 工具并提取图标
- **GitHub 备份** — 写操作自动 commit，后台推送

**逻辑元数据（catalog.json）** — 不搬动、不复制技能目录

- **13 个分类** — Core/Orchestration、Software Engineering、Architecture、Debugging、Testing、Security、Scientific Research、AI/ML、Computer Vision、Mathematics、Frontend、3D Rendering、Project-Specific；一个技能可有多个分类
- **中文可搜** — 查询词经中英同义词展开匹配英文描述，并索引正文前段
- **治理检查** — 规范校验、重复检测、依赖/相关技能解析、兼容性检查、冲突检测、元数据覆盖度
- **更新检测** — 本地漂移（content_hash 对比）+ 上游 GitHub commit 比对（`check_updates` / `check_upstream_updates`）
- **项目技能配置** — 按项目声明技能集合，支持启用/禁用、依赖解析、导入导出、按目录信号推荐

**MCP Server（61 个工具）**

每个工具都声明了 MCP `annotations`（`readOnlyHint` / `destructiveHint` / `idempotentHint` / `openWorldHint`），
agent 调用前就能分清哪些是查询、哪些会改磁盘且不可逆：
**31 个只读 · 17 个破坏性 · 4 个联网 · 9 个只增不改**。

```bash
python -m unittest discover -s tests -v    # 自检工具定义
```

让 agent 直接管理技能，不需要打开面板，也不依赖 HTTP 服务常驻。直接 `import hub.py` 复用函数。Skills Manager 只对外提供自己的 MCP Server（用于技能管理），**不再读取、同步或修改其他 Agent 的 MCP 配置文件**。

> 帮我看看哪些 agent 缺 skill
> 我刚下了个 skill 放在 D:\下载\xxx.zip，帮我装上
> 帮我校验一下所有 skill 的格式
> skill 备份一下推到 github

### 安装

需要 Python 3.11+，**零第三方依赖**。

```bash
git clone https://github.com/gjh66699/skills-manager.git
cd skills-manager
python hub.py --port 8899
```

浏览器打开 http://127.0.0.1:8899

**一键启动（Windows）**：`launch.py` 会先探测端口，没在跑就后台静默启动（不弹黑窗口），
就绪后打开浏览器。可以给 `pythonw.exe launch.py` 建桌面快捷方式，图标用 `icons/app.ico`。

开机自启：

```bash
python autostart.py on      # 开机静默启动
python autostart.py off     # 关闭
python autostart.py status  # 查看
```

指定中心库位置：

```bash
python hub.py --port 8899 --central "D:\my-skills"
```

### 接入 MCP

```json
{
  "mcpServers": {
    "skills-manager": {
      "command": "python",
      "args": ["<skills-manager目录>/mcp_server.py"]
    }
  }
}
```

重启 agent 后就能用自然语言管理技能。共 61 个工具，其中 31 个只读、17 个破坏性、
4 个联网、9 个只增不改。每个工具都带 MCP `annotations`，调用方能在调用前
分清查询和不可逆写入。

**Docker 运行**：

```bash
docker build -t skills-manager .
docker run --rm -i skills-manager          # stdio MCP server，直接收发 JSON-RPC
```

镜像基于 `python:3.12-slim`，只带 MCP 服务端（`mcp_server.py`、`hub.py`、`catalog.py`、`catalog.json`），
内置一个示例技能在 `/data/skills`；要管真实中心库就把自己的库挂载到 `/data/skills`。

只要读权限的场景用只读适配器（27 个只读工具，任何写工具都不注册，
白名单工具若未标注只读则拒绝启动）：

```json
{
  "mcpServers": {
    "skills-manager-readonly": {
      "command": "python",
      "args": ["<skills-manager目录>/mcp_readonly.py"]
    }
  }
}
```

各家 agent 的配置**格式和字段名都不一样**，逐家的可复制片段见
**[docs/MCP-SETUP.md](docs/MCP-SETUP.md)** —— 覆盖 25+ 个 agent，包括
Zed 的 `context_servers`、OpenCode 的 `mcp` + 数组 command、Copilot 的 `type: local` + 必填 `tools`、
Codex 的 TOML、Goose 的 YAML。这份文档只作为**手动把自己接入 skills-manager MCP Server** 的参考；
Skills Manager 不再管理外部 MCP 配置。

### 渐进式技能加载

Agent 不该把整个技能库塞进上下文。技能分三层按需返回，每层单独一次调用：

| 层级 | 工具 | 返回 |
|---|---|---|
| L1 发现 | `search_skills` / `list_skills` | name、简短描述、分类、版本 —— 分页，不含正文 |
| L1 详情 | `get_skill_metadata` | 版本、许可证、依赖、上游来源、资源清单 |
| L2 指令 | `get_skill_instructions` | SKILL.md 正文，超长时带 `next_offset` 可续读 |
| L3 资源 | `list_skill_resources` → `read_skill_resource` | 一次读一个参考文件或脚本 |

搜索支持中文查询匹配英文描述，并索引正文前段，所以「frontmatter 英文、正文中文」
的技能也能搜到。完整走一遍「发现 → 加载 → 读资源」约 13KB，而整库 SKILL.md 合计约 1.3MB。

分类、标签、依赖、上游来源、版本这些逻辑元数据存在 `hub.py` 旁边的 `catalog.json`，
**不搬动、不复制任何技能目录**。

### 挂载策略与上下文预算

所有 Agent 共用一套「挂载策略适配器」，不为单个 Agent 写死特例：

| 策略 | 适用 Agent | 落地方式 |
|---|---|---|
| `per_skill_junction` | 15 个逐个 junction 的启用 Agent | 只增删链接本身，不碰实体目录与中心库 |
| `copy_mount` | `COPY_MOUNT_AGENTS`（如 `antigravity-cli`） | 受管副本；移除时移到 `backup/<ts>/` 可回滚，自定义目录保留 |
| `whole_dir_link` | skills 目录整体指向中心库的 Agent | 报告为 `dir-link`；优先用原生 `config_filter` 收敛，否则先 `--dry-run` 预览切换为逐技能 junction |
| `config_filter`（可选） | Antigravity `skills.json`、Codex `[[skills.config]]`、Claude `skillOverrides`、Copilot `disabledSkills`、OpenCode `permission.skill` | 原生白名单/开关，不搬文件 |

> **Antigravity 备注**：它还会从共享目录 `~/.agents/skills` 等发现技能；因此对 Antigravity 取消挂载技能时还会把技能名写入 `~/.gemini/config/skills.json` 顶层 `exclude`（挂载时移除），否则同名技能会从共享目录漏回。2.43.1 实测支持逐技能 junction。

**Core Global Profile（core-global）**：30 个通用高频技能组成的全局常驻基线（含 `orca-cli` / `orca-team-local` / `orchestration`），天然排除 `scope: project-only`；
不在基线里的技能仍可通过 `skills-manager-readonly` MCP 的 L1/L2/L3 按需读取。

```bash
python profiles.py plan                 # dry-run：全 Agent 收敛到全局基线的计划
python profiles.py export saot          # dry-run：从项目 Profile 生成项目级配置
python budget.py                        # 全 Agent 原生常驻上下文预算估算（技能 + 插件）
```

`apply_profile` / `sync_global_core` / `export_project_config` 默认 `dry_run=true`，
真实写盘需要 `dry_run=false, confirm=true`，写前自动备份到 `backup/<ts>/`。
`agents.json` 里还可以写 `keep_extra: {"<agent>": ["技能", ...]}`，用于在基线收敛时按 Agent
额外保留不在基线里的挂载（不会被摘掉）。对明确不纳管的 Agent 可写
`unmanaged: {"<agent>": "原因"}` 记录原因（仅备注，不影响功能；该 Agent 保持在 `enabled` 之外）。
例如 `stepcode` 通过插件目录分发技能、没有全局 skills 目录，因此标记为不纳管。

### 项目技能配置

项目按名字声明要用的技能，不复制文件。**Profile 是按需发现与推荐技能的资源集合，不是能力白名单**——
不限制 Agent 可访问的技能范围，也不限制 Agent 的自主研究、算法选择、工具创造与技术决策。
支持项目级启用/禁用、依赖解析、导出导入为可移植 JSON，以及按项目目录真实信号
（`package.json`、`requirements.txt`、文件类型）推荐技能。

```bash
python catalog.py seed        # 从 frontmatter 补全分类
```

### 支持的 agent（不维护固定名单）

agent 是**自动探测**的：扫描用户目录与已知位置中包含 `skills/` 或 `plugins/` 目录的 Agent，
也可以手动添加任意路径。**不读取、不写入**任何 Agent 的 MCP 配置文件。

**名单里没有你的 agent？** 用「添加 Agent」填任意路径 —— 先探测目录、报告找到什么，
再纳入管理。不需要改代码，也没有白名单。

**外部 MCP 配置不归它管**：Skills Manager 不再管理、同步或移除其他 Agent 的 MCP 配置，
唯一对外提供的是自己的 stdio MCP Server（`mcp_server.py` / `mcp_readonly.py`）。
如需把该 Server 接到某个 Agent，只能按 [docs/MCP-SETUP.md](docs/MCP-SETUP.md) 手动配置。

> 本机构建时自动探测到 27 个 agent —— 这只是「这台机器装了哪些」，不是能力上限。

### 安全

- 本地 HTTP 接口的 POST 只接受同源请求（校验 Origin / Sec-Fetch-Site）
- 所有写操作前自动备份到 `backup/<时间戳>/`
- 删除 skill 是**移到回收区**，不是 `rm`，可恢复
- 只处理链接，实体目录不碰（除非你显式要求转链接）
- `.gitignore` 已排除 `agents.json`、日志、备份、截图

### 已知限制

- 上下文预算为保守估算，不是目标 Agent 分词器的精确 token 数
- 部分 agent 的 `skills/` 目录整体就是中心库的 junction，需要靠原生 config_filter 或 `profiles.py` 收敛
- 扫描以「目录含 `SKILL.md`」为判定标准（大小写不敏感）
- 插件不纳入统一管理：各家插件依赖自己的 marketplace 与 `${PLUGIN_ROOT}` 环境变量，搬过去会失效

## License

MIT
