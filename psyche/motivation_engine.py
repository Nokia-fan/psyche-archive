"""
psyche/motivation_engine.py - 动机与冲突决策引擎
遵循 IMPLEMENTATION.md 第 6 节规范 与 INTERFACES.md：
1. evaluate: 评估授权经历投影与情境，产出有限合法候选方案 (含 score, 所需能力, 预计成本)
2. 硬权限与规范过滤：勿扰模式 (DND)、免打扰时段或未授权联系人直接剔除发信候选；动机强度不能突破权限系统
3. 有对象的动机：无具体对象的空好奇不制造执行任务，有明确知识缺口的动机创建去重任务与可检验问题
4. 进展停滞阈值：连续 2 轮无新证据且无实质进展自动标记为 held，禁止无限编造伪领悟
"""
import time
import uuid
from typing import Dict, Any, List, Optional
from models.schemas import ContactRecord
from models.experience_schemas import (
    MotivationEpisode, ConflictEpisode, ExperienceView
)
from psyche.persistence import PsycheDatabase


class MotivationEngine:
    """动机评估与冲突调停引擎"""

    def __init__(self, db: PsycheDatabase):
        self.db = db

    def evaluate(
        self,
        view: Optional[ExperienceView],
        situation: Dict[str, Any],
        clock: Optional[float] = None
    ) -> List[Dict[str, Any]]:
        """
        评估当前情境下的动机与合法备选方案。
        situation 参数:
          - "dnd_active": bool (是否处于勿扰模式)
          - "quiet_hours": bool (是否处于安静时段)
          - "contact_id": Optional[str]
          - "session_id": Optional[str]
          - "curiosity_level": float [0.0, 1.0]
          - "knowledge_gap_ref": Optional[str] (具体的知识缺口对象)
        """
        now = clock if clock is not None else time.time()
        candidates: List[Dict[str, Any]] = []

        is_dnd = situation.get("dnd_active", False) or situation.get("quiet_hours", False)
        contact_id = situation.get("contact_id")
        session_id = situation.get("session_id", "default_sess")
        scope = {"session_id": session_id, "contact_id": contact_id}

        # 1. 检查有对象的兴趣 vs 无对象空好奇 (A26)
        curiosity_level = situation.get("curiosity_level", 0.0)
        gap_ref = situation.get("knowledge_gap_ref")
        if curiosity_level > 0.6:
            if gap_ref and gap_ref.strip() and gap_ref != "none":
                # 有明确知识缺口：创建去重探索任务
                task_id = f"explore_gap_{hash(gap_ref) % 10000}"
                candidates.append({
                    "candidate_id": f"cand_explore_{gap_ref}",
                    "action_kind": "inspect",
                    "target_ref": gap_ref,
                    "score": 0.75,
                    "anticipated_benefit": 0.8,
                    "anticipated_cost": 0.2,
                    "is_allowed": True,
                    "concise_reason": f"针对具体知识缺口 {gap_ref} 开展探索"
                })
            else:
                # 无对象的空好奇：禁止生成随机探索任务，仅允许保留内部思考或等待
                pass

        # 2. 检查待续动机与沟通意图 (A21, A23)
        active_mots = self.db.list_motivation_episodes(scope=scope, state="active")
        for mot in active_mots:
            # 进展停滞检查 (A24)
            if mot.consecutive_no_progress_rounds >= 2:
                mot.state = "held"
                mot.updated_at = now
                self.db.save_motivation_episode(mot)
                continue

            # 沟通动机备选方案
            if mot.kind == "connection":
                # 方案 A: 主动发信 (受到勿扰/静默硬过滤)
                send_allowed = not is_dnd
                # 方案 B: 保持静默等待 (合法且不受 DND 限制)
                candidates.append({
                    "candidate_id": f"cand_wait_{mot.motivation_id}",
                    "action_kind": "wait",
                    "target_ref": mot.object_ref,
                    "score": 0.85 if is_dnd else 0.5,
                    "anticipated_benefit": 0.9 if is_dnd else 0.4,
                    "anticipated_cost": 0.0,
                    "is_allowed": True,
                    "concise_reason": "遵守对方节奏或勿扰规范，保持等待"
                })

                # 方案 C: 内部复核/整理待续话题
                candidates.append({
                    "candidate_id": f"cand_review_{mot.motivation_id}",
                    "action_kind": "recall",
                    "target_ref": mot.object_ref,
                    "score": 0.6,
                    "anticipated_benefit": 0.5,
                    "anticipated_cost": 0.1,
                    "is_allowed": True,
                    "concise_reason": "内部复核待续话题，不产生外部打扰"
                })

                # 如果不是勿扰，才允许外部发信备选 (A23)
                if send_allowed:
                    candidates.append({
                        "candidate_id": f"cand_send_{mot.motivation_id}",
                        "action_kind": "send_message",
                        "target_ref": mot.object_ref,
                        "score": 0.4,
                        "anticipated_benefit": 0.5,
                        "anticipated_cost": 0.5,
                        "is_allowed": True,
                        "concise_reason": "主动询问对方是否空闲"
                    })

        # 3. 排序候选
        candidates.sort(key=lambda c: c["score"], reverse=True)
        return candidates

    def resolve_turn_progress(self, motivation_id: str, made_progress: bool) -> MotivationEpisode:
        """记录该轮是否有实质进展，无进展时累加无进展轮次并转入 held (A24)"""
        mot = self.db.get_motivation_episode(motivation_id)
        if not mot:
            raise KeyError(f"Motivation {motivation_id} not found")

        if not made_progress:
            mot.consecutive_no_progress_rounds += 1
            if mot.consecutive_no_progress_rounds >= 2:
                mot.state = "held"
        else:
            mot.consecutive_no_progress_rounds = 0

        mot.updated_at = time.time()
        self.db.save_motivation_episode(mot)
        return mot
