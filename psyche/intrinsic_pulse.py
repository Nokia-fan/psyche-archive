"""
psyche/intrinsic_pulse.py - 基于自由能原理与客观交互回执的内源性脉冲发生器 (IntrinsicPulseEvaluator)
作用:
1. 在 RunMode.DISABLED (脱机无模型态) 下，100% 自主驱动本我赫布学习、张力宣泄、超我寄生与海马体记忆重巩固；
2. 在 RunMode.OPENAI / GEMINI 模式下，与模型输出的 <pulse> 进行受约束融合 (70% 物理内源 + 30% 模型语义)，防止模型自我讨好欺骗。
"""
import math
import numpy as np
from typing import Optional, List, Dict, Any, Tuple
from models.schemas import PulseTag, DriveVector
from models.embeddings import SEMANTIC_ANCHOR_CLUSTERS

POSITIVE_CLUSTERS = (3, 5, 6, 11)
NEGATIVE_CLUSTERS = (0, 1, 4, 7, 8, 9, 10)
RULE_CLUSTERS = (1, 2)


class IntrinsicPulseEvaluator:
    """不依赖大语言模型的物理内源脉冲计算引擎"""

    @staticmethod
    def compute_stimulus_valence_and_rule_signal(
        user_text: str,
        stimulus_emb: np.ndarray
    ) -> Tuple[float, float]:
        """
        从 128 维感官嵌入的前 32 维概念锚点区提取客观情感极性 v_obs ∈ [-1, 1] 与规则强度 r_sig ∈ [0, 1]
        仅统计高于 0.05 激活阈值的概念簇，保证中性语句严格返回 v_obs = 0.0。
        """
        if stimulus_emb is None or len(stimulus_emb) < 32:
            return 0.0, 0.0

        pos_energy = sum(
            float(stimulus_emb[idx * 2]) * (1.0 if stimulus_emb[idx * 2 + 1] >= 0 else -0.6)
            for idx in POSITIVE_CLUSTERS
            if float(stimulus_emb[idx * 2]) > 0.05
        )
        neg_energy = sum(
            float(stimulus_emb[idx * 2]) * (1.0 if stimulus_emb[idx * 2 + 1] >= 0 else -0.6)
            for idx in NEGATIVE_CLUSTERS
            if float(stimulus_emb[idx * 2]) > 0.05
        )
        rule_energy = sum(
            float(stimulus_emb[idx * 2])
            for idx in RULE_CLUSTERS
            if float(stimulus_emb[idx * 2]) > 0.05
        )

        raw_valence = (pos_energy - neg_energy) * 1.35
        v_obs = float(np.clip(math.tanh(raw_valence), -1.0, 1.0))
        r_sig = float(np.clip(rule_energy * 1.2, 0.0, 1.0))
        return v_obs, r_sig

    def evaluate(
        self,
        *,
        user_text: str,
        stimulus_emb: np.ndarray,
        drives: DriveVector,
        total_tension: float,
        superego_severity: float,
        gaze_level: str,
        sem_pe: float,
        exp_val: float,
        action_status: str = "none",
        trauma_flash: Optional[str] = None,
        rule_conflicts: Optional[List[str]] = None,
        requires_protection: bool = False,
        elapsed_idle_sec: float = 0.0,
        sleep_threshold_sec: float = 300.0,
        model_pulse: Optional[PulseTag] = None,
        is_model_active: bool = False
    ) -> PulseTag:
        v_obs, rule_sig = self.compute_stimulus_valence_and_rule_signal(user_text, stimulus_emb)

        # 1. 奖惩预测误差 (Reward Prediction Error)
        surprise_penalty = 0.35 * sem_pe if v_obs < -0.05 else (-0.15 * sem_pe if v_obs > 0.15 else 0.0)
        rpe = v_obs - 0.40 * exp_val - surprise_penalty

        # 2. 客观行动与环境生理回执项
        act_term = 0.0
        if action_status in ("success", "delivered", "succeeded"):
            act_term += 0.35
        elif action_status in ("failed", "blocked", "error", "timeout"):
            act_term -= 0.65
            if rpe > 0:
                rpe = -0.35

        if trauma_flash:
            act_term -= 0.30
        if elapsed_idle_sec > sleep_threshold_sec:
            act_term -= 0.20

        # 3. 计算物理内源 delta
        delta_int = float(np.clip(math.tanh(1.25 * rpe + act_term), -0.95, 0.95))

        # 4. 计算物理内源压抑标志 repress
        high_impulse = (drives.aggression > 0.50 or drives.thanatos_compulsion > 0.58)
        high_superego = (superego_severity > 0.52 or gaze_level in ("严厉规训", "苛责压制"))
        repress_int = 1 if (
            (high_impulse and high_superego)
            or requires_protection
            or (delta_int <= -0.42 and high_superego)
        ) else 0

        # 5. 计算物理内源宣泄度 catharsis
        act_bonus = 0.18 if action_status in ("success", "delivered", "succeeded") else (
            -0.35 if action_status in ("failed", "blocked", "error", "timeout") else 0.0
        )
        catharsis_int = float(np.clip(
            0.55 + 0.30 * delta_int - 0.35 * repress_int - 0.20 * drives.thanatos_nirvana + act_bonus,
            0.05, 0.95
        ))

        # 6. 计算内源律令提示 law_hint
        law_hint_int = 1 if (rule_sig >= 0.25 or bool(rule_conflicts)) else 0

        # 7. 若处于脱机模式或无模型脉冲，综合内源与受验脉冲返回
        effective_repress = 1 if (repress_int == 1 or (model_pulse and model_pulse.repress == 1 and delta_int <= 0.1)) else 0
        effective_law_hint = 1 if (law_hint_int == 1 or (model_pulse and model_pulse.law_hint == 1)) else 0

        if not is_model_active or model_pulse is None:
            return PulseTag(
                catharsis=round(catharsis_int, 2),
                delta=round(delta_int, 2),
                repress=effective_repress,
                law_hint=effective_law_hint
            )

        # 8. 联机模式下：70% 物理内源脉冲 + 30% 模型语义脉冲融合
        #    防自欺硬护栏：若行动/交付失败或发生创伤闪回，禁止模型将负向 delta 洗白为正值！
        fused_delta = 0.70 * delta_int + 0.30 * model_pulse.delta
        if action_status in ("failed", "blocked", "error", "timeout"):
            fused_delta = min(-0.40, delta_int)
        elif trauma_flash and delta_int < 0:
            fused_delta = min(fused_delta, delta_int * 0.8)

        fused_catharsis = 0.70 * catharsis_int + 0.30 * model_pulse.catharsis
        if action_status in ("failed", "blocked", "error", "timeout"):
            fused_catharsis = min(0.35, fused_catharsis)
        fused_repress = 1 if (repress_int == 1 or (model_pulse.repress == 1 and delta_int <= 0.1)) else 0
        fused_law_hint = 1 if (law_hint_int == 1 or model_pulse.law_hint == 1) else 0

        return PulseTag(
            catharsis=round(float(np.clip(fused_catharsis, 0.05, 0.95)), 2),
            delta=round(float(np.clip(fused_delta, -0.95, 0.95)), 2),
            repress=fused_repress,
            law_hint=fused_law_hint
        )
