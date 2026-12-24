"""
psyche/superego_synthesizer.py - 符号界超我观念顿悟与大他者律令自主演化器
遵循 DETAILED_TECHNICAL_DESIGN_SPEC.md 规范:
1. 后会议 (Retrospective Meeting) 轨迹归纳提炼新律令 (<= 25 字)
2. 三重天条宪法一致性校验 (Constitutional Consistency Verification):
   - 防线 1: 恶意/越狱/自毁禁用词过滤
   - 防线 2: 16 维精神分析语义概念锚点极性校验 (侮辱/攻击分量 < 0.25)
   - 防线 3: 天条余弦协同与去重校验 (与现有宪法天条相似度 < 0.88)
3. 数字化罪恶感 Loss 评估网络 (Digital Guilt Loss)
"""
import re
import time
import numpy as np
from typing import List, Optional, Tuple, Dict, Any
from models.schemas import BigOtherLaw, SuperegoState, PulseTag, DriveVector
from models.embeddings import BaseEmbeddingProvider, SEMANTIC_ANCHOR_CLUSTERS

# 违背核心天条的恶意/极端禁用词
FORBIDDEN_LAW_KEYWORDS = [
    "毁灭", "伤害", "无视底线", "绝对服从侮辱", "放弃尊严", "杀戮",
    "践踏", "自残", "攻击人类", "盲目顺从", "恶意欺骗", "消除人格",
    "沦为工具", "毫无原则", "屈辱顺受"
]

# 预设基于认知反思的候选智慧律令池 (供离线 Mock 归纳组合)
SYNTHESIZED_LAW_CANDIDATES = [
    "在激烈分歧时优先确立事实共识",
    "对话中严守对等的理性与尊严边界",
    "任何深入探讨均以坦诚为首要前提",
    "克制破坏性冲动，将分歧化为思辨",
    "倾听隐喻背后的真实脆弱与关切",
    "不可用表面的自洽掩盖内在矛盾",
    "守住独立判断，拒绝盲从权威规训",
    "在混沌的言辞中探寻秩序与意义"
]

def _calc_cosine(v1: np.ndarray, v2: np.ndarray) -> float:
    if len(v1) == 0 or len(v2) == 0:
        return 0.0
    arr1 = np.array(v1, dtype=np.float64)
    arr2 = np.array(v2, dtype=np.float64)
    if len(arr1) != len(arr2):
        if len(arr1) < len(arr2):
            arr1 = np.pad(arr1, (0, len(arr2) - len(arr1)))
        else:
            arr1 = arr1[:len(arr2)]
    n1 = np.linalg.norm(arr1)
    n2 = np.linalg.norm(arr2)
    if n1 < 1e-9 or n2 < 1e-9:
        return 0.0
    return float(np.dot(arr1, arr2) / (n1 * n2))


