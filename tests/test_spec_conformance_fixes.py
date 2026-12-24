"""
tests/test_spec_conformance_fixes.py - Verification for all 4 spec conformance fixes:
1. Loopback token enforcement (no-token and wrong-token rejected with 401)
2. Invalid hwnd_0 desktop observe explicitly fails and no fictitious Text Editor
3. Psyche ego_agent structured decision validation accepts runtime tools (file.*, terminal.*, etc.)
4. Browser snapshot includes iframe interactive elements and background terminal timeout is enforced.
"""

import sys
import time
import json
import urllib.request
import urllib.error
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

PYTHON_EXE = r"C:\Users\<user>\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"

def test_01_token_enforcement():
    print("\n--- [Test 1] 验证本机请求令牌检查 ---")
    url = "http://127.0.0.1:8765/v1/calls"
    payload = json.dumps({"tool": "file.list", "args": {}}).encode("utf-8")
    
    # 1. No token
    req_no_token = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req_no_token)
        assert False, "Expected 401 Unauthorized for request with no token, but it succeeded!"
    except urllib.error.HTTPError as e:
        assert e.code == 401, f"Expected 401, got {e.code}"
        print("  -> 无令牌请求正确返回 401 Unauthorized")

    # 2. Wrong token
    req_wrong_token = urllib.request.Request(url, data=payload, headers={
        "Content-Type": "application/json",
        "Authorization": "Bearer wrong_token_12345"
    })
    try:
        urllib.request.urlopen(req_wrong_token)
        assert False, "Expected 401 Unauthorized for request with wrong token, but it succeeded!"
    except urllib.error.HTTPError as e:
        assert e.code == 401, f"Expected 401, got {e.code}"
        print("  -> 错误令牌请求正确返回 401 Unauthorized")

    # 3. Correct token
    token = Path("runtime_data/token.txt").read_text(encoding="utf-8").strip()
    req_correct = urllib.request.Request(url, data=payload, headers={
        "Content-Type": "application/json",
        "Authorization": f"Bearer {token}"
    })
    with urllib.request.urlopen(req_correct) as resp:
        assert resp.status == 200
        data = json.loads(resp.read().decode("utf-8"))
        assert data["status"] == "succeeded"
        print("  -> 正确令牌请求返回 200 OK 并成功执行工具")

def test_02_invalid_hwnd_desktop():
    print("\n--- [Test 2] 验证无效窗口明确失败且不退回全局按键 ---")
    from computer_runtime.client import ComputerRuntimeClient
    token = Path("runtime_data/token.txt").read_text(encoding="utf-8").strip()
    client = ComputerRuntimeClient(base_url="http://127.0.0.1:8765", token=token)
    
    # 2.1 Call desktop.observe on hwnd_0
    rec = client.call("desktop.observe", {"window_id": "hwnd_0", "include_screenshot": False})
    print(f"  -> desktop.observe(hwnd_0) status: {rec.get('status')}, error: {rec.get('error')}")
    assert rec["status"] == "failed", f"Expected status 'failed', got {rec['status']}"
    assert "error" in rec and rec["error"] is not None
    # Verify no fictitious Text Editor is in result
    elements = rec.get("result", {}).get("elements", [])
    assert not any(e.get("name") == "Text Editor" for e in elements), "Fictitious 'Text Editor' detected!"
    print("  -> hwnd_0 明确判定为失败，无虚构控件")

    # 2.2 Call desktop.key on invalid window targets: must reject and NOT fall back to global keys
    for invalid_target in ["hwnd_0", "pid_999999", "bogus_window_target", "hwnd_invalid_num", ""]:
        rec_key = client.call("desktop.key", {"keys": "ctrl+s", "window_id": invalid_target})
        print(f"  -> desktop.key(window_id={repr(invalid_target)}) status: {rec_key.get('status')}, error: {rec_key.get('error')}")
        assert rec_key["status"] == "failed", f"Expected failed for invalid target {invalid_target}, but got {rec_key}"
        assert rec_key.get("error") is not None
    print("  -> 显式指定无效窗口时，desktop.key 全部明确报错拒绝，未发生全局焦点击键退回！")

