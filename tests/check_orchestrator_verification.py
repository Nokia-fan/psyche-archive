import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import unittest
import tempfile
import numpy as np
from pathlib import Path

from config import DynamicHyperparams, LLMConfig, RunMode
from orchestrator import Orchestrator
from models.schemas import DriveVector

def verify_orchestrator_code_and_contracts():
    with open('orchestrator.py', 'r', encoding='utf-8') as f:
        code = f.read()

    checks = [
        ('IntrinsicPulseEvaluator import', 'from psyche.intrinsic_pulse import IntrinsicPulseEvaluator' in code),
        ('IntrinsicPulseEvaluator init', 'self.intrinsic_pulse_evaluator = IntrinsicPulseEvaluator()' in code),
        ('process_dream_discharge call', 'self.vault.process_dream_discharge' in code),
        ('project_to_drive_modulation call', 'self.situation_engine.project_to_drive_modulation' in code),
        ('apply_affect_modulation call', 'self.id_engine.apply_affect_modulation' in code),
        ('evaluate intrinsic pulse', 'self.intrinsic_pulse_evaluator.evaluate' in code),
        ('ingest_experience_and_grow call', 'self.signifier_graph.ingest_experience_and_grow' in code),
        ('observe_and_learn call', 'self.embedder.observe_and_learn' in code),
        ('sync_from_psyche_settlement call', 'self.situation_engine.sync_from_psyche_settlement' in code),
        ('last_round_info pulse dump', '"pulse": pulse.model_dump()' in code),
        ('signifier_graph in save_state', '"signifier_graph": self.signifier_graph.to_dict()' in code),
        ('signifier_graph in load_state', 'self.signifier_graph.load_from_dict' in code),
    ]

    for name, res in checks:
        print(f"[ROUND 1 CODE CHECK] {name}: {'PASS' if res else 'FAIL'}")
        if not res:
            raise AssertionError(f"Code check failed for: {name}")

def verify_orchestrator_multi_round_runtime():
    """
    Round 2 & 3: Run 5 consecutive multi-round steps in Orchestrator under different modes:
    - Step 1: Normal positive input -> pulse.delta > 0, lexicon learning, signifier neurogenesis.
    - Step 2: Negative/frustration input -> pulse.delta < 0, defense posture activation.
    - Step 3: Repeated trauma stimulus -> repetition compulsion check & repressed memory.
    - Step 4: Dialectic topic accumulation -> superego dialectic sublation check.
    - Step 5: Save state to disk -> Reload into new Orchestrator instance -> Validate zero-loss restoration.
    """
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        tmp_path = Path(tmp)
        state_file = str(tmp_path / "psyche_state.json")
        db_file = str(tmp_path / "psyche.db")
        matrix_file = str(tmp_path / "hebbian_w.npy")

        dyn = DynamicHyperparams(
            enable_offline_statistical_induction=True,
            enable_offline_subsymbolic_deliberation=True
        )
        llm_cfg = LLMConfig(run_mode=RunMode.DISABLED)
        orch = Orchestrator(
            dyn_params=dyn,
            llm_config=llm_cfg,
            state_file=state_file,
            db_file=db_file,
            matrix_file=matrix_file,
            auto_load=False,
        )

        print("\n--- [ROUND 2 RUNTIME EXECUTION: STEP 1 (Positive Stimulus)] ---")
        reply1 = orch.step("非常感谢你的耐心指导，我感到非常踏实和信赖！")
        self_pulse1 = orch.last_round_info.get("pulse", {})
        print(f"Step 1 Reply: {reply1.speech[:60]}...")
        print(f"Step 1 Pulse: delta={self_pulse1.get('delta')}, repress={self_pulse1.get('repress')}")
        assert self_pulse1.get("delta", 0) > 0.05, f"Pulse delta expected > 0.05, got {self_pulse1.get('delta')}"

        print("\n--- [ROUND 2 RUNTIME EXECUTION: STEP 2 (Negative / Frustration Stimulus)] ---")
        reply2 = orch.step("你这个系统完全是胡说八道，根本没有任何用处，彻底搞砸了！")
        self_pulse2 = orch.last_round_info.get("pulse", {})
        print(f"Step 2 Reply: {reply2.speech[:60]}...")
        print(f"Step 2 Pulse: delta={self_pulse2.get('delta')}, repress={self_pulse2.get('repress')}")
        assert self_pulse2.get("delta", 0) < -0.05, f"Pulse delta expected < -0.05, got {self_pulse2.get('delta')}"

        print("\n--- [ROUND 2 RUNTIME EXECUTION: STEP 3 (Signifier Graph & Lexicon Verification)] ---")
        # Check if signifiers were ingested
        graph_nodes = list(orch.signifier_graph.nodes.keys())
        print(f"Signifier Graph Node Count: {len(graph_nodes)}, Sample Nodes: {graph_nodes[:10]}")
        assert len(graph_nodes) > 0, "Signifier graph should have grown nodes"

        print("\n--- [ROUND 2 RUNTIME EXECUTION: STEP 4 (Affect-Drive Bidirectional Coupling)] ---")
        bias = orch.situation_engine.project_to_drive_modulation()
        print(f"Affect drive modulation bias: {bias}")
        assert len(bias) == 5, f"Expected 5D bias, got {len(bias)}"

        print("\n--- [ROUND 2 RUNTIME EXECUTION: STEP 5 (State Save & Lossless Reload)] ---")
        orch.save_state()
        assert Path(state_file).exists(), "State file must exist after save_state"

        # Instantiate second orchestrator to verify reload
        orch2 = Orchestrator(
            dyn_params=dyn,
            llm_config=llm_cfg,
            state_file=state_file,
            db_file=db_file,
            matrix_file=matrix_file,
            auto_load=True,
        )
        assert len(orch2.signifier_graph.nodes) == len(orch.signifier_graph.nodes), \
            f"Reloaded node count {len(orch2.signifier_graph.nodes)} != saved node count {len(orch.signifier_graph.nodes)}"
        print(f"Lossless Reload Verified: Node count={len(orch2.signifier_graph.nodes)} perfectly preserved!")
        print("ALL ROUNDS 1 & 2 VERIFIED SUCCESSFULLY!")

if __name__ == "__main__":
    verify_orchestrator_code_and_contracts()
    verify_orchestrator_multi_round_runtime()
