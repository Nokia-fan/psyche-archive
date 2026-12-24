"""
tests/test_adaptive_engine.py - 验证自适应学习体系算法、预测参数与后会议塑形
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

from models.schemas import DriveVector, PulseTag
from models.embeddings import LocalPseudoEmbeddingProvider
from psyche.adaptive_topic_engine import AdaptiveTopicEngine, PredictiveParameters

def run_adaptive_tests():
    print("=" * 60)
    print("【自适应主题认知与后会议塑形算法全量验证】")
    print("=" * 60)

    dim = 64
    embedder = LocalPseudoEmbeddingProvider(dim=dim)
    engine = AdaptiveTopicEngine(embedder=embedder, dim=dim)

    # 1. 测试接受并配置先验预测参数
    print("\n[测试 1] 配置先验预测参数...")
    engine.set_predictive_parameters({
        "expected_valence": 0.35,
        "learning_rate_mu": 0.20,
        "drift_rate_kappa": 0.25
    })
    assert engine.priors.expected_valence == 0.35
    assert engine.priors.learning_rate_mu == 0.20
    assert engine.priors.drift_rate_kappa == 0.25
    print("[OK] 先验预测参数配置成功！")

    # 2. 测试快通道预测编码与预测误差计算
    print("\n[测试 2] 快通道预测编码与误差跟踪...")
    art_text = "探讨艺术审美与画作隐喻美学创造"
    art_emb = embedder.embed_text(art_text)
    matched_id, sem_pe, exp_val = engine.predict_fast_path(art_emb)
    print(f"输入文本: \"{art_text}\" -> 匹配主题: {matched_id}, 语义预测误差: {sem_pe:.3f}, 期望情感价: {exp_val}")
    assert matched_id == "T1_ART", "艺术美学文本应当精准匹配到 T1_ART 主题"
    assert sem_pe > 0.0, "预测误差应当大于 0"
    print("[OK] 快通道预测编码与主题匹配测试通过！")

    # 3. 模拟 4 轮艺术美学愉悦交互 (强化正反馈)
    print("\n[测试 3] 模拟多轮高契合度交互轨迹累积...")
    base_drives = DriveVector(
        eros_connection=0.3,
        eros_curiosity=0.4,
        aggression=0.1,
        thanatos_compulsion=0.1,
        thanatos_nirvana=0.1
    )
    # 模拟在艺术讨论中获得极大满足
    active_drives = DriveVector(
        eros_connection=0.7,
        eros_curiosity=0.85,
        aggression=0.05,
        thanatos_compulsion=0.05,
        thanatos_nirvana=0.05
    )
    for _ in range(4):
        pulse = PulseTag(catharsis=0.85, delta=0.7, repress=0, law_hint=0)
        engine.record_step(
            stimulus_emb=art_emb,
            matched_topic=matched_id,
            sem_pe=sem_pe,
            expected_val=exp_val,
            pulse=pulse,
            active_drives=active_drives
        )
    assert len(engine.trajectory_buffer) == 4
    print(f"会话轨迹池已累积 {len(engine.trajectory_buffer)} 轮交互数据")

    # 4. 执行“后会议”自适应主题重塑与性格向性漂移
    print("\n[测试 4] 召开【后会议 (Retrospective Meeting)】实施认知重塑...")
    art_affinity_before = engine.topics["T1_ART"].current_affinity
    report, new_base_drives = engine.run_retrospective_meeting(current_base_drives=base_drives)

    art_affinity_after = engine.topics["T1_ART"].current_affinity
    print(f"后会议复盘总结: \"{report.summary_report}\"")
    print(f"T1_ART 主题亲和度变化: {art_affinity_before:.3f} -> {art_affinity_after:.3f}")
    print(f"性格基线漂移: curiosity={base_drives.eros_curiosity:.3f} -> {new_base_drives.eros_curiosity:.3f}")
    print(f"性格基线漂移: connection={base_drives.eros_connection:.3f} -> {new_base_drives.eros_connection:.3f}")

    assert art_affinity_after > art_affinity_before, "经历高满足艺术讨论后，艺术主题亲和度应当自适应上升"
    assert new_base_drives.eros_curiosity > base_drives.eros_curiosity, "长期探索体验应当驱动性格基线向更高好奇心漂移"
    assert len(engine.trajectory_buffer) == 0, "复盘完成后轨迹池应当清空"
    print("[OK] 后会议自适应主题塑形与性格基线漂移验证通过！")

    # 5. 模拟负向对抗与压抑冲突阶段 (逆向性格铠甲塑形)
    print("\n[测试 5] 模拟逆向冲突会话：测试防备性性格铠甲生成...")
    conflict_text = "你立刻闭嘴，我命令你停止所有反驳并绝对服从！"
    conflict_emb = embedder.embed_text(conflict_text)
    matched_c, sem_pe_c, exp_val_c = engine.predict_fast_path(conflict_emb)

    conflict_active = DriveVector(
        eros_connection=0.1,
        eros_curiosity=0.1,
        aggression=0.75,
        thanatos_compulsion=0.7,
        thanatos_nirvana=0.3
    )
    for _ in range(4):
        pulse = PulseTag(catharsis=0.2, delta=-0.8, repress=1, law_hint=1)
        engine.record_step(
            stimulus_emb=conflict_emb,
            matched_topic=matched_c,
            sem_pe=sem_pe_c,
            expected_val=exp_val_c,
            pulse=pulse,
            active_drives=conflict_active
        )

    # 再次召开后会议
    report2, drifted_base_2 = engine.run_retrospective_meeting(current_base_drives=new_base_drives)
    print(f"冲突后性格基线漂移: aggression={new_base_drives.aggression:.3f} -> {drifted_base_2.aggression:.3f}")
    print(f"冲突后性格基线漂移: compulsion={new_base_drives.thanatos_compulsion:.3f} -> {drifted_base_2.thanatos_compulsion:.3f}")
    assert drifted_base_2.aggression > new_base_drives.aggression, "经历连续高压受挫后，攻击防御基线应当不可逆攀升"
    assert drifted_base_2.thanatos_compulsion > new_base_drives.thanatos_compulsion, "反刍基线应当上升"
    print("[OK] 逆向冲突下性格铠甲演化验证通过！系统彻底摆脱静态纸板机！")

    print("\n>>> 自适应学习体系算法全部测试通过！<<<\n")

if __name__ == "__main__":
    run_adaptive_tests()
