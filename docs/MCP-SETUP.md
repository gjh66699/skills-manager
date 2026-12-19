# MCP 配置通用指南（仅手动接入参考）

给市面上各类 AI agent **手动**配置 MCP server 时，**文件位置、语法、字段名全都不一样**。
这份文档按「格式族」归类，给你可以直接照抄的写法。

> **范围说明**：Skills Manager 已经**不再管理、同步或修改任何 Agent 的 MCP 配置**（没有 MCP 管理面板、没有 `mcp_sync` / `mcp_remove` / `mcp_list` 工具）。
> 本文只用于你想**手动**把 `skills-manager` 自己的 MCP Server 接进某个 Agent 时照抄；程序不会替你写这些文件。
> 本文以配置 `skills-manager` 为例。

## 先确认两个值

```bash
where python     # Windows：Python 绝对路径
which python     # macOS / Linux

# mcp_server.py 的绝对路径 = 本仓库克隆位置
```

下文用 `C:\Python313\python.exe` 和 `D:\skills-manager\mcp_server.py` 占位，**换成你自己的**。

---

# 格式族 A · 标准 JSON（最常见）

**顶层键** `mcpServers`，**启动命令** `command` + `args`。

```json
{
  "mcpServers": {
    "skills-manager": {
      "type": "stdio",
      "command": "C:\\Python313\\python.exe",
      "args": ["D:\\skills-manager\\mcp_server.py"]
    }
  }
}
```

要点：

- `type` 可以省略（默认 stdio）
- Windows 路径的反斜杠在 JSON 里要写成 `\\`
- 文件里已有别的 server 就**合并**，不要覆盖整个文件

| Agent | 文件 |
|---|---|
| WorkBuddy | `~/.workbuddy/mcp.json` |
| WorkBuddy AI | `~/.workbuddy-ai/mcp.json` |
| CodeBuddy | `~/.codebuddy/mcp.json` |
| CommandCode | `~/.commandcode/mcp.json` |
| Factory | `~/.factory/mcp.json` |
| Cursor | `~/.cursor/mcp.json` |
| Junie (JetBrains) | `~/.junie/mcp/*.json` |
| Kiro | `~/.kiro/settings/mcp.json` |
| Amp | `~/.config/amp/settings.json` |
| **Claude Desktop** | Win: `%APPDATA%\Claude\claude_desktop_config.json`<br>mac: `~/Library/Application Support/Claude/claude_desktop_config.json` |
| **Windsurf** | `~/.codeium/windsurf/mcp_config.json` |
| **Cline**（VS Code 扩展） | Win: `%APPDATA%\Code\User\globalStorage\saoudrizwan.claude-dev\settings\cline_mcp_settings.json` |
| **Roo Code**（VS Code 扩展） | Win: `%APPDATA%\Code\User\globalStorage\rooveterinaryinc.roo-cline\settings\mcp_settings.json` |
| **VS Code Copilot** | 工作区 `.vscode/mcp.json`，或用户设置里 `mcp.servers` |
| **Antigravity**（Google） | Win: `%APPDATA%\antigravity\User\mcp.json`<br>mac: `~/Library/Application Support/antigravity/User/mcp.json` |

> Cline / Roo / Windsurf 也可以直接在应用内的 MCP 设置界面里添加，不用手改文件。

---

# 格式族 B · 混在 settings.json 里

**语法和 A 完全一样**，但这个文件里还塞着 model、providers、security 等其它配置。

```json
{
  "model": "claude-sonnet-4",
  "providers": { "...": "..." },
  "mcpServers": {
    "skills-manager": {
      "type": "stdio",
      "command": "C:\\Python313\\python.exe",
      "args": ["D:\\skills-manager\\mcp_server.py"]
    }
  },
  "security": { "...": "..." }
}
```

要点：

- **只往 `mcpServers` 里加一项**，其它键一个字都别动
- 改前备份；JSON 不允许尾逗号
- 验证：`python -m json.tool <文件>`

| Agent | 文件 |
|---|---|
| Qoder | `~/.qoder/settings.json` |
| Qoder CN | `~/.qoder-cn/settings.json` |
| Qwen Code | `~/.qwen/settings.json` |
| Gemini CLI | `~/.gemini/settings.json`（也可能在 `~/.gemini/config/mcp_config.json`） |
| **Zed** | `~/.config/zed/settings.json` —— **键名是 `context_servers`**，不是 `mcpServers` |

Zed 的写法：

