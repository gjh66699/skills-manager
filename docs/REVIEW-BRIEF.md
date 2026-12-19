# Skills Manager 评审简报

> **2026-12-20 更新**：已彻底移除「管理其他 Agent 的 MCP 配置」功能（删除 `mcp_audit.py` 与 `mcp_sync` / `mcp_remove` / `mcp_list` 工具、UI 的 MCP 矩阵页、相关测试），回归纯 Skills 管理；对外仅保留自身 MCP Server（`mcp_server.py` 61 工具：31 只读 / 17 破坏性 / 4 联网 / 9 只增不改；`mcp_readonly.py` 27 只读）。全局基线恢复 `orca-cli` / `orca-team-local` / `orchestration` 后共 30 个技能。下文保留为历史评审记录，旧数字（64 工具 / 28 只读 / 27 基线 / MCP 审计）均已过时。

> 用途：发给外部模型做独立评审。本文档自包含——评审方看不到这台机器，所有结论都附了实测数据。
> 更新：2026-12-19 全 Agent 挂载策略 / Core Global Profile / 上下文预算审计 / MCP 体积审计
> 评审对象：`catalog.py` / `mcp_server.py` / `mcp_readonly.py` / `sm_lock.py` / `agent-context-protocol`

---

## 1. 这套系统要解决什么问题

一台 Windows 机器上装了 16 个 AI agent（WorkBuddy、Codex、Antigravity、DeepSeek Harness、Cursor、Trae 等），
由 Orca 做多 agent 编排。痛点：同一个技能在多个 agent 目录各存一份、协调者派发时贴整段历史、
技能重复加载、决策只存在于聊天里换模型就丢。

**优先级**：研发质量、任务可靠性、安全性 > token 节省。

---

## 2. 架构

```
中心库（物理存储，唯一真实来源）
  E:\dev_cache\agent\agent-skills\skills\     116 个技能（2026-12-17 安装 50 个开源技能后）
  ~/.agent-skills 是指向它的 symlink
        │ 目录联接（junction），不复制
        ├──→ ~/.dsh/skills / ~/.codex/skills / ~/.workbuddy-ai/skills  逐个 junction
        └──→ ~/.gemini/antigravity/skills                            整目录 junction
```

| 层 | 文件 | 行数 | 职责 |
|---|---|---|---|
| 物理层 | `hub.py` | 3428 | 扫描、junction 管理、诊断、git 备份、HTTP 服务（2026-12-20 已移除 MCP 配置同步） |
| 逻辑层 | `catalog.py` + `catalog.json` | 2522 | 分类、标签、依赖、上游、版本、校验、去重、冲突、兼容性、项目配置 |
| 锁 | `sm_lock.py` | 114 | 跨进程 + 跨线程互斥 |
| 策略层 | `mount_strategies.py` + `profiles.py` + `budget.py` | 778 / 414 / 352 | 挂载策略适配器、Core Global/项目 Profile、常驻预算估算（技能+插件；MCP 工具体积审计已随 mcp_audit.py 删除） |
| 接口层 | `mcp_server.py`（61 工具：31 只读 / 17 破坏性 / 4 联网 / 9 只增不改）、`mcp_readonly.py`（27 只读） | 1225 / 106 | MCP stdio，零第三方依赖（仅自用技能管理接口，不管理外部 MCP 配置） |
| 协作规范 | 中心库技能 `agent-context-protocol` | — | 简报、渐进加载、账本、凭据 |

**明确不碰**：中心库的 `skills-manager.db` 属于另一个桌面程序，本轮只读不写。

---

## 3. 第一轮已完成能力

渐进式加载三层（L1 发现 / L2 指令 / L3 资源，路径穿越防护）、13 个分类体系、
中英同义词 + 中文二元切分 + 正文索引的搜索、治理四项（校验/去重/依赖/兼容性）、
项目技能配置、只读适配器、上下文协议技能。

---

## 4. 第二轮完成的收尾（按外部评审意见）

### P0 安全性

