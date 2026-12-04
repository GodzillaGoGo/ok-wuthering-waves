"""Minimal Streamable-HTTP MCP client for the running local ok-wuthering-waves instance."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import time
import urllib.request

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def discover_server(project_dir: Path = REPO_ROOT) -> dict:
    from ok.core.mcp_server import discover_mcp_servers

    servers = discover_mcp_servers([project_dir])
    if not servers:
        # Fallback: read newest connection json directly (e.g. if psutil inspect differs)
        conn_dir = project_dir / "logs" / "mcp" / "connections"
        files = sorted(conn_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True) if conn_dir.is_dir() else []
        if not files:
            raise RuntimeError(f"No live OK-WW MCP server found under {project_dir}")
        return json.loads(files[0].read_text(encoding="utf-8"))
    return servers[0]


class McpClient:
    def __init__(self, url: str, token: str):
        self.url = url
        self.token = token
        self.session_id: str | None = None
        self._id = 0

    def _post(self, payload: dict, timeout: float = 30.0) -> dict | None:
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        if self.session_id:
            headers["mcp-session-id"] = self.session_id
        req = urllib.request.Request(
            self.url,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(req, timeout=timeout) as resp:
                sid = resp.headers.get("mcp-session-id")
                if sid:
                    self.session_id = sid
                body = resp.read().decode("utf-8", errors="replace").strip()
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"HTTP {exc.code} from {self.url}: {err_body}") from exc
        if not body:
            return None
        if body.startswith("event:") or body.startswith("data:"):
            for line in body.splitlines():
                if line.startswith("data:"):
                    return json.loads(line[5:].strip())
        return json.loads(body)

    def initialize(self) -> None:
        self._id += 1
        self._post({
            "jsonrpc": "2.0",
            "id": self._id,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "ok-ww-axis-client", "version": "1.0"},
            },
        })
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def call_tool(self, name: str, arguments: dict | None = None, timeout: float = 30.0):
        self._id += 1
        resp = self._post({
            "jsonrpc": "2.0",
            "id": self._id,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments or {}},
        }, timeout=timeout)
        if not resp:
            return None
        if "error" in resp:
            raise RuntimeError(f"MCP error: {resp['error']}")
        result = resp.get("result", {})
        if result.get("isError"):
            raise RuntimeError(f"MCP tool error: {result}")
        if "structuredContent" in result:
            return result["structuredContent"]
        content = result.get("content") or []
        if content and content[0].get("type") == "text":
            text = content[0].get("text", "")
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                return text
        return result


def wait_for_run(client: McpClient, run_id: str, timeout_s: float = 180.0, poll_s: float = 1.0) -> dict:
    deadline = time.monotonic() + timeout_s
    last = {}
    while time.monotonic() < deadline:
        last = client.call_tool("get_run_status", {"run_id": run_id})
        state = str((last or {}).get("state", "")).casefold()
        if state in {"succeeded", "failed", "stopped", "cancelled", "completed", "error"}:
            return last
        time.sleep(poll_s)
    client.call_tool("stop_task", {"run_id": run_id})
    raise TimeoutError(f"Run {run_id} timed out after {timeout_s}s; last={last}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Call local OK-WW MCP server.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("screenshot")
    sub.add_parser("list-tasks")
    p_code = sub.add_parser("run-code")
    p_code.add_argument("source", help="Python snippet or @file")
    p_code.add_argument("--wait", type=float, default=30.0)
    p_task = sub.add_parser("run-task")
    p_task.add_argument("file_path")
    p_task.add_argument("--wait", type=float, default=180.0)
    p_status = sub.add_parser("status")
    p_status.add_argument("run_id")
    p_stop = sub.add_parser("stop")
    p_stop.add_argument("run_id")

    args = parser.parse_args(argv)
    info = discover_server()
    client = McpClient(info["url"], info["token"])
    client.initialize()

    if args.cmd == "screenshot":
        out = client.call_tool("screenshot")
    elif args.cmd == "list-tasks":
        out = client.call_tool("list_tasks")
    elif args.cmd == "run-code":
        src = Path(args.source[1:]).read_text(encoding="utf-8") if args.source.startswith("@") else args.source
        started = client.call_tool("run_code", {"source": src})
        out = wait_for_run(client, started["run_id"], timeout_s=args.wait) if args.wait > 0 else started
    elif args.cmd == "run-task":
        started = client.call_tool("run_task", {"file_path": str(Path(args.file_path).resolve())})
        out = wait_for_run(client, started["run_id"], timeout_s=args.wait) if args.wait > 0 else started
    elif args.cmd == "status":
        out = client.call_tool("get_run_status", {"run_id": args.run_id})
    elif args.cmd == "stop":
        out = client.call_tool("stop_task", {"run_id": args.run_id})
    else:
        raise AssertionError(args.cmd)

    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
