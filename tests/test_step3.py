"""
tests/test_step3.py - 验证 Step 3: 自我紧凑调用、容错正则解析与二级慢通道守卫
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

from config import LLMConfig, RunMode
from models.schemas import PulseTag
from psyche.ego_agent import EgoAgent
from psyche.meta_judge import MetaJudge

def run_step3_tests():
    print("=" * 60)
    print("【Step 3 检查点测试】：自我紧凑三段式调用、正则护栏与慢通道触发守卫")
    print("=" * 60)

    cfg = LLMConfig(run_mode=RunMode.MOCK)
    ego = EgoAgent(config=cfg)
    judge = MetaJudge(config=cfg)

    # 1. 测试标准格式解析
    print("\n[测试 1] 标准三段式标签解析测试...")
    raw_valid = (
        "<monologue>胸口像有一团火在烧，但他显然是有备而来。不能被牵着鼻子走，先稳住阵脚。</monologue>\n"
        "<speech>关于你提到的第二点，我有不同看法。</speech>\n"
        '<pulse catharsis="0.45" delta="-0.3" repress="1" law_hint="0"/>'
    )
    parsed = ego.parse_compact_output(raw_valid)
    print(f"解析结果 -> 闪念: \"{parsed.monologue[:20]}...\"")
    print(f"解析结果 -> 对外: \"{parsed.speech}\"")
    print(f"解析结果 -> 脉冲: catharsis={parsed.pulse.catharsis}, delta={parsed.pulse.delta}, repress={parsed.pulse.repress}")
    assert parsed.pulse.catharsis == 0.45
    assert parsed.pulse.delta == -0.3
    assert parsed.pulse.repress == 1
    assert parsed.pulse.law_hint == 0
    print("[OK] 标准标签解析成功！")

    # 2. 测试容错正则解析与回退护栏 (畸形/缺失输出)
    print("\n[测试 2] 容错正则解析与降级默认值护栏测试...")
    raw_corrupted = "我不同意你的观点，请重述。<pulse delta=\"invalid\" />"
    corrupted_parsed = ego.parse_compact_output(raw_corrupted)
    print(f"畸形输入解析后脉冲: {corrupted_parsed.pulse}")
    assert corrupted_parsed.pulse.catharsis == 0.5, "应当回退默认 catharsis=0.5"
    assert corrupted_parsed.pulse.delta == 0.0, "应当回退默认 delta=0.0"
    assert corrupted_parsed.pulse.repress == 0, "应当回退默认 repress=0"
    assert len(corrupted_parsed.speech) > 0, "应当从文本中自动抢救出言语内容"
    print("[OK] 容错降级护栏成功抵御畸形输入！")

    # 3. 测试 Ego Mock 生成完整链路
    print("\n[测试 3] Ego Mock 模式完整动态调用测试...")
    dyn_context = ego.format_dynamic_context(
        explicit_memories=["昨日探讨过工作效率"],
        somatic_marker="你感到太阳穴隐隐跳动，胸腔翻涌着掌控欲与尖锐反驳冲动。",
        trauma_flashback=None,
        gaze_level="严厉规训",
        gaze_directive="不可逾矩：必须维持理性且建设性的对话！",
        recent_chat=[{"role": "user", "content": "你根本什么都不懂"}],
        user_input="你再这样我就投诉你！"
    )
    output = ego.generate(dyn_context, hijacked_params={"temperature": 1.1, "max_tokens": 250})
    print(f"Mock 闪念: \"{output.monologue}\"")
    print(f"Mock 言说: \"{output.speech}\"")
    print(f"Mock 脉冲: {output.pulse}")
    assert 20 <= len(output.monologue) <= 90, "闪念字数控制合理"
    assert output.pulse.repress in (0, 1)
    print("[OK] Ego Agent 闭环生成与解析通过！")

    # 4. 测试二级慢通道触发守卫与评估
    print("\n[测试 4] 二级慢通道触发守卫 (0-Token 节流机制)...")
    # 平常轮次 (repress=0, law_hint=0, round=3)
    normal_pulse = PulseTag(catharsis=0.6, delta=0.1, repress=0, law_hint=0)
    should_run = judge.should_trigger(normal_pulse, round_count=3, batch_rounds=8)
    print(f"平常轮次触发判定: {should_run} (期望为 False, 0 Token 消耗)")
    assert should_run is False

    # 冲突压抑轮次 (repress=1)
    repress_pulse = PulseTag(catharsis=0.3, delta=-0.5, repress=1, law_hint=0)
    should_run_repress = judge.should_trigger(repress_pulse, round_count=3, batch_rounds=8)
    print(f"压抑冲突轮次触发判定: {should_run_repress} (期望为 True)")
    assert should_run_repress is True

    # 满 8 轮归档
    batch_pulse = PulseTag(catharsis=0.5, delta=0.0, repress=0, law_hint=0)
    should_run_batch = judge.should_trigger(batch_pulse, round_count=8, batch_rounds=8)
    print(f"第 8 轮批处理触发判定: {should_run_batch} (期望为 True)")
    assert should_run_batch is True

    # 执行 MetaJudge 评估
    meta_res = judge.evaluate(
        user_input="你再这样我就投诉你！",
        ego_monologue="心头火烧得厉害，但超我凝视太刺眼，必须压抑咽下！",
        ego_speech="我理解您的情绪，我们可以客观讨论解决办法。",
        pulse=repress_pulse,
        recent_chat=[]
    )
    print(f"MetaJudge 输出: summary=\"{meta_res.episode_summary}\", trauma=\"{meta_res.repressed_trauma}\"")
    assert meta_res.repressed_trauma is not None, "压抑轮次应当提炼压抑创伤条目"
    print("[OK] 二级慢通道触发守卫与输出评估验证通过！")

    print("\n>>> Step 3 检查点全部测试通过！<<<\n")

if __name__ == "__main__":
    run_step3_tests()
