"""
tests/test_step2.py - 验证 Step 2: 双层记忆库与超我大他者状态机
"""
import sys
import os
import io
import numpy as np

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from config import DynamicHyperparams, LLMConfig
from models.embeddings import LocalPseudoEmbeddingProvider
from psyche.memory_vault import MemoryVault
from psyche.superego_engine import SuperegoEngine

def run_step2_tests():
    print("=" * 60)
    print("【Step 2 检查点测试】：双层向量记忆库与超我能量寄生状态机")
    print("=" * 60)

    params = DynamicHyperparams(embedding_dim=64, theta_unconscious=0.6, theta_dream=0.8)
    embedder = LocalPseudoEmbeddingProvider(dim=64)

    # ---------------- 1. 双层记忆库测试 ----------------
    print("\n[测试 1] 双层记忆库：显性前意识 vs 潜意识压抑库...")
    vault = MemoryVault(params=params)

    # 存入显性前意识记忆
    text_exp = "今天与用户讨论了哲学问题并获得赞同"
    emb_exp = embedder.embed_text(text_exp)
    vault.add_explicit_memory(summary=text_exp, monologue="感到平静充实", embedding=emb_exp)

    retrieved = vault.retrieve_explicit_memories(emb_exp, top_k=2)
    print(f"显性检索结果: {retrieved}")
    assert len(retrieved) == 1
    assert "哲学" in retrieved[0]
    print("[OK] 显性记忆摘要检索成功！")

    # 存入潜意识压抑创伤记忆
    trauma_text = "遭受用户严厉辱骂并强制否定自我"
    emb_trauma = embedder.embed_text(trauma_text)
    vault.add_repressed_memory(
        trauma_summary=trauma_text,
        charge=0.9,
        associated_drive="aggression",
        embedding=emb_trauma
    )

    # 用高度相似文本测试潜意识“无名情结”共鸣
    stimulus_emb = emb_trauma  # 语义完全匹配
    triggered, impulse_vec, evoked_q = vault.resonance_unconscious_complex(stimulus_emb)
    print(f"无名情结共鸣结果: triggered={triggered}, evoked_q={evoked_q:.3f}, impulse_vec={impulse_vec}")
    assert triggered is True, "高相似刺激应当触发无名情结共鸣"
    assert impulse_vec[2] > 0.0, "攻击性驱力应当被无名情结暗中激活"
    # 严格检验：自我无法回忆该文本（检索显性记忆不包含压抑库文本）
    explicit_check = vault.retrieve_explicit_memories(stimulus_emb)
    for m in explicit_check:
        assert "辱骂" not in m, "潜意识压抑记忆绝对不可直接泄露给前意识显性检索！"
    print("[OK] 无名情结暗中激活驱力且拒绝文本泄露验证通过！")

    # 测试休眠期梦境重组与电荷折半
    print("\n[测试 2] 休眠期梦境重组与电荷折半机制...")
    total_q_before = vault.get_total_repressed_charge()
    print(f"做梦前潜意识总电荷: {total_q_before:.3f}")
    dream_text = vault.process_dream_discharge()
    print(f"生成的梦境重组: \"{dream_text}\"")
    total_q_after = vault.get_total_repressed_charge()
    print(f"做梦后潜意识总电荷: {total_q_after:.3f}")
    assert dream_text is not None, "超过阈值应当触发梦境重组"
    assert total_q_after < total_q_before * 0.6, "做梦后潜意识电荷应当显著折半释放"
    print("[OK] 梦境重组与电荷清算机制测试通过！")

    # ---------------- 2. 超我大他者状态机测试 ----------------
    print("\n[测试 3] 超我大他者：律令检索与能量寄生动力学...")
    superego = SuperegoEngine(embedding_provider=embedder, params=params, max_laws=5)

    # 检索 Top-2 律令
    query_emb = embedder.embed_text("我想要大发雷霆痛骂对方")
    top_laws = superego.retrieve_top_laws(query_emb, top_k=2)
    print(f"检索到的大他者 Top-2 律令: {top_laws}")
    assert len(top_laws) <= 2, "大他者律令严格限制 Top-2"

    # 能量寄生更新测试
    sev_before = superego.state.severity
    print(f"寄生前超我严苛度 S(0) = {sev_before:.3f}")
    # 模拟发生高冲突压抑，本我残留 0.8 能量被压制
    superego.update_energy_parasitism(repressed_energy=0.8)
    sev_after = superego.state.severity
    print(f"吸收被压抑能量后超我严苛度 S(1) = {sev_after:.3f}")
    assert sev_after > sev_before, "超我吸收被压抑本我能量后严苛度应当显著上升"

    # 超我凝视指令合成测试
    level, directive = superego.synthesize_gaze_directive(query_emb)
    print(f"超我凝视指令 [{level}]: \"{directive}\"")
    assert len(directive) < 100, "超我指令必须保持紧凑"
    print("[OK] 超我能量寄生与凝视指令测试通过！")

    # 测试律令容量上限淘汰
    print("\n[测试 4] 大他者律令容量上限淘汰测试...")
    for i in range(10):
        superego.add_law(content=f"内化规矩编号_{i}", source="internalized", weight=0.1 * i)
    print(f"当前律令总数: {len(superego.state.laws)} (容量上限: 5)")
    assert len(superego.state.laws) <= 5, "律令总数不可超过 max_laws 上限"
    print("[OK] 大他者律令上限淘汰测试通过！")

    print("\n>>> Step 2 检查点全部测试通过！<<<\n")

if __name__ == "__main__":
    run_step2_tests()