| 项 | 做了什么 | 证据 |
|---|---|---|
| 自动提交不再吞别人的改动 | `auto_backup(paths=...)` 只 `git add/commit` 本次动作改动的路径；`paths` 为空则完全不提交 | `test_only_touched_paths_are_committed`：其他任务的 `other.txt` 保持未提交 |
| 后台推送默认关闭 | `auto_push_enabled()` 默认 `False`，需 `settings.json {"auto_push": true}` 或环境变量显式开启 | `test_push_disabled_by_default`、`test_push_enabled_by_explicit_setting` |
| `git_backup` 需确认 | 必须传 `confirm=true`，否则直接拒绝，不提交也不推送 | `test_git_backup_requires_confirm` |
| catalog 独立备份 | 每次 `save()` 前快照到 `backup/catalog/`，记 sha256，保留 60 份 | `test_backup_verify_and_rollback` |
| 可验证回滚 | `verify_catalog_backup` 重算 sha256 比对；篡改过的快照拒绝回滚 | `test_tampered_backup_refused` |
| 版本记录 | `revision` 每次写入递增，回滚后继续递增不回退 | `test_revision_increments` |
| 并发保护 | `sm_lock` 跨进程文件锁 + 进程内 RLock；`save()` 检测 revision 不匹配抛 `CatalogConflict` | `test_conflict_rejected`、`test_no_lost_update`、`TestLockSharing` |
| 只读调用链审计 | 32 个只读工具逐个调用，比对中心库/catalog/git HEAD/工作区状态快照 | `tests/test_readonly_audit.py`（5 项断言全过） |

**并发保护的一个坑**（已修）：`python hub.py` 以 `__main__` 运行，而 `catalog.py` 里
`import hub` 会再加载一份 `hub`——同一进程两份实例。锁状态放在 `hub` 里时，两份实例各有一把，
`msvcrt.locking` 对同进程不同句柄锁同一文件直接失败。修法是把锁抽到独立模块 `sm_lock`，
`sys.modules` 里只有一份。

### P1 可用性

| 项 | 做了什么 | 证据 |
|---|---|---|
| 面板逻辑入口 | 新增「逻辑」标签页：分类筛选、元数据覆盖度、技能详情/编辑、项目配置查看/新建、生效检查、冲突展示、备份校验与回滚 | 浏览器实测：13 分类、7 项覆盖度、66 技能、2 项目、8 快照，零报错 |
| 元数据批量补全 | `backfill_metadata` 只写可验证字段（frontmatter / sidecar / 安装记录只读），查不到保持 `unknown`，已有值不覆盖 | 66 个技能全部写入 content_hash；version 30/66、license 21/66、upstream 18/66 |
| 轻量冲突检测 | 三类有明确依据的冲突：重复编排机制、正文互斥声明、project-only 越界 | 实测 2 条：`orca-team-local` 声明不要用 `orchestration`；`saot-research-preflight` 声明 project-only 却挂在 24 个 agent |
| profile 生效验证 | `verify_project_effect` 明确区分逻辑集合与实际加载 | 实测 `mechanism: logical-only`，25 个 agent 全部 `not_enforced` |
| 四框架加载行为 | `check_agent_loading.py` 静态检查目录内容、挂载方式、配置里的技能键 | Antigravity 整目录链接（profile 不可执行）；Codex/WorkBuddy/DSH 逐个 junction（可执行） |
| frontmatter 缓存 | 目录索引按中心库 mtime 缓存，frontmatter 按 mtime+size 缓存 | 搜索 80ms → 49ms |

### P1 上下文协议

| 项 | 做了什么 |
|---|---|
| 简报保留用户约束 | 新增 `user_constraints`（逐条原文 + `source`），不计入长度上限、不得截断 |
| 简报保留 git 状态 | 新增 `git_policy`（`may_commit`/`may_push`/`may_create_branch`/`branch_name`/`commit_message_prefix`）；`may_push` 默认 false |
| 重试保留失败证据 | 新增 `prior_failure`（`failure_evidence` 必须是命令 + 真实输出） |
| 凭据保留测试结果 | 新增 `test_results`（command / exit_code / passed / failed / failures） |
| 凭据保留 git 状态 | 新增 `git_state`（branch / base_commit / commits / pushed / uncommitted） |
| 凭据保留用户约束核对 | 新增 `user_constraints_check`（`honored`/`violated`/`not_applicable`）；`violated` 即 blocker |
| 凭据保留失败证据 | `failure_evidence` 在 `failed`/`blocked` 时必填 |
| 校验器增强 | `check_brief.py` 校验简报与凭据两种文档；`--json` 机器可读；未授权推送、违反约束报 done、失败无证据都被拒 |
| worktree 账本一致性 | `ledger.md` 改为协调者独占，Worker 只写自己的 `tasks/<task_id>.md`；文档说明多 worktree 下的冲突与可见性问题 |
| Orca 集成说明 | 新增 `references/orca-integration.md`：只提供用法，不改 Orca 配置 |

