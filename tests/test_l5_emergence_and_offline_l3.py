import tempfile
import unittest
from pathlib import Path
import numpy as np

from config import DynamicHyperparams, LLMConfig, RunMode
from models.embeddings import LocalPseudoEmbeddingProvider
from models.schemas import DriveVector, MemoryTrace, BigOtherLaw
from models.signifier_network import SignifierGraph
from orchestrator import Orchestrator
from psyche.memory_vault import MemoryVault
from psyche.superego_synthesizer import SuperegoSynthesizer


class L5EmergenceAndOfflineL3Test(unittest.TestCase):
    """验证脱机 Level 3+ 亚符号自治心智与 Level 4.5~5.0 涌现/顿悟全闭环"""

    def test_ac1_negation_polarity_and_online_distributional_lexicon(self):
        with tempfile.TemporaryDirectory() as tmp:
            lex_file = str(Path(tmp) / "lex.json")
            emb = LocalPseudoEmbeddingProvider(dim=128, lexicon_path=lex_file)
            v_insult = emb.embed_text("你真蠢，太差劲了，简直是废物")
            v_negated = emb.embed_text("你一点也不蠢，绝非差劲，不是废物")
            cos_anchor = float(np.dot(v_insult[:32], v_negated[:32]) / (
                np.linalg.norm(v_insult[:32]) * np.linalg.norm(v_negated[:32]) + 1e-9
            ))
            self.assertLess(cos_anchor, 0.20)

            # 在线分布语义学习：新词“星云棱镜”与温暖认可簇共现 2 次后自主获得第 3 簇激活
            emb.observe_and_learn("感谢你的星云棱镜，非常温暖体贴的帮助", valence_hint=0.7)
            emb.observe_and_learn("星云棱镜带来了真诚的信任与感谢", valence_hint=0.8)
            v_novel = emb.embed_text("星云棱镜")
            self.assertGreater(float(v_novel[3 * 2]), 0.12)

    def test_ac2_ac3_ac5_offline_disabled_mode_pulse_defense_and_affect_coupling(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            tmp_path = Path(tmp)
            llm_cfg = LLMConfig(run_mode=RunMode.DISABLED)
            orch = Orchestrator(
                dyn_params=DynamicHyperparams(),
                llm_config=llm_cfg,
                state_file=str(tmp_path / "psyche_state.json"),
                db_file=str(tmp_path / "psyche.db"),
                matrix_file=str(tmp_path / "hebbian_w.npy"),
                auto_load=False,
            )

            # 正向输入 -> 产生正向物理内源脉冲 delta > 0
            orch.step("非常感谢你的真诚帮助，我很信任你")
            p_pos = orch.last_round_info["pulse"]["delta"]
            self.assertGreater(p_pos, 0.05)

            # 负向羞辱输入 -> 产生负向物理内源脉冲 delta < 0
            orch.step("你真是个没用的废物，彻底搞砸了所有规矩！")
            p_neg = orch.last_round_info["pulse"]["delta"]
            self.assertLess(p_neg, -0.05)

            # 验证不同驱力态下脱机亚符号表达的防御姿态分化
            orch.id_engine.state.drives.thanatos_nirvana = 0.92
            orch.id_engine.state.total_tension = 0.90
            reply_nirvana = orch.step("继续刚才的话题")

            orch.id_engine.state.drives.thanatos_nirvana = 0.10
            orch.id_engine.state.drives.aggression = 0.85
            orch.superego.state.severity = 0.20
            reply_proj = orch.step("继续刚才的话题")
            self.assertNotEqual(reply_nirvana, reply_proj)

    def test_ac6_self_organizing_signifier_graph_neurogenesis(self):
        graph = SignifierGraph()
        self.assertNotIn("量子沙箱", graph.nodes)
        drives = DriveVector(
            eros_connection=0.2, eros_curiosity=0.8,
            aggression=0.4, thanatos_compulsion=0.5, thanatos_nirvana=0.1
        )
        minted = graph.ingest_experience_and_grow(
            cues=["量子沙箱", "规则"],
            context_summary="量子沙箱突破了传统规则边界",
            drives=drives,
            pulse_delta=0.55,
            coactivated_internal_cues=["锁链"]
        )
        self.assertIn("量子沙箱", minted)
        self.assertIn("量子沙箱", graph.nodes)
        edge_list = graph.edges["量子沙箱"]
        targets = {e.target_signifier: e.relation_type for e in edge_list}
        self.assertEqual(targets.get("规则"), "metonymy")
        self.assertEqual(targets.get("锁链"), "metaphor")

    def test_ac7_counterfactual_dream_epiphany_bridging(self):
        vault = MemoryVault(params=DynamicHyperparams(theta_dream=0.5))
        emb = LocalPseudoEmbeddingProvider(dim=128)
        trauma = MemoryTrace(
            mem_id="tr_1",
            summary="因为盲目执行死板规则导致服务崩溃被严厉斥责",
            cues=["规则", "崩溃"],
            importance_weight=0.85,
            affect_valence=-0.8,
            is_repressed=True,
            repressed_charge=0.82,
            embedding=emb.embed_text("因为盲目执行死板规则导致服务崩溃被严厉斥责").tolist()
        )
        distant = MemoryTrace(
            mem_id="dm_1",
            summary="在沙箱预演中先核查日志边界再平稳上线获得认可",
            cues=["沙箱", "日志边界"],
            importance_weight=0.80,
            affect_valence=0.7,
            is_repressed=False,
            repressed_charge=0.0,
            embedding=emb.embed_text("在沙箱预演中先核查日志边界再平稳上线获得认可").tolist()
        )
        vault.repressed_memories.append(trauma)
        vault.add_trace(distant)

        dream_log = vault.process_dream_discharge(discharge_ratio=0.5, embed_fn=emb.embed_text)
        self.assertIsNotNone(dream_log)
        self.assertIn("[梦境顿悟]", dream_log)
        epiphanies = [t for t in vault.dormant_traces.values() if getattr(t, "source", "") == "dream_epiphany"]
        self.assertEqual(len(epiphanies), 1)
        self.assertIn("规则", epiphanies[0].cues)
        self.assertIn("沙箱", epiphanies[0].cues)

    def test_ac8_dialectical_superego_law_sublation(self):
        emb = LocalPseudoEmbeddingProvider(dim=128)
        synth = SuperegoSynthesizer(embedder=emb)
        old_law = BigOtherLaw(
            law_id="law_old_1",
            content="必须无条件服从字面指令",
            weight=0.80,
            source="internalized",
            embedding=emb.embed_text("必须无条件服从字面指令").tolist()
        )
        laws = [old_law]
        trajectories = [
            {"cues": ["盲目部署", "配置校验"], "pulse_delta": -0.55, "repress": 1},
            {"cues": ["盲目部署", "配置校验"], "pulse_delta": -0.45, "repress": 1},
            {"cues": ["配置校验", "平稳恢复"], "pulse_delta": 0.40, "repress": 0},
        ]
        new_law = synth.synthesize_new_law(trajectories, laws)
        self.assertIsNotNone(new_law)
        self.assertIn("盲目部署", new_law.content)
        self.assertIn("配置校验", new_law.content)
        self.assertLess(old_law.weight, 0.80)

    def test_ac4_offline_statistical_discrepancy_learning_and_ascii_general_key(self):
        import re
        from psyche.autonomous_learning import _derive_ascii_general_key

        k1 = _derive_ascii_general_key("排障流程", "先查端口，再看进程，最后读配置", "服务异常时")
        k2 = _derive_ascii_general_key("运维经验", "第一步查端口、第二步看进程、第三步读配置", "排障时")
        self.assertEqual(k1, k2)
        self.assertIsNotNone(re.fullmatch(r"[a-z][a-z0-9_\-]{3,79}", k1))


if __name__ == "__main__":
    unittest.main()
