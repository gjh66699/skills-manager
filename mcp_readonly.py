#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Skills Manager 只读 MCP 适配器（渐进式加载 + 只读治理查询）

用途：给 Orca 的协调者 / Worker 一个**只能读**的技能接口。
暴露 L1 发现、L2 读指令、L3 读资源，以及经逐项审查确认无副作用的治理查询；
所有写操作一律不注册。

与 E:\\AgentWorkspace\\Orca\\Setup\\toolhub-readonly.py 的区别：
- 那份是 Orca 环境里已验收的只读白名单（当前 10 个工具：hub_overview / list_skills /
  list_agents / agent_skills / search_skills / get_skill_metadata / get_skill_instructions /
  list_skill_resources / read_skill_resource / get_project_profile），属于 Orca 配置，不在这里改。
- 这份（27 个只读工具）在其基础上多暴露了 L3 资源读取、只读治理查询、诊断、
  上下文预算审计与挂载策略矩阵，协调者可以真正按需加载技能并看清各 Agent 的预算。
- 两者互不影响；要用哪份由 MCP 配置决定。本适配器不再包含 mcp_list（外部 MCP 配置管理已移除）。

最小权限：只放「能读、且不会改任何状态」的工具。
明确不开放（见 EXCLUDED 注释）：
- git_status        —— 输出含 remote URL，可能带凭据
- agent_probe       —— 接受任意路径做目录探测
- scan_path         —— 接受任意路径做文件系统扫描
这三者都不是技能发现/加载/治理查询所必需。

配置示例：
{
  "mcpServers": {
    "skills-manager-readonly": {
      "command": "python",
      "args": ["D:/devtool-hub/mcp_readonly.py"]
    }
  }
}
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

ADAPTER_VERSION = "1.4.0"

# 只读白名单：发现 + 加载 + 读取类治理工具，一个写工具都不放
ALLOW = frozenset({
    # 总览与挂载
    "hub_overview", "list_agents", "agent_skills", "list_skills",
    # L1 发现
    "search_skills", "get_skill_metadata", "list_categories",
    # L2 / L3 按需加载
    "get_skill_instructions", "list_skill_resources", "read_skill_resource",
    # 只读治理：校验、重复、依赖、兼容性、冲突、覆盖度、本地漂移
    "validate_skill", "detect_duplicates", "check_dependencies", "check_compatibility",
    "detect_conflicts", "metadata_coverage", "check_updates",
    # 只读诊断：环境问题列表、挂载策略矩阵、上下文预算（不再提供外部 MCP 配置分布）
    "diagnose", "mount_strategies", "context_budget",
    # 项目技能配置（只读部分；Profile 是发现与推荐资源集合，不是能力白名单）
    "list_projects", "get_project_profile", "export_project_profile",
    "recommend_skills_for_project", "verify_project_effect",
    # catalog 备份查看与校验（只读；不含 rollback）
    "list_catalog_backups", "verify_catalog_backup",
})

# 明确不进入只读适配器的只读工具：
# - git_status / agent_probe / scan_path：信息泄露面或任意路径探测
# - check_upstream_updates：会联网查询 GitHub API，只读适配器保持纯本地
EXCLUDED = frozenset({"git_status", "agent_probe", "scan_path", "check_upstream_updates"})


def configure(upstream):
    """把主 MCP 的工具表裁剪为只读白名单（在启动时调用，导入模块本身无副作用）。"""
    missing = ALLOW - set(upstream.HANDLERS)
    if missing:
        raise RuntimeError(f"Skills Manager 版本变化，缺少已批准的工具: {sorted(missing)}")

    # 只放「既有白名单、又明确标注 readOnlyHint」的工具。
    # 标注缺失或为 false 一律剔除 —— 宁可少暴露，不可误开放。
    tools = [
        t for t in upstream.TOOLS
        if t.get("name") in ALLOW and t.get("annotations", {}).get("readOnlyHint") is True
    ]
    dropped = ALLOW - {t["name"] for t in tools}
    if dropped:
        raise RuntimeError(f"这些工具未标注为只读，已拒绝暴露: {sorted(dropped)}")

    # 写操作集合里绝不能出现白名单工具
    if set(upstream.hub.WRITE_ACTIONS) & ALLOW:
        raise RuntimeError("Skills Manager 版本变化：只读工具被标记为写操作")
    if set(getattr(upstream, "MCP_WRITE_TOOLS", ())) & ALLOW:
        raise RuntimeError("Skills Manager 版本变化：只读工具出现在 MCP 写工具集合")

    upstream.TOOLS = tools
    upstream.HANDLERS = {k: upstream.HANDLERS[k] for k in ALLOW}
    upstream.SERVER_INFO = {"name": "skills-manager-readonly", "version": ADAPTER_VERSION}


def main():
    import mcp_server as upstream
    configure(upstream)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8")
        sys.stdout.reconfigure(encoding="utf-8")
    upstream.main()


if __name__ == "__main__":
    main()
