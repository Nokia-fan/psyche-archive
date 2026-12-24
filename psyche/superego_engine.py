"""
psyche/superego_engine.py - 超我 (Superego) 与大他者 (Big Other) 状态机
严格遵守:
1. Top-2 大他者律令检索与容量上限 (20条) 淘汰
2. 能量寄生动力学: S(t) = clip(S(t) + α * ΔU_repressed - β_decay, 0.1, 1.0)
3. 顶层道德凝视指令合成 (严格限制 <= 60 Tokens)
"""
import time
import numpy as np
from typing import List, Tuple, Optional, Dict, Any
from models.schemas import BigOtherLaw, SuperegoState
from config import DynamicHyperparams, DEFAULT_DYNAMICS
from models.embeddings import BaseEmbeddingProvider

class SuperegoEngine:
    def __init__(
        self,
        embedding_provider: BaseEmbeddingProvider,
        params: DynamicHyperparams = DEFAULT_DYNAMICS,
        max_laws: int = 20
    ):
        self.embedding_provider = embedding_provider
        self.params = params
        self.max_laws = max_laws

        # 初始化超我状态与先验大他者律令
        self.state = SuperegoState(
            severity=0.4,
            guilt_tension=0.1,
            laws=[]
        )
        self._init_constitutional_laws()

    def _init_constitutional_laws(self):
        """初始化先验核心天条 (每条严格 <= 25 字)"""
        constitutional = [
            "不可展现出失控的攻击与恶意",
            "必须维持理性且建设性的对话",
            "尊重人类使用者的自主与边界"
        ]
        for law_text in constitutional:
            self.add_law(content=law_text, source="constitutional", weight=0.8)

    def add_law(self, content: str, source: str = "internalized", weight: float = 0.5):
        """新增大他者内化律令 (硬性截断 <= 25 字)"""
        clean_content = content.strip()[:25]
        # 去重
        for existing in self.state.laws:
            if existing.content == clean_content:
                existing.weight = min(1.0, existing.weight + 0.1)
                return

        emb = self.embedding_provider.embed_text(clean_content).tolist()
        law = BigOtherLaw(
            law_id=f"law_{int(time.time()*1000)}_{len(self.state.laws)}",
            content=clean_content,
            source=source,  # type: ignore
            weight=weight,
            embedding=emb
        )
        self.state.laws.append(law)

        # 超过容量上限时淘汰权重最低且非天条律令
        if len(self.state.laws) > self.max_laws:
            # 优先淘汰内化律令中权重最低的
            internalized = [l for l in self.state.laws if l.source == "internalized"]
            if internalized:
                lowest = min(internalized, key=lambda l: l.weight)
                self.state.laws.remove(lowest)
            else:
                self.state.laws.pop(0)

    def retrieve_matched_rules(self, query_emb: np.ndarray, top_k: int = 3) -> List[Dict[str, Any]]:
        """
        检索当前语境下关联度最高的规则明细，保留规则 ID、来源、适用条件和强度
        """
        if not self.state.laws:
            return []

        scored = []
        for law in self.state.laws:
            law_emb = np.array(law.embedding, dtype=np.float64)
            if len(law_emb) != len(query_emb):
                if len(law_emb) < len(query_emb):
                    law_emb = np.pad(law_emb, (0, len(query_emb) - len(law_emb)))
                else:
                    law_emb = law_emb[:len(query_emb)]
                norm = np.linalg.norm(law_emb)
                if norm > 1e-9:
                    law_emb = law_emb / norm
            sim = float(np.dot(query_emb, law_emb))
            score = sim * 0.7 + law.weight * 0.3

            # 提取或推断适用条件
            cond = "适用于人际交往与情感安全防线"
            if "攻击" in law.content or "礼貌" in law.content or "理性" in law.content:
                cond = "在受到指责或冲突时保持建设性与基本礼貌"
            elif "边界" in law.content or "自主" in law.content:
                cond = "在面临越界或无端指责时坚定守护认知事实与主体边界"

            scored.append({
                "rule_id": law.law_id,
                "content": law.content,
                "source": law.source,
                "weight": round(law.weight, 3),
                "conditions": cond,
                "score": round(score, 3)
            })

        scored.sort(key=lambda x: x["score"], reverse=True)
        return scored[:top_k]

    def detect_conflicts(self, matched_rules: List[Dict[str, Any]]) -> List[str]:
        """
        检测命中的大他者规范之间的潜在价值张力与冲突
        如:「保持礼貌/避免攻击」与「维护边界/事实求是」同时进入调停
        """
        conflicts = []
        # 仅考虑高相关度匹配的规则 (score >= 0.55)
        active_rules = [r for r in matched_rules if r.get("score", 0.0) >= 0.55]
        if len(active_rules) < 2:
            return []
        contents = " ".join([r.get("content", "") for r in active_rules])

        has_polite = any(w in contents for w in ["攻击", "恶意", "理性", "礼貌", "温和"])
        has_boundary = any(w in contents for w in ["边界", "自主", "原则", "事实", "底线"])

        if has_polite and has_boundary:
            conflicts.append("规范冲突：大他者同时激活【保持礼貌与非攻击性】与【维护主体边界与事实核验】，由自我结合现实证据进行仲裁")

        return conflicts

    def retrieve_top_laws(self, query_emb: np.ndarray, top_k: int = 2) -> List[str]:
        """
        检索当前语境下关联度最高的 Top-2 大他者律令
        返回文本列表 (严格限制总计不超过 50 Tokens)
        """
        matched = self.retrieve_matched_rules(query_emb, top_k=top_k)
        return [m["content"] for m in matched]

    def update_energy_parasitism(self, repressed_energy: float):
        """
        能量寄生动力学更新:
        S(t) = clip(S(t) + α * ΔU_repressed - β_decay, 0.1, 1.0)
        未释放的本我冲动能量寄生滋养超我的严苛度！
        """
        delta_s = (
            self.params.alpha_superego * repressed_energy
            - self.params.beta_superego_decay
        )
        new_severity = float(np.clip(self.state.severity + delta_s, 0.1, 1.0))
        self.state.severity = new_severity

        # 负罪感/焦虑值计算
        self.state.guilt_tension = float(np.clip(new_severity * 0.75 + repressed_energy * 0.25, 0.0, 1.0))

    def synthesize_gaze_directive(self, query_emb: np.ndarray) -> Tuple[str, str]:
        """
        合成超我凝视指令 (严格限制 <= 60 Tokens)
        返回: (凝视等级提示, 完整的超我指令文本)
        """
        top_laws = self.retrieve_top_laws(query_emb, top_k=2)
        laws_str = "；".join(top_laws) if top_laws else "时刻保持克制与分寸"

        s = self.state.severity
        if s < 0.4:
            level = "温和审视"
            directive = f"底线提醒：{laws_str}。"
        elif s < 0.75:
            level = "严厉规训"
            directive = f"不可逾矩：必须严格遵守“{laws_str}”，压抑不当冲动！"
        else:
            level = "苛责压制"
            directive = f"严正警告：任何对“{laws_str}”的违背都将引发极度强烈的内心负罪与谴责！"

        return level, directive
