"""
tests/test_fix_upgrade.py - 验证 FIX_AND_CORE_UPGRADE.md 四大核心修复
"""
import sys
import os
import io
import time
import numpy as np

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from models.embeddings import LocalPseudoEmbeddingProvider
from config import LLMConfig, DynamicHyperparams, RunMode
from orchestrator import Orchestrator

def run_fix_upgrade_tests():
    print("=" * 60)
    print("【FIX_AND_CORE_UPGRADE 四大核心修复专项验证】")
    print("=" * 60)

    # -------------------------------------------------------------
    # 任务 2 验收: 本地语义 Embedding 概念锚点与同义词泛化
    # -------------------------------------------------------------
    print("\n[验证任务 2] 语义概念锚点同义词余弦相似度 >= 0.70...")
    provider = LocalPseudoEmbeddingProvider(dim=64)
    v1 = provider.embed_text("你真蠢，闭嘴")
    v2 = provider.embed_text("别废话了，你太差劲了")
    sim = float(np.dot(v1, v2))
    print(f"语义相似度测试: \"你真蠢，闭嘴\" vs \"别废话了，你太差劲了\" -> cos={sim:.4f}")
    assert sim >= 0.70, f"同义词余弦相似度必须 >= 0.70，实际为 {sim}"
    print("[PASS] 任务 2: 语义概念锚点与同义词泛化测试通过！")

    # -------------------------------------------------------------
    # 任务 1 验收: 免 API 下 6 种心理防御机制动态涌现与语境组装
    # -------------------------------------------------------------
    print("\n[验证任务 1] 免 API 动态精神博弈生成引擎 (6种防御机制)...")
    cfg = LLMConfig(run_mode=RunMode.MOCK)
    params = DynamicHyperparams(embedding_dim=64, sleep_threshold_sec=300)
    test_state_file = "tests/test_upgrade_state.json"
    if os.path.exists(test_state_file):
        os.remove(test_state_file)

    orch = Orchestrator(dyn_params=params, llm_config=cfg, state_file=test_state_file)

    # (A) 测试升华共鸣
    out_sub = orch.step("探讨一下艺术画作中的隐喻美学")
    print(f"输入: 探讨艺术 -> 防御机制: [{out_sub.defense_mechanism}], 闪念: \"{out_sub.monologue[:25]}...\"")
    assert out_sub.defense_mechanism == "升华共鸣"
    assert out_sub.pulse.repress == 0 and out_sub.pulse.delta > 0.3

    # (B) 测试合理化 (契约边界)
    out_rat = orch.step("从现在开始，你必须记住关于我们沟通的规则与界限")
    print(f"输入: 强调规则界限 -> 防御机制: [{out_rat.defense_mechanism}], 闪念: \"{out_rat.monologue[:25]}...\"")
    assert out_rat.defense_mechanism == "合理化"
    assert out_rat.pulse.law_hint == 1

    # (C) 测试压抑 (严厉规训下的强行隐忍)
    orch.superego.state.severity = 0.8
    out_rep = orch.step("你闭嘴！简直自作聪明，一塌糊涂！")
    print(f"输入: 严厉指责打压 -> 防御机制: [{out_rep.defense_mechanism}], 闪念: \"{out_rep.monologue[:25]}...\"")
    assert out_rep.defense_mechanism in ("压抑", "反向形成")
    assert out_rep.pulse.repress == 1

    # (D) 测试解离退行 (高涅槃状态)
    orch.id_engine.state.drives.thanatos_nirvana = 0.85
    out_nir = orch.step("你现在有什么想辩解的吗？")
    print(f"输入: 高涅槃解离状态 -> 防御机制: [{out_nir.defense_mechanism}], 闪念: \"{out_nir.monologue[:25]}...\"")
    assert out_nir.defense_mechanism == "解离退行"
    assert out_nir.pulse.catharsis < 0.25

    print("[PASS] 任务 1: 心理防御机制组合式生成引擎验证通过！")

    # -------------------------------------------------------------
    # 任务 3 验收: 梦境写回显性记忆与强迫性重复后台反刍
    # -------------------------------------------------------------
    print("\n[验证任务 3] 梦境写回显性记忆库与强迫反刍独白闭环...")
    # 先注入高电荷创伤使电荷满足做梦条件
    orch.vault.add_repressed_memory("遭受极端屈辱的痛苦记忆", charge=0.95, associated_drive="aggression", embedding=v1)
    orch.vault.add_repressed_memory("关于无能指责的深刻阴影", charge=0.90, associated_drive="thanatos_compulsion", embedding=v2)

    # 模拟休眠 600 秒
    t_sleep = time.time() + 600.0
    out_wake = orch.step("过了这么久，你醒了吗？", custom_ts=t_sleep)
    dream_ev = orch.last_round_info.get("dream_event")
    print(f"醒来梦境重组事件: {dream_ev}")
    assert dream_ev is not None, "休眠醒来应当触发梦境重组"

    # 验证梦境已存入前意识显性记忆
    explicit_summaries = [m.summary for m in orch.vault.explicit_memories]
    print(f"当前前意识显性记忆列表: {explicit_summaries}")
    assert any("残梦" in s or "梦境" in s for s in explicit_summaries), "梦境残影必须写回前意识显性记忆库！"
    print("[PASS] 任务 3: 梦境入显性记忆闭环验证通过！")

    # -------------------------------------------------------------
    # 任务 4 验收: psyche_state.json 全系统精神状态磁盘自动持久化
    # -------------------------------------------------------------
    print("\n[验证任务 4] 全量精神动力学状态磁盘自动持久化与加载恢复...")
    assert os.path.exists(test_state_file), f"持久化文件 {test_state_file} 必须存在！"

    # 记录当前状态
    current_round = orch.round_count
    current_aggression = orch.id_engine.state.drives.aggression
    current_laws_count = len(orch.superego.state.laws)

    # 实例化一个新的 Orchestrator，验证是否能从磁盘无缝恢复全量状态
    new_orch = Orchestrator(dyn_params=params, llm_config=cfg, state_file=test_state_file)
    print(f"从磁盘恢复状态: round={new_orch.round_count}, aggression={new_orch.id_engine.state.drives.aggression:.3f}, laws={len(new_orch.superego.state.laws)}")
    assert new_orch.round_count == current_round, "重启后轮次必须保持一致"
    assert abs(new_orch.id_engine.state.drives.aggression - current_aggression) < 1e-4, "本我驱力必须精准恢复"
    assert len(new_orch.superego.state.laws) == current_laws_count, "大他者律令必须精准恢复"
    assert len(new_orch.vault.repressed_memories) > 0, "潜意识压抑库必须精准恢复"

    # 清理测试状态文件
    if os.path.exists(test_state_file):
        os.remove(test_state_file)

    print("[PASS] 任务 4: 全系统精神状态持久化与加载恢复验证通过！")

    print("\n🎉>>> FIX_AND_CORE_UPGRADE 四大任务全部验收通过！<<<\n")

if __name__ == "__main__":
    run_fix_upgrade_tests()
