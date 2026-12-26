# 开源高质量 Skills 调研、筛选与安装报告

> **⚠️ 历史快照**：本文是 **2026-12-17** 安装轮次的报告，下方所有表格里的数字（116 技能、catalog rev 67、57 工具等）都是当时状态，后续已多次变化。最新状态见下面这张表。

## 现状速览（2026-12-22 更新）

| 项目 | 当前状态 |
|---|---|
| 中心库技能数 | **121**（12-26 新增 `gemini-frontend-design`；此前 120 的沿革：116 → 纳入 av-downloader → 归档 manage-skills → 收编 apkseep / client-license-validation-bypass / ida-reverse / softseep / zerox-core → 移除旧版 audio-downloader） |
| 全局基线 | **30** 个（含 orca-cli / orca-team-local / orchestration；description 全部 ≤200 字符） |
| Agent | 发现 27 个，启用 26 个（stepcode 无 skills 目录未启用）；Antigravity / Claude Code 整目录链接 + 原生过滤（各生效可见 30/120）；其余 24 个为真实目录 + 逐技能 junction（opencode 额外保留既有 ego-browser / openmotion 2 个链接）；全部收敛到全局基线 30 |
| catalog | revision 88，121 条；categories 121/121、content_hash 121/121；license 80/121、upstream_ref 65/121、tags 56/121、version 45/121、depends_on 0/121（其余为技能未声明或无可核实来源，不编造） |
| 外部 MCP 配置管理 | **已移除**（2026-12-20），回归纯 Skills 管理；只对外提供自身 MCP Server：61 工具（31 只读 / 17 破坏性 / 4 联网 / 9 只增不改），只读适配器 27 工具 |
| 测试与 CI | 143 个单元测试通过；CI 四个 job 全绿（py3.11 / py3.13 / MCP 握手 / docker） |

---

- 日期：2026-12-17
- 执行：WorkBuddy（Skills Manager 维护方）
- 目标目录：`E://dev_cache//agent//agent-skills//skills`（Skills Manager 中心库）
- 范围：只做开源技能调研、审查、安装、验证与交接；不改 Orca/DSH 配置，不执行第三方安装脚本，不推送 Git。

## 一、结论摘要

| 项目 | 结果 |
|---|---|
| 中心库技能数 | **66 → 116（新增 50）** |
| 安装来源 | 10 个仓库，全部记录固定 commit SHA、仓库 URL、原路径、许可证、内容哈希 |
| 核心归档 | `backup/skills-install-20261217/`（manifest + 安装前 catalog 快照 + 回滚脚本） |
| 全局通用技能 | 25 个，挂载到 15 个逐个挂载型启用 Agent（共 375 个链接） |
| 项目专用技能 | 25 个，不做全局挂载，只写入项目 Profile（SAOT / Web） |
| 整目录链接 Agent | 9 个（Antigravity 等），自动看到全部 116 个；项目专用技能在其中同样可见（Profile 是发现/推荐资源集合，不是能力白名单，不做物理隔离要求） |
| 重复检测 | **0**（精确/相似/同上游均为 0） |
| 冲突检测 | 新增编排冲突 **0**；既有互斥 1 条；项目专用可见性（scope）问题 26 条（原因见第七章） |
| 安全审查 | 无提示注入、无恶意指令；88 处规则命中逐条人工复核，全部为安全文档的正常内容 |
| 规范校验 | 116/116 通过；新增技能的相对链接 181 条，27 条不解析的均为示例路径/在线文档路径 |
| 测试 | 91 个单元测试通过；MCP 握手 57 工具；只读适配器渐进式加载实测通过 |
| 未做的事 | 未提交/未推送中心库 Git；未改 Orca、DSH 配置；未执行第三方脚本；未开始 SAOT 开发 |

## 二、调研仓库

全部仓库均已用 GitHub API 核实：真实存在、未归档（Archived=false）、默认分支为 `main`，并记录了拉取时所用 commit。
没有下载/安装整个仓库——每个技能都经过单独阅读与选用。

