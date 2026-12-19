# -*- coding: utf-8 -*-
"""MCP server 工具体积审计（只读统计 + 显式 --probe）。

背景：每个 Agent 启动时会把所有已配置 MCP server 的工具 schema 注入上下文。
工具多、schema 大的 server（例如 70 个工具 / 80+ KB）会长期吃掉常驻预算。
本模块只做「测量 + 分级 + 建议」，不修改任何 MCP 配置。

用法：
    python mcp_audit.py --probe        # 逐个 stdio server 发 initialize + tools/list 测量（会启动子进程，显式执行）
    python mcp_audit.py                # 读缓存出报告
    python mcp_audit.py --json
测量结果缓存在 tmp/mcp_probe_cache.json；MCP 工具（mcp_list）与 budget 只读缓存，
不会在工具调用里偷偷启动子进程。
"""
from __future__ import annotations

import datetime
import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hub  # noqa: E402

CACHE_FILE = hub.TMP_DIR / "mcp_probe_cache.json"

HEAVY_TOOLS = 20          # 工具数阈值
HEAVY_BYTES = 20 * 1024   # schema JSON 体积阈值（约 5k~6.5k tokens）


def load_cache() -> dict:
    try:
        if CACHE_FILE.is_file():
            d = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                return d
    except Exception:
        pass
    return {}


def _canon(cfg: dict) -> str:
    c = dict(cfg or {})
    c.pop("env", None)
    c.pop("disabled", None)
    return json.dumps(c, sort_keys=True, ensure_ascii=False)


def distinct_configs(scan_data: dict | None = None) -> dict:
    """{server: {"cfg": 代表性配置, "agents": [...], "variants": n}}"""
    s = scan_data if scan_data is not None else hub.scan()
    out = {}
    for srv, per in (s.get("mcp") or {}).items():
        cfgs = {}
        agents = []
        for aid, entries in per.items():
            if not entries:
                continue
            cfg = entries[0].get("cfg") or {}
            agents.append(aid)
            cfgs.setdefault(_canon(cfg), cfg)
        if not cfgs:
            continue
        # 取出现次数最多的写法作为代表
        best = max(cfgs.items(), key=lambda kv: sum(
            1 for aid, entries in per.items()
            if entries and _canon(entries[0].get("cfg") or {}) == kv[0]))
        out[srv] = {"cfg": best[1], "agents": sorted(agents), "variants": len(cfgs)}
    return out


def _parse_mcp_body(raw: str, ctype: str):
    """解析 JSON 或 SSE 响应，返回 JSON-RPC 消息列表。"""
    out = []
    if "text/event-stream" in (ctype or "").lower():
        for line in raw.splitlines():
            line = line.strip()
            if line.startswith("data:"):
                try:
                    out.append(json.loads(line[5:].strip()))
                except Exception:
                    pass
    else:
        try:
            d = json.loads(raw)
            out.extend(d if isinstance(d, list) else [d])
        except Exception:
            for line in raw.splitlines():
                line = line.strip()
                if line.startswith("data:"):
                    try:
                        out.append(json.loads(line[5:].strip()))
                    except Exception:
                        pass
    return out