```json
{
  "context_servers": {
    "skills-manager": {
      "command": {
        "path": "C:\\Python313\\python.exe",
        "args": ["D:\\skills-manager\\mcp_server.py"]
      }
    }
  }
}
```

---

# 格式族 C · JSONC（带注释）

**语法接近 A，但允许注释和尾逗号**，字段名也可能不同。

### OpenCode

文件：`~/.config/opencode/opencode.jsonc`

```jsonc
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "skills-manager": {
      "type": "local",                        // local = 本地进程，remote = 远程
      "command": ["C:\\Python313\\python.exe", "D:\\skills-manager\\mcp_server.py"],
      "environment": { "KEY": "value" },      // 注意不是 env
      "enabled": true
    }
  }
}
```

三个差异要记住：

1. `type` 用 **`local` / `remote`**，不是 `stdio` / `http`
2. `command` 是**数组**，第一个元素是程序、其余是参数（没有独立的 `args`）
3. 环境变量字段叫 **`environment`**，不是 `env`

远程 server：

```jsonc
"my-remote": { "type": "remote", "url": "https://example.com/mcp", "enabled": true }
```

---

# 格式族 D · TOML

表名是小写下划线的 `mcp_servers`，语法和 JSON 完全不同。

文件：`~/.codex/config.toml`

```toml
[mcp_servers.skills-manager]
command = 'C:\Python313\python.exe'
args = ['D:\skills-manager\mcp_server.py']
```

要点：

- TOML 用**单引号**，反斜杠**不用转义**
- `env_vars` 和 JSON 的 `env` **不是一个东西**：
  - `env_vars` = 允许透传的系统环境变量**名单**（值来自系统环境）
  - 要写具体值，用子表：

```toml
[mcp_servers.skills-manager.env]
MY_TOKEN = "abc123"
```

- 支持 `startup_timeout_sec = 120`、`enabled = false` 等独有字段
- **TOML 写错会让 agent 直接启动失败**，改前备份，改后验证：

```bash
python -c "import tomllib;tomllib.load(open(r'C:\Users\你\.codex\config.toml','rb'))"
```

| Agent | 文件 | 说明 |
|---|---|---|
| Codex | `~/.codex/config.toml` | 支持完整 |
| StepCode | `~/.stepcode/config.toml` | 取决于版本，不生效说明该版本不支持 MCP |

---

# 格式族 E · YAML

文件：`~/.config/goose/config.yaml`

```yaml
extensions:
  skills-manager:
    type: stdio
    cmd: C:\Python313\python.exe
    args:
      - D:\skills-manager\mcp_server.py
    enabled: true
```

要点：Goose 的键是 `extensions`，程序字段叫 `cmd`。也支持在应用内的 Extensions 面板添加。

---

# 格式族 F · 特殊位置

| Agent | 文件 | 特殊之处 |
|---|---|---|
| **Claude Code** | `~/.claude.json` | 在 **home 根目录**，不在 `~/.claude/` 里。文件通常很大（含项目历史），改前务必备份 |
| **Copilot** | `~/.copilot/mcp-config.json` | `type` 用 `local`/`http`；**`tools` 字段必填**，不写不加载 |
| **Gemini CLI** | `~/.gemini/settings.json` | 也可能读 `~/.gemini/config/mcp_config.json` |

### Claude Code

```json
{
  "mcpServers": {
    "skills-manager": {
      "type": "stdio",
      "command": "C:\\Python313\\python.exe",
      "args": ["D:\\skills-manager\\mcp_server.py"]
    }
  }
}
```

也可以用命令：`claude mcp add skills-manager -- python D:\skills-manager\mcp_server.py`

### Copilot

```json
{
  "mcpServers": {
    "skills-manager": {
      "type": "local",
      "command": "C:\\Python313\\python.exe",
      "args": ["D:\\skills-manager\\mcp_server.py"],
      "tools": ["*"]
    }
  }
}
```

- `type` 必须是 `"local"` 或 `"http"`，**没有 stdio 这个值**
- `tools: ["*"]` 开放全部工具；也可以写具体名单来限制权限
- 远程：`{"type": "http", "url": "...", "tools": ["*"]}`

---

# 完整对照表

