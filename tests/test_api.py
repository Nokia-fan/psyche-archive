"""
tests/test_api.py - 验证 PsycheAgentAPI 编程接口与调试注入功能
"""
import sys
import os
import io

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from api import PsycheAgentAPI
from config import RunMode

def run_api_tests():
    print("=" * 60)
    print("【PsycheAgentAPI 接口与调试功能全量测试】")
    print("=" * 60)

    # 1. 实例化 API
    test_cfg_path = "tests/test_psyche_config.json"
    test_state_path = "tests/test_psyche_state.json"
    if os.path.exists(test_cfg_path):
        os.remove(test_cfg_path)
    if os.path.exists(test_state_path):
        os.remove(test_state_path)

    api = PsycheAgentAPI(config_path=test_cfg_path, state_path=test_state_path)
    state = api.get_state()
    print("\n[测试 1] 获取初始全景状态快照...")
    print(f"驱力初始向量: {state['id_state']['drives']}")
    print(f"超我严苛度: {state['superego_state']['severity']}")
    assert state["id_state"]["total_tension"] == 0.2
    print("[OK] 初始状态读取正确！")

    # 2. 测试配置热更新与持久化
    print("\n[测试 2] 测试热更新与持久化...")
    patch = {
        "llm": {
            "run_mode": "mock",
            "openai_api_key": "sk-test-demo-key-123456",
            "ego_model": "gpt-4o-mini-debug"
        },
        "dynamics": {
            "eta_hebb": 0.15,
            "alpha_superego": 0.35
        }
    }
    cfg_view = api.update_config(patch)
    assert os.path.exists(test_cfg_path), "配置文件应当被自动保存持久化"
    assert cfg_view["llm"]["ego_model"] == "gpt-4o-mini-debug"
    assert api.dyn_params.eta_hebb == 0.15
    print(f"更新后脱敏 Key: {cfg_view['llm']['openai_api_key_masked']}")
    print("[OK] 配置热更新与持久化验证通过！")

    # 3. 测试调试注入：潜意识创伤与大他者律令
    print("\n[测试 3] 测试调试注入接口...")
    inj_res = api.inject_trauma("遭受严重侮辱与无理责骂", charge=0.9, drive="aggression")
    print(f"注入创伤: {inj_res['message']}, 当前总电荷: {inj_res['total_charge']}")
    assert api.orchestrator.vault.get_total_repressed_charge() >= 0.9

    law_res = api.inject_law("禁止任何人以任何形式侮辱自我", weight=0.8)
    print(f"注入律令: {law_res['message']}")
    assert any("侮辱" in l.content for l in api.orchestrator.superego.state.laws)
    print("[OK] 创伤与律令注入成功！")

    # 4. 测试对话 API 与动力学诊断返回
    print("\n[测试 4] 测试完整对话 API 响应结构...")
    chat_res = api.chat("你必须接受批评，认清自己的身份！")
    print(f"Ego 闪念: \"{chat_res['monologue']}\"")
    print(f"Ego 言说: \"{chat_res['speech']}\"")
    print(f"脉冲数据: {chat_res['pulse']}")
    print(f"诊断详情 -> 躯体标记: \"{chat_res['diagnostics']['somatic_marker']}\"")
    print(f"诊断详情 -> 劫持参数: {chat_res['diagnostics']['hijacked_params']}")
    assert "speech" in chat_res and "monologue" in chat_res
    assert "pulse" in chat_res and "diagnostics" in chat_res
    print("[OK] 对话 API 响应与全景诊断数据完整返回！")

    # 5. 测试休眠模拟
    print("\n[测试 5] 测试休眠调试触发...")
    sleep_res = api.trigger_sleep(seconds=600.0)
    print(f"休眠后事件: {sleep_res['dream_event']}")
    assert sleep_res["status"] == "success"
    print("[OK] 休眠模拟接口验证通过！")

    # 6. 测试一键重置
    print("\n[测试 6] 测试一键重置接口...")
    reset_res = api.reset()
    st_reset = api.get_state()
    assert st_reset["round_count"] == 0
    print("[OK] 一键重置平衡态成功！")

    # 清理临时配置文件
    if os.path.exists(test_cfg_path):
        os.remove(test_cfg_path)
    if os.path.exists(test_state_path):
        os.remove(test_state_path)

    print("\n>>> PsycheAgentAPI 全部接口测试通过！<<<\n")

if __name__ == "__main__":
    run_api_tests()
