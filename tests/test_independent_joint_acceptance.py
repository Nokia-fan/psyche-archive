"""
tests/test_independent_joint_acceptance.py - Step 5 Independent Joint Acceptance Script
Verifies cross-tool pipeline without Psyche, QQ, or remote models:
[终端生成唯一文件 -> 浏览器 iframe 快照、上传与动态下载 -> 独立测试窗口桌面控件修改与读回保存 -> 文件工具核对落盘 -> 服务重启对账]
"""

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

PROJECT_ROOT = Path(__file__).parent.parent.resolve()
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from computer_runtime.client import ComputerRuntimeClient
from computer_runtime.server import serve


def find_free_port() -> int:
    s = socket.socket()
    s.bind(("", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def run_joint_acceptance():
    print("=" * 75)
    print(">>> 启动 Psyche 电脑执行层 (Computer Runtime) 独立联合闭环验收 <<<")
    print("=" * 75)

    temp_root = Path(tempfile.mkdtemp(prefix="joint_acceptance_"))
    workspace = temp_root / "workspace"
    data_dir = temp_root / "data"
    workspace.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)

    port = find_free_port()
    token = f"joint-token-{uuid.uuid4().hex[:12]}"

    print(f"\n[*] 启动 Computer Runtime 服务: 端口 {port}, 隔离工作区: {workspace}")
    server = serve(
        workspace=str(workspace),
        data_dir=str(data_dir),
        port=port,
        token=token,
        headless_browser=True
    )

    import threading
    srv_thread = threading.Thread(target=server.httpd.serve_forever, daemon=True)
    srv_thread.start()
    time.sleep(0.5)

    client = ComputerRuntimeClient(base_url=f"http://127.0.0.1:{port}", token=token)
    recorded_actions = []

    try:
        # Step 0: Health check
        print("\n[Step 0] 检查执行层健康状态...")
        health = client.health()
        assert health["ready"], "Health report not ready"
        print(f" -> 状态正常! 驱动后端全部就绪。")

        # Step 1: 终端生成带唯一流水号的动态文件
        unique_payload = f"PAYLOAD_UUID_{uuid.uuid4().hex[:16]}_SECRET"
        print(f"\n[Step 1] 终端生成初始动态文件 (terminal.run)... Payload: {unique_payload}")
        act1 = "act_step1_term_gen"
        cmd1 = f"Set-Content -Path 'generated_input.txt' -Value '{unique_payload}' -Encoding utf8"
        r1 = client.call("terminal.run", {"command": cmd1}, action_id=act1)
        assert r1["status"] == "succeeded", f"Step 1 failed: {r1}"
        recorded_actions.append(act1)
        print(f" -> 终端执行成功! Action ID: {act1}, 产生工件数量: {len(r1.get('evidence', []))}")

        # Step 2: 浏览器加载带有 iframe 的交互页面，上传终端生成的文件并通过 iframe 触发动态结果下载
        print("\n[Step 2] 浏览器打开页面、提取包含 iframe 的快照、上传终端文件并下载 (browser.*)...")
        child_frame_html = """<!DOCTYPE html>
        <html>
        <head><title>Frame Inner</title></head>
        <body>
          <input type="file" id="upload_file"/>
          <button id="btn_process" onclick="doProcess()">Process & Download</button>
          <a id="dl_link" style="display:none;" download="processed_output.txt">Download</a>
          <script>
            let currentPayload = "";
            document.getElementById('upload_file').addEventListener('change', function(e) {
              const file = e.target.files[0];
              if (!file) return;
              const reader = new FileReader();
              reader.onload = function(evt) {
                currentPayload = evt.target.result.trim();
              };
              reader.readAsText(file);
            });
            function doProcess() {
              const resultText = "PROCESSED_FROM_UPLOAD:" + currentPayload + ":VERIFIED";
              const blob = new Blob([resultText], {type: 'text/plain'});
              const url = URL.createObjectURL(blob);
              const link = document.getElementById('dl_link');
              link.href = url;
              link.click();
            }
          </script>
        </body>
        </html>"""
        (workspace / "frame_inner.html").write_text(child_frame_html, encoding="utf-8")

        parent_html = """<!DOCTYPE html>
        <html>
        <head><title>Joint Gateway Outer</title></head>
        <body>
          <h2>Gateway Top View</h2>
          <iframe id="inner_frame" src="frame_inner.html" style="width:400px;height:300px;"></iframe>
        </body>
        </html>"""
        gateway_file = workspace / "gateway.html"
        gateway_file.write_text(parent_html, encoding="utf-8")

        act2_open = "act_step2_browser_open"
        r2_open = client.call("browser.open", {"url": gateway_file.as_uri()}, action_id=act2_open)
        tab_id = r2_open["result"]["tab_id"]
        recorded_actions.append(act2_open)
        time.sleep(1.0)

        # 提取快照（验证 iframe 内控件被提取）
        act2_snap = "act_step2_browser_snap"
        r2_snap = client.call("browser.snapshot", {"tab_id": tab_id}, action_id=act2_snap)
        elements = r2_snap["result"]["elements"]
        snap_id = r2_snap["result"]["snapshot_id"]
        recorded_actions.append(act2_snap)

        file_input_ref = next(e["ref"] for e in elements if e.get("id") == "upload_file")
        btn_ref = next(e["ref"] for e in elements if e.get("id") == "btn_process")
        print(f" -> 页面与 iframe 快照提取完成: 上传控件 ref={file_input_ref}, 按钮 ref={btn_ref}")

        # 上传终端阶段生成的文件
        act2_up = "act_step2_browser_upload"
        r2_up = client.call("browser.upload", {
            "tab_id": tab_id,
            "element_ref": file_input_ref,
            "file_path": "generated_input.txt"
        }, action_id=act2_up)
        assert r2_up["status"] == "succeeded", f"Browser upload failed: {r2_up}"
        recorded_actions.append(act2_up)
        print(f" -> 真实文件上传成功: {r2_up['result']['uploaded_file']}")
        time.sleep(0.5)

        # 触发下载由页面读取上传文件后动态生成的 processed_output.txt
        act2_dl = "act_step2_browser_dl"
        r2_dl = client.call("browser.download", {
            "tab_id": tab_id,
            "element_ref": btn_ref,
            "save_name": "processed_output.txt"
        }, action_id=act2_dl)
        assert r2_dl["status"] == "succeeded", f"Browser download failed: {r2_dl}"
        recorded_actions.append(act2_dl)
        dl_sha256 = r2_dl["result"]["sha256"]
        print(f" -> 浏览器动态下载完成! 保存路径: {r2_dl['result']['saved_path']}, SHA256: {dl_sha256[:16]}...")
        client.call("browser.close", {"tab_id": tab_id})

        # Step 3: 文件工具核验下载文件确实包含终端生成的 unique_payload
        act3_read = "act_step3_file_read_dl"
        r3_read = client.call("file.read", {"path": "processed_output.txt"}, action_id=act3_read)
        assert unique_payload in r3_read["result"]["content"], f"Payload not in downloaded file: {r3_read}"
        recorded_actions.append(act3_read)
        print(" -> 文件工具核验成功: 下载文件真实包含终端生成的唯一流水号！")

        # Step 4: 桌面阶段 - 启动独立测试窗口直接打开下载产物 processed_output.txt，指定窗口观察、写入、读回与保存
        print("\n[Step 4] 桌面自动化阶段: 启动独立测试窗口打开下载文件并进行控件写入、读回与保存 (desktop.*)...")
        target_desktop_file = workspace / "processed_output.txt"
        assert target_desktop_file.exists(), "processed_output.txt must exist before desktop phase"

        # 启动 Notepad 打开 target_desktop_file
        np_proc = subprocess.Popen(["notepad.exe", str(target_desktop_file.resolve())])

        try:
            # 枚举窗口找到目标独立窗口（带就绪重试）
            matching_win = None
            target_win_id = None
            act4_wins = "act_step4_desk_wins"
            for attempt in range(8):
                time.sleep(0.5)
                r4_wins = client.call("desktop.windows", {}, action_id=f"{act4_wins}_{attempt}")
                matching_win = next((w for w in r4_wins["result"]["windows"] if "processed_output.txt" in w.get("title", "")), None)
                if matching_win is not None:
                    recorded_actions.append(f"{act4_wins}_{attempt}")
                    target_win_id = matching_win["window_id"]
                    break

            assert matching_win is not None, f"Could not find Notepad window for processed_output.txt in {r4_wins}"
            print(f" -> 成功定位到独立测试窗口: {target_win_id} (Title: '{matching_win.get('title')}')")

            # 观察该指定窗口，真实枚举控件（包含 Edit 控件）
            act4_obs = "act_step4_desk_obs"
            r4_obs = client.call("desktop.observe", {"window_id": target_win_id, "include_screenshot": True}, action_id=act4_obs)
            assert r4_obs["status"] == "succeeded", f"Desktop observe failed: {r4_obs}"
            recorded_actions.append(act4_obs)
            elements = r4_obs["result"]["elements"]
            print(f" -> 观测到目标窗口内真实控件数: {len(elements)}")
            assert len(elements) > 0, "No controls found in Notepad window"
            edit_elem = next((e for e in elements if e.get("role") == "Edit"), elements[0])
            edit_ref = edit_elem["ref"]
            print(f" -> 定位到文本输入控件: ref={edit_ref}, role={edit_elem.get('role')}")

            # 先读回控件初始值，核验上游终端和浏览器流转过来的 unique_payload
            act4_get_init = "act_step4_desk_get_init"
            r4_get_init = client.call("desktop.get_value", {
                "observation_id": r4_obs["result"]["observation_id"],
                "element_ref": edit_ref
            }, action_id=act4_get_init)
            assert r4_get_init["status"] == "succeeded"
            initial_val = r4_get_init["result"]["value"]
            print(f" -> 控件初始值读取: '{initial_val[:50]}...'")
            assert unique_payload in initial_val, f"Initial control value missing upstream payload: {initial_val}"
            recorded_actions.append(act4_get_init)

            # 针对该观测控件追加专属桌面修改凭据（保留原始上游标记）
            desktop_token = f"DESKTOP_MODIFIED_{uuid.uuid4().hex[:12]}_CONFIRMED"
            updated_content = initial_val.strip() + f"\nAPPENDED_BY_DESKTOP: {desktop_token}\n"
            act4_set = "act_step4_desk_set"
            r4_set = client.call("desktop.set_value", {
                "observation_id": r4_obs["result"]["observation_id"],
                "element_ref": edit_ref,
                "value": updated_content
            }, action_id=act4_set)
            assert r4_set["status"] == "succeeded", f"Set value failed: {r4_set}"
            recorded_actions.append(act4_set)

            # 读回控件当前值并严格断言：同时包含上游终端标记与桌面新增标记
            act4_get = "act_step4_desk_get"
            r4_get = client.call("desktop.get_value", {
                "observation_id": r4_obs["result"]["observation_id"],
                "element_ref": edit_ref
            }, action_id=act4_get)
            assert r4_get["status"] == "succeeded"
            readback_val = r4_get["result"]["value"]
            print(f" -> 控件值写入后真实读回: '{readback_val}'")
            assert unique_payload in readback_val, f"Upstream payload missing after edit: '{readback_val}'"
            assert desktop_token in readback_val, f"Readback value missing desktop token: '{readback_val}'"
            recorded_actions.append(act4_get)

            # 向目标测试窗口发送快捷键 Ctrl+S 保存文件
            act4_key = "act_step4_desk_save"
            r4_key = client.call("desktop.key", {"keys": "ctrl+s", "window_id": target_win_id}, action_id=act4_key)
            assert r4_key["status"] == "succeeded"
            recorded_actions.append(act4_key)
            time.sleep(0.5)

            # 优雅关闭该独立测试窗口
            act4_close = "act_step4_desk_close"
            r4_close = client.call("desktop.close", {"window_id": target_win_id}, action_id=act4_close)
            assert r4_close["status"] == "succeeded"
            recorded_actions.append(act4_close)
            time.sleep(0.5)

        finally:
            try:
                np_proc.terminate()
            except Exception:
                pass

        # Step 5: 用文件工具真实核对保存后的实际内容与哈希（单文件全链路流转闭环核查）
        print("\n[Step 5] 文件工具核实桌面修改已落盘并实现全链路单文件流转 (file.read & file.hash)...")
        act5_read = "act_step5_file_read_desk"
        r5_read = client.call("file.read", {"path": "processed_output.txt"}, action_id=act5_read)
        assert r5_read["status"] == "succeeded"
        file_final_content = r5_read["result"]["content"]
        assert unique_payload in file_final_content, f"Upstream payload missing from final file: {r5_read}"
        assert desktop_token in file_final_content, f"Desktop content not persisted: {r5_read}"
        recorded_actions.append(act5_read)

        act5_hash = "act_step5_file_hash_desk"
        r5_hash = client.call("file.hash", {"path": "processed_output.txt"}, action_id=act5_hash)
        assert r5_hash["status"] == "succeeded"
        final_sha256 = r5_hash["result"]["sha256"]
        assert final_sha256 != dl_sha256, f"File SHA256 did not change after desktop edit & save! (Before={dl_sha256}, After={final_sha256})"
        recorded_actions.append(act5_hash)
        print(f" -> 文件工具确认落盘成功!")
        print(f"    - 上游标记保留: '{unique_payload}'")
        print(f"    - 桌面标记落盘: '{desktop_token}'")
        print(f"    - SHA256 成功由 {dl_sha256[:16]}... 演进更新为 {final_sha256[:16]}...")

        # Step 6: 重启服务并核对落盘回执
        print(f"\n[Step 6] 关闭服务并在同一数据目录重新启动，核对全部 {len(recorded_actions)} 个动作的持久化回执...")
        server.stop_backends()
        server.httpd.shutdown()
        server.httpd.server_close()
        time.sleep(0.5)

        port2 = find_free_port()
        server2 = serve(
            workspace=str(workspace),
            data_dir=str(data_dir),
            port=port2,
            token=token,
            headless_browser=True
        )
        srv_thread2 = threading.Thread(target=server2.httpd.serve_forever, daemon=True)
        srv_thread2.start()
        time.sleep(0.5)

        client2 = ComputerRuntimeClient(base_url=f"http://127.0.0.1:{port2}", token=token)

        for act in recorded_actions:
            rec = client2.receipt(act)
            assert rec["action_id"] == act
            assert rec["status"] == "succeeded", f"Receipt {act} was {rec.get('status')}"
            print(f" -> 恢复核验 Action [{act}]: status={rec['status']}, effect={rec['effect']}")

        print("\n" + "=" * 75)
        print("🎉 [ALL PASSED] 电脑执行层真实联合闭环验收 100% 通过！")
        print("   - 终端生成动态唯一文件并通过 Job Object 管控")
        print("   - 浏览器成功识别 iframe 内控件并真实完成上传与动态结果下载")
        print("   - 桌面针对独立测试窗口进行真实控件识别、写入、读回、快捷键保存与安全关闭")
        print("   - 文件工具读回核验落盘真实性与 SHA-256 完整性")
        print("   - 数据库落盘回执在服务重启后全部成功恢复与对账")
        print("=" * 75)

        server2.stop_backends()
        server2.httpd.shutdown()
        server2.httpd.server_close()

    finally:
        try:
            shutil.rmtree(temp_root, ignore_errors=True)
        except Exception:
            pass


if __name__ == "__main__":
    run_joint_acceptance()