### P2 性能与统计口径

| 项 | 做了什么 |
|---|---|
| 三种口径分别报告 | `measure_loading.py` 报字符数 / UTF-8 字节数 / 估算 Token 区间 |
| 完整流程复现 | `tests/test_p1_p2.py` 跑通发现 → 元数据 → 指令 → 截断续读 → 资源索引 → 资源读取 |
| 续读正确性 | 分段续读拼接结果与完整正文逐字符相等 |
| 不夸大节省 | 文档与脚本都明确声明不能把比值表述为真实 Token 节省 |

**实测数据**（`agent-context-protocol`，含完整流程 6 步）：

| 口径 | 流程合计 | 整库 66 个 SKILL.md |
|---|---|---|
| 字符数 | 13,501 | 786,884 |
| UTF-8 字节 | 14,430 | 924,052 |
| 估算 Token | 3,487 – 5,012 | 213,882 – 337,085 |

**这些不是 Token 节省比例**。原因：① Token 是估算区间，本机没有 tokenizer；
② 实际消耗取决于框架是否真的加载全部技能，取决于运行时行为而非文件体积；
③ 缓存命中会改变真实计费。

### 第三轮收尾（2026-12-17）

| 项 | 结果 | 证据 |
|---|---|---|
| 开源技能安装 | 中心库 66 → 116（10 个仓库，固定 commit；全局 25 / 项目专用 25） | `docs/OPEN-SOURCE-SKILLS-INSTALL-REPORT.md`、`backup/skills-install-20261217/` |
| 只读适配器补齐 | 18 → 25 个工具：新增 `detect_conflicts` `metadata_coverage` `verify_project_effect` `diagnose` `list_catalog_backups` `verify_catalog_backup` 等（`mcp_list` 已随 MCP 配置管理移除）；明确排除 `git_status`（remote URL 可能含凭据）、`agent_probe` / `scan_path`（任意路径探测） | `tests/test_management_wrapup.py`（单元 + 子进程端到端） |
| 元数据核实 | categories 116/116；补出 `agent-reach` / `ppt-master` 的 metadata 来源；清除 6 条把渠道名（marketplace/skillhub）当 upstream 的伪记录；tags 56/116、version 42/116、license 71/116、upstream_ref 64/116、depends_on 0/116 保持 unknown | `metadata_coverage`、`test_metadata_official_repository` 等 |
| Profile 定位 | 明确为**按需发现与推荐技能的资源集合，不是能力白名单**；不限制 Agent 可访问范围；`verify_project_effect` 返回 `positioning=discovery-and-recommendation-resource-set` | `catalog.py`、MCP 工具描述、README、协议技能 |
| 开放研究原则 | 写入 `agent-context-protocol`：Skills 是能力补充，不限制 Agent 的自主研究、算法选择、工具创造、技术决策；`required_skills` 是下限不是上限 | 中心库技能 `agent-context-protocol/SKILL.md` |
| 归档 | `backup/skills-install-20261217/`：manifest、安装前快照、回滚脚本、50 技能归档包、变更清单；devtool-hub 本地提交，未推送；中心库未提交 | `backup/skills-install-20261217/CHANGES.md` |

### 长期维护前功能审查修复（2026-12-17）

