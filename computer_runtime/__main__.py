"""
__main__.py - Entry point for `python -m computer_runtime`
Supports `serve` and `cli` modes.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import time

from computer_runtime.client import main_cli
from computer_runtime.server import serve


def main():
    if sys.platform == "win32":
        try:
            sys.stdout.reconfigure(encoding="utf-8")
            sys.stderr.reconfigure(encoding="utf-8")
        except Exception:
            pass

    parser = argparse.ArgumentParser(
        prog="python -m computer_runtime",
        description="Psyche Computer Runtime - Windows Execution Layer"
    )
    subparsers = parser.add_subparsers(dest="mode", required=True)

    # serve command
    serve_parser = subparsers.add_parser("serve", help="Start the execution runtime HTTP server and Web UI")
    serve_parser.add_argument("--workspace", default="./runtime_workspace", help="Path to execution workspace directory")
    serve_parser.add_argument("--allow-host-read", action="store_true", help="Allow read-only tools to use local absolute paths outside the workspace")
    serve_parser.add_argument("--data-dir", default="./runtime_data", help="Path to data directory (actions.db, artifacts)")
    serve_parser.add_argument("--port", type=int, default=8765, help="HTTP listen port (default 8765)")
    serve_parser.add_argument("--host", default="127.0.0.1", help="HTTP listen host (default 127.0.0.1)")
    serve_parser.add_argument("--token", default=None, help="Service auth token (generated if not provided)")
    serve_parser.add_argument("--cua-driver-cmd", default=None, help="Explicit path to cua-driver executable")
    serve_parser.add_argument("--no-headless-browser", action="store_true", help="Launch visible Edge browser instead of headless")
    serve_parser.add_argument("--verbose", "-v", action="store_true", help="Enable verbose debug logging")

    # cli command
    cli_parser = subparsers.add_parser("cli", help="Execute CLI commands against a running runtime")
    cli_parser.add_argument("cli_args", nargs=argparse.REMAINDER, help="Arguments passed to CLI")

    # If first argument is one of cli subcommands without explicit 'cli', handle gracefully
    args_to_parse = sys.argv[1:]
    if args_to_parse and args_to_parse[0] in ("health", "tools", "call", "receipt", "artifact"):
        sys.exit(main_cli(args_to_parse))

    parsed = parser.parse_args()

    if parsed.mode == "cli":
        sys.exit(main_cli(parsed.cli_args))
    elif parsed.mode == "serve":
        log_level = logging.DEBUG if parsed.verbose else logging.INFO
        logging.basicConfig(
            level=log_level,
            format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
        )
        server = serve(
            workspace=parsed.workspace,
            data_dir=parsed.data_dir,
            port=parsed.port,
            host=parsed.host,
            token=parsed.token,
            cua_driver_cmd=parsed.cua_driver_cmd,
            headless_browser=not parsed.no_headless_browser,
            allow_host_read=parsed.allow_host_read
        )
        try:
            server.httpd.serve_forever()
        except KeyboardInterrupt:
            print("\n[Computer Runtime] 正在关闭服务...")
            server.stop_backends()
            server.httpd.server_close()
            print("[Computer Runtime] 服务已退出。")


if __name__ == "__main__":
    main()