| Agent | 文件 | 顶层键 | type 值 | 特殊 |
|---|---|---|---|---|
| WorkBuddy | `~/.workbuddy/mcp.json` | `mcpServers` | `stdio` | — |
| WorkBuddy AI | `~/.workbuddy-ai/mcp.json` | `mcpServers` | `stdio` | — |
| CodeBuddy | `~/.codebuddy/mcp.json` | `mcpServers` | `stdio` | — |
| CommandCode | `~/.commandcode/mcp.json` | `mcpServers` | `stdio` | — |
| Factory | `~/.factory/mcp.json` | `mcpServers` | `stdio` | — |
| Cursor | `~/.cursor/mcp.json` | `mcpServers` | `stdio` | — |
| Junie | `~/.junie/mcp/*.json` | `mcpServers` | `stdio` | — |
| Kiro | `~/.kiro/settings/mcp.json` | `mcpServers` | `stdio` | — |
| Amp | `~/.config/amp/settings.json` | `mcpServers` | `stdio` | — |
| Claude Desktop | `%APPDATA%\Claude\claude_desktop_config.json` | `mcpServers` | `stdio` | 位置随系统 |
| Windsurf | `~/.codeium/windsurf/mcp_config.json` | `mcpServers` | `stdio` | — |
| Cline | VS Code globalStorage | `mcpServers` | `stdio` | 扩展目录 |
| Roo Code | VS Code globalStorage | `mcpServers` | `stdio` | 扩展目录 |
| VS Code Copilot | `.vscode/mcp.json` | `servers` | `stdio` | 工作区级 |
| Qoder | `~/.qoder/settings.json` | `mcpServers` | `stdio` | 混在其它配置 |
| Qoder CN | `~/.qoder-cn/settings.json` | `mcpServers` | `stdio` | 混在其它配置 |
| Qwen Code | `~/.qwen/settings.json` | `mcpServers` | `stdio` | 混在其它配置 |
| Gemini CLI | `~/.gemini/settings.json` | `mcpServers` | `stdio` | 两个位置 |
| **Zed** | `~/.config/zed/settings.json` | **`context_servers`** | 无 | 嵌套 command |
| **OpenCode** | `~/.config/opencode/opencode.jsonc` | **`mcp`** | **`local`/`remote`** | **command 是数组**，`environment` |
| **Copilot** | `~/.copilot/mcp-config.json` | `mcpServers` | **`local`/`http`** | **`tools` 必填** |
| **Claude Code** | `~/.claude.json` | `mcpServers` | `stdio` | 在 home 根目录 |
| **Codex** | `~/.codex/config.toml` | **`mcp_servers`** | 无 | **TOML** |
| **Goose** | `~/.config/goose/config.yaml` | **`extensions`** | `stdio` | **YAML**，字段叫 `cmd` |
| StepCode | `~/.stepcode/config.toml` | `mcp_servers` | 无 | TOML，看版本 |

---

# 这些差异现在由谁处理

**由你手动处理。** Skills Manager 现在只识别包含 `skills/` 或 `plugins/` 目录的 Agent 来管理技能；
它不扫描 MCP 配置文件、不读取其中内容，也不会写入或删除任何 MCP 条目。
下表仅供你手工合并配置时对照格式：

- JSONC 的注释、尾逗号：手工编辑时注意保留合法 JSON
- `command` 写成数组（OpenCode）：按上面对应格式族的片段照抄
- `type: local` + 必填 `tools`（Copilot / VS Code）：别忘了 `tools: ["*"]`
- 任何 Agent 的 MCP 配置改完都必须**完全重启该 Agent** 才生效

---

# 常见问题

**配好了但 agent 里看不到工具？**
MCP 配置是**启动时读取**的，必须**完全退出再打开**那个 agent，刷新页面没用。

**提示找不到 python？**
用绝对路径。Windows 用 `where python` 查；有多个版本时选想要的那个。

**提示 No module named ...？**
`mcp_server.py` 是零依赖的（只用标准库）。报缺模块说明用的不是这个脚本，或 Python 环境不对。

**同一个 server 要在多个 agent 各配一份？**
架构必然 —— 每个 agent 独立进程、各读各的配置，没有全局注册表。
Skills Manager 不再提供一键同步；请按上面各家片段手动复制配置，改完重启对应 Agent。

**怎么确认配好了？**
重启 agent 后问它：「列一下我现在有哪些 agent」—— 能列出全部 agent 就说明 skills-manager 的 MCP 工具已加载。

---

# 参考

- MCP 官方客户端列表：https://modelcontextprotocol.io/clients
- 客户端大全：https://github.com/punkpeye/awesome-mcp-clients
- 各 agent 的官方文档（MCP 支持情况以官方为准，本文可能滞后）
