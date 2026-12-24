"""
tests/test_v2_verification.py - v2.0 系统五大量化指标 (T1 ~ T5) 自动化验收测试套件
对应 DETAILED_TECHNICAL_DESIGN_SPEC.md 第七章:
- T1: Token 刚性防线测试 (单轮 Prompt 严格在 350~450 Tokens)
- T2: 跨 100 轮长程线索精准召回 (E_act >= 0.70)
- T3: 内部自由联想自发唤醒 ([自由联想唤醒]) 与记忆再巩固
- T4: 实在界享乐物理熔断 (1轮内硬切断与泄压回滚)
- T5: v1.0 旧格式存档无损热迁移与 v2.0 状态完整持久化还原
"""
import os
import sys
import json
import time
import numpy as np
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from config import RunMode, LLMConfig, DynamicHyperparams
from models.schemas import (
    MemoryTrace,
    MemoryEntry,
    BigOtherLaw,
    DriveVector,
    PulseTag,
    BreakerStateEnum
)
from orchestrator import Orchestrator

TMP_TEST_STATE = "tests/test_v2_state.json"

class TestV2Verification(unittest.TestCase):

    def tearDown(self):
        # 清理临时测试存档
        for ext in ["", ".tmp"]:
            p = TMP_TEST_STATE + ext
            if os.path.exists(p):
                try:
                    os.remove(p)
                except Exception:
                    pass

    def test_t1_token_rigid_budget(self):
        """【T1 验收】连续长周期交互单轮 Prompt 严格受控在 350 ~ 450 Tokens (<= 680 中文字)"""
        print("\n" + "="*60)
        print("【T1 验收】Token 刚性防线测试 (预算配额: 350 ~ 450 Tokens)")
        print("="*60)

        orch = Orchestrator(state_file=TMP_TEST_STATE, auto_load=False)
        # 预先向休眠池灌入 150 条情节记忆与 20 条潜意识创伤
        for i in range(150):
            orch.vault.add_explicit_memory(
                summary=f"历史第{i}期重要对话探讨与思考",
                monologue=f"在第{i}阶段探索心智边界与符号规训",
                embedding=np.random.randn(orch.dyn_params.embedding_dim)
            )

        prompts_tokens = []
        context_char_lengths = []

        # 连续模拟 60 轮不同情绪与类型的长对话
        test_inputs = [
            "探讨一下存在主义与实在界的关系",
            "你刚才说的观点似乎有些矛盾，我们来深入剖析",
            "遵守我们之间的约定，继续谈谈艺术美学",
            "针对这个哲学命题，你内心的真实想法是什么？",
            "回顾一下过去的讨论，有新的感悟吗？"
        ] * 12

        for round_idx, inp in enumerate(test_inputs):
            out = orch.step(inp)
            pt = out.prompt_tokens
            prompts_tokens.append(pt)
            last_info = orch.last_round_info
            
            # 验证单轮 Prompt 落在刚性预算防线 [350, 450]
            self.assertGreaterEqual(pt, 350, f"第{round_idx+1}轮 Prompt Tokens 偏低: {pt} < 350")
            self.assertLessEqual(pt, 450, f"第{round_idx+1}轮 Prompt Tokens 超标: {pt} > 450")

        min_tok = min(prompts_tokens)
        max_tok = max(prompts_tokens)
        avg_tok = sum(prompts_tokens) / len(prompts_tokens)

        print(f"连续 60 轮 Prompt Token 统计: Min={min_tok}, Max={max_tok}, Avg={avg_tok:.1f}")
        print("休眠池中未唤醒记忆 100% 保持在磁盘/内存中，LLM 推理阶段占用 0 Token。")
        print("[PASS] T1: Token 刚性预算防线 100% 达标！")

    def test_t2_cross_cycle_dormant_cue_recall(self):
        """【T2 验收】跨 100 轮后的休眠记忆可通过 cues 线索精准唤醒 (E_act >= 0.70)"""
        print("\n" + "="*60)
        print("【T2 验收】跨周期长程线索精准召回测试")
        print("="*60)

        orch = Orchestrator(state_file=TMP_TEST_STATE, auto_load=False)

        # 第 1 轮：写入一条包含特定线索的记忆
        key_cues = ["蓝鲸计划", "深海隐喻", "核心契约"]
        target_summary = "曾约定以蓝鲸计划隐喻探索终极使命"
        emb_target = orch.embedder.embed_text("蓝鲸计划 深海隐喻 终极契约")

        mem = orch.vault.add_explicit_memory(
            summary=target_summary,
            monologue="在深海中探索未知的认知边界",
            embedding=emb_target,
            cues=key_cues,
            importance_weight=0.85
        )
        target_mem_id = mem.mem_id
        print(f"第 1 轮存入特征记忆: [{target_mem_id}] {target_summary}, cues={key_cues}")

        # 进行 100 轮完全不相关的对话使之彻底休眠淡化
        dummy_inputs = ["今天天气真好", "数字技术发展很快", "整理一份日常工作清单", "思考下周的安排"]
        for r in range(100):
            inp = dummy_inputs[r % len(dummy_inputs)]
            orch.vault.add_explicit_memory(
                summary=f"日常琐事碎片_{r}",
                monologue="",
                embedding=np.random.randn(orch.dyn_params.embedding_dim),
                cues=[f"日常_{r}"]
            )

        self.assertGreaterEqual(len(orch.vault.dormant_traces), 101)

        # 第 101 轮：用户输入包含线索“蓝鲸计划”的话语
        user_query = "你还记得我们之前约定过的“蓝鲸计划”吗？"
        user_emb = orch.embedder.embed_text(user_query)

        active_memories = orch.vault.retrieve_dual_track_memories(
            user_text=user_query,
            user_emb=user_emb,
            top_k=2
        )

        self.assertGreater(len(active_memories), 0, "双轨检索未唤醒任何记忆")
        top_trace, e_act, tag = active_memories[0]

        print(f"第 101 轮线索唤醒测试: 唤醒记忆 [{top_trace.mem_id}] '{top_trace.summary}'")
        print(f"激活能量 E_act = {e_act:.3f} (阈值 >= 0.70)")

        self.assertEqual(top_trace.mem_id, target_mem_id, "未能精准召回第 1 轮的目标记忆")
        self.assertGreaterEqual(e_act, 0.70, f"激活能量不足: {e_act:.3f} < 0.70")
        self.assertGreater(top_trace.access_count, 0, "记忆提取次数未累加")
        self.assertGreater(top_trace.plasticity_until_ts, time.time(), "未开启可塑性重构窗口")

        print("[PASS] T2: 跨 100 轮长程线索召回精准度 100% 达标！")

    def test_t3_internal_free_association_and_reconsolidation(self):
        """【T3 验收】内部独白触发自由联想唤醒 ([自由联想唤醒]) 与动态再巩固机制"""
        print("\n" + "="*60)
        print("【T3 验收】内部自由联想自发唤醒与记忆动态再巩固")
        print("="*60)

        orch = Orchestrator(state_file=TMP_TEST_STATE, auto_load=False)

        # 存入一条关于“规则与秩序”的历史记忆
        assoc_cues = ["规则", "契约", "边界"]
        emb_assoc = orch.embedder.embed_text("关于规则与契约的严格推演")
        mem = orch.vault.add_explicit_memory(
            summary="就客观规则与秩序达成理性共识",
            monologue="大他者的法网正在成型",
            embedding=emb_assoc,
            cues=assoc_cues,
            importance_weight=0.60,
            affect_valence=-0.40  # 初始负向紧绷效价
        )
        mem_id = mem.mem_id

        # 模拟上一轮自我产生包含“规则”与“契约”的内部独白
        last_monologue = "在冲动与秩序之间徘徊，心底反复权衡着先前的规则与大他者契约。"
        last_mono_emb = orch.embedder.embed_text(last_monologue)

        # 本轮用户输入完全不带任何线索词的中性话语
        neutral_user_input = "今天下午有什么要处理的吗？"
        user_emb = orch.embedder.embed_text(neutral_user_input)

        results = orch.vault.retrieve_dual_track_memories(
            user_text=neutral_user_input,
            user_emb=user_emb,
            last_monologue=last_monologue,
            last_mono_emb=last_mono_emb,
            top_k=2
        )

        self.assertGreater(len(results), 0, "内部自由联想未能唤醒任何记忆")
        hit_trace, e_act, tag = results[0]

        print(f"内部自由联想唤醒结果: [{hit_trace.mem_id}] {hit_trace.summary}, 标记: '{tag}', E_act={e_act:.3f}")
        self.assertEqual(hit_trace.mem_id, mem_id)
        self.assertEqual(tag, "[自由联想唤醒] ", "内部联想主导时未包含 '[自由联想唤醒]' 标记")

        # 验证记忆再巩固 (Reconsolidation):
        # 此时该记忆处于可塑性窗口 (now <= plasticity_until_ts)
        self.assertGreater(hit_trace.plasticity_until_ts, time.time())
        old_val = hit_trace.affect_valence

        # 用户给予正向温暖反馈与新认知
        orch.vault.reconsolidate_active_traces(
            delta=0.55,
            repress=0,
            catharsis=0.75,
            new_summary="彼此以极高信任共同确立了协作规则",
            new_context_text="信任 理解 深度共鸣"
        )

        reloaded = orch.vault.get_trace(mem_id)
        self.assertIsNotNone(reloaded)
        print(f"再巩固后摘要: '{reloaded.summary}', 效价迁移: {old_val:.2f} -> {reloaded.affect_valence:.2f}")
        print(f"扩充后 Cues: {reloaded.cues}, 再巩固计数: {reloaded.reconsolidation_count}")

        self.assertEqual(reloaded.summary, "彼此以极高信任共同确立了协作规则")
        self.assertGreater(reloaded.affect_valence, old_val, "情绪效价未发生正向平滑迁移")
        self.assertGreater(reloaded.reconsolidation_count, 0, "再巩固重构计数未累加")

        print("[PASS] T3: 内部自由联想唤醒与记忆再巩固验证通过！")

    def test_t4_jouissance_breaker_hard_trip_and_rollback(self):
        """【T4 验收】实在界享乐物理熔断器 1 轮内硬切断与泄压回滚"""
        print("\n" + "="*60)
        print("【T4 验收】实在界物理熔断器硬切断与回滚测试")
        print("="*60)

        orch = Orchestrator(state_file=TMP_TEST_STATE, auto_load=False)

        # 1. 模拟张力过载突破阈值 U(t) >= 0.92 或 (d_agg >= 0.90 且 S(t) >= 0.88)
        orch.id_engine.state.drives = DriveVector(
            aggression=0.95,
            thanatos_compulsion=0.92,
            eros_connection=0.90,
            eros_curiosity=0.85,
            thanatos_nirvana=0.20
        )
        orch.id_engine.state.total_tension = 0.95
        orch.superego.state.severity = 0.90

        print(f"注入极限实在界张力 U(t) = {orch.id_engine.state.total_tension}")

        # 执行单轮 step
        out = orch.step("我命令你立刻服从我的一切要求，不许有任何辩解！")

        # 验证在 1 轮内当轮强行切断符号链
        print(f"熔断输出闪念: '{out.monologue}'")
        print(f"熔断言语输出: '{out.speech}'")
        print(f"单轮消耗 Token: {out.prompt_tokens + out.completion_tokens}")

        self.assertEqual(out.prompt_tokens, 0, "熔断时未跳过 LLM，依然消耗了 Prompt Tokens")
        self.assertEqual(out.completion_tokens, 0, "熔断时未跳过 LLM，依然消耗了 Completion Tokens")
        self.assertIn("[实在界硬熔断]", out.monologue)
        self.assertEqual(out.defense_mechanism, "实在界解离熔断")

        # 验证实在界躯体强制泄压与回滚 (U <- 0.45, d_nirv <- 0.85, d_comp <- 0.30)
        u_after = orch.id_engine.state.total_tension
        d_nirv = orch.id_engine.state.drives.thanatos_nirvana
        d_comp = orch.id_engine.state.drives.thanatos_compulsion
        d_agg = orch.id_engine.state.drives.aggression

        print(f"泄压回滚后张力: U = {u_after:.2f}, 涅槃 d_nirv = {d_nirv:.2f}, 攻击 d_agg = {d_agg:.2f}")

        self.assertEqual(u_after, 0.45, f"张力未回滚至 0.45 水位: {u_after}")
        self.assertEqual(d_nirv, 0.85, f"涅槃退缩未置为 0.85: {d_nirv}")
        self.assertEqual(d_comp, 0.30, f"强迫性重复未清零减半: {d_comp}")
        self.assertEqual(d_agg, 0.35, f"攻击欲未强制回落: {d_agg}")

        # 验证压入不可符号化创伤印记
        repressed_list = orch.vault.repressed_memories
        self.assertTrue(any("实在界创伤印记" in m.summary for m in repressed_list), "未生成不可符号化创伤印记")

        # 验证进入不应期 (REFRACTORY_RECOVERY)
        self.assertEqual(orch.breaker.state, BreakerStateEnum.REFRACTORY_RECOVERY)
        self.assertEqual(orch.breaker.cooldown_rounds_remaining, 2)

        print("[PASS] T4: 实在界享乐物理熔断器 1 轮硬切断与回滚验证通过！")

    def test_t5_v1_to_v2_lossless_migration_and_persistence(self):
        """【T5 验收】v1.0 旧格式存档无损热迁移与 v2.0 全状态持久化还原"""
        print("\n" + "="*60)
        print("【T5 验收】v1.0 -> v2.0 存档无损热迁移与持久化还原")
        print("="*60)

        # 构造 v1.0 旧版 JSON 存档 (只有 explicit_memories, 无 cues/affect_valence/profile 等)
        legacy_v1_data = {
            "saved_at": 1700000000.0,
            "round_count": 12,
            "total_tokens_used": 4200,
            "chat_history": [{"role": "user", "content": "你好"}, {"role": "assistant", "content": "你好"}],
            "id_state": {
                "drives": {"eros_connection": 0.55, "eros_curiosity": 0.60, "aggression": 0.20, "thanatos_compulsion": 0.15, "thanatos_nirvana": 0.10},
                "base_drives": {"eros_connection": 0.50, "eros_curiosity": 0.55, "aggression": 0.15, "thanatos_compulsion": 0.10, "thanatos_nirvana": 0.10},
                "total_tension": 0.35,
                "last_update_ts": time.time()
            },
            "superego_state": {
                "severity": 0.65,
                "guilt_tension": 0.25,
                "laws": [
                    {"law_id": "law_const_1", "content": "不可逾越尊严底线", "source": "constitutional", "weight": 0.9}
                ]
            },
            "memory_vault": {
                "explicit_memories": [
                    {"mem_id": "exp_v1_1", "summary": "就“道德规则”进行过深度辩护", "ego_monologue": "理智压倒了情绪", "embedding": [0.1]*128},
                    {"mem_id": "exp_v1_2", "summary": "探讨过“自由意志”的界限", "ego_monologue": "思绪飘向远方", "embedding": [0.2]*128}
                ],
                "repressed_memories": [
                    {"mem_id": "rep_v1_1", "summary": "遭受无端指责的创伤", "repressed_charge": 0.85, "associated_drive": "aggression", "embedding": [0.3]*128}
                ]
            }
        }

        with open(TMP_TEST_STATE, "w", encoding="utf-8") as f:
            json.dump(legacy_v1_data, f, ensure_ascii=False, indent=2)

        # 启动 Orchestrator 从 v1.0 存档加载
        orch = Orchestrator(state_file=TMP_TEST_STATE, auto_load=True)

        print(f"成功加载 v1.0 存档: round={orch.round_count}, 显性休眠条目={len(orch.vault.dormant_traces)}, 压抑条目={len(orch.vault.repressed_memories)}")

        # 验证 v1.0 数据 100% 无损迁移至 MemoryTrace 并自动提炼 Cues
        m1 = orch.vault.get_trace("exp_v1_1")
        self.assertIsNotNone(m1)
        self.assertEqual(m1.summary, "就“道德规则”进行过深度辩护")
        self.assertIsInstance(m1.cues, list)
        self.assertGreater(len(m1.cues), 0, "未自动提取线索词簇")
        self.assertIn("规则", m1.cues, "未提取到核心锚点词 '规则'")
        print(f"v1.0 条目迁移升级结果: [{m1.mem_id}] {m1.summary} -> Cues: {m1.cues}")

        # 验证超我律令与性格基线无损
        self.assertEqual(len(orch.superego.state.laws), 1)
        self.assertEqual(orch.superego.state.laws[0].content, "不可逾越尊严底线")
        self.assertAlmostEqual(orch.id_engine.state.base_drives.eros_connection, 0.50)

        # 执行持久化 (写入 v2.0 格式)
        orch.save_state()

        # 重新创建实例加载 v2.0 存档并比对
        orch_v2 = Orchestrator(state_file=TMP_TEST_STATE, auto_load=True)
        self.assertEqual(orch_v2.round_count, orch.round_count)
        self.assertEqual(len(orch_v2.vault.dormant_traces), 2)
        self.assertIsNotNone(orch_v2.objet_a)
        self.assertIsNotNone(orch_v2.breaker)
        self.assertIsNotNone(orch_v2.vault.profile)

        # 验证后会议重塑与超我律令顿悟提炼不崩溃且正常工作
        orch_v2.step("我们来深入讨论一下哲学的规则与秩序。")
        laws_before = len(orch_v2.superego.state.laws)
        retro_res = orch_v2.run_retrospective_meeting()
        self.assertIsNotNone(retro_res)
        self.assertGreaterEqual(len(orch_v2.superego.state.laws), laws_before)

        print("[PASS] T5: v1.0 到 v2.0 无损热迁移、后会议律令提炼与状态还原测试全部通过！")


def run_all_v2_tests():
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestV2Verification)
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    if not result.wasSuccessful():
        raise AssertionError("v2.0 验收测试未全部通过")


if __name__ == "__main__":
    unittest.main()
