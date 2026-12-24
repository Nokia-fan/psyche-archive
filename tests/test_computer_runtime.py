"""
test_computer_runtime.py - Full Verification & Acceptance Suite for Psyche Computer Runtime
Verifies all 7 specification acceptance criteria from PSYCHE_COMPUTER_RUNTIME_IMPLEMENTATION.md.
"""

import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

# Add project root to sys.path
PROJECT_ROOT = Path(__file__).parent.parent.resolve()
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from computer_runtime.contracts import ActionEffect, ActionStatus
from computer_runtime.store import ActionConflictError, ActionStore
from computer_runtime.filesystem import FileSandboxError, FilesystemBackend
from computer_runtime.terminal import TerminalBackend
from computer_runtime.browser import BrowserBackend
from computer_runtime.desktop import DesktopBackend
from computer_runtime.server import ComputerRuntimeServer
from computer_runtime.client import ComputerRuntimeClient, main_cli
from psyche.tools import PsycheToolRegistry


class TestComputerRuntime(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="psyche_rt_test_")
        self.workspace = Path(self.temp_dir) / "workspace"
        self.data_dir = Path(self.temp_dir) / "data"
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.data_dir.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        try:
            shutil.rmtree(self.temp_dir, ignore_errors=True)
        except Exception:
            pass

    # -------------------------------------------------------------------------
    # Acceptance 1 & 6: Action Store, Idempotency & Artifacts
    # -------------------------------------------------------------------------
    def test_01_store_idempotency_and_artifacts(self):
        store = ActionStore(self.data_dir)

        # 1. Action creation
        rec1, is_new = store.check_or_create_action(
            action_id="act_001",
            tool="file.write",
            args={"path": "hello.txt", "text": "test content"}
        )
        self.assertTrue(is_new)
        self.assertEqual(rec1.action_id, "act_001")
        self.assertEqual(rec1.status, ActionStatus.RUNNING.value)

        # 2. Update action to succeeded
        updated = store.update_action(
            action_id="act_001",
            status=ActionStatus.SUCCEEDED.value,
            effect=ActionEffect.VERIFIED.value,
            result={"written": True}
        )
        self.assertEqual(updated.status, ActionStatus.SUCCEEDED.value)

        # 3. Idempotent re-query with identical tool and args
        rec2, is_new2 = store.check_or_create_action(
            action_id="act_001",
            tool="file.write",
            args={"path": "hello.txt", "text": "test content"}
        )
        self.assertFalse(is_new2)
        self.assertEqual(rec2.status, ActionStatus.SUCCEEDED.value)

        # 4. Conflict detection when same action_id has different args
        with self.assertRaises(ActionConflictError):
            store.check_or_create_action(
                action_id="act_001",
                tool="file.write",
                args={"path": "different.txt", "text": "conflict"}
            )

        # 5. Artifact saving and reading
        art_info = store.save_artifact(
            artifact_id="art_001",
            content="Hello Artifact Data",
            filename="test.txt",
            mime_type="text/plain",
            action_id="act_001"
        )
        self.assertEqual(art_info["artifact_id"], "art_001")
        self.assertEqual(art_info["mime_type"], "text/plain")

        read_res = store.get_artifact("art_001")
        self.assertIsNotNone(read_res)
        raw_bytes, mime, fname = read_res
        self.assertEqual(raw_bytes.decode("utf-8"), "Hello Artifact Data")
        self.assertEqual(mime, "text/plain")

    # -------------------------------------------------------------------------
    # Acceptance 2: Local Filesystem Sandboxed Operations
    # -------------------------------------------------------------------------
    def test_02_filesystem_sandboxed_operations(self):
        fs = FilesystemBackend(self.workspace)

        # 1. Directory with Chinese and spaces
        nested_dir = "测试 目录/子 文件夹"
        fs.mkdir(nested_dir)
        self.assertTrue((self.workspace / nested_dir).is_dir())

        # 2. File write
        file_rel = f"{nested_dir}/测试 文件.txt"
        content_text = "第 1 行：认知神经动力学\n第 2 行：符号认知自知架构\n第 3 行：自动化计算机执行层\n第 4 行：结尾。"
        w_res = fs.write_file(file_rel, content_text)
        self.assertEqual(w_res["bytes_written"], len(content_text.encode("utf-8")))

        # 3. File stat & hash
        st_res = fs.stat_path(file_rel)
        self.assertTrue(st_res["is_file"])
        h_res = fs.hash_file(file_rel)
        self.assertEqual(len(h_res["sha256"]), 64)

        # 4. Search by name & text
        s_name = fs.search("测试", mode="name")
        self.assertGreaterEqual(s_name["count"], 1)

        s_text = fs.search("符号认知", mode="text")
        self.assertGreaterEqual(s_text["count"], 1)
        self.assertEqual(s_text["matches"][0]["line"], 2)

        # 5. File read range
        r_res = fs.read_file(file_rel, start_line=2, end_line=3)
        self.assertIn("符号认知自知架构", r_res["content"])
        self.assertNotIn("第 1 行", r_res["content"])

        # 6. Copy and move
        copy_dest = f"{nested_dir}/副本.txt"
        fs.copy(file_rel, copy_dest)
        self.assertTrue((self.workspace / copy_dest).is_file())

        move_dest = f"{nested_dir}/重命名.txt"
        fs.move(copy_dest, move_dest)
        self.assertFalse((self.workspace / copy_dest).exists())
        self.assertTrue((self.workspace / move_dest).is_file())

        # 7. Delete
        fs.delete(move_dest)
        self.assertFalse((self.workspace / move_dest).exists())

        # 8. Sandbox security check (path traversal attempt must be blocked)
        with self.assertRaises(FileSandboxError):
            fs.resolve_path("../../outside.txt")

    # -------------------------------------------------------------------------
    # Acceptance 3: Terminal & Process Management (Job Objects)
    # -------------------------------------------------------------------------
    def test_03_terminal_execution_and_job_objects(self):
        store = ActionStore(self.data_dir)
        term = TerminalBackend(self.workspace, store)

        # 1. Foreground command with exit code 0
        res0 = term.run_command("Write-Output 'PSYCHE_RUNTIME_OK'")
        self.assertEqual(res0["exit_code"], 0)
        self.assertIn("PSYCHE_RUNTIME_OK", res0["stdout"])

        # 2. Foreground non-zero exit code (e.g. 7)
        res7 = term.run_command("exit 7")
        self.assertEqual(res7["exit_code"], 7)

        # 3. Background command with incremental output reading
        bg_cmd = "for ($i=1; $i -le 3; $i++) { Write-Output \"COUNT_$i\"; Start-Sleep -Milliseconds 200 }"
        bg_res = term.run_command(bg_cmd, background=True)
        job_id = bg_res["job_id"]
        self.assertTrue(bg_res["is_background"])

        # Poll incremental output (with polling timeout for busy/parallel test runners)
        out1 = None
        for _ in range(25):
            time.sleep(0.1)
            out1 = term.get_job_output(job_id, stdout_offset=0)
            if "COUNT_" in out1["stdout"]:
                break
        self.assertIn("COUNT_", out1["stdout"])

        # Wait for completion
        time.sleep(0.7)
        status_done = term.get_job_status(job_id)
        self.assertFalse(status_done["running"])
        self.assertEqual(status_done["exit_code"], 0)

        # 4. Job Cancellation (Windows Job Object termination)
        long_cmd = "Start-Sleep -Seconds 30"
        long_bg = term.run_command(long_cmd, background=True)
        long_id = long_bg["job_id"]
        cancel_res = term.cancel_job(long_id)
        self.assertTrue(cancel_res["cancelled"])
        self.assertFalse(cancel_res["running"])

    # -------------------------------------------------------------------------
    # Acceptance 4: Real Browser (Playwright / Edge)
    # -------------------------------------------------------------------------
    def test_04_browser_playwright_edge_lifecycle(self):
        store = ActionStore(self.data_dir)
        browser = BrowserBackend(self.data_dir, store, self.workspace, headless=True)
        browser.start()
        ready, err = browser.is_ready()
        if not ready:
            self.skipTest(f"Browser backend not ready on this environment: {err}")

        try:
            # 1. Create a local HTML fixture in workspace
            html_fixture = """<!DOCTYPE html>
            <html>
            <head><title>Psyche Test Page</title></head>
            <body>
              <h1>Cognitive Agent Form</h1>
              <input id="user_input" name="username" placeholder="Enter username" />
              <button id="btn_submit" onclick="document.getElementById('status').innerText='SUBMITTED_SUCCESS'">Submit</button>
              <div id="status">INITIAL_WAITING</div>
            </body>
            </html>
            """
            fixture_path = self.workspace / "test_fixture.html"
            fixture_path.write_text(html_fixture, encoding="utf-8")
            file_url = fixture_path.as_uri()

            # 2. Open tab
            tab_res = browser.open_tab(file_url)
            tab_id = tab_res["tab_id"]
            self.assertEqual(tab_res["title"], "Psyche Test Page")

            # 3. Extract Snapshot
            snap = browser.snapshot(tab_id)
            self.assertGreater(snap["element_count"], 0)
            refs = {e["id"]: e["ref"] for e in snap["elements"] if e.get("id")}
            input_ref = refs.get("user_input")
            btn_ref = refs.get("btn_submit")
            self.assertIsNotNone(input_ref)
            self.assertIsNotNone(btn_ref)

            # 4. Fill input
            fill_res = browser.fill(tab_id, input_ref, "PsycheAgent_2026", snapshot_id=snap["snapshot_id"])
            self.assertEqual(fill_res["action"], "filled")

            # 5. Click button
            clk_res = browser.click(tab_id, btn_ref, snapshot_id=snap["snapshot_id"])
            self.assertEqual(clk_res["action"], "clicked")

            # 6. Wait for text
            w_res = browser.wait(tab_id, condition="text", value="SUBMITTED_SUCCESS", timeout_s=5.0)
            self.assertTrue(w_res["matched"])

            # 7. Screenshot artifact
            shot_res = browser.screenshot(tab_id, full_page=False)
            self.assertTrue(shot_res["artifact_id"].startswith("art_shot_"))
            # Verify artifact exists in store
            art_data = store.get_artifact(shot_res["artifact_id"])
            self.assertIsNotNone(art_data)
            self.assertEqual(art_data[1], "image/png")

            # 8. Close tab
            browser.close_tab(tab_id)
        finally:
            browser.stop()

    # -------------------------------------------------------------------------
    # Acceptance 5: Windows Desktop Automation
    # -------------------------------------------------------------------------
    def test_05_desktop_automation(self):
        store = ActionStore(self.data_dir)
        desk = DesktopBackend(self.data_dir, store)
        desk.start()

        # 1. Enumerate visible windows
        win_info = desk.list_windows()
        self.assertIn("windows", win_info)
        self.assertIsInstance(win_info["windows"], list)

        # 2. Enumerate apps
        app_info = desk.list_apps()
        self.assertIn("apps", app_info)

        # 3. Observe screen / window
        obs = desk.observe("screen", include_screenshot=True)
        self.assertIn("observation_id", obs)
        self.assertIn("elements", obs)

        # 4. Test desktop keys
        key_res = desk.send_keys("ctrl+s")
        self.assertEqual(key_res["keys"], "ctrl+s")

        desk.stop()

    # -------------------------------------------------------------------------
    # Acceptance 6: Standalone Server & CLI End-to-End
    # -------------------------------------------------------------------------
    def test_06_server_and_cli_e2e(self):
        # Pick dynamic free port
        import socket
        s = socket.socket()
        s.bind(("", 0))
        test_port = s.getsockname()[1]
        s.close()

        server = ComputerRuntimeServer(
            workspace=self.workspace,
            data_dir=self.data_dir,
            port=test_port,
            token="test-secret-token",
            headless_browser=True
        )
        server.start_backends()

        from http.server import ThreadingHTTPServer
        from computer_runtime.server import ComputerRuntimeHTTPHandler
        ComputerRuntimeHTTPHandler.runtime_server = server
        httpd = ThreadingHTTPServer(("127.0.0.1", test_port), ComputerRuntimeHTTPHandler)
        server.httpd = httpd

        import threading
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        time.sleep(0.3)

        base_url = f"http://127.0.0.1:{test_port}"
        client = ComputerRuntimeClient(base_url=base_url, token="test-secret-token")

        try:
            # 1. Health check
            h = client.health()
            self.assertTrue(h["ready"])
            self.assertEqual(h["version"], "1.0.0")

            # 2. Tools list
            tools = client.tools()
            self.assertGreaterEqual(len(tools), 15)
            tool_names = [x["name"] for x in tools]
            self.assertIn("file.write", tool_names)
            self.assertIn("terminal.run", tool_names)
            self.assertIn("browser.open", tool_names)
            self.assertIn("desktop.observe", tool_names)

            # 3. Call tool via Client
            call_res = client.call(
                tool="file.write",
                args={"path": "cli_test.txt", "text": "CLI Execution Verification"},
                action_id="act_cli_001"
            )
            self.assertEqual(call_res["status"], "succeeded")
            self.assertEqual(call_res["effect"], "verified")

            # 4. Query receipt
            rec = client.receipt("act_cli_001")
            self.assertEqual(rec["action_id"], "act_cli_001")
            self.assertEqual(rec["status"], "succeeded")

            # 5. CLI invocation test (main_cli exit code 0)
            args_file = self.workspace / "args_temp.json"
            args_file.write_text(json.dumps({"path": "cli_test.txt"}), encoding="utf-8")
            cli_code = main_cli([
                "--url", base_url,
                "--token", "test-secret-token",
                "call", "file.stat",
                "--args-file", str(args_file)
            ])
            self.assertEqual(cli_code, 0)

            # 6. Web UI endpoint check
            import urllib.request
            req_ui = urllib.request.Request(f"{base_url}/ui")
            with urllib.request.urlopen(req_ui) as resp:
                self.assertEqual(resp.status, 200)
                html_body = resp.read().decode("utf-8")
                self.assertIn("Psyche Computer Runtime 控制台", html_body)

        finally:
            server.stop_backends()
            httpd.shutdown()
            httpd.server_close()

    # -------------------------------------------------------------------------
    # Acceptance 7: Psyche Kernel Integration Verification
    # -------------------------------------------------------------------------
    def test_07_psyche_kernel_integration(self):
        # Pick dynamic free port
        import socket
        s = socket.socket()
        s.bind(("", 0))
        test_port = s.getsockname()[1]
        s.close()

        server = ComputerRuntimeServer(
            workspace=self.workspace,
            data_dir=self.data_dir,
            port=test_port,
            token="kernel-token",
            headless_browser=True
        )
        server.start_backends()

        from http.server import ThreadingHTTPServer
        from computer_runtime.server import ComputerRuntimeHTTPHandler
        ComputerRuntimeHTTPHandler.runtime_server = server
        httpd = ThreadingHTTPServer(("127.0.0.1", test_port), ComputerRuntimeHTTPHandler)
        server.httpd = httpd

        import threading
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        time.sleep(0.3)

        base_url = f"http://127.0.0.1:{test_port}"

        try:
            # 1. Psyche Tool Registry connected to runtime
            registry = PsycheToolRegistry()
            # Point client to test instance
            registry._runtime_client = ComputerRuntimeClient(base_url=base_url, token="kernel-token")

            # 2. Check available tools宣告
            tools = registry.get_available_tools()
            cu_tool = next((x for x in tools if x["name"] == "computer_use"), None)
            self.assertIsNotNone(cu_tool)
            self.assertTrue(cu_tool["enabled"])

            # 3. Direct execution of runtime tools through Psyche registry
            call_res = registry.execute("file.write", {"path": "kernel_integrated.txt", "text": "Integration OK"})
            self.assertTrue(call_res["success"])
            self.assertEqual(call_res["status"], "succeeded")

            # 4. When runtime is explicitly unavailable, computer_use reports unavailable
            # Point to dead port
            registry._runtime_client = ComputerRuntimeClient(base_url="http://127.0.0.1:9", token="bad")
            cu_res = registry.execute("computer_use", {"action": "click", "params": {"x": 10, "y": 20}})
            self.assertFalse(cu_res["success"])
            self.assertEqual(cu_res["status"], "failed")
            self.assertIn("error", cu_res["result"])

        finally:
            server.stop_backends()
            httpd.shutdown()
            httpd.server_close()


if __name__ == "__main__":
    unittest.main()