| 仓库 | 许可证 | 状态 | 固定 commit | 仓库技能数 | 采用 | 说明 |
|---|---|---|---|---:|---:|---|
| [obra/superpowers](https://github.com/obra/superpowers) | MIT | main / 未归档 / 最近推送 2026-12-16 | `522986dabe61` | 15 | 3 | 通用软件工程方法论。只取调试/验证/评审接收 3 项；编排与派发类全部不取，避免与 Orca 竞争。 |
| [mattpocock/skills](https://github.com/mattpocock/skills) | MIT | main / 未归档 / 最近推送 2026-12-17 | `58a9c78923dc` | 39 | 2 | 代码库设计词汇与领域建模。与 addyosmani 重叠的流程类不取；按固定 commit 重拉，保证记录与内容一致。 |
| [addyosmani/agent-skills](https://github.com/addyosmani/agent-skills) | MIT | main / 未归档 / 最近推送 2026-12-03 | `57d90c8b288b` | 26 | 11 | 通用研发工程流程主体：规格、任务分解、上下文、TDD、评审、简化、安全加固、API、Git、性能、ADR。 |
| [openai/skills](https://github.com/openai/skills) | 无仓库级 LICENSE 文件；逐技能 LICENSE.txt 为 Apache-2.0 | main / 未归档 / 最近推送 2026-10-28 | `49f948faa925` | 43 | 3 | 安全最佳实践、威胁建模、Jupyter 实验。Playwright 与现有浏览器技能重复不取。 |
| [anthropics/skills](https://github.com/anthropics/skills) | 无仓库级 LICENSE 文件；逐技能 LICENSE.txt 为 Apache-2.0 | main / 未归档 / 最近推送 2026-12-04 | `c82f95bc9d46` | 20 | 1 | 只取 MCP 服务器构建指南。文档类（docx/pdf/pptx/xlsx）与现有库同名技能重复。 |
| [trailofbits/skills](https://github.com/trailofbits/skills) | CC-BY-SA-4.0 | main / 未归档 / 最近推送 2026-12-16 | `c8b882174a4a` | 100 | 4 | 通用安全审计方法论 4 项（差异审查、审计上下文、危险接口识别、供应链风险）。工具/链生态专项 96 项未取。 |
| [huggingface/skills](https://github.com/huggingface/skills) | Apache-2.0 | main / 未归档 / 最近推送 2026-12-17 | `b6c2970abe68` | 23 | 4 | 论文检索、视觉模型训练、显存估算、hf CLI。云平台/训练基础设施类未取。 |
| [K-Dense-AI/scientific-agent-skills](https://github.com/K-Dense-AI/scientific-agent-skills) | MIT | main / 未归档 / 最近推送 2026-12-14 | `157fc7be3a4b` | 177 | 10 | 科学统计、实验设计、不确定度、可视化、scikit-learn、PyTorch Lightning、Transformers。其余 167 项多为生命科学等专业领域。 |
| [vercel-labs/agent-skills](https://github.com/vercel-labs/agent-skills) | README 声明 MIT（无独立 LICENSE 文件） | main / 未归档 / 最近推送 2026-12-11 | `18e8440f8e9e` | 9 | 2 | React 性能与组合模式 2 项；部署/CLI 类不取。 |
| [cesartevisual/threejs-skills](https://github.com/cesartevisual/threejs-skills) | MIT | main / 未归档 / 最近推送 2026-12-15 | `b7d31cb4a058` | 26 | 10 | Three.js 核心 10 项（场景、几何、材质、着色器、动画、性能、WebGPU、R3F、调试、总入口）。 |

### 补充调研但未安装的仓库

| 仓库/渠道 | 许可证 | 状态 | 处理 |
|---|---|---|---|
| [roboflow/computer-vision-skills](https://github.com/roboflow/computer-vision-skills) | Apache-2.0 | 2026-12-16 / 未归档 | 已拉取审查；技能面向 Roboflow 平台工作流，与本地 PyTorch/OpenCV 研发路径不一致，未安装。 |
| [microsoft/playwright-cli](https://github.com/microsoft/playwright-cli) | Apache-2.0 | 2026-12-15 / 未归档 | 已拉取审查；主要是 Playwright CLI 用法，与现有浏览器自动化技能功能重叠，未安装。 |
| [NVIDIA/skills](https://github.com/NVIDIA/skills) | Apache-2.0 | 2026-12-17 / 未归档 | 仅做目录级查看；以 NVIDIA 平台工具为主，未逐项审查，未安装。 |
| [trailofbits/skills-curated](https://github.com/trailofbits/skills-curated) | （未下载） | —— | 与 trailofbits/skills 同源；本轮未另行下载/审查。 |
| [skills.sh / agentskills.io](https://skills.sh ・ https://agentskills.io) | —— | —— | 补充发现渠道：仅用于核对发现标准与关键词，未作为安装来源。 |

## 三、已安装技能清单（50 个）

列含义：**分类** 取自 `catalog.json`；**挂载** 中 `global` = 已挂到 15 个逐个挂载型启用 Agent，`project` = 只进项目 Profile、不全局挂载；**用途/安装理由** 为安装时登记的备注。

### addyosmani/agent-skills（11）

| 安装名 | 分类 | 挂载 | 用途 / 安装理由 |
|---|---|---|---|
| `spec-driven-development` | software-engineering, architecture | global | 在写代码前先写规格：需求不清或较大改动时先产出一份可评审的规格。 |
| `planning-and-task-breakdown` | software-engineering, core-orchestration | global | 把规格或需求拆成有依赖顺序、可独立执行的任务。 |
| `context-engineering` | software-engineering | global | 整理会话上下文：开始新任务、输出质量下降或切换模型时用。 |
| `test-driven-development` | testing, software-engineering | global | 红-绿-重构循环：先写失败测试再实现，覆盖新功能、修 bug、改行为。 |
| `code-review-and-quality` | software-engineering, testing | global | 五维代码审查与合并质量门槛（正确性/可读性/架构/安全/性能）。 |
| `code-simplification` | software-engineering | global | 在行为不变前提下简化代码：复杂度高、难读但能跑时用。 |
| `security-and-hardening` | security | global | 输入处理与安全加固指引：审计输入处理器、处理用户输入、上生产前。 |
| `api-and-interface-design` | architecture, software-engineering | global | 设计稳定的 API、模块边界与公共接口。 |
| `git-workflow-and-versioning` | software-engineering | global | git 工作流与版本管理规范：提交、分支、冲突解决。 |
| `performance-optimization` | software-engineering | global | 前后端、查询与数据库性能分析与优化。 |
| `documentation-and-adrs` | software-engineering, architecture | global | 记架构决策（ADR）与文档；检测文档是否已与代码漂移。 |

### obra/superpowers（3）

| 安装名 | 分类 | 挂载 | 用途 / 安装理由 |
|---|---|---|---|
| `systematic-debugging` | debugging | global | 系统化调试：先找根因再修，四阶段流程；遇任何 bug/测试失败时用。 |
| `verification-before-completion` | testing, software-engineering | global | 声称完成前必须跑验证命令并附证据；与交付闸门互补。 |
| `receiving-code-review` | software-engineering | global | 如何接收和处理代码审查反馈：先验证再实施，不盲从也不敷衍。 |

### mattpocock/skills（2）

| 安装名 | 分类 | 挂载 | 用途 / 安装理由 |
|---|---|---|---|
| `codebase-design` | architecture, software-engineering | global | 深模块设计的共享词汇：模块/接口/深度/接缝，用于设计或评审模块接口。 |
| `domain-modeling` | architecture, software-engineering | global | 建立并打磨项目的领域模型与术语表（GLOSSARY.md）。 |

### trailofbits/skills（4）

| 安装名 | 分类 | 挂载 | 用途 / 安装理由 |
|---|---|---|---|
| `differential-review` | security, testing | global | 面向安全差异审查的代码变更评审，按代码规模自适应深度。 |
| `audit-context-building` | security | global | 审计前理解代码：每个函数的假设与保证、进入 bug 搜寻前建立上下文。 |
| `sharp-edges` | security | global | 识别易误用的 API、危险配置与可导致安全误用的设计。 |
| `supply-chain-risk-auditor` | security | global | 审计依赖的供应链风险：直接依赖的版本匹配公告与可疑包。 |

### openai/skills（3）

| 安装名 | 分类 | 挂载 | 用途 / 安装理由 |
|---|---|---|---|
| `security-best-practices` | security | global | 语言/框架特定的安全最佳实践审查。 |
| `security-threat-model` | security, architecture | global | 基于仓库的威胁建模：信任边界、资产、攻击能力与滥用路径。 |
| `jupyter-notebook` | scientific-research, ai-ml | project (saot) | 创建/编辑 Jupyter 笔记本用于实验、探索与分析。 |

### anthropics/skills（1）

| 安装名 | 分类 | 挂载 | 用途 / 安装理由 |
|---|---|---|---|
| `mcp-builder` | software-engineering, ai-ml | global | 构建高质量 MCP 服务器的指南。 |

### huggingface/skills（4）

| 安装名 | 分类 | 挂载 | 用途 / 安装理由 |
|---|---|---|---|
| `huggingface-papers` | scientific-research | project (saot) | 查阅 Hugging Face 论文页与论文 API（元数据/引用）。 |
| `huggingface-vision-trainer` | ai-ml, computer-vision | project (saot) | 训练/微调视觉模型（D-FINE/RT-DETR/YOLOS 等目标检测、图像分类）。 |
| `hf-mem` | ai-ml | project (saot) | 估算 Hugging Face 模型的 GPU 显存需求与部署可行性。 |
| `hf-cli` | ai-ml | project (saot) | Hugging Face Hub CLI 使用（下载/上传模型、数据集、Spaces）。 |

### K-Dense-AI/scientific-agent-skills（10）

| 安装名 | 分类 | 挂载 | 用途 / 安装理由 |
|---|---|---|---|
| `scientific-visualization` | scientific-research, mathematics | project (saot) | 出版级科学图表设计与审计（Matplotlib/Seaborn/Plotly）。 |
| `statistical-analysis` | scientific-research, mathematics | project (saot) | 统计检验选择、假设检查、效应量与功效分析。 |
| `experimental-design` | scientific-research | project (saot) | 实验/研究设计：随机化、区组、样本量与设计类型。 |
| `uncertainty-and-units` | scientific-research, mathematics | project (saot) | 物理单位与测量不确定度传播（pint/uncertainties）。 |
| `statistical-power` | scientific-research, mathematics | project (saot) | 样本量与统计功效计算，研究规划阶段使用。 |
| `scientific-critical-thinking` | scientific-research | project (saot) | 评估科学主张与证据质量：设计效度、偏差、混杂。 |
| `matplotlib` | scientific-research, mathematics | project (saot) | Matplotlib 绘图库：精细控制图表元素。 |
| `scikit-learn` | ai-ml, scientific-research | project (saot) | scikit-learn 监督/无监督学习与模型评估。 |
| `pytorch-lightning` | ai-ml | project (saot) | PyTorch Lightning 训练代码组织（LightningModule/Trainer）。 |
| `transformers` | ai-ml | project (saot) | Hugging Face Transformers 模型加载、pipeline 推理与 Trainer 微调。 |

### vercel-labs/agent-skills（2）

| 安装名 | 分类 | 挂载 | 用途 / 安装理由 |
|---|---|---|---|
| `vercel-composition-patterns` | frontend | global | React 组件组合模式（compound components、context、组合 API）。 |
| `vercel-react-best-practices` | frontend | global | Vercel 工程团队的 React/Next.js 性能与最佳实践。 |

### cesartevisual/threejs-skills（10）

| 安装名 | 分类 | 挂载 | 用途 / 安装理由 |
|---|---|---|---|
| `threejs-web` | 3d-rendering, frontend | project (saot/web-app) | Three.js 完整 Web 3D 体验的规划与实现入口。 |
| `threejs-scene` | 3d-rendering, frontend | project (saot/web-app) | Three.js 场景层级、相机取景、坐标变换与渲染器生命周期。 |
| `threejs-geometry` | 3d-rendering, frontend | project (saot/web-app) | Three.js 几何体选择与 BufferGeometry/InstancedMesh 使用。 |
| `threejs-materials` | 3d-rendering, frontend | project (saot/web-app) | Three.js PBR 材质、贴图与颜色管理。 |
| `threejs-shaders` | 3d-rendering, frontend | project (saot/web-app) | Three.js GLSL 着色器与自定义材质效果。 |
| `threejs-animation` | 3d-rendering, frontend | project (saot/web-app) | Three.js 动画片段、骨骼动画与滚动时间线。 |
| `threejs-performance` | 3d-rendering, frontend | project (saot/web-app) | Three.js 帧时间、着色器编译卡顿、draw call 与 GPU 负载优化。 |
| `threejs-webgpu` | 3d-rendering, frontend | project (saot/web-app) | Three.js WebGPURenderer、TSL 节点材质与 WebGPU 迁移。 |
| `threejs-r3f` | 3d-rendering, frontend | project (saot/web-app) | React Three Fiber 场景构建与生命周期。 |
| `threejs-debugging` | 3d-rendering, debugging | project (saot/web-app) | 诊断 Three.js 黑屏、丢模型、颜色错误、闪烁、拾取错误与上下文丢失。 |

## 四、未采用技能及拒绝原因

未采用的原因分四类：**（A）编排冲突风险**、**（B）功能重复/已有更合适版本**、**（C）领域或平台不匹配**、**（D）本机条件不匹配/依赖未授权外部服务**。

### 1. obra/superpowers：15 个中未采用 12 个

- **A 编排冲突风险（不引入第二套编排体系，Orca 保持唯一主要编排）**：`using-superpowers`、`dispatching-parallel-agents`、`subagent-driven-development`、`executing-plans`、`writing-plans`、`using-git-worktrees`、`finishing-a-development-branch`。
- **B 重复**：`test-driven-development`（保留 addyosmani 版本）、`requesting-code-review`（addyo 的 `code-review-and-quality` 已覆盖审查）、`brainstorming` / `diagnosing-superpowers` / `writing-skills`（流程辅助，未带来增量）。
- 只采用 3 个与 Orca 不冲突的独立方法论：`systematic-debugging`、`verification-before-completion`、`receiving-code-review`。

### 2. addyosmani/agent-skills：26 个中未采用 15 个

- **B 重复**：`debugging-and-error-recovery`（已选 `systematic-debugging`）、`browser-testing-with-devtools`（现有浏览器自动化技能覆盖）、`frontend-ui-engineering`（现有前端/设计技能覆盖）、`incremental-implementation` / `source-driven-development` / `doubt-driven-development` / `constraint-driven-development`（偏流程约束，与已选规格/计划技能重叠）。
- **C 范围外/流程仪式化**：`ci-cd-and-automation`、`observability-and-instrumentation`、`shipping-and-launch`、`deprecation-and-migration`、`accessibility-engineering`、`idea-refine`、`interview-me`、`using-agent-skills`（后者与 `agent-context-protocol` 的角色重叠）。

### 3. trailofbits/skills：100 个中未采用 96 个

- **C 平台/语言生态不匹配**：绝大多数为工具与生态专项——`aflpp`、`atheris`、`cargo-fuzz`、`codeql`、`burpsuite-project-parser`、`address-sanitizer`、`constant-time-analysis`、区块链生态（Algorand/Cairo/Cosmos/Solidity 类扫描器）、`firebase-apk-scanner`、`chrome-mcp-troubleshooting` 等。
- 只采用 4 个与语言无关的安全审计方法论技能：`differential-review`、`audit-context-building`、`sharp-edges`、`supply-chain-risk-auditor`。

### 4. openai/skills：43 个中未采用 40 个

- **C/D 平台绑定或超出范围**：Figma 系列 7 项、Notion 4 项、`cloudflare-deploy`、`netlify-deploy`、`render-deploy`、`vercel-deploy`、`sentry`、`linear`、`chatgpt-apps`、`speech`、`transcribe`、`imagegen`、`screenshot`、`migrate-to-codex` 等。
- **B 重复**：`playwright`、`playwright-interactive`（与现有浏览器自动化技能重叠）。
- **B 重复/未取**：`pdf`（现有 pdf 技能）、`skill-creator` / `skill-installer`（已有技能管理与创建流程）。

### 5. anthropics/skills：20 个中未采用 19 个

- **B 重复**：`docx`、`pdf`、`pptx`、`xlsx`（现有库已有同名技能）、`frontend-design`（已有设计/前端技能）、`webapp-testing`（浏览器自动化类已有）、`skill-creator`、`template`、`theme-factory`、`web-artifacts-builder`。
- **C/A 平台绑定或非通用**：`claude-api`、`brand-guidelines`、`internal-comms`、`slack-gif-creator`、`canvas-design`、`algorithmic-art`、`discernment-nudge`、`doc-coauthoring`、`academy-guide`。

### 6. huggingface/skills：23 个中未采用 19 个

- **D 云端重依赖/本机不匹配**：`hf-jobs`、`hf-sandbox`、`hf-share-trace`、`hf-space-*`、`hf-cloud-*`（AWS/SageMaker 系列）、`huggingface-spaces`、`huggingface-zerogpu`、`huggingface-gradio`、`huggingface-trackio`。
- **C 范围外**：`train-sentence-transformers`、`transformers-js`、`trl-training`、`huggingface-datasets`（SAOT 以视觉训练为主，且训练平台/云端流程未获授权使用）。

### 7. K-Dense-AI/scientific-agent-skills：177 个中未采用 167 个

- **C 专业领域不匹配**：绝大多数为生命科学、化学、临床、组学、药物发现等（如 `biopython`、`cellxgene-census`、`deepchem`、`clinical-reports`、`alphagenome`、`bulk-rnaseq` 等），与 SAOT 和通用研发无关。
- **B 重复/过窄**：其余为大量库级包装技能（如 `dask`、`polars`、`seaborn`、`sympy` 等），优先保留与 SAOT 统计/实验/PyTorch 直接相关的 10 项，避免库级技能泛滥。

### 8. vercel-labs/agent-skills：9 个中未采用 7 个

- **D 本机不匹配**：`deploy-to-vercel`、`vercel-cli-with-tokens`（需要平台账号/令牌，涉及外部部署，未授权）；`react-native-skills`、`react-view-transitions`、`vercel-optimize`、`web-design-guidelines`、`writing-guidelines`（超出当前范围或与现有前端/文档技能重叠）。

### 9. cesartevisual/threejs-skills：26 个中未采用 16 个

- **C 范围外（本轮按优先级取核心 10 项）**：`threejs-physics`、`threejs-audio`、`threejs-xr`、`threejs-particles`、`threejs-postprocessing`、`threejs-product-viewer`、`threejs-testing`、`threejs-deployment`、`threejs-html`、`threejs-assets`、`threejs-lighting`、`threejs-interaction`、`threejs-spatial-data`、`threejs-upgrade`、`threejs-game`、`threejs-accessibility`。可按后续任务需要再补。

### 10. mattpocock/skills：39 个中未采用 37 个

- **B 重复**：流程、TDD、评审、诊断、实现、文档、写作类（`tdd`、`code-review`、`diagnosing-bugs`、`implement`、`implement-spec`、`to-spec`、`to-tickets`、`research`、`pr`、`handoff`、`writing-for-agents` 等）与 addyosmani/superpowers 已选技能大面积重叠。
- **B/C 未取**：`ask-matt`、`grill-me`、`grill-with-docs`、`grilling`、`ea`、`software-factory`、`setup-*`、`wizard`、`retro`、`teach`、`writing-*` 等偏个人工作流/教学/配置。只取两个互补的架构词汇技能 `codebase-design`、`domain-modeling`。

### 11. 其他补充调研

- `roboflow/computer-vision-skills`：已拉取审查，面向 Roboflow 平台工作流，与本地 PyTorch/OpenCV 路线不一致，未安装。
- `microsoft/playwright-cli`：主要是 CLI 使用说明，与现有浏览器自动化技能重叠，未安装。
- `NVIDIA/skills`：仅做目录级查看，以平台工具为主，未逐项审查，未安装。
- `trailofbits/skills-curated`：未下载（与已审查的 `trailofbits/skills` 同源）。
- 未执行任何第三方仓库提供的安装脚本；`hf-cli` 文档中出现的 `curl … | bash` 是上游安装说明文本，仅作为文档存在，未运行。

## 五、与已有 66 个技能的重复关系

- `catalog.detect_duplicates()`：**exact 0 / similar 0 / same_upstream 0**。新技能与旧库没有同名、无高度相似描述、无同上游重复。
- 功能层面：旧 66 个偏「工具操作/执行类」（浏览器、音频、图像生成、文档/表格、3D 生成、编码 MCP 等）；新增 50 个填补的是「研发方法论与专业计算」空白：规格/计划/上下文/TDD/评审/简化、系统化调试与交付验证、安全审计方法论（4+2 项）、科学统计与实验设计（10 项）、Three.js（10 项）、React 工程实践（2 项）、HF 视觉与训练工作流（4 项）。
- 唯一注意的边界项：`agent-context-protocol`（旧库已有）与新装的 `planning-and-task-breakdown`、`context-engineering` 同属「编排/上下文」语义，但冲突检测实测 `duplicate_orchestration = null`——后者不声明调度/派发机制，只做需求拆解与上下文整理；Orca 保持唯一编排。

## 六、安装前后数量与各 Agent 挂载状态

| 指标 | 安装前 | 安装后 |
|---|---:|---:|
| 中心库技能总数 | 66 | 116 |
| 新增 | — | 50（10 个仓库） |
| catalog.json revision | 13 | 67 |
| SAOT 项目 Profile 启用数 | 6 | 31 |
| Web 项目 Profile 启用数 | 5 | 15 |

新增技能占用：50 个目录合计 **3.04 MB**。

### 各 Agent 的技能挂载状态（安装后实测）

`现有可见` = 该 Agent 的 skills 目录中可见的技能总数（含原有 66 个）。`整目录链接` = skills 目录整体指向中心库，无法按技能排除。

| Agent | 启用 | 整目录链接 | 可见技能总数 | 本次全局技能(25) | 本次项目技能可见(25) | 形态 |
|---|---|---|---:|---:|---:|---|
| agents | 是 | 否 | 91 | 25 | 0 | 逐个 junction |
| antigravity | 是 | 是 | 116 | 25 | 25 | 整目录链接 |
| claude | 否 | 是 | 116 | 25 | 25 | 整目录链接 |
| codebuddy | 是 | 否 | 90 | 25 | 0 | 逐个 junction |
| codex | 是 | 否 | 90 | 25 | 0 | 逐个 junction |
| commandcode | 是 | 否 | 90 | 25 | 0 | 逐个 junction |
| copilot | 是 | 否 | 90 | 25 | 0 | 逐个 junction |
| cursor | 否 | 是 | 116 | 25 | 25 | 整目录链接 |
| dsh | 是 | 否 | 90 | 25 | 0 | 逐个 junction |
| factory | 是 | 否 | 90 | 25 | 0 | 逐个 junction |
| gemini | 否 | 是 | 116 | 25 | 25 | 整目录链接 |
| jianying | 否 | 否 | 0 | 0 | 0 | 未启用/未挂载 |
| junie | 否 | 是 | 116 | 25 | 25 | 整目录链接 |
| mavis | 是 | 否 | 90 | 25 | 0 | 逐个 junction |
| minimax | 是 | 否 | 90 | 25 | 0 | 逐个 junction |
| opencode | 否 | 否 | 2 | 0 | 0 | 未启用/未挂载 |
| qoder | 是 | 否 | 90 | 25 | 0 | 逐个 junction |
| qoder-cn | 是 | 否 | 90 | 25 | 0 | 逐个 junction |
| qoderwork | 否 | 是 | 116 | 25 | 25 | 整目录链接 |
| qoderworkcn | 否 | 是 | 116 | 25 | 25 | 整目录链接 |
| qwen | 否 | 是 | 116 | 25 | 25 | 整目录链接 |
| trae | 是 | 否 | 90 | 25 | 0 | 逐个 junction |
| trae-cn | 否 | 是 | 116 | 25 | 25 | 整目录链接 |
| workbuddy | 是 | 否 | 91 | 25 | 0 | 逐个 junction |
| workbuddy-ai | 是 | 否 | 90 | 25 | 0 | 逐个 junction |
| zcode | 是 | 否 | 90 | 25 | 0 | 逐个 junction |

- 逐个挂载型启用 Agent 共 15 个，全部完成：全局 25 个 → 15 × 25 = **375 个 junction**；项目专用 25 个在这 15 个 Agent 上均 **0 可见**（挂载层隔离有效）。
- 整目录链接型 9 个（antigravity、claude、cursor、gemini、junie、qoderwork、qoderworkcn、qwen、trae-cn）：自动看到全部 116 个，**项目专用 25 个也随之可见**；这是框架挂载机制导致的限制，不能声称项目隔离在它们身上生效。
- 其余 2 个未启用 Agent（jianying、opencode）：未挂载任何新技能。

## 七、安全审查与冲突检查结果

### 1. 安全扫描

- 对 50 个已安装技能的全部 `.md/.py/.sh/.ts/.js/.txt/.json` 内容做了规则扫描：
  - **提示注入**（`ignore previous instructions`、中文对应表达等）：**0 命中**。
  - **沙箱/权限绕过类指令**：**0 命中**。
  - **数据外泄/远程执行规则**：共 88 处命中，**全部逐条人工复核**：
    - 79 处为 `.env` / 密钥管理相关文本，全部出现在安全指南（如「不要把 .env 提交进 Git」；`security-and-hardening`、`code-review-and-quality` 的检查清单）。
    - 8 处为安全文档中的威胁示例（OWASP XSS 说明、威胁建模枚举、MCP 鉴权代码）。
    - 1 处为 `hf-cli` 文档引用上游的 `curl … | bash` 安装说明，仅文档文本，未执行。
- 没有发现要求提升权限、绕过沙箱、自动上传数据或执行隐藏脚本的指令。
- 第三方脚本只作为技能资源存放；**本次未执行任何第三方脚本**。

### 2. 脚本与 Windows 兼容性

- 13 个已安装技能带脚本，共 45 个脚本文件：`.py` 43 个、`.ts` 1 个、`.sh` 1 个；无 `.bat/.ps1`。
- `.py` 脚本为标准 Python；`systematic-debugging/find-polluter.sh` 为 shell 脚本，Windows 上需 Git Bash/WSL 才能运行（属可选用工具脚本，不影响技能加载）；`condition-based-waiting-example.ts` 为示例代码。
- 全部脚本仅作为资源被引用，技能不会自动执行它们。

### 3. 规范与链接

- `validate_skill`：116/116 通过。修复了 frontmatter 解析器对「跨行纯文本 description」的支持缺陷（`vercel-composition-patterns` 因此通过；已补回归测试）。
- 新技能的相对 Markdown 链接 181 条，其中 27 条无法在本机解析，均为示例占位路径（如 `./src/ordering/GLOSSARY.md`）或上游在线文档路径（如 HF 文档 `../model_doc/vit`），不是缺失的运行必需资源。
- 元数据覆盖（全库 116）：content_hash 116/116、categories 115/116、license 71/116、upstream_ref 68/116、tags 55/116、version 42/116、depends_on 0/116。**新增 50 个**：categories/tags/upstream/license/source_revision/content_hash/notes 均 50/50；查无 version 的保留 unknown，不编造。

### 4. 冲突检测

- `detect_conflicts()` 共 27 条：
  - `duplicate_orchestration`：**null**（无多个技能竞争编排）。
  - `mutual_exclusions`：1 条，既有：`orca-team-local` 正文明确要求使用 Orca 的编排/CLI 技能、不要启用竞争的 `orchestration`。本轮未引入新的编排互斥。
  - `scope_violations`：26 条——25 个项目专用新技能（经整目录链接的 9 个 Agent 可见）+ 既有 `saot-research-preflight`。在逐个挂载型 Agent 上，项目专用技能均为 0 可见。
- 工具明确限制：只识别有明确依据的冲突（声明字段、分类、正文原句），**不做自然语言语义矛盾推断**。

## 八、项目推荐技能组合

### SAOT 项目（`saot` Profile，31 项）：编排 + 科研 + 视觉/数学 + Three.js

- 编排/协作：`orca-team-local`、`orca-cli`、`orchestration`、`agent-context-protocol`、`dev-god`
- 科研预检与专项：`saot-research-preflight`
- 科学计算与实验统计（10）：`experimental-design`、`statistical-analysis`、`statistical-power`、`scientific-critical-thinking`、`scientific-visualization`、`uncertainty-and-units`、`matplotlib`、`scikit-learn`、`pytorch-lightning`、`transformers`
- HF 论文/视觉/工具（4）：`huggingface-papers`、`huggingface-vision-trainer`、`hf-mem`、`hf-cli`
- Jupyter：`jupyter-notebook`
- Three.js / 三维交互（10）：`threejs-web`、`threejs-scene`、`threejs-geometry`、`threejs-materials`、`threejs-shaders`、`threejs-animation`、`threejs-performance`、`threejs-webgpu`、`threejs-r3f`、`threejs-debugging`

### 通用软件工程（15 个逐个挂载型启用 Agent 已直接可见的 25 个全局技能）

- 规格与计划：`spec-driven-development`、`planning-and-task-breakdown`、`context-engineering`
- 实现与质量：`test-driven-development`、`code-review-and-quality`、`code-simplification`、`documentation-and-adrs`、`api-and-interface-design`
- 调试与验证：`systematic-debugging`、`verification-before-completion`、`receiving-code-review`
- 架构词汇：`codebase-design`、`domain-modeling`
- 安全：`security-and-hardening`、`differential-review`、`audit-context-building`、`sharp-edges`、`supply-chain-risk-auditor`、`security-best-practices`、`security-threat-model`
- Git/性能/MCP：`git-workflow-and-versioning`、`performance-optimization`、`mcp-builder`
- React：`vercel-composition-patterns`、`vercel-react-best-practices`

### Web 项目（`web-app` Profile，15 项）

`orca-team-local`、`orca-cli`、`orchestration`、`agent-context-protocol`、`dev-god` + 上述 10 个 Three.js 技能。

## 九、尚未解决的问题与限制

1. **Project Profile 的定位（2026-12-17 晚已明确）**：它是按需发现与推荐技能的资源集合，不是 Agent 能力白名单——不限制 Agent 可访问的技能范围，不要求物理隔离。`verify_project_effect` 仅如实报告可见范围与 Profile 的差异（`positioning=discovery-and-recommendation-resource-set`、`mechanism=logical-only`），不构成强制要求。
2. **9 个整目录链接 Agent 可见全部 116 个技能**（antigravity、claude、cursor、gemini、junie、qoderwork、qoderworkcn、qwen、trae-cn）；15 个逐个挂载型启用 Agent 可见全局 25 个 + 原有技能，项目专用 25 个未挂载。这是各环境的挂载现状，不是缺陷。
3. **上游版本信息缺失**：多数上游 SKILL.md 不写 `version`，新技能只记录到上游 commit；version 字段保持 unknown。
4. **冲突检测的边界**：只做有明确依据的识别（指令互斥、编排竞争、scope 可见性），不声称检测任意语义冲突。
5. **`agent-e-storage` 的分类已在管理端收尾补上**（`project-specific` + 5 个标签）；`find-skills` 目录在 21:26 被其他任务改动，本轮未触碰。
6. **中心库 Git 未提交未推送**：工作区包含本项目的改动（50 个新技能目录 + `agent-context-protocol` 的未提交改动），另有外部任务于 21:51 修改的 `orca-team-local/SKILL.md`、`saot-research-preflight/SKILL.md`（非本轮，未触碰、未纳入归档）；按授权约束未提交、未推送。变更分类与归档见 `backup/skills-install-20261217/CHANGES.md`。
7. **未对所有技能做运行期行为测试**：只做了结构/链接/脚本静态检查与渐进式加载实测；未执行各技能附带脚本（按要求不执行未经审查的脚本）。
8. `trailofbits/skills` 为 CC-BY-SA-4.0：再分发需保留署名与相同许可，记录在元数据中。

## 十、回滚方法

回滚材料（全部在 `D://devtool-hub//backup//skills-install-20261217//`）：

- `manifest.json`：记录 50 个安装项、25 个全局挂载名、25 个项目专用名、安装前快照 id `r0013-2026-12-17_212942`（revision 13，66 技能）。
- `catalog-before.json`：安装前 catalog 快照副本（sha256 `cb3464ad…a6a5`，与 `backup/catalog/r0013-2026-12-17_212942.json` 一致）。
- `rollback.py`：默认 dry-run，加 `--apply` 才执行：
  1. 解除 15 个 Agent 上指向中心库的 375 个全局 junction（只删链接，不动目标）；
  2. 把中心库新增的 50 个技能目录**移动**到 `backup/skills-rollback-<时间戳>/skills/`（不直接删除）；
  3. 调用 `catalog.rollback_catalog('r0013-2026-12-17_212942', verify=True)` 校验 sha256 后恢复 `catalog.json`（版本号继续递增）。
- dry-run 已实测输出 375 个链接、50 个技能、快照 id，未做任何修改。任何 git 操作仍需另行授权，脚本不执行 git。

## 十一、供 Dot 接入 Orca 的正式交接说明

### 当前可直接使用的状态

- **中心库**：`E://dev_cache//agent//agent-skills//skills`，116 个技能（原 66 + 本次 50），`catalog.json` revision 67。
- **Skills Manager 服务**：`http://127.0.0.1:8899`（已重启加载新端点），`/api/health` 正常。
- **MCP**：`D://devtool-hub//mcp_server.py`，57 个工具、annotations 合法、握手自检通过；**只读适配器** `D://devtool-hub//mcp_readonly.py`（18 个只读工具，写操作一律拒绝）。
- **Orca 侧只读适配器未改**：`E://AgentWorkspace//Orca//Setup//toolhub-readonly.py` 原样保留，不与 Dot 冲突。
- **协作协议技能**：中心库 `agent-context-protocol`（SKILL.md + 5 个 references + `scripts/check_brief.py`），可跨框架作为协调者/Worker 的上下文协议；集成方式见其中 `references/orca-integration.md`，不改 Orca 内部程序。

### 建议 Dot 的接入步骤（只读、无副作用）

1. 协调者通过 MCP 先做 **L1 发现**：`search_skills(query=…)` / `list_skills(category=…)`，只取 name/描述/分类，不注入全文。
2. 确定相关技能后 **L2**：`get_skill_instructions(name=…)` 读 SKILL.md 正文；需要细节时 **L3**：`list_skill_resources` → `read_skill_resource` 逐个读参考文件。
3. 派发前用 `agent-context-protocol/scripts/check_brief.py --json -` 校验任务简报（字段：objective、relevant_files、required_skills、dependencies、base_commit、write_scope、acceptance、user_constraints、git_policy、prior_failure；未授权推送 `may_push:true` 会被拒）。
4. 查询项目技能组合：`get_project_profile(project='saot')`（31 项）/ `'web-app'`（15 项）。Profile 是按需发现与推荐技能的资源集合，**不是能力白名单**，不限制 Agent 可访问范围，也不限制其自主研究、算法选择、工具创造与技术决策；`verify_project_effect(project='saot')` 返回 `positioning=discovery-and-recommendation-resource-set`、`mechanism=logical-only`，仅用于了解可见范围现状。
5. Worker 回传按 `references/handoff.md` 格式（含 `git_state`、`test_results`、`user_constraints_check`、`failure_evidence`），再用 `check_brief.py --receipt` 校验。
6. 账本：协调者独占维护 `.agent-context/ledger.md`，Worker 只写独立交接记录 `.agent-context/tasks/<task_id>.md`；多 Git Worktree 场景以协调者共享账本为准，Worker 提交独立交接。

### 边界声明

- 本轮未修改 Orca 配置、DSH 配置、Dot 的 WorkBuddy Bridge 验收或任何停派/停止线规则。
- 中心库 Git 有未提交改动（含其他任务遗留）；新安装 50 个目录未提交、未推送。DoT 若要统一提交，请先与用户确认范围。
- 详细架构与能力缺口/已验证项见 `D://devtool-hub//docs//REVIEW-BRIEF.md`。

## 十二、复现命令与验证证据

```bash
# 全量单元测试（91 个）
cd /d/devtool-hub && python -m unittest discover -s tests

# MCP 握手自检（57 工具 + annotations）
python tests/check_handshake.py

# 校验全部技能（116/116）
python -c "import catalog; print([n for n in catalog.all_skill_names() if not catalog.validate_skill(n)['ok']])"

# 重复 / 冲突 / 覆盖度
python -c "import catalog, json; print(json.dumps(catalog.detect_duplicates(), ensure_ascii=False))"
python -c "import catalog, json; r=catalog.detect_conflicts(); print(r['total'], r['duplicate_orchestration'])"
python -c "import catalog, json; print(json.dumps(catalog.metadata_coverage(), ensure_ascii=False))"

# 回滚演练（不改文件）
python backup/skills-install-20261217/rollback.py
```

**实测证据摘要**：

- 安装脚本执行：`import: True 导入 50 个 skill 到中心库`；`metadata set: 50`；`backfill: True filled 50`；`after: 116 added: 50`。
- 挂载：`mounted global to agents` 覆盖 15 个逐个挂载型启用 Agent，各 25 个；`mount failures: []`；整目录链接 `antigravity` 自动跳过（已整体可见）。
- 只读 MCP 实测（8 步流程）：`search_skills('three.js 材质')` → `threejs-animation/debugging/geometry`；`search_skills('相机标定')` → `saot-research-preflight`；`list_skills(category=security)` → 4 项；`get_skill_instructions('systematic-debugging')` 1000B；`list_skill_resources` 列出 5 个参考文件；`get_project_profile('saot')` 31 项启用。
- `verify_project_effect('saot')`：`positioning=discovery-and-recommendation-resource-set`、`mechanism=logical-only`、`not_enforced=25`、`enforced_on=['jianying']`（仅描述可见范围差异，不代表要求强制隔离）。
- 回滚脚本 dry-run：`待解除的 Agent 链接: 375`、`待移出中心库: 50`、`待恢复快照 r0013-2026-12-17_212942`。

---

附：证据文件位置

- 安装清单与快照：`D://devtool-hub//backup//skills-install-20261217//`
- `catalog.json`：`D://devtool-hub//catalog.json`（revision 67）
- 安装脚本：`D://devtool-hub//tmp//skills-research//install_skills.py`
- 调研源（临时，可清理）：`D://devtool-hub//tmp//skills-research//`

## 十三、管理端收尾（2026-12-17 晚）

### 1. 只读 MCP 适配器与主 MCP 的差异处理

逐项审查了 10 个未进入只读适配器的只读工具，按「无副作用 + 最小权限」处理：

| 工具 | 处理 | 理由 |
|---|---|---|
| `detect_conflicts` | **加入** | 只读治理查询（读 catalog/技能正文/挂载状态） |
| `metadata_coverage` | **加入** | 只读统计 |
| `verify_project_effect` | **加入** | 只读诊断（报告 Profile 与可见范围差异） |
| `diagnose` | **加入** | 只读问题列表（复用已审计的 `hub.scan()`） |
| `mcp_list` | **加入** | 只读分布统计，不返回配置内容 |
| `list_catalog_backups` | **加入** | 只读快照列表 |
| `verify_catalog_backup` | **加入** | 只读 sha256 校验（不含 rollback） |
| `git_status` | **排除** | 返回 remote URL，可能含凭据，超出最小权限 |
| `agent_probe` | **排除** | 接受任意路径做目录探测，不属于治理查询 |
| `scan_path` | **排除** | 接受任意路径做文件系统扫描，不属于治理查询 |

结果：只读适配器 18 → **25 个工具**（版本 1.2.0）。`mcp_readonly.py` 改为启动时才裁剪工具表（`configure()`），导入模块无副作用；启动时强制校验白名单工具全部 `readOnlyHint=true` 且不在 `WRITE_ACTIONS`/`MCP_WRITE_TOOLS`。实测：25 个放行、`git_status`/`scan_path`/`agent_probe`/`rollback_catalog` 全部返回「未知工具」。

### 2. 元数据核实补充（只写可核实项，unknown 保持 unknown）

- `categories` 116/116：补 `agent-e-storage` → `project-specific`（按 SKILL.md 实际内容）。
- `upstream_ref` 64/116：从 `metadata.homepage` / `metadata.official_repository` 补出 `agent-reach`、`ppt-master`；同时清除 6 条把渠道名（`marketplace`/`skillhub`）当 upstream 的历史伪记录（改为未知）。
- `tags` 56/116：新装 50 个 + 原有 5 个 + `agent-e-storage`；其余无可靠来源，保持 unknown。
- `version` 42/116、`license` 71/116、`content_hash` 116/116；`depends_on` 0/116（不编造）。
- 新增回归测试：嵌套 metadata 来源提取、渠道名不算上游、Profile 定位字段。

### 3. Profile 定位与开放研究原则

- Project Profile 明确定位为**按需发现与推荐技能的资源集合，不是能力白名单**：不限制 Agent 可访问范围，不要求物理隔离；`catalog.py`、MCP 工具描述、README、安装报告与 `verify_project_effect` 返回均已统一表述。
- `agent-context-protocol/SKILL.md` 与 `references/skill-loading.md` 增加「Skills are capability supplements」原则：所有 Skills 都是能力补充，不得限制核心 Agent 的自主研究、算法选择、工具创造及技术决策；`required_skills` 是下限不是上限。
- SAOT / Web 项目 Profile 的备注同步更新为上述定位。

### 4. Git 改动范围与独立归档

- **devtool-hub**：本轮改动（只读适配器、元数据、Profile 定位、测试、文档）在本地提交，**未推送**；`ui/index.html` 的既有 3D 书架未提交改动未纳入。
- **中心库**：工作区包含三类改动——① 50 个新技能目录（本轮安装）；② `agent-context-protocol` 的未提交改动（前一轮协议增强 + 本轮开放研究原则补充）；③ 外部任务在 21:51 修改的 `orca-team-local/SKILL.md`、`saot-research-preflight/SKILL.md`（非本轮，未触碰、未纳入归档）。未提交、未推送，未混入其他任务文件。
- **归档**：`backup/skills-install-20261217/` 下新增 `archive/skills-50-20261217.tar.gz`（50 个已安装技能目录快照 + sha256）、`archive/agent-context-protocol.tar.gz`（协议技能快照）、`CHANGES.md`（本轮变更清单与分类）；并复制 `install_skills.py`、`selection_paths.json` 使备份目录自包含。
- 测试：102 个单元测试全过；MCP 握手 57 工具；只读适配器 25 工具端到端通过；协议技能 `validate_skill` 通过。