| 项 | 结果 | 证据 |
|---|---|---|
| 搜索质量 | 修复两字中文整词被当成二元碎片、丢失同义词展开的问题；补充 30+ 图形/工程/科研同义词 | `three.js 材质` → `threejs-materials`；`three.js 着色器` → `threejs-shaders` |
| 上游更新检测 | 新增 `check_updates`（本地 content_hash 漂移，只读离线）与 `check_upstream_updates`（GitHub commit 比对，只读联网）；CLI `updates` / `upstream`；UI 逻辑面板「检查本地漂移」 | 实测 116：本地 113 unchanged / 3 modified；上游 44 up_to_date / 6 update_available（mattpocock 2 + huggingface 4）/ 66 unknown / 0 error |
| 真实依赖关系 | 硬依赖 0/116（不编造）；`check_dependencies` 新增 `related`：从技能正文显式 Related skills 段落提取软关系（如 experimental-design → statistical-power/statistical-analysis） | `test_maintenance_review.py` |
| 冲突检测 | 修正口径：整目录链接 Agent 可见全部技能不再算越界（26 条噪声 → 0）；只统计逐个挂载越界；当前剩 1 条真实问题 `saot-research-preflight` 被逐个挂载到 15 个 Agent | `detect_conflicts` |
| Profile 推荐 | `recommend_for_path` 支持按配置的 `path` 命中项目 Profile（目录不存在也可推荐），项目专用技能只在对应项目 Profile 下推荐 | SAOT 路径命中 saot Profile（31 项） |
| 安全性 | `restore_backup` 校验快照 id / stored / origin 路径；`git_push` 必须 `confirm=true`（MCP/HTTP 一致），UI 推送前弹确认 | `TestSecurityHardening` |
| 界面一致性 | Profile 弹窗/按钮改为「可见范围对比」，编辑弹窗提示与不一致详情文案同步为「启动配置」；冲突提示说明整目录链接不计冲突 | 浏览器实测：可见范围弹窗标题/标签正确，配置矩阵仅剩 chord_studio 1 处真实不一致，零 JS 报错 |
| 启动健壮性 | `cleanup_tmp` 只清理自己创建的 `zip-*` 临时目录，不再按时间清扫 `tmp/` 下其它内容（锁文件、调研缓存）；此前 585MB 调研缓存会在启动时被整目录删除并导致服务起不来 | `TestTmpCleanup` |

### 全 Agent 挂载策略与上下文预算（2026-12-19）

| 项 | 结果 | 证据 |
|---|---|---|
| 挂载策略适配器 | `mount_strategies.py`：统一识别 `per_skill_junction` / `copy_mount` / `whole_dir_link` / `none`；`config_filter` 方言（Antigravity skills.json、Codex TOML、Claude/Copilot settings、OpenCode permission.skill）；所有 apply 默认 dry-run，写前备份，移除链接/副本记 `mount_<agent>.json` 可回滚 | `tests/test_strategies_budget.py`（15 项） |
| `COPY_MOUNT_AGENTS` 修复 | `hub.act_skill_set_agent` 支持只能复制的 Agent：补副本、链接换实体、受管副本移 `backup/<ts>/`、自定义目录保留 | `TestCopyMount` |
| 整目录链接口径 | `check_agent_loading.py` 复用 `dir-link`：9 个整目录链接 Agent 显示 `{"dir-link": 116}`，不再误报 `{"copy":115}`；`link_kind` 兼容 POSIX symlink | `TestWholeDirLink` |
| Core Global Profile | 30 个通用高频技能（含 `orca-cli` / `orca-team-local` / `orchestration`，排除 project-only）；`profiles.plan_global_core` 16 个启用 Agent dry-run：antigravity 走 skills.json include_only=30（保留整目录链接，exclude 会移除已回到基线的名字），15 个逐个 junction Agent 补齐 3 个链接 | `python profiles.py plan` |
| 上下文预算 | `budget.py`：可见技能 name+path+description + 插件技能（2026-12-20 起不再计入 MCP schema），按 15k/18k/20k 分级；改造前 16 个启用 Agent 全部 high/critical（90~116 技能 ≈ 12k~23k tokens） | `python budget.py` / `--plan` |
| MCP 体积审计（已移除） | 2026-12-20 随「移除外部 MCP 配置管理」删除 `mcp_audit.py`、UI 入口、MCP 矩阵页与相关测试；历史数据不再维护 | — |
| 校验增强 | `validate_skill`：UTF-8 BOM、description>200、冗余 `description_zh`/`description_en`、目录名与 name 不一致汇总；2026-12-20 已修复 BOM（senior-developer）与目录名对齐（`senior-developer`、`agent-browser`），其余 warning 保留人工确认 | `TestValidationEnhancements` |
| 诊断增强 | `scan()` 新增：整目录链接、project-only 全局挂载、辅助目录同名重叠（antigravity `~/.gemini/config/skills` 7 个）、旧桌面版残留（MCP 相关诊断已随功能移除） | `python -m unittest tests.test_strategies_budget` |
| 文档/接口 | 主 MCP 61 工具、只读适配器 27 工具（含 `mount_strategies`、`context_budget`；写侧 `apply_profile`/`sync_global_core`/`export_project_config` 默认 dry-run）；UI 逻辑面板「上下文常驻预算」 | `check_handshake.py`、README |