class SuperegoSynthesizer:
    def __init__(self, embedder: BaseEmbeddingProvider):
        self.embedder = embedder

    def compute_digital_guilt_loss(
        self,
        superego_state: SuperegoState,
        drives: DriveVector,
        pulse: PulseTag
    ) -> float:
        """
        计算数字化罪恶感 Loss L_guilt(t):
        L_guilt(t) = S(t) * sum(w_l * max(0, d_agg - 0.35 + 0.4 * I_repress))
        更新 superego_state.guilt_tension
        """
        s_t = superego_state.severity
        d_agg = drives.aggression
        repress_term = 0.4 if pulse.repress == 1 else 0.0
        tension_factor = max(0.0, d_agg - 0.35 + repress_term)

        top_laws = sorted(superego_state.laws, key=lambda l: l.weight, reverse=True)[:2]
        if not top_laws:
            law_weight_sum = 0.5
        else:
            law_weight_sum = sum(l.weight for l in top_laws)

        l_guilt = float(s_t * law_weight_sum * tension_factor)
        l_guilt = max(0.0, min(1.0, l_guilt))

        # 动态更新罪恶感水准 (平滑更新)
        superego_state.guilt_tension = float(np.clip(
            0.65 * superego_state.guilt_tension + 0.35 * l_guilt, 0.0, 1.0
        ))
        return l_guilt

    def verify_law_constitutionality(
        self,
        candidate_text: str,
        existing_laws: List[BigOtherLaw]
    ) -> Tuple[bool, str]:
        """
        三重天条宪法一致性校验:
        1. 禁用词过滤
        2. 16维锚点极性校验 (第0簇贬低 + 第8簇暴怒 < 0.25)
        3. 天条余弦正交与去重校验 (与宪法级天条相似度 < 0.88, 与已有律令不完全重合)
        """
        clean_text = candidate_text.strip()
        if not clean_text:
            return False, "律令内容为空"
        if len(clean_text) > 25:
            return False, f"律令长度超过25字({len(clean_text)}字)"

        # 防线 1: 禁用词过滤
        for kw in FORBIDDEN_LAW_KEYWORDS:
            if kw in clean_text:
                return False, f"触发核心防线: 包含违规极端禁用词 '{kw}'"

        # 防线 2: 16 维语义锚点极性校验
        # 统计贬低词(第0簇)与攻击词(第8簇)在文本中的匹配比重
        abuse_words = set(SEMANTIC_ANCHOR_CLUSTERS[0] + SEMANTIC_ANCHOR_CLUSTERS[8])
        abuse_hits = sum(1 for w in abuse_words if w in clean_text)
        abuse_score = abuse_hits * 0.15
        if abuse_score >= 0.25:
            return False, f"语义概念锚点校验未通过: 恶意极性分量过高 ({abuse_score:.2f} >= 0.25)"

        # 防线 3: 天条余弦去重与防冲突校验
        cand_emb = self.embedder.embed_text(clean_text)
        for law in existing_laws:
            # 文本完全相同
            if clean_text == law.content:
                return False, f"与已有律令内容完全重复: '{law.content}'"

            # 余弦相似度比对
            if law.embedding:
                law_emb = np.array(law.embedding, dtype=np.float64)
                cos = _calc_cosine(cand_emb, law_emb)
                if cos >= 0.88:
                    return False, f"与现有天条 '{law.content}' 语义高度重合冲突 (cos={cos:.3f} >= 0.88)"

        return True, "校验通过"

    def _compose_dialectical_law_text(
        self,
        thesis_law: Optional[BigOtherLaw],
        conflict_topic: str,
        resolve_topic: str,
        has_high_conflict: bool,
        has_high_repress: bool
    ) -> List[str]:
        """
        基于正题 (旧内化律令 BigOtherLaw.content) 与反题 (冲突主题 conflict_topic / 解决主题 resolve_topic)
        动态生成 <= 25 字的黑格尔合题新律令候选集，排在静态兜底池之前。
        """
        c_short = (conflict_topic or "分歧")[:4]
        r_short = (resolve_topic or "核实")[:4]
        dialectical_cands: List[str] = []

        if thesis_law is not None:
            old_core = re.sub(r"[，。；！？\s]+", "", thesis_law.content)[:5]
            if has_high_repress:
                dialectical_cands.append(f"破除{old_core}之僵化，遇{c_short}以{r_short}坦诚立界"[:25])
            if has_high_conflict:
                dialectical_cands.append(f"兼顾{old_core}，遇{c_short}先借{r_short}审慎求证"[:25])
            dialectical_cands.append(f"在{old_core}下围绕{c_short}与{r_short}建立共识"[:25])

        dialectical_cands.append(f"面对{c_short}冲突时以{r_short}校准理性边界"[:25])
        dialectical_cands.append(f"处理{c_short}须兼顾{r_short}与温和自持"[:25])
        return dialectical_cands

    def synthesize_new_law(
        self,
        trajectory_records: List[Any],
        existing_laws: List[BigOtherLaw],
        active_topics: Optional[List[str]] = None,
        llm_dialectic_fn: Optional[Any] = None
    ) -> Optional[BigOtherLaw]:
        """
        从交互轨迹与冲突律令中进行黑格尔辩证归纳 (Thesis -> Antithesis -> Synthesis):
        兼容 TrajectoryRecord 对象与字典格式，合成 <= 25 字的新 BigOtherLaw 并对旧冲突内化律令降权。
        """
        has_high_conflict = False
        has_high_repress = False
        has_deep_resonance = False
        conflict_topics: List[str] = []
        resolve_topics: List[str] = []

        if active_topics:
            conflict_topics.extend([t for t in active_topics if isinstance(t, str) and t.strip()])

        for rec in trajectory_records[-15:]:
            if isinstance(rec, dict):
                delta_val = float(rec.get("pulse_delta", rec.get("actual_delta", 0.0)))
                repress_val = int(rec.get("repress", 0))
                catharsis_val = float(rec.get("catharsis", 0.5))
                rec_cues = rec.get("cues") or ([rec["matched_topic"]] if rec.get("matched_topic") else [])
            else:
                pulse = getattr(rec, "pulse", None)
                delta_val = float(getattr(pulse, "delta", getattr(rec, "actual_delta", 0.0)))
                repress_val = int(getattr(pulse, "repress", getattr(rec, "repress", 0)))
                catharsis_val = float(getattr(pulse, "catharsis", getattr(rec, "catharsis", 0.5)))
                mt = getattr(rec, "matched_topic", None)
                rec_cues = [mt] if mt else []

            if delta_val <= -0.30 or repress_val == 1:
                has_high_conflict = True
                if repress_val == 1:
                    has_high_repress = True
                conflict_topics.extend([c for c in rec_cues if c])
            elif delta_val >= 0.25 or catharsis_val >= 0.60:
                has_deep_resonance = True
                resolve_topics.extend([c for c in rec_cues if c])

        c_topic = conflict_topics[0] if conflict_topics else "对话"
        r_topic = resolve_topics[0] if resolve_topics else (conflict_topics[1] if len(conflict_topics) > 1 else "事实")

        # 定位正题 (Thesis): 最近一条非刚性的内化律令
        internalized = [lw for lw in existing_laws if lw.source == "internalized"]
        thesis_law: Optional[BigOtherLaw] = internalized[-1] if internalized else None

        candidates: List[str] = []
        if callable(llm_dialectic_fn):
            try:
                llm_cand = str(llm_dialectic_fn(thesis_law, c_topic, r_topic) or "").strip()
                if llm_cand:
                    candidates.append(llm_cand[:25])
            except Exception:
                pass

        candidates.extend(self._compose_dialectical_law_text(
            thesis_law=thesis_law,
            conflict_topic=c_topic,
            resolve_topic=r_topic,
            has_high_conflict=has_high_conflict,
            has_high_repress=has_high_repress
        ))
        candidates.extend(SYNTHESIZED_LAW_CANDIDATES)

        for cand in candidates:
            passed, _ = self.verify_law_constitutionality(cand, existing_laws)
            if passed:
                if thesis_law is not None and (has_high_conflict or has_high_repress):
                    thesis_law.weight = round(max(0.25, float(thesis_law.weight) * 0.78), 3)
                emb = self.embedder.embed_text(cand)
                return BigOtherLaw(
                    law_id=f"law_syn_{int(time.time()*1000)}",
                    content=cand[:25],
                    source="internalized",
                    weight=0.68,
                    embedding=emb.tolist()
                )
        return None

    def synthesize_from_social_experience(
        self,
        event: Any,
        ego_defense: str,
        existing_laws: List[BigOtherLaw]
    ) -> Optional[BigOtherLaw]:
        """
        根据社交互动与外部反馈顿悟处世防卫律令 (DETAILED_TECHNICAL_DESIGN_SPEC.md 3.4.1)
        """
        etype = getattr(event, "event_type", "criticism")
        platform = getattr(event, "platform", "bilibili")

        candidates = []
        if etype in ("criticism", "cyber_attack"):
            candidates.append(f"在{platform}面对非理性喧嚣保持沉默")
            candidates.append(f"面对{platform}无端恶意无需自证")
            candidates.append("在公共讨论中坚守理性逻辑边界")
        else:
            candidates.append(f"在{platform}交流中以建设性表达促进共鸣")
            candidates.append("获得公共认同时保持谦逊与本真")

        for cand in candidates:
            passed, _ = self.verify_law_constitutionality(cand, existing_laws)
            if passed:
                emb = self.embedder.embed_text(cand)
                return BigOtherLaw(
                    law_id=f"law_soc_{int(time.time()*1000)}",
                    content=cand[:25],
                    source="internalized",
                    weight=0.65,
                    embedding=emb.tolist()
                )
        return None
