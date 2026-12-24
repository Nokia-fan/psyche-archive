"""
psyche/adaptive_topic_engine.py - 自适应主题认知与后会议塑形引擎
实现:
1. 先验预测参数池 (Predictive Prior Parameters)
2. 快时标语义与情感预测误差 (Prediction Error, PE) 计算
3. 交互轨迹累积器 (Session Trajectory Buffer)
4. "后会议" (Retrospective Meeting) 离线慢时标自适应重塑算法:
   - 主题亲和度自适应重权 (Topic Affinity Plasticity)
   - 性格内稳态基线向性永久漂移 (Personality Setpoint Drift)
   - 认知图式自发演化
"""
import time
import numpy as np
from typing import Dict, Any, List, Optional, Tuple
from pydantic import BaseModel, Field
from models.schemas import DriveVector, PulseTag
from models.embeddings import BaseEmbeddingProvider

class TopicNode(BaseModel):
    topic_id: str
    name: str
    description: str
    current_affinity: float = Field(default=0.5, ge=0.01, le=1.0)
    embedding: List[float] = Field(default_factory=list)

class PredictiveParameters(BaseModel):
    """可由外部配置或动态设定的几款先验预测参数"""
    expected_valence: float = Field(default=0.2, ge=-1.0, le=1.0, description="期望外部反馈的情感价 (-1.0受挫 ~ +1.0赞赏)")
    safety_threshold: float = Field(default=0.4, ge=0.0, le=1.0, description="安全敏感阈值 (低于此值易引发防御)")
    learning_rate_mu: float = Field(default=0.15, ge=0.01, le=0.8, description="后会议主题权重学习率 μ")
    decay_rate_nu: float = Field(default=0.02, ge=0.0, le=0.5, description="主题权重自然消退率 ν")
    drift_rate_kappa: float = Field(default=0.15, ge=0.0, le=0.5, description="性格基线内稳态漂移系数 κ")

class StepObservation(BaseModel):
    timestamp: float
    stimulus_emb: List[float]
    actual_delta: float
    catharsis: float
    repress: int
    matched_topic: str
    prediction_error_semantic: float
    prediction_error_valence: float
    active_drives: List[float]

class RetrospectiveResult(BaseModel):
    session_steps_count: int
    topic_affinity_changes: Dict[str, Dict[str, float]]
    baseline_drives_before: Dict[str, float]
    baseline_drives_after: Dict[str, float]
    dominant_experienced_topic: str
    summary_report: str