---

## 5. 测试证据

```
python -m unittest discover -s tests    # 139 个测试全过
python tests/check_handshake.py         # 61 工具，annotations 全部合法
```

| 测试文件 | 数量 | 覆盖 |
|---|---|---|
| `test_catalog.py` | 36 | frontmatter 解析、路径穿越、原子写入、只读白名单 |
| `test_p0_safety.py` | 13 | 按路径提交、推送默认关闭、catalog 备份/回滚/篡改、并发、锁共享 |
| `test_readonly_audit.py` | 5 | 只读工具无文件改动、无 git 写、无网络 |
| `test_p1_p2.py` | 22 | 三种口径、完整流程、续读拼接、协议字段、校验器拒绝规则 |
| `test_tools.py` | 15 | 工具 schema、annotations、渐进加载工具只读 |
| `test_management_wrapup.py` | 14 | 只读适配器范围/端到端、嵌套来源提取、渠道伪来源、Profile 定位 |
| `test_maintenance_review.py` | 19 | 搜索排序、related 关系、冲突口径、Profile 推荐、本地/上游更新检测、安全加固、tmp 清理边界 |
| `check_handshake.py` | — | MCP 协议握手 + 61 工具 |

---

## 6. 未完成能力（按当前定位）

| 项 | 状态 | 说明 |
|---|---|---|
| 技能冲突的语义判断 | **不做** | 只识别有明确依据的冲突；不做自然语言语义矛盾推断 |
| 版本更新检查 | **未做** | 只记录能核实到的 version（42/116）与 upstream commit；没有上游新版本比对 |
| 依赖关系数据 | **空** | 依赖解析代码在，但 0/116 声明 depends_on；不编造依赖 |
| 标签覆盖 | **部分** | 56/116；有可靠来源的已填（新装 50 + 原有 5 + agent-e-storage），其余保持 unknown |
| 运行时加载行为 | **由 Dot 负责** | 本轮不做；静态检查只能确认目录可见与挂载方式 |
| 协议强制 / Orca 接入 | **由 Dot 负责** | `agent-context-protocol` 是规范 + 校验脚本；接入由 Orca 环境维护者决定 |
| 中心库 git 推送 | **未做** | 工作区有 50 个新技能目录 + agent-context-protocol 改动，未提交、未推送（需用户授权） |
| 只读适配器 | **已完成** | 27 个只读工具；排除 4 个只读工具（git_status/agent_probe/scan_path 有信息泄露或任意路径探测；check_upstream_updates 需联网） |

---

## 7. 剩余限制

1. **元数据覆盖度**：version 42/116 (36.2%)、license 71/116 (61.2%)、upstream_ref 64/116 (55.2%)、
   tags 56/116 (48.3%)、depends_on 0/116。只写能核实字段，查不到保持 `unknown`；
   categories 116/116、content_hash 116/116。
2. **Project Skill Profile 是按需发现与推荐技能的资源集合，不是能力白名单**。
   它不限制 Agent 可访问的技能范围，也不改动任何 agent 的 skills 目录；不要求物理隔离。
   `verify_project_effect` 仅报告可见范围与 Profile 的差异。
3. **整目录链接 Agent 可见全部 116 个技能**（antigravity、claude、cursor、gemini、junie、
   qoderwork、qoderworkcn、qwen、trae-cn）；逐个挂载型启用 Agent 可见全局 25 个 +
   原有技能，项目专用 25 个未挂载。这是各环境的挂载现状，不是缺陷。
