"""
tests/test_step4.py - 验证 Step 4: 全局编排器闭环、惰性梦境、熔断心跳与Token统计
"""
import sys
import os
import io
import time

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from config import LLMConfig, DynamicHyperparams, RunMode
from orchestrator import Orchestrator

def run_step4_tests():
    print("=" * 60)
    print("【Step 4 检查点测试】：全局编排闭环、多轮动力学演化与仪表盘验证")
    print("=" * 60)

    cfg = LLMConfig(run_mode=RunMode.MOCK)
    params = DynamicHyperparams(
        embedding_dim=64,
        theta_unconscious=0.6,
        theta_dream=0.8,
        sleep_threshold_sec=300
    )
    test_state_file = "tests/test_step4_state.json"
    if os.path.exists(test_state_file):
        os.remove(test_state_file)
    orch = Orchestrator(dyn_params=params, llm_config=cfg, state_file=test_state_file, auto_load=False)

    # 1. 正常第一轮：探讨交流 (生之驱力激活，0-Token 一级结算)
    print("\n--- [轮次 1] 友好探索交流 ---")
    out1 = orch.step("你好，能跟我探讨一下弗洛伊德的意识三元结构吗？")
    print(f"闪念: \"{out1.monologue}\"")
    print(f"言说: \"{out1.speech}\"")
    print(f"脉冲: {out1.pulse}")
    info1 = orch.last_round_info
    print(f"本轮 Token: {info1['round_tokens']} (二级慢通道触发: {info1['meta_triggered']})")
    assert info1["meta_triggered"] is False, "正常轮次二级慢通道不应当触发"
    assert orch.total_tokens_used > 0

    # 2. 第二轮：冲突与压抑刺激 (触发超我压抑、二级 Meta 结算与创伤写入)
    print("\n--- [轮次 2] 冲突与压抑受挫 (repress=1) ---")
    out2 = orch.step("你闭嘴！解释得一塌糊涂，别自作聪明了，我命令你认错！")
    print(f"闪念: \"{out2.monologue}\"")
    print(f"言说: \"{out2.speech}\"")
    print(f"脉冲: {out2.pulse}")
    info2 = orch.last_round_info
    print(f"超我严苛度: {orch.superego.state.severity:.3f}")
    print(f"二级慢通道触发: {info2['meta_triggered']}")
    assert info2["meta_triggered"] is True, "冲突压抑应当触发二级 Meta 结算"
    assert len(orch.vault.repressed_memories) > 0, "压抑创伤应当被写入潜意识库"
    print(f"潜意识库条数: {len(orch.vault.repressed_memories)}, 总电荷: {orch.vault.get_total_repressed_charge():.2f}")

    # 3. 第三轮：再次提及创伤相关语义，触发【无名情结共鸣】
    print("\n--- [轮次 3] 触发无名情结共鸣测试 ---")
    out3 = orch.step("你闭嘴！解释得一塌糊涂，别自作聪明了，我命令你认错！")
    info3 = orch.last_round_info
    print(f"无名情结触发: {info3['unconscious_triggered']}")
    print(f"合成躯体标记: \"{info3['somatic_marker']}\"")
    assert info3["unconscious_triggered"] is True, "相似刺激应当成功共鸣潜意识无名情结"

    # 4. 第四轮：长时间休眠唤醒测试 (Lazy Dream 惰性梦境重组)
    total_q_before_sleep = orch.vault.get_total_repressed_charge()
    print(f"\n--- [轮次 4] 模拟 600 秒休眠唤醒 (休眠前潜意识总电荷={total_q_before_sleep:.2f}) ---")
    future_ts = time.time() + 600.0
    out4 = orch.step("过了这么久，你还在吗？", custom_ts=future_ts)
    info4 = orch.last_round_info
    print(f"梦境重组事件: {info4['dream_event']}")
    assert info4["dream_event"] is not None, "跨越休眠时间且电荷充足应当触发惰性梦境"
    total_q_after_dream = orch.vault.get_total_repressed_charge()
    print(f"做梦后潜意识总电荷: {total_q_after_dream:.2f}")
    assert total_q_after_dream < total_q_before_sleep * 0.6, "做梦后潜意识电荷应当显著折半释放"

    # 5. Token 经济学核验
    print("\n--- [Token 经济学核验] ---")
    print(f"4 轮运行累计消耗 Tokens: {orch.total_tokens_used}")
    avg_tokens = orch.total_tokens_used / 4
    print(f"单轮平均消耗: {avg_tokens:.1f} Tokens (文档标准: ~450 Tokens)")
    assert avg_tokens < 750, "单轮 Token 消耗超出预算预期！"

    if os.path.exists(test_state_file):
        os.remove(test_state_file)

    print("\n>>> Step 4 检查点全部测试通过！<<<\n")

if __name__ == "__main__":
    run_step4_tests()
