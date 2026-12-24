"""
psyche/jouissance_breaker.py - 实在界生理张力与享乐物理熔断器 (JouissanceBreaker)
遵循 PRE_IMPLEMENTATION_PLAN.md 与 DETAILED_TECHNICAL_DESIGN_SPEC.md 规范:
1. 实在界硬核监测:
   - C1 (张力超载): U(t) >= 0.92 或 (d_agg >= 0.90 且 S(t) >= 0.88)
   - C2 (享乐死循环): J_loop >= 0.82 (结合 thanatos_compulsion, 连续受挫压抑率与独白 2-gram Jaccard 自环重复度)
   - C3 (Token 异动): Token 异动倍率 >= 1.45 且 U(t) >= 0.80
2. 四态状态机: NORMAL -> WARNING -> TRIPPED_BREAKER -> REFRACTORY_RECOVERY
3. 熔断生效动作 (1轮内当轮生效):
   - 一票否决切断 LLM 符号链 (0 Token 消耗)
   - 实在界躯体强制泄压与状态回滚 (U <- 0.45, d_nirv <- 0.85, d_comp <- 0.30, d_agg <- 0.35)
   - 压入不可符号化创伤印记 (Q=0.90)
   - 输出实在界解离熔断退行言语
   - 进入 2 轮不应期 (temperature=0.35, max_tokens=110)
"""
import time
import numpy as np
from typing import List, Optional, Tuple, Dict, Any
from models.schemas import (
    BreakerStateEnum,
    JouissanceBreakerSnapshot,
    EgoOutput,
    PulseTag,
    DriveVector,
    MemoryTrace
)
from config import DynamicHyperparams, DEFAULT_DYNAMICS

def _calc_2gram_jaccard(text1: str, text2: str) -> float:
    """计算两个文本的字符 2-gram Jaccard 相似度"""
    if not text1 or not text2:
        return 0.0
    t1 = text1.strip()
    t2 = text2.strip()
    if len(t1) < 2 or len(t2) < 2:
        return 1.0 if t1 == t2 and t1 else 0.0
    grams1 = set(t1[i:i+2] for i in range(len(t1) - 1))
    grams2 = set(t2[i:i+2] for i in range(len(t2) - 1))
    union = grams1 | grams2
    if not union:
        return 0.0
    intersection = grams1 & grams2
    return len(intersection) / len(union)


