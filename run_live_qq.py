"""Start Psyche with the previously paired local NapCat account and its saved login."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import socket
import sqlite3
import subprocess
from tempfile import NamedTemporaryFile

from psyche.onebot_learner import LocalOneBotTransport


ROOT = Path(__file__).resolve().parent
QQ_DIR = ROOT / "downloads" / "qq"
NAPCAT = QQ_DIR / "napcat-runtime"
HISTORY = QQ_DIR / "psyche-live-history.db"
NAPCAT_WORK = NAPCAT / "napcat"
PROFILE_NAME = "napcat-profile.json"
HOST_TERMINAL_NAME = "host-terminal-access.json"


def paired_qq():
    with sqlite3.connect(HISTORY.as_uri() + "?mode=ro", uri=True) as db:
        pairs = db.execute("SELECT DISTINCT bot_account, sender_id FROM inbound_events WHERE channel = 'qq'").fetchall()
    if len(pairs) < 1:
        raise ValueError("Expected at least one previously paired QQ contact")
    bot, contact = pairs[0]
    if not (bot.isdecimal() and contact.isdecimal() and bot != contact):
        raise ValueError("Expected distinct numeric bot and contact accounts")
    configs = [p for p in (NAPCAT / "napcat" / "config").glob("onebot*.json")
               if bot in re.findall(r"[0-9]+", p.stem)]
    if len(configs) != 1:
        raise ValueError("Could not match the existing NapCat profile")
    network = json.loads(configs[0].read_text(encoding="utf-8-sig"))["network"]
    listener, = [x for x in network["httpServers"] if x.get("enable") and x.get("name") == "psyche-local"]
    callback, = [x for x in network["httpClients"] if x.get("enable") and x.get("name") == "psyche-inbound"]
    if (listener["host"] != "127.0.0.1" or callback["url"] != "http://127.0.0.1:8002/api/qq/inbound"
            or not listener.get("token") or not callback.get("token")):
        raise ValueError("The saved loopback OneBot and signed callback configuration is required")
    return bot, contact, listener, callback


def listening(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


def online_pair(transport, bot):
    status = transport.call("/get_status", {})
    if status.get("status") != "ok" or (status.get("data") or {}).get("online") is not True:
        return False
    login = transport.call("/get_login_info", {})
    return login.get("status") == "ok" and str((login.get("data") or {}).get("user_id")) == bot


def native_data_dir(path):
    root = Path(path).resolve(strict=True)
    # Check metadata only: QQ owns the native database and encrypted device profile.
    if not ((root / "nt_qq" / "global" / "nt_db" / "login.db").is_file()
            and (root / "nt_qq" / "global" / "nt_data" / "msf" / "Registry20").is_file()):
        raise ValueError("Not an existing Windows QQ native login profile")
    return root


def write_local_record(path, record):
    with NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as temp:
        draft = Path(temp.name)
        try:
            json.dump(record, temp, ensure_ascii=False, indent=2)
            temp.write("\n")
            temp.close()
            draft.replace(path)
        finally:
            temp.close()
            draft.unlink(missing_ok=True)


def pin_profile(local, path, bot, transport):
    data_dir = native_data_dir(path)
    if not online_pair(transport, bot):
        raise ValueError("The paired QQ account must be online before pinning its existing profile")
    write_local_record(local / PROFILE_NAME, {
        "schema": 1, "account": bot, "native_data_dir": str(data_dir),
        "napcat_work_dir": str(NAPCAT_WORK.resolve()),
        "online_verified_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    })


def host_shell_granted(local, bot, contact):
    grant = local / HOST_TERMINAL_NAME
    try:
        record = json.loads(grant.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return False
    return (isinstance(record, dict) and record.get("schema") == 1 and record.get("enabled") is True
            and record.get("account") == bot and record.get("contact") == contact)


def napcat_environment(local, bot):
    env = os.environ.copy()
    pin = local / PROFILE_NAME
    if pin.is_file():
        record = json.loads(pin.read_text(encoding="utf-8"))
        if (record.get("schema") != 1 or record.get("account") != bot
                or Path(record["napcat_work_dir"]).resolve() != NAPCAT_WORK.resolve()):
            raise ValueError("Saved NapCat profile does not match this pairing and runtime")
        env["NAPCAT_QQ_DATA_DIR"] = str(native_data_dir(record["native_data_dir"]))
        env["NAPCAT_WORKDIR"] = str(NAPCAT_WORK.resolve())
    return env


def bundled_napcat_running():
    """Also detect the supervisor/worker while neither port has bound yet."""
    powershell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    cmd = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
           "Get-Process -Name node -ErrorAction SilentlyContinue | ForEach-Object { $_.Path }; exit 0")
    processes = subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-Command", cmd],
                               capture_output=True, check=True, timeout=5,
                               creationflags=subprocess.CREATE_NO_WINDOW)
    executable = os.path.normcase(str((NAPCAT / "node.exe").resolve()))
    return any(os.path.normcase(line.strip()) == executable
               for line in processes.stdout.decode("utf-8-sig").splitlines())


def start_saved_napcat(local, bot, onebot_port):
    import msvcrt

    # Two launchers can reach here before either has opened a listener.
    with (local / "napcat-start.lock").open("a+b") as lock:
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        try:
            if listening(onebot_port) or listening(6099) or bundled_napcat_running():
                return False
            env = napcat_environment(local, bot)
            with (local / "napcat.log").open("ab") as log:
                subprocess.Popen([str(NAPCAT / "node.exe"), str(NAPCAT / "index.js"), "-q", bot],
                                 cwd=NAPCAT, env=env, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                 creationflags=subprocess.CREATE_NO_WINDOW)
            return True
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start-napcat", action="store_true", help="Reuse NapCat's saved login when not already running")
    parser.add_argument("--prepare-only", action="store_true", help="Keep existing autonomous jobs idle during chat preparation")
    parser.add_argument("--enable-terminal", action="store_true",
                        help="Enable terminal tools and learned skills for the paired QQ contact, including any saved host grant")
    local_actions = parser.add_mutually_exclusive_group()
    local_actions.add_argument("--pin-napcat-profile", metavar="DIR",
                               help="Remember the existing Windows QQ data directory after verifying the paired account is online")
    local_actions.add_argument("--grant-host-terminal", action="store_true",
                               help="Save unrestricted host command access for the paired private QQ contact")
    local_actions.add_argument("--revoke-host-terminal", action="store_true",
                               help="Remove host command access from the pairing on the next Psyche launch")
    args = parser.parse_args()
    bot, contact, listener, callback = paired_qq()
    local = Path(os.environ["LOCALAPPDATA"]) / "PsycheLiveQQ"
    local.mkdir(exist_ok=True)
    port = int(listener["port"])
    origin = f"http://127.0.0.1:{port}"
    transport = LocalOneBotTransport(origin, listener["token"], allowed_endpoints=("/get_login_info", "/get_status"))
    if args.grant_host_terminal or args.revoke_host_terminal:
        write_local_record(local / HOST_TERMINAL_NAME, {
            "schema": 1, "account": bot, "contact": contact, "enabled": args.grant_host_terminal,
            "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        })
        print("Saved host terminal access for the paired private QQ contact." if args.grant_host_terminal
              else "Revoked saved host terminal access.")
        return
    if args.pin_napcat_profile:
        try:
            pin_profile(local, args.pin_napcat_profile, bot, transport)
        except (OSError, ValueError) as exc:
            parser.exit(1, f"Could not pin the existing QQ profile: {exc}\n")
        print("Verified the live pairing and pinned its native QQ profile. No credentials copied; NapCat was not restarted.")
        return
    if listening(8002):
        parser.exit(1, "The live Psyche port 8002 is already in use.\n")
    if listening(port):
        health = transport.call("/get_login_info", {})
        if health.get("status") != "ok" or str((health.get("data") or {}).get("user_id")) != bot:
            parser.exit(1, "The online OneBot account does not match the saved Psyche pairing.\n")
        print("NapCat account matches the saved pairing.", flush=True)
    elif args.start_napcat and not listening(6099):
        if start_saved_napcat(local, bot, port):
            print("NapCat is trying its saved login; if it expires, use its local login page.", flush=True)
        else:
            print("NapCat is already running; waiting for its existing login without launching another copy.", flush=True)

    matrix = local / "hebbian_w.npy"
    if not matrix.exists():
        shutil.copy2(ROOT / "psyche" / "hebbian_w.npy", matrix)
    os.environ.update(PSYCHE_QQ_URL=origin, PSYCHE_QQ_ACCOUNT=bot, PSYCHE_QQ_CONTACT=contact,
                      PSYCHE_QQ_TOKEN=listener["token"], PSYCHE_QQ_WEBHOOK_SECRET=callback["token"],
                      PSYCHE_DB_PATH=str(HISTORY), PSYCHE_STATE_PATH=str(QQ_DIR / "psyche-live-state.json"),
                      PSYCHE_HEBBIAN_MATRIX_PATH=str(matrix))
    os.chdir(ROOT)
    import server

    if args.prepare_only or args.enable_terminal:
        from api import PsycheAgentAPI

        host_shell = args.enable_terminal and host_shell_granted(local, bot, contact)

        class LiveQQAPI(PsycheAgentAPI):
            def __init__(self, *a, **kw):
                super().__init__(*a, **kw)
                orch = self.orchestrator
                binding = orch.db.get_or_create_session_binding(channel="qq", bot_account=bot, sender_id=contact)
                orch.heartbeat.session_id = binding.internal_session_id
                if args.prepare_only:
                    orch.deliberation_worker.enabled = False
                    orch.heartbeat.stop()
                if args.enable_terminal:
                    from psyche.terminal_workspace import TerminalWorkspace
                    orch.terminal_workspace = TerminalWorkspace(
                        local / "workspace", local / "skills", db=orch.db, bot_account=bot,
                        contact_id=contact, reserved_ids=orch.skill_loader.registry, node=NAPCAT / "node.exe",
                        project_path=ROOT, allow_host_shell=host_shell, project_entrypoint=__file__)
                if host_shell and not args.prepare_only:
                    orch.deliberation_engine.host_session_id = binding.internal_session_id
                if not args.prepare_only and hasattr(orch.heartbeat, "runtime"):
                    orch.heartbeat.runtime.notify_stimulus("live_qq_init")

            def tick_proactive_tasks(self, *a, **kw):
                return [] if args.prepare_only else super().tick_proactive_tasks(*a, **kw)

            def get_tool_status(self):
                result = super().get_tool_status()
                result["paired_qq_terminal"] = "host" if host_shell else "workspace" if args.enable_terminal else "disabled"
                return result

            def get_qq_status(self):
                result = super().get_qq_status()
                device = result["device_status"]
                device["health_status"] = "offline"
                try:
                    if online_pair(transport, bot):
                        device["health_status"] = "healthy"
                except (OSError, ValueError, AttributeError):
                    pass
                return result

        server.PsycheAgentAPI = LiveQQAPI
    server.run_server(port=8002, auto_open=False)


if __name__ == "__main__":
    main()