def probe_http(cfg: dict, timeout: float = 8.0) -> dict:
    """探测 Streamable-HTTP / SSE 类型的 MCP server（只做 initialize + tools/list）。"""
    import urllib.request
    t0 = time.time()
    url = cfg.get("url")
    if not url:
        return {"ok": False, "error": "缺少 url", "ms": 0}
    session = {"id": None}

    def post(body):
        hdrs = {"Content-Type": "application/json",
                "Accept": "application/json, text/event-stream"}
        if session["id"]:
            hdrs["Mcp-Session-Id"] = session["id"]
        req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"),
                                     headers=hdrs, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            sid = r.headers.get("Mcp-Session-Id") or r.headers.get("mcp-session-id")
            if sid:
                session["id"] = sid
            ctype = r.headers.get("Content-Type", "")
            raw = r.read().decode("utf-8", "replace")
            return raw, ctype

    try:
        raw, ctype = post({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                           "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                      "clientInfo": {"name": "skills-manager-audit", "version": "1.0"}}})
        try:
            post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        except Exception:
            pass
        raw, ctype = post({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        tools = None
        for m in _parse_mcp_body(raw, ctype):
            if m.get("id") == 2 and isinstance(m.get("result"), dict):
                tools = m["result"].get("tools")
        ms = int((time.time() - t0) * 1000)
        if tools is None:
            return {"ok": False, "error": "HTTP 未返回 tools/list", "ms": ms, "transport": "http"}
        blob = json.dumps(tools, ensure_ascii=False, separators=(",", ":"))
        return {"ok": True, "tools": len(tools), "schema_bytes": len(blob.encode("utf-8")),
                "tool_names_sample": [t.get("name") for t in tools[:5] if isinstance(t, dict)],
                "ms": ms, "transport": "http"}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {str(e)[:100]}",
                "ms": int((time.time() - t0) * 1000), "transport": "http"}


def probe_server(cfg: dict, timeout: float = 8.0) -> dict:
    """启动一个 stdio MCP server，发 initialize + tools/list，量工具数与 schema 字节数。"""
    t0 = time.time()
    if cfg.get("disabled") is True:
        return {"ok": False, "disabled": True, "error": "配置里已停用 (disabled=true)", "ms": 0}
    cmd = cfg.get("command")
    if not cmd:
        if cfg.get("url"):
            return probe_http(cfg, timeout)
        return {"ok": False, "error": "既无 command 也无 url", "ms": 0}
    exe = hub._resolve_cmd(str(cmd))
    if exe is False:
        return {"ok": False, "error": f"命令不可达: {cmd}", "ms": 0}
    argv = [str(exe) if exe else str(cmd)] + [str(a) for a in (cfg.get("args") or [])]
    env = dict(os.environ)
    for k, v in (cfg.get("env") or {}).items():
        if v is not None:
            env[str(k)] = str(v)
    msgs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                    "clientInfo": {"name": "skills-manager-audit", "version": "1.0"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    ]
    payload = "".join(json.dumps(m) + "\n" for m in msgs)
    try:
        proc = subprocess.Popen(
            argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            cwd=str(hub.HUB_DIR), env=env, text=True, encoding="utf-8", errors="replace",
            creationflags=getattr(hub, "_NO_WINDOW", 0))
    except Exception as e:
        return {"ok": False, "error": f"启动失败: {type(e).__name__}: {e}", "ms": int((time.time() - t0) * 1000)}
    q: "queue.Queue[str]" = queue.Queue()

    def reader():
        try:
            for line in proc.stdout:
                q.put(line)
        except Exception:
            pass
        q.put("")

    th = threading.Thread(target=reader, daemon=True)
    th.start()
    try:
        proc.stdin.write(payload)
        proc.stdin.flush()
    except Exception:
        pass
    tools = None
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            line = q.get(timeout=max(0.05, deadline - time.time()))
        except queue.Empty:
            break
        if line == "":
            break
        line = line.strip()
        if not line:
            continue
        try:
            d = json.loads(line)
        except Exception:
            continue
        if d.get("id") == 2 and isinstance(d.get("result"), dict):
            tools = d["result"].get("tools")
            break
    try:
        proc.kill()
    except Exception:
        pass
    try:
        proc.wait(timeout=2)
    except Exception:
        pass
    ms = int((time.time() - t0) * 1000)
    if tools is None:
        return {"ok": False, "error": f"超时或未返回 tools/list（{timeout}s）", "ms": ms}
    blob = json.dumps(tools, ensure_ascii=False, separators=(",", ":"))
    return {"ok": True, "tools": len(tools), "schema_bytes": len(blob.encode("utf-8")),
            "tool_names_sample": [t.get("name") for t in tools[:5] if isinstance(t, dict)],
            "ms": ms}


def probe_all(timeout: float = 8.0, only: list[str] | None = None) -> dict:
    configs = distinct_configs()
    servers = {}
    for srv, info in sorted(configs.items()):
        if only and srv not in only:
            continue
        r = probe_server(info["cfg"], timeout=timeout)
        r["agents"] = info["agents"]
        servers[srv] = r
    out = {"generated": hub.now_iso(), "timeout": timeout, "servers": servers}
    CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
    CACHE_FILE.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


def _est_tokens_from_bytes(n: int) -> dict:
    # JSON schema 以 ASCII 为主：粗估 4~3 字节/token
    return {"low": n // 4, "high": max(n // 3, n // 4)}


def summary(scan_data: dict | None = None) -> dict:
    """读缓存 + 当前配置，给出每个 server 与每个 agent 的体积统计（纯只读）。"""
    s = scan_data if scan_data is not None else hub.scan()
    cache = load_cache()
    cached = cache.get("servers") or {}
    configs = distinct_configs(s)
    servers = []
    for srv, info in sorted(configs.items(), key=lambda kv: -len(kv[1]["agents"])):
        c = cached.get(srv)
        row = {"server": srv, "agents": info["agents"], "agent_count": len(info["agents"]),
               "variants": info["variants"], "probed": bool(c), "ok": bool(c and c.get("ok")),
               "tools": (c or {}).get("tools"), "schema_bytes": (c or {}).get("schema_bytes"),
               "error": (c or {}).get("error")}
        row["disabled"] = bool(c and c.get("disabled"))
        row["transport"] = (c or {}).get("transport") or ("http" if (info["cfg"].get("url") and not info["cfg"].get("command")) else "stdio")
        if c and c.get("ok"):
            est = _est_tokens_from_bytes(int(c.get("schema_bytes") or 0))
            row["token_est_low"], row["token_est_high"] = est["low"], est["high"]
            row["level"] = ("heavy" if (int(c.get("tools") or 0) > HEAVY_TOOLS
                                        or int(c.get("schema_bytes") or 0) > HEAVY_BYTES)
                            else "ok")
        elif row["disabled"]:
            row["level"] = "disabled"
        else:
            row["level"] = "unknown" if not c else "unreachable"
        servers.append(row)

    by_agent = {}
    for srv, info in configs.items():
        c = cached.get(srv) or {}
        for aid in info["agents"]:
            b = by_agent.setdefault(aid, {"servers": 0, "tools": 0, "schema_bytes": 0,
                                          "unreachable": [], "unknown": []})
            b["servers"] += 1
            if c.get("ok"):
                b["tools"] += int(c.get("tools") or 0)
                b["schema_bytes"] += int(c.get("schema_bytes") or 0)
            elif c.get("disabled"):
                b["disabled"] = (b.get("disabled") or 0) + 1
            elif c:
                b["unreachable"].append(srv)
            else:
                b["unknown"].append(srv)
    for aid, b in by_agent.items():
        est = _est_tokens_from_bytes(b["schema_bytes"])
        b["token_est_low"], b["token_est_high"] = est["low"], est["high"]
    return {"generated": cache.get("generated"), "cache_file": str(CACHE_FILE),
            "cache_present": bool(cache), "heavy_tools": HEAVY_TOOLS, "heavy_bytes": HEAVY_BYTES,
            "servers": servers, "by_agent": by_agent,
            "note": "schema 体积来自显式运行 `python mcp_audit.py --probe` 的缓存；"
                    "未探测的 server 标 unknown。本报告只做测量与分级，不改任何 MCP 配置。"}


def main(argv: list[str]) -> int:
    do_probe = "--probe" in argv
    as_json = "--json" in argv
    timeout = 8.0
    only = None
    if "--timeout" in argv:
        timeout = float(argv[argv.index("--timeout") + 1])
    if "--only" in argv:
        only = [x for x in argv[argv.index("--only") + 1].split(",") if x]
    if do_probe:
        r = probe_all(timeout=timeout, only=only)
        if as_json:
            print(json.dumps(r, ensure_ascii=False, indent=2))
            return 0
        print(f"probed {len(r['servers'])} servers @ {r['generated']}")
        for srv, v in sorted(r["servers"].items()):
            if v.get("ok"):
                print(f"  {srv:24} tools={v['tools']:3} schema={v['schema_bytes']:7} B  {v['ms']} ms")
            else:
                print(f"  {srv:24} FAILED: {v.get('error')}  {v.get('ms')} ms")
        return 0
    s = summary()
    if as_json:
        print(json.dumps(s, ensure_ascii=False, indent=2))
        return 0
    if not s["cache_present"]:
        print("还没有探测缓存。先运行: python mcp_audit.py --probe")
    print(f"{'server':24} {'agents':>6} {'tools':>6} {'schema':>9}  level")
    for r in s["servers"]:
        tools = "-" if r["tools"] is None else str(r["tools"])
        b = "-" if r["schema_bytes"] is None else f"{r['schema_bytes']/1024:.1f} KB"
        print(f"{r['server']:24} {r['agent_count']:6} {tools:>6} {b:>9}  {r['level']}")
    print("\nby agent:")
    for aid, b in sorted(s["by_agent"].items()):
        print(f"  {aid:14} servers={b['servers']:2} tools={b['tools']:3} "
              f"schema={b['schema_bytes']/1024:6.1f} KB  est_tokens={b['token_est_low']}~{b['token_est_high']}"
              + (f"  unreachable={b['unreachable']}" if b["unreachable"] else "")
              + (f"  unknown={len(b['unknown'])}" if b["unknown"] else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
