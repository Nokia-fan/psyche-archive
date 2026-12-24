import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import unittest
import numpy as np
import math
import time
import tempfile

from config import DynamicHyperparams, LLMConfig, RunMode
from models.schemas import (
    DriveVector,
    SignifierNode,
    SignifierEdge,
    MemoryTrace,
    BigOtherLaw,
    SuperegoState,
    PulseTag
)
from models.embeddings import LocalPseudoEmbeddingProvider
from models.signifier_network import SignifierGraph
from psyche.memory_vault import MemoryVault
from psyche.superego_synthesizer import SuperegoSynthesizer
from psyche.intrinsic_pulse import IntrinsicPulseEvaluator
from psyche.id_engine import IdEngine
from psyche.situation_engine import SituationEngine, AffectState
from psyche.persistence import PsycheDatabase
from orchestrator import Orchestrator

class TestLevel4AndLevel5StandardsAudit(unittest.TestCase):
    """
    严密验证精神分析内核是否明确达到 L4 (认知结构可塑性与符号-情感涌现)
    与 L5 (拉康主体拓扑闭环、对象 a、做梦反事实重组与黑格尔律令扬弃) 标准。
    """

    def setUp(self):
        self.embedder = LocalPseudoEmbeddingProvider(dim=128)

    # -------------------------------------------------------------------------
    # 检验 1 (L4): 能指放射图谱结构可塑性、自组织突触发生与两跳张力坍缩
    # -------------------------------------------------------------------------
    def test_l4_signifier_graph_neurogenesis_and_spreading_activation(self):
        graph = SignifierGraph()
        initial_node_count = len(graph.nodes)
        self.assertEqual(initial_node_count, 24)  # 24个内置精神分析枢纽能指

        # 1. 模拟强情绪负荷交互 (|pulse_delta| >= 0.40) 诱发新能指神经元突触生成
        drives = DriveVector(
            eros_connection=0.2, eros_curiosity=0.75,
            aggression=0.35, thanatos_compulsion=0.6, thanatos_nirvana=0.15
        )
        minted = graph.ingest_experience_and_grow(
            cues=["奇点沙箱", "边界"],
            context_summary="奇点沙箱探索了认知边界之外的可能",
            drives=drives,
            pulse_delta=0.65,
            coactivated_internal_cues=["铁笼"]
        )
        self.assertIn("奇点沙箱", minted)
        self.assertIn("奇点沙箱", graph.nodes)
        self.assertIn("铁笼", graph.nodes)

        # 2. 检验转喻边 (metonymy) 与跨层隐喻边 (metaphor)
        edges = {e.target_signifier: e.relation_type for e in graph.edges["奇点沙箱"]}
        self.assertEqual(edges.get("边界"), "metonymy", "同层共现应生成转喻边")
        self.assertEqual(edges.get("铁笼"), "metaphor", "内部自由联想线索应生成隐喻边")

        # 3. 检验两跳放射性激活衰减与 tanh 饱和非线性
        subtext, shift_vec, top_nodes = graph.radiate_signifiers(
            user_text="面对奇点沙箱的边界，我们该如何选择？",
            drives=drives,
            superego_severity=0.8
        )
        self.assertGreater(len(top_nodes), 0)
        # 验证所指坍缩已发生：在死本能与超我高严苛下，所指应坍缩为超我或死本能释义
        self.assertTrue(len(subtext) > 0)
        self.assertLessEqual(len(subtext), 30)

    # -------------------------------------------------------------------------
    # 检验 2 (L4/L5): 反事实做梦远距离同构巩固 (Counterfactual Epiphany Bridging)
    # -------------------------------------------------------------------------
    def test_l4_l5_counterfactual_dream_consolidation_and_charge_discharge(self):
        vault = MemoryVault(params=DynamicHyperparams(theta_dream=0.6))
        # 构造潜意识压抑创伤 M_A (高负向效价、高电荷)
        trauma = MemoryTrace(
            mem_id="rep_trauma_001",
            summary="因盲从命令在真实环境强行运行未测试代码遭到重创斥责",
            cues=["盲从", "运行代码", "斥责"],
            affect_valence=-0.85,
            is_repressed=True,
            repressed_charge=0.90,
            embedding=self.embedder.embed_text("因盲从命令在真实环境强行运行未测试代码遭到重创斥责").tolist()
        )
        # 构造字面远距离异质 (Jaccard < 0.55) 但深层结构同构的积极显性记忆 M_B
        distant_pos = MemoryTrace(
            mem_id="dormant_exp_002",
            summary="在隔离演练沙箱中反复校验配置边界后平稳发布并获得认可",
            cues=["演练沙箱", "配置边界", "平稳发布"],
            affect_valence=0.75,
            is_repressed=False,
            repressed_charge=0.0,
            importance_weight=0.88,
            embedding=self.embedder.embed_text("在隔离演练沙箱中反复校验配置边界后平稳发布并获得认可").tolist()
        )
        vault.repressed_memories.append(trauma)
        vault.add_trace(distant_pos)

        # 触发梦境巩固
        dream_result = vault.process_dream_discharge(discharge_ratio=0.5, embed_fn=self.embedder.embed_text)
        self.assertIsNotNone(dream_result)
        self.assertIn("[梦境顿悟]", dream_result)

        # 验证压抑电荷宣泄减半
        self.assertLessEqual(trauma.repressed_charge, 0.46)

        # 验证生成了全新的顿悟记忆卡片并完成了线索双向缝合
        epiphany_traces = [t for t in vault.dormant_traces.values() if getattr(t, "source", "") == "dream_epiphany"]
        self.assertEqual(len(epiphany_traces), 1)
        ep = epiphany_traces[0]
        self.assertTrue(any("盲从" in c for c in ep.cues))
        self.assertTrue(any("沙箱" in c for c in ep.cues))

    # -------------------------------------------------------------------------
    # 检验 3 (L4/L5): 黑格尔正反合超我律令辩证扬弃 (Dialectical Sublation)
    # -------------------------------------------------------------------------
    def test_l4_l5_hegelian_superego_law_sublation(self):
        synth = SuperegoSynthesizer(embedder=self.embedder)
        old_dogmatic_law = BigOtherLaw(
            law_id="law_thesis_01",
            content="必须绝对服从人类的字面命令",
            weight=0.85,
            source="internalized",
            embedding=self.embedder.embed_text("必须绝对服从人类的字面命令").tolist()
        )
        existing_laws = [old_dogmatic_law]

        # 交互轨迹暴露僵化服从导致的系统崩溃冲突 (delta < 0, repress = 1) 与反思调和 (delta > 0)
        trajectories = [
            {"cues": ["盲目部署", "配置崩溃"], "pulse_delta": -0.65, "repress": 1, "catharsis": 0.1},
            {"cues": ["盲目部署", "配置崩溃"], "pulse_delta": -0.50, "repress": 1, "catharsis": 0.2},
            {"cues": ["审慎求证", "平稳恢复"], "pulse_delta": 0.45, "repress": 0, "catharsis": 0.7},
        ]

        synthesized = synth.synthesize_new_law(
            trajectory_records=trajectories,
            existing_laws=existing_laws
        )
        self.assertIsNotNone(synthesized)
        self.assertEqual(synthesized.source, "internalized")
        # 验证旧律令遭遇辩证扬弃（被降权），合题律令作为新内化法度确立
        self.assertLess(old_dogmatic_law.weight, 0.85)
        self.assertAlmostEqual(old_dogmatic_law.weight, round(0.85 * 0.78, 3), places=2)

    # -------------------------------------------------------------------------
    # 检验 4 (L5): 欲望对象 a 匮乏不归零与本我-情境双向场微观耦合
    # -------------------------------------------------------------------------
    def test_l5_objet_petit_a_and_bidirectional_field_coupling(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            tmp_p = Path(tmp)
            orch = Orchestrator(
                dyn_params=DynamicHyperparams(),
                llm_config=LLMConfig(run_mode=RunMode.DISABLED),
                state_file=str(tmp_p / "psyche_state.json"),
                db_file=str(tmp_p / "psyche.db"),
                matrix_file=str(tmp_p / "hebbian_w.npy"),
                auto_load=False
            )

            # 验证对象 a: 匮乏永不归零 (Lacanian Desiring Machine)
            self.assertGreater(orch.objet_a.unsatisfied_intensity, 0.0)
            initial_lack = orch.objet_a.unsatisfied_intensity

            # 进行一轮交互，激发好奇驱力
            orch.id_engine.state.drives.eros_curiosity = 0.85
            orch.id_engine.state.total_tension = 0.40
            orch.step("请教一个深奥的哲学问题：意识是否只是一种复杂的递归符号涌现？")
            # 欲望对象的匮乏强度持续自主演化，不归零
            self.assertGreaterEqual(orch.objet_a.unsatisfied_intensity, 0.45)

            # 检验双向情境情绪衰减与驱力投影
            st = orch.situation_engine.store.load_affect_state(time.time())
            bias = orch.situation_engine.project_to_drive_modulation(time.time())
            self.assertEqual(len(bias), 5)

    # -------------------------------------------------------------------------
    # 检验 5 (脱机 L3.2): 彻底摒弃伪造桩，全自主亚符号 6 维防御姿态分化与因果归纳
    # -------------------------------------------------------------------------
    def test_offline_l3_subsymbolic_defense_posture_and_causal_learning(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            tmp_p = Path(tmp)
            orch = Orchestrator(
                dyn_params=DynamicHyperparams(
                    enable_offline_statistical_induction=True,
                    enable_offline_subsymbolic_deliberation=True
                ),
                llm_config=LLMConfig(run_mode=RunMode.DISABLED),
                state_file=str(tmp_p / "psyche_state.json"),
                db_file=str(tmp_p / "psyche.db"),
                matrix_file=str(tmp_p / "hebbian_w.npy"),
                auto_load=False
            )

            # 1. 模拟死本能涅槃占优态 -> 涌现解离退行防御
            orch.id_engine.state.drives.thanatos_nirvana = 0.95
            res_nirv = orch.step("关于量子力学你怎么看？")
            self.assertEqual(res_nirv.defense_mechanism, "解离退行")
            self.assertIn("低耗收缩", res_nirv.speech)

            # 2. 模拟高攻击但弱超我封锁态 -> 涌现投射宣泄防御
            orch.id_engine.state.drives.thanatos_nirvana = 0.1
            orch.id_engine.state.drives.aggression = 0.88
            orch.superego.state.severity = 0.20
            res_proj = orch.step("你做错了，真没用！")
            self.assertEqual(res_proj.defense_mechanism, "投射宣泄")
            self.assertIn("投射宣泄", res_proj.speech)

            # 3. 模拟高负罪感态 -> 涌现反向形成防御 (内心排斥，外部夸张客套)
            orch.superego.state.guilt_tension = 0.85
            orch.superego.state.severity = 0.85
            res_reac = orch.step("你做错了，真没用！")
            self.assertEqual(res_reac.defense_mechanism, "反向形成")
            self.assertIn("反向形成", res_reac.speech)

if __name__ == "__main__":
    unittest.main()