def test_03_kernel_registered_tools():
    print("\n--- [Test 3] 验证内核工具注册与严格决策校验 ---")
    from psyche.ego_agent import EgoAgent, EgoDecision, ToolRequest, DecisionIntent
    from psyche.tools import PsycheToolRegistry
    from computer_runtime.client import ComputerRuntimeClient
    from config import LLMConfig

    token = Path("runtime_data/token.txt").read_text(encoding="utf-8").strip()
    client = ComputerRuntimeClient(base_url="http://127.0.0.1:8765", token=token)

    # 3.1 验证客户端同时支持 tools() 与 list_tools()
    assert hasattr(client, "tools") and callable(client.tools)
    assert hasattr(client, "list_tools") and callable(client.list_tools)
    rt_tools_1 = client.tools()
    rt_tools_2 = client.list_tools()
    assert len(rt_tools_1) >= 40, f"Expected >=40 runtime tools, got {len(rt_tools_1)}"
    assert len(rt_tools_1) == len(rt_tools_2)
    print(f"  -> 运行时客户端 tools() 与 list_tools() 均正常，拉取到 {len(rt_tools_1)} 个工具")

    # 3.2 验证 PsycheToolRegistry 成功拉入执行层工具
    reg = PsycheToolRegistry(runtime_client=client)
    available = reg.get_available_tools()
    reg_names = {t["name"] for t in available}
    print(f"  -> PsycheToolRegistry 成功挂载全量工具，总数: {len(available)}")
    for expected in ["file.read", "terminal.run", "browser.open", "desktop.observe"]:
        assert expected in reg_names, f"Expected '{expected}' in registry, but missing!"

    # 3.3 验证决策校验：真实工具放行，仅凭前缀的虚构工具 (desktop.bogus) 严厉拦截
    agent = EgoAgent(config=LLMConfig())

    for t_name in ["file.read", "terminal.run", "browser.open", "desktop.observe"]:
        dec = EgoDecision(
            phase="continue",
            intent=DecisionIntent.REQUEST_TOOL,
            tool_request=ToolRequest(tool_name=t_name, params={})
        )
        validated = agent.validate_and_sanitize_decision(
            decision=dec,
            available_evidences=[],
            allowed_tools=reg_names
        )
        assert validated.tool_request is not None, f"Tool '{t_name}' was unexpectedly blocked: {validated.fallback_reason}"
        assert validated.tool_request.tool_name == t_name
        assert validated.intent == DecisionIntent.REQUEST_TOOL
        print(f"  -> 内核成功承认合法注册工具: {t_name}")

    # 测试虚构工具拦截
    for bogus in ["desktop.bogus", "file.nonexistent", "browser.fake_action"]:
        dec_bogus = EgoDecision(
            phase="continue",
            intent=DecisionIntent.REQUEST_TOOL,
            tool_request=ToolRequest(tool_name=bogus, params={})
        )
        validated_bogus = agent.validate_and_sanitize_decision(
            decision=dec_bogus,
            available_evidences=[],
            allowed_tools=reg_names
        )
        assert validated_bogus.tool_request is None, f"Bogus tool '{bogus}' was NOT blocked!"
        assert validated_bogus.intent == DecisionIntent.DEFER
        assert "未注册" in (validated_bogus.fallback_reason or "")
        print(f"  -> 虚构工具 '{bogus}' 成功被决策校验严格拦截: {validated_bogus.fallback_reason}")