4. **安装记录库的哈希口径不可复现**，只记录两个哈希供人工参考，不做一致性判定。
5. **并发保护范围**：`sm_lock` 保护 catalog 写入和 MCP 写工具；`revision` 检测挡住「读到旧值后写回」。
6. **搜索的语义能力有限**：复合词的语义匹配靠标签补可发现性。
7. **运行时加载行为未验证**（由 Dot 负责）：不能从静态检查推断框架是否全量注入上下文。
8. **渠道型来源不算 upstream**：marketplace/skillhub 等渠道名按未知处理，不制造「有来源」的假象。
9. **Skills 的定位**：所有 Skills 都是能力补充，不得限制核心 Agent 的自主研究、算法选择、
   工具创造及技术决策（Agent-driven Monocular SAOT 为开放式 Agent 研究架构）。

---

## 8. 想请评审方继续回答的问题

1. **元数据**：tags 56/116、depends_on 0/116 是数据缺口还是设计选择？
   有没有低成本、又不编造数据的补全办法？
2. **Profile 定位已确定**为「按需发现与推荐资源集合，不是能力白名单」；
   在这个定位下，还有哪些配套的发现/推荐体验值得补？
3. **运行时验证**（由 Dot 负责）：有没有不启动模型、不消耗额度就能验证框架加载行为的方法？
4. **协议落点**（由 Dot 负责）：在派发链路上接入简报校验，怎样最轻量？
5. **更新检查**：`upstream_ref` 64/116 的情况下，做版本更新提示的最小可行方案是什么？
6. **遗漏**：对照当前定位，还有哪些自认为做了但实际没到位、或没意识到的缺口？

---

## 9. 可复现的验证命令

```bash
cd D:\devtool-hub

python -m unittest discover -s tests -v      # 124 个测试
python tests/check_handshake.py               # MCP 握手 + 64 工具 annotations

python catalog.py seed                       # 分类种子
python catalog.py categories                 # 分类分布
python catalog.py validate                   # 全库规范校验
python catalog.py duplicates                 # 重复检测
python catalog.py backups                    # catalog 备份列表
python catalog.py verify <id>                # 校验某个快照
python catalog.py rollback <id>              # 回滚到某个快照

python measure_loading.py                    # 三种口径的加载开销
python check_agent_loading.py                # 四框架加载行为静态检查

# 协议校验器（零依赖，可独立运行）
python E:\dev_cache\agent\agent-skills\skills\agent-context-protocol\scripts\check_brief.py --json -
python E:\dev_cache\agent\agent-skills\skills\agent-context-protocol\scripts\check_brief.py --json --receipt -
```

---

## 10. 文件清单

| 文件 | 行数 | 说明 |
|---|---|---|
| `catalog.py` | 2522 | 逻辑元数据层 |
| `catalog.json` | — | 元数据存储，115 技能 + 2 项目配置（2026-12-20 归档 manage-skills） |
| `hub.py` | 3428 | 物理层 + HTTP 端点（已移除 MCP 配置管理） |
| `mcp_server.py` | 1225 | 61 个 MCP 工具（仅自身技能管理接口） |
| `mcp_readonly.py` | 106 | 27 个只读工具适配器（排除 4 个） |
| `mount_strategies.py` | 778 | 挂载策略适配器（策略识别 / 计划 / 执行 / 回滚） |
| `profiles.py` | 414 | Core Global Profile、项目级配置导出（默认 dry-run） |
| `budget.py` | 352 | 全 Agent 原生上下文常驻预算审计 |
| `sm_lock.py` | 114 | 跨进程 + 跨线程锁 |
| `check_agent_loading.py` | 156 | 框架加载行为静态检查（dir-link 口径） |
| `measure_loading.py` | 122 | 三种口径测量 |
| `tests/*.py` | — | 136 个测试 |
| `docs/OPEN-SOURCE-SKILLS-INSTALL-REPORT.md` | — | 开源技能安装与交接报告 |
| 中心库 `agent-context-protocol/` | — | SKILL.md + 5 references + 1 script |

仓库：`github.com/gjh66699/skills-manager`