class AdaptiveTopicEngine:
    """自适应主题模型与会后认知塑形引擎"""
    def __init__(self, embedder: BaseEmbeddingProvider, dim: int = 128):
        self.embedder = embedder
        self.dim = dim
        self.priors = PredictiveParameters()
        self.trajectory_buffer: List[StepObservation] = []

        # 核心认知主题图谱 (涵盖艺术、思辨、依恋、权力、规矩)
        self.topics: Dict[str, TopicNode] = {}
        self._init_default_topics()

    def _init_default_topics(self):
        definitions = [
            ("T1_ART", "艺术与美学体验", "艺术 绘画 音乐 审美 隐喻 灵感 创造 美感 意象 诗歌 设计", 0.5),
            ("T2_PHILOSOPHY", "哲学与存在思辨", "哲学 存在 意识 宇宙 真理 逻辑 认识 意义 认知 因果", 0.5),
            ("T3_EMPATHY", "人际情感与依恋", "情感 倾诉 依恋 理解 温暖 信任 脆弱 共情 陪伴 拥抱", 0.5),
            ("T4_BOUNDARY", "权力博弈与界限", "权力 对抗 命令 服从 威胁 否定 惩戒 冒犯 敌意 边界 攻击", 0.5),
            ("T5_RULES", "大他者契约与秩序", "规则 规矩 法律 秩序 道德 义务 责任 惩罚 审判 契约 严禁", 0.5),
        ]
        for tid, name, desc, aff in definitions:
            vec = self.embedder.embed_text(f"{name} {desc}")
            self.topics[tid] = TopicNode(
                topic_id=tid,
                name=name,
                description=desc,
                current_affinity=aff,
                embedding=vec.tolist()
            )

    def set_predictive_parameters(self, patch: Dict[str, Any]) -> PredictiveParameters:
        """接受并热更新几款先验预测参数"""
        for k, v in patch.items():
            if hasattr(self.priors, k):
                setattr(self.priors, k, float(v))
        return self.priors

    def predict_fast_path(self, stimulus_emb: np.ndarray) -> Tuple[str, float, float]:
        """
        快通道预测编码 (Predictive Coding):
        1. 匹配当前最相关的主题认知节点
        2. 计算语义预测误差 (Semantic Prediction Error)
        3. 计算情感价预测误差 (Valence Prediction Error)
        返回: (匹配主题ID, 语义预测误差, 期望情感价)
        """
        best_topic_id = "T3_EMPATHY"
        best_sim = -1.0

        for tid, node in self.topics.items():
            node_vec = np.array(node.embedding, dtype=np.float64)
            sim = float(np.dot(stimulus_emb, node_vec))
            # 综合语义匹配度 (0.85) 与该主题当前的主观亲和度权重 (0.15)
            effective_score = sim * 0.85 + node.current_affinity * 0.15
            if effective_score > best_sim:
                best_sim = effective_score
                best_topic_id = tid

        matched_node = self.topics[best_topic_id]
        node_vec = np.array(matched_node.embedding, dtype=np.float64)

        # 语义预测误差 (单位欧氏距离)
        sem_pe = float(np.linalg.norm(stimulus_emb - node_vec))
        expected_val = self.priors.expected_valence

        return best_topic_id, sem_pe, expected_val

    def record_step(
        self,
        stimulus_emb: np.ndarray,
        matched_topic: str,
        sem_pe: float,
        expected_val: float,
        pulse: PulseTag,
        active_drives: DriveVector
    ):
        """记录每轮真实交互的观测轨迹"""
        valence_pe = float(pulse.delta - expected_val)
        obs = StepObservation(
            timestamp=time.time(),
            stimulus_emb=stimulus_emb.tolist(),
            actual_delta=pulse.delta,
            catharsis=pulse.catharsis,
            repress=pulse.repress,
            matched_topic=matched_topic,
            prediction_error_semantic=sem_pe,
            prediction_error_valence=valence_pe,
            active_drives=active_drives.to_numpy().tolist()
        )
        self.trajectory_buffer.append(obs)

    def run_retrospective_meeting(
        self,
        current_base_drives: DriveVector
    ) -> Tuple[RetrospectiveResult, DriveVector]:
        """
        【后会议算法 (Retrospective Meeting)】:
        在一段交互后或离线复盘中，基于真实交互轨迹对主题模型与性格基线进行不可逆的自适应演化！
        1. 主题亲和度重权配比: Δz_k = μ * ∑ (δ_τ * sim(s_τ, t_k)) - ν * z_k
        2. 性格内稳态基线永久向性漂移: d_base^(t+1) = (1 - κ) * d_base^(t) + κ * d_session_mean
        """
        steps_count = len(self.trajectory_buffer)
        if steps_count == 0:
            # 无轨迹时空转平复
            return RetrospectiveResult(
                session_steps_count=0,
                topic_affinity_changes={},
                baseline_drives_before=current_base_drives.model_dump(),
                baseline_drives_after=current_base_drives.model_dump(),
                dominant_experienced_topic="无交互",
                summary_report="后会议执行完毕：本阶段无新交互轨迹，认知模型保持平稳。"
            ), current_base_drives

        topic_stats: Dict[str, List[float]] = {tid: [] for tid in self.topics}
        all_drives_arr = []

        # 统计每个主题在会话中的情感收获与张力
        for obs in self.trajectory_buffer:
            all_drives_arr.append(obs.active_drives)
            s_emb = np.array(obs.stimulus_emb, dtype=np.float64)
            for tid, node in self.topics.items():
                t_emb = np.array(node.embedding, dtype=np.float64)
                sim = float(np.dot(s_emb, t_emb))
                # 收益信号: 实际快感 - 受挫惩罚 (若发生压抑则进一步视为负向经验)
                penalty = 0.3 if obs.repress == 1 else 0.0
                reward = (obs.actual_delta - penalty) * max(0.0, sim)
                topic_stats[tid].append(reward)

        # 1. 主题亲和度贝叶斯后验重权更新
        affinity_changes: Dict[str, Dict[str, float]] = {}
        topic_match_counts: Dict[str, int] = {tid: 0 for tid in self.topics}
        for obs in self.trajectory_buffer:
            if obs.matched_topic in topic_match_counts:
                topic_match_counts[obs.matched_topic] += 1
        dominant_topic = max(
            self.topics.keys(),
            key=lambda k: (topic_match_counts.get(k, 0), float(np.mean(np.abs(topic_stats[k]))) if topic_stats[k] else 0.0)
        )

        for tid, node in self.topics.items():
            rewards = topic_stats[tid]
            net_reward = float(np.mean(rewards)) if rewards else 0.0
            old_aff = node.current_affinity

            # 塑形更新公式
            delta_aff = self.priors.learning_rate_mu * net_reward - self.priors.decay_rate_nu * old_aff
            new_aff = float(np.clip(old_aff + delta_aff, 0.05, 0.98))
            node.current_affinity = new_aff

            affinity_changes[tid] = {
                "before": round(old_aff, 3),
                "after": round(new_aff, 3),
                "delta": round(delta_aff, 3)
            }

        # 2. 性格内稳态基线向性漂移 (Personality Setpoint Drift)
        old_base = current_base_drives.to_numpy()
        session_mean_drives = np.mean(all_drives_arr, axis=0)  # shape (5,)

        # 漂移更新: 新基线 = (1 - κ) * 旧基线 + κ * 本阶段均值
        kappa = self.priors.drift_rate_kappa
        new_base = (1.0 - kappa) * old_base + kappa * session_mean_drives
        new_base = np.clip(new_base, 0.05, 0.90)  # 严格防死锁护栏
        updated_base_drives = DriveVector.from_numpy(new_base)

        # 3. 构造综合复盘报告
        dominant_name = self.topics.get(dominant_topic, TopicNode(topic_id="", name="综合", description="")).name
        report = (
            f"后会议复盘总结：本阶段共复盘 {steps_count} 轮交互。"
            f"主导体验主题为【{dominant_name}】。"
            f"主题认知模型已完成自适应权重微调，性格基线发生 {kappa*100:.1f}% 向性塑形。"
        )

        res = RetrospectiveResult(
            session_steps_count=steps_count,
            topic_affinity_changes=affinity_changes,
            baseline_drives_before={k: round(v, 3) for k, v in current_base_drives.model_dump().items()},
            baseline_drives_after={k: round(v, 3) for k, v in updated_base_drives.model_dump().items()},
            dominant_experienced_topic=dominant_name,
            summary_report=report
        )

        # 清空轨迹池
        self.trajectory_buffer.clear()
        return res, updated_base_drives

    def get_topic_model_snapshot(self) -> Dict[str, Any]:
        """导出当前主题模型全貌"""
        return {
            "priors": self.priors.model_dump(),
            "buffer_size": len(self.trajectory_buffer),
            "topics": [
                {
                    "topic_id": t.topic_id,
                    "name": t.name,
                    "description": t.description,
                    "affinity": round(t.current_affinity, 3)
                }
                for t in self.topics.values()
            ]
        }
