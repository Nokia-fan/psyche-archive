"""
client.py - Python SDK & CLI for Psyche Computer Runtime
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from computer_runtime.contracts import ActionReceipt, ActionStatus


class ComputerRuntimeClient:
    def __init__(self, base_url: str = "http://127.0.0.1:8765", token: Optional[str] = None):
        self.base_url = base_url.rstrip("/")
        self.token = token or os.environ.get("PSYCHE_RUNTIME_TOKEN", "")

    def _request(
        self,
        method: str,
        path: str,
        data: Optional[Dict[str, Any]] = None,
        timeout: float = 60.0
    ) -> Tuple[int, Any, Dict[str, str]]:
        url = f"{self.base_url}{path}"
        headers = {
            "User-Agent": "Psyche-Computer-Runtime-Client/1.0",
            "Accept": "application/json"
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"

        body_bytes = None
        if data is not None:
            headers["Content-Type"] = "application/json; charset=utf-8"
            body_bytes = json.dumps(data, ensure_ascii=False).encode("utf-8")

        req = urllib.request.Request(url, data=body_bytes, headers=headers, method=method)
        try:
            from psyche.local_http import urlopen
            with urlopen(req, timeout=timeout) as resp:
                status_code = resp.status
                resp_headers = dict(resp.headers)
                content_type = resp_headers.get("Content-Type", "")
                raw = resp.read()
                if "application/json" in content_type:
                    return status_code, json.loads(raw.decode("utf-8")), resp_headers
                return status_code, raw, resp_headers
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                parsed = json.loads(raw.decode("utf-8"))
            except Exception:
                parsed = {"error": f"HTTP_{e.code}", "message": raw.decode("utf-8", errors="replace")}
            return e.code, parsed, dict(e.headers)
        except Exception as e:
            raise ConnectionError(f"Failed to connect to Computer Runtime at {url}: {e}")

    def health(self) -> Dict[str, Any]:
        code, body, _ = self._request("GET", "/v1/health")
        if code != 200:
            raise RuntimeError(f"Health check failed (HTTP {code}): {body}")
        return body

    def tools(self) -> List[Dict[str, Any]]:
        code, body, _ = self._request("GET", "/v1/tools")
        if code != 200:
            raise RuntimeError(f"List tools failed (HTTP {code}): {body}")
        return body.get("tools", [])

    list_tools = tools

    def call(
        self,
        tool: str,
        args: Dict[str, Any],
        action_id: Optional[str] = None,
        idempotency_key: Optional[str] = None,
        timeout: float = 60.0
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"tool": tool, "args": args}
        if action_id:
            payload["action_id"] = action_id
        if idempotency_key:
            payload["idempotency_key"] = idempotency_key

        code, body, _ = self._request("POST", "/v1/calls", data=payload, timeout=timeout)
        if code in (401, 400, 404, 409):
            raise ValueError(f"HTTP {code}: {body.get('message') or body}")
        return body

    def receipt(self, action_id: str) -> Dict[str, Any]:
        code, body, _ = self._request("GET", f"/v1/calls/{urllib.parse.quote(action_id)}")
        if code != 200:
            raise ValueError(f"HTTP {code}: {body.get('message') or body}")
        return body

    def artifact(self, artifact_id: str, out_path: Optional[str] = None) -> bytes:
        code, raw_bytes, headers = self._request("GET", f"/v1/artifacts/{urllib.parse.quote(artifact_id)}")
        if code != 200:
            raise ValueError(f"Failed to fetch artifact {artifact_id} (HTTP {code})")
        if out_path:
            p = Path(out_path).resolve()
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(raw_bytes)
        return raw_bytes


def main_cli(args: Optional[List[str]] = None) -> int:
    """
    CLI command entry point:
    Exit codes:
      0: Request admitted or tool succeeded
      1: Tool failure or uncertain status receipt
      2: Format, authentication, or connection failure
    """
    if sys.platform == "win32":
        try:
            sys.stdout.reconfigure(encoding="utf-8")
            sys.stderr.reconfigure(encoding="utf-8")
        except Exception:
            pass

    parser = argparse.ArgumentParser(description="Psyche Computer Runtime CLI")
    parser.add_argument("--url", default="http://127.0.0.1:8765", help="Runtime service endpoint")
    parser.add_argument("--token", default=None, help="Auth token")

    subparsers = parser.add_subparsers(dest="command", required=True)

    # health
    subparsers.add_parser("health", help="Check runtime health and backend readiness")

    # tools
    subparsers.add_parser("tools", help="List registered tools and schemas")

    # call
    call_parser = subparsers.add_parser("call", help="Call a tool")
    call_parser.add_argument("tool", help="Tool name, e.g. file.stat, terminal.run")
    call_parser.add_argument("--args-file", required=True, help="Path to JSON file containing arguments")
    call_parser.add_argument("--action-id", default=None, help="Action ID")
    call_parser.add_argument("--timeout", type=float, default=60.0, help="Call timeout in seconds")

    # receipt
    rec_parser = subparsers.add_parser("receipt", help="Query action receipt by ID")
    rec_parser.add_argument("action_id", help="Action ID")

    # artifact
    art_parser = subparsers.add_parser("artifact", help="Fetch artifact by ID")
    art_parser.add_argument("artifact_id", help="Artifact ID")
    art_parser.add_argument("--out", required=True, help="Output destination path")

    parsed_args = parser.parse_args(args)
    client = ComputerRuntimeClient(base_url=parsed_args.url, token=parsed_args.token)

    cmd = parsed_args.command
    try:
        if cmd == "health":
            data = client.health()
            print(json.dumps(data, ensure_ascii=False, indent=2))
            return 0

        elif cmd == "tools":
            data = client.tools()
            print(json.dumps(data, ensure_ascii=False, indent=2))
            return 0

        elif cmd == "call":
            args_path = Path(parsed_args.args_file).resolve()
            if not args_path.is_file():
                sys.stderr.write(f"Error: args-file not found: {parsed_args.args_file}\n")
                return 2

            try:
                args_data = json.loads(args_path.read_text(encoding="utf-8"))
            except Exception as e:
                sys.stderr.write(f"Error: Failed to parse args-file JSON: {e}\n")
                return 2

            receipt = client.call(
                tool=parsed_args.tool,
                args=args_data,
                action_id=parsed_args.action_id,
                timeout=parsed_args.timeout
            )
            print(json.dumps(receipt, ensure_ascii=False, indent=2))

            status = receipt.get("status")
            if status in (ActionStatus.SUCCEEDED.value, ActionStatus.RUNNING.value):
                return 0
            else:
                return 1

        elif cmd == "receipt":
            receipt = client.receipt(parsed_args.action_id)
            print(json.dumps(receipt, ensure_ascii=False, indent=2))
            status = receipt.get("status")
            if status in (ActionStatus.SUCCEEDED.value, ActionStatus.RUNNING.value):
                return 0
            else:
                return 1

        elif cmd == "artifact":
            client.artifact(parsed_args.artifact_id, out_path=parsed_args.out)
            print(f"Artifact {parsed_args.artifact_id} saved to {parsed_args.out}")
            return 0

    except ConnectionError as e:
        sys.stderr.write(f"Connection failure: {e}\n")
        return 2
    except ValueError as e:
        sys.stderr.write(f"Format or Authentication failure: {e}\n")
        return 2
    except Exception as e:
        sys.stderr.write(f"Unexpected error: {e}\n")
        return 2

    return 0


if __name__ == "__main__":
    sys.exit(main_cli())