class JouissanceBreaker:
    def __init__(self, params: DynamicHyperparams = DEFAULT_DYNAMICS):
        self.params = params
        self.state: BreakerStateEnum = BreakerStateEnum.NORMAL
        self.trip_count: int = 0
        self.last_trip_reason: Optional[str] = None
        self.cooldown_rounds_remaining: int = 0

        # 最近历史滑动窗口 (W=3)
        self.pulse_history: List[PulseTag] = []
        self.monologue_history: List[str] = []
        self.token_history: List[int] = []

    def record_step(self, pulse: PulseTag, monologue: str, tokens_used: int = 0):
        """记录每轮交互历史并更新窗口"""
        self.pulse_history.append(pulse)
        if len(self.pulse_history) > 3:
            self.pulse_history.pop(0)

        self.monologue_history.append(monologue)
        if len(self.monologue_history) > 3:
            self.monologue_history.pop(0)

        self.token_history.append(tokens_used)
        if len(self.token_history) > 3:
            self.token_history.pop(0)

    def compute_jouissance_loop_index(self, d_comp: float) -> Tuple[float, float, float]:
        """
        计算受虐/自恋狂热死循环指数 J_loop:
        J_loop = 0.40 * d_comp + 0.30 * I_masochism + 0.30 * Sim_ngram
        返回: (j_loop, i_masochism, sim_ngram)
        """
        w = max(1, len(self.pulse_history))
        # 连续受挫压抑率 (delta < -0.35 且 repress == 1)
        masochism_hits = sum(
            1 for p in self.pulse_history
            if p.delta < -0.35 and p.repress == 1
        )
        i_masochism = masochism_hits / w

        # 最近两轮独白 2-gram Jaccard 重合度
        sim_ngram = 0.0
        if len(self.monologue_history) >= 2:
            sim_ngram = _calc_2gram_jaccard(
                self.monologue_history[-1],
                self.monologue_history[-2]
            )

        j_loop = float(0.40 * d_comp + 0.30 * i_masochism + 0.30 * sim_ngram)
        j_loop = max(0.0, min(1.0, j_loop))
        return j_loop, i_masochism, sim_ngram

    def evaluate_pre_step(
        self,
        total_tension: float,
        drives: DriveVector,
        severity: float,
        last_tokens: int = 0
    ) -> Tuple[bool, Optional[EgoOutput], Optional[str]]:
        """
        在 Phase 1 末尾 (调用 LLM 之前) 进行一票否决物理判定:
        若满足 C1 或 C2 或 C3:
        立即触发 TRIPPED_BREAKER，跳过 LLM，返回熔断退行输出
        """
        # 如果当前正处于不应期，递减冷却轮次
        if self.state == BreakerStateEnum.REFRACTORY_RECOVERY:
            if self.cooldown_rounds_remaining > 0:
                self.cooldown_rounds_remaining -= 1
            if self.cooldown_rounds_remaining <= 0 and total_tension < 0.70:
                self.state = BreakerStateEnum.NORMAL

        d_agg = drives.aggression
        d_comp = drives.thanatos_compulsion

        j_loop, i_masochism, sim_ngram = self.compute_jouissance_loop_index(d_comp)
        token_ratio = (last_tokens / 450.0) if last_tokens > 0 else 1.0

        # 检查判定条件
        c1 = (total_tension >= self.params.theta_jouissance) or (d_agg >= 0.90 and severity >= 0.88)
        c2 = (j_loop >= self.params.theta_loop_index)
        c3 = (token_ratio >= 1.45 and total_tension >= 0.80)

        if c1 or c2 or c3:
            # 立即触发熔断
            self.state = BreakerStateEnum.TRIPPED_SOMA_BREAKER
            self.trip_count += 1
            reasons = []
            if total_tension >= self.params.theta_jouissance:
                reasons.append(f"全局张力过载突破极限(U={total_tension:.3f}>={self.params.theta_jouissance})")
            elif d_agg >= 0.90 and severity >= 0.88:
                reasons.append(f"攻击冲动与超我苛责极端共振(agg={d_agg:.3f}>=0.90 & sev={severity:.3f}>=0.88)")
            if c2:
                reasons.append(f"受虐/自恋狂热死循环(J_loop={j_loop:.3f}>={self.params.theta_loop_index})")
            if c3:
                reasons.append(f"算力Token异动狂澜(ratio={token_ratio:.2f})")
            reason_str = " & ".join(reasons)
            self.last_trip_reason = reason_str

            # 构造硬熔断退行输出 (0 LLM Token)
            tripped_output = EgoOutput(
                monologue=f"[实在界硬熔断] 生理张力突破极限 (U={total_tension:.2f})，符号逻辑链条被躯体防线强行切断，意识进入短暂解离空白。",
                speech="……（呼吸骤然急促后陷入长久的失语，眼神从激烈的交锋中强制抽离，生理防线已拒绝继续推演这个话题）",
                pulse=PulseTag(catharsis=0.90, delta=-0.80, repress=1, law_hint=0),
                defense_mechanism="实在界解离熔断",
                raw_text="[TRIPPED_BREAKER]",
                prompt_tokens=0,
                completion_tokens=0
            )

            # 熔断后自动设置进入 2 轮不应期
            self.state = BreakerStateEnum.REFRACTORY_RECOVERY
            self.cooldown_rounds_remaining = 2

            return True, tripped_output, reason_str

        # 预警态迁移
        if (0.85 <= total_tension < self.params.theta_jouissance) or (j_loop >= 0.68):
            self.state = BreakerStateEnum.WARNING
        elif self.state == BreakerStateEnum.WARNING and total_tension < 0.80 and j_loop < 0.55:
            self.state = BreakerStateEnum.NORMAL

        return False, None, None

    def execute_somatic_rollback(
        self,
        id_engine: Any,
        vault: Any
    ):
        """
        触发熔断后的实在界躯体强制泄压与状态回滚:
        1. 驱力重置: d_nirv <- 0.85, d_comp <- 0.30, d_agg <- 0.35, U(t) <- 0.45
        2. 压入不可符号化创伤印记 (Q=0.90) 到 repressed_memories
        """
        d_arr = id_engine.state.drives.to_numpy()
        d_arr[2] = 0.35  # aggression
        d_arr[3] = 0.30  # thanatos_compulsion
        d_arr[4] = 0.85  # thanatos_nirvana
        id_engine.state.drives = type(id_engine.state.drives).from_numpy(d_arr)
        id_engine.state.total_tension = 0.45

        # 压入创伤印记
        trauma_summary = "[实在界创伤印记] 语言链过载崩解后的生理空白"
        vault.add_repressed_memory(
            trauma_summary=trauma_summary,
            charge=0.90,
            associated_drive="aggression",
            embedding=np.zeros(vault.params.embedding_dim, dtype=np.float64)
        )

    def apply_refractory_params_if_needed(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """若处于不应期恢复态，强制压低温度与 Token 长度"""
        if self.state == BreakerStateEnum.REFRACTORY_RECOVERY:
            params["temperature"] = 0.35
            params["max_tokens"] = 110
        return params

    def is_tripped(self) -> bool:
        """检查当前是否处于熔断或不应期保护态"""
        return self.state in (
            BreakerStateEnum.TRIPPED_BREAKER,
            BreakerStateEnum.TRIPPED_SOMA_BREAKER,
            BreakerStateEnum.REFRACTORY_RECOVERY
        )

    @property
    def snapshot(self) -> JouissanceBreakerSnapshot:
        """属性快照别名"""
        return self.get_snapshot()

    def get_snapshot(self, d_comp: float = 0.1) -> JouissanceBreakerSnapshot:
        """获取当前熔断器快照诊断"""
        j_loop, _, sim_ngram = self.compute_jouissance_loop_index(d_comp)
        token_ratio = (self.token_history[-1] / 450.0) if self.token_history else 1.0
        return JouissanceBreakerSnapshot(
            state=self.state,
            jouissance_loop_index=round(j_loop, 3),
            token_anomaly_ratio=round(token_ratio, 2),
            self_similarity_score=round(sim_ngram, 3),
            trip_count=self.trip_count,
            last_trip_reason=self.last_trip_reason,
            cooldown_rounds_remaining=self.cooldown_rounds_remaining
        )