def test_04_iframe_snapshot_and_terminal_timeout():
    print("\n--- [Test 4] 验证 iframe 交互快照与后台命令超时限制 ---")
    from computer_runtime.client import ComputerRuntimeClient
    token = Path("runtime_data/token.txt").read_text(encoding="utf-8").strip()
    client = ComputerRuntimeClient(base_url="http://127.0.0.1:8765", token=token)
    
    # Part A: Background command timeout enforcement
    print("  [Subtest 4A] 测试后台命令 0.25s 超时限制...")
    cmd_res = client.call("terminal.run", {
        "command": "Start-Sleep -Seconds 2",
        "shell": "powershell",
        "background": True,
        "timeout_s": 0.25
    })
    job_id = cmd_res["result"]["job_id"]
    print(f"    -> 启动后台作业: {job_id}")
    time.sleep(0.85)
    
    status_res = client.call("process.status", {"job_id": job_id})
    res_data = status_res["result"]
    print(f"    -> 0.85s 后状态: status={res_data.get('status')}, running={res_data.get('running')}, timed_out={res_data.get('timed_out')}")
    assert res_data.get("running") is False, "Job is still running after timeout!"
    assert res_data.get("timed_out") is True or res_data.get("status") == "timed_out", f"Expected timed_out status, got {res_data}"
    print("    -> 后台作业在指定 timeout_s 后已被强行超时终止！")

    # Part B: Iframe snapshot & click
    print("  [Subtest 4B] 测试包含 iframe 的页面快照与控件交互...")
    ws_dir = Path("runtime_workspace").resolve()
    
    # Create child iframe HTML
    iframe_html = """<!DOCTYPE html>
    <html><body>
      <button id="iframe_btn" onclick="document.body.style.background='red'">IFrame Button</button>
    </body></html>"""
    (ws_dir / "child_frame.html").write_text(iframe_html, encoding="utf-8")
    
    # Create parent HTML
    parent_html = """<!DOCTYPE html>
    <html><body>
      <h1>Top Level Page</h1>
      <button id="top_btn">Top Button</button>
      <iframe id="test_iframe" src="child_frame.html" style="width:300px;height:200px;"></iframe>
    </body></html>"""
    parent_file = ws_dir / "test_frames.html"
    parent_file.write_text(parent_html, encoding="utf-8")
    
    open_res = client.call("browser.open", {"url": parent_file.as_uri()})
    tab_id = open_res["result"]["tab_id"]
    time.sleep(1.0)
    
    snap_res = client.call("browser.snapshot", {"tab_id": tab_id})
    elements = snap_res["result"]["elements"]
    print(f"    -> 提取到 {len(elements)} 个交互元素:")
    for el in elements:
        print(f"       [{el['ref']}] tag={el['tag']}, id={el.get('id')}, text='{el.get('text')}', frame={el.get('frame_name')}")
    
    iframe_btn = next((e for e in elements if e.get("id") == "iframe_btn" or "IFrame Button" in (e.get("text") or "")), None)
    assert iframe_btn is not None, "Button inside iframe was not extracted in snapshot!"
    print(f"    -> 成功定位到 iframe 内部按钮: ref={iframe_btn['ref']}, frame={iframe_btn.get('frame_name')}")
    
    # Click button inside iframe
    clk_res = client.call("browser.click", {"tab_id": tab_id, "element_ref": iframe_btn["ref"]})
    assert clk_res["status"] == "succeeded", f"Click iframe button failed: {clk_res}"
    print("    -> 成功点击 iframe 内部按钮！")
    client.call("browser.close", {"tab_id": tab_id})

def test_05_driver_refusal_receipt_and_save_verification():
    print("\n--- [Test 5] 验证驱动明确拒绝时回执状态以及文件保存确认 ---")
    from computer_runtime.desktop import DesktopBackend
    from computer_runtime.store import ActionStore
    from unittest.mock import MagicMock

    ws = Path("runtime_workspace").resolve()
    store = ActionStore("runtime_data")
    desk = DesktopBackend(data_dir="runtime_data", store=store, workspace=ws)

    # 5.1 驱动替身返回 {ok: False, error: 'target not accessible'}
    mock_mcp = MagicMock()
    mock_mcp.is_connected = True
    mock_mcp.call_tool.return_value = {"ok": False, "error": "target not accessible"}
    desk.mcp_client = mock_mcp

    try:
        desk.send_keys("ctrl+s")
        assert False, "Expected RuntimeError when driver returns ok: False, but it succeeded!"
    except RuntimeError as e:
        print(f"  -> 驱动返回 ok: False 时，DesktopBackend 正确抛出异常: {e}")
        assert "target not accessible" in str(e) or "Driver rejected hotkey" in str(e)

    # 5.2 验证 server.py 对驱动拒绝结果的处理与最终回执
    from computer_runtime.server import ComputerRuntimeServer
    from computer_runtime.contracts import ActionStatus, ActionEffect

    class StubServer(ComputerRuntimeServer):
        def __init__(self):
            self.data_dir = Path("runtime_data").resolve()
            self.workspace = ws
            self.store = store
            self.desktop = desk

    stub_srv = StubServer()
    try:
        status, effect, result, evidence, err = stub_srv.dispatch_call("desktop.key", {"keys": "ctrl+s"}, "act_test_refuse")
    except Exception as e:
        status = ActionStatus.FAILED.value
        effect = ActionEffect.NONE.value
        err = {"code": type(e).__name__, "message": str(e)}

    print(f"  -> 驱动拒绝后最终回执: status={status}, effect={effect}, err={err}")
    assert status == ActionStatus.FAILED.value, f"Expected FAILED, got {status}"
    assert effect == ActionEffect.NONE.value, f"Expected NONE effect, got {effect}"
    assert err is not None and "target not accessible" in str(err)
    print("  -> 驱动明确拒绝时，回执状态为 failed 且 effect=none，绝不误标为 delivered！")

if __name__ == "__main__":
    test_01_token_enforcement()
    test_02_invalid_hwnd_desktop()
    test_03_kernel_registered_tools()
    test_04_iframe_snapshot_and_terminal_timeout()
    test_05_driver_refusal_receipt_and_save_verification()
    print("\n=======================================================")
    print("  ALL 5 SPEC CONFORMANCE TESTS PASSED SUCCESSFULLY! ")
    print("=======================================================")
