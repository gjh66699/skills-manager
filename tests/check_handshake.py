# -*- coding: utf-8 -*-
"""MCP 协议自检：走一遍真实的 stdio 握手 + tools/list，校验暴露给客户端的工具定义。

跑法：python tests/check_handshake.py
退出码 0 = 通过，1 = 失败。CI 直接调用它。
"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXPECTED_TOOLS = 64


def main():
    msgs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                    "clientInfo": {"name": "ci", "version": "0"}}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    ]
    payload = "\n".join(json.dumps(m) for m in msgs) + "\n"

    proc = subprocess.run(
        [sys.executable, str(ROOT / "mcp_server.py")],
        input=payload, capture_output=True, text=True, timeout=30,
        cwd=str(ROOT),
    )
    out = [l for l in proc.stdout.splitlines() if l.strip()]
    if not out:
        print(f"[FAIL] 没有输出。stderr: {proc.stderr[:500]}")
        return 1

    replies = []
    for line in out:
        try:
            replies.append(json.loads(line))
        except json.JSONDecodeError:
            print(f"[SKIP] 非 JSON 行: {line[:120]}")

    init = next((r for r in replies if r.get("id") == 1), None)
    if not init or "result" not in init:
        print(f"[FAIL] initialize 无响应: {init}")
        return 1
    print(f"[OK] initialize -> protocolVersion="
          f"{init['result'].get('protocolVersion')} "
          f"server={init['result'].get('serverInfo', {}).get('name')}")

    tools_msg = next((r for r in replies if r.get("id") == 2), None)
    if not tools_msg or "result" not in tools_msg:
        print(f"[FAIL] tools/list 无响应: {tools_msg}")
        return 1
    tools = tools_msg["result"]["tools"]

    if len(tools) != EXPECTED_TOOLS:
        print(f"[FAIL] 工具数 {len(tools)} != {EXPECTED_TOOLS}")
        return 1
    print(f"[OK] tools/list -> {len(tools)} 个工具")

    missing = [t["name"] for t in tools if "annotations" not in t]
    if missing:
        print(f"[FAIL] 缺 annotations: {missing}")
        return 1

    bad = []
    for t in tools:
        a = t["annotations"]
        for k in ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint"):
            if not isinstance(a.get(k), bool):
                bad.append(f"{t['name']}.{k}")
        if a.get("readOnlyHint") and a.get("destructiveHint"):
            bad.append(f"{t['name']} 同时只读+破坏性")
    if bad:
        print(f"[FAIL] annotations 有误: {bad}")
        return 1

    print(f"[OK] 全部 {len(tools)} 个工具都带合法的 annotations")
    print("PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
