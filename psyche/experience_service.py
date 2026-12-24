"""
psyche/experience_service.py - 经验服务核心门禁与闭环管理
遵循 IMPLEMENTATION.md P2/P3 规范 与 INTERFACES.md：
1. observe: 对入库真实事件生成只读投影 ExperienceView，严格事实与解释分离；
   去重创建动机/线索，幂等执行，绝不篡改原始事实。
2. attach_outcome: 绑定真实回执与期待，计算差异；无历史期待时不伪造。
3. commit: 事务化原子提交经 EvidenceValidator 校验的 ReflectionProposal；
   过期版本 (stale) 绝不写入业务表，仅写审计。
4. delete_event_and_invalidate_derivatives: 响应用户隐私/撤回指令，物理级联擦除与失效。
"""
import time
import json
import uuid
import hashlib
from typing import Dict, Any, Optional, List, Tuple

from models.schemas import EventRecord, InterpretationRecord, PendingIntentRecord, IntentStatus
from models.experience_schemas import (
    ExperienceView, MotivationEpisode, ConflictEpisode,
    ReflectionProposal, ReflectionDecision
)
from psyche.persistence import PsycheDatabase
from psyche.evidence_validator import EvidenceValidator, ValidationResult


class ExperienceService:
    """单一经验服务，统一协调事件观测、解释演化、动机生成与原子提交"""

    def __init__(
        self,
        db: PsycheDatabase,
        validator: Optional[EvidenceValidator] = None,
        budget_ledger: Optional[Any] = None
    ):
        self.db = db
        self.validator = validator or EvidenceValidator()
        self.budget_ledger = budget_ledger
        self._observed_idempotency_keys = set()

    def observe(
        self,
        event_id: str,
        actor_scope: Dict[str, Any],
        idempotency_key: Optional[str] = None
    ) -> ExperienceView:
        """
        观测已入库的真实事件：
        1. 作用域隔离检查，严禁跨会话越权
        2. 事实不可变投影
        3. 幂等提取动机/线索，避免重复生成
        """
        # 1. 查询原始事件
        event = self.db.get_event(event_id)
        if not event:
            raise KeyError(f"Event {event_id} not found in database")

        caller_sess = actor_scope.get("session_id")
        if caller_sess and event.session_id != caller_sess:
            raise PermissionError(f"越权访问: 事件属于会话 [{event.session_id}]，调用方会话为 [{caller_sess}]")

        # 2. 检查幂等性
        dedup_key = idempotency_key or f"{event_id}:{caller_sess}"
        is_first_observation = dedup_key not in self._observed_idempotency_keys
        self._observed_idempotency_keys.add(dedup_key)

        # 3. 读取当前事件关联的解释、意图及差异 (只读投影)
        interps = self.db.list_interpretations(source_event_id=event_id, limit=20)
        interp_dicts = [
            {
                "interpretation_id": i.interpretation_id,
                "meaning": getattr(i, "possible_meaning", getattr(i, "primary_hypothesis", "")),
                "status": i.status,
                "confidence": i.confidence,
                "version": getattr(i, "version", 1),
                "support_evidence_ids": getattr(i, "support_evidence_ids", [])
            }
            for i in interps if i.status != "invalidated"
        ]

        # 读取待续意图
        all_intents = self.db.list_pending_intents(session_id=event.session_id)
        intent_dicts = [
            {
                "intent_id": it.intent_id,
                "topic": getattr(it, "topic_or_draft", getattr(it, "topic", "")),
                "status": it.status,
                "version": it.version
            }
            for it in all_intents if it.status in (IntentStatus.OPEN, IntentStatus.WAITING)
        ]

        # 4. 如果是首次观测且事件中包含待续话题或显式线索，去重创建 MotivationEpisode
        discrepancies = []
        # 查询数据库中是否已存在基于该事件的动机 (跨重启幂等)
        existing_mots = self.db.list_motivation_episodes(scope=actor_scope)
        already_has_mot = any(m.origin_event_id == event_id for m in existing_mots)

        if is_first_observation and not already_has_mot:
            # 分析事件是否包含忙碌/待续
            raw_text = event.raw_content
            if any(k in raw_text for k in ("忙", "稍后", "晚点", "下次", "暂停", "改天", "有会", "有事", "过会", "待会")):
                # 记录保持联系/待续动机
                mot = MotivationEpisode(
                    scope=actor_scope,
                    object_ref=f"event:{event_id}",
                    kind="connection",
                    origin_event_id=event_id,
                    evidence_refs=[event_id],
                    intensity=0.6,
                    unresolved=0.8,
                    state="active"
                )
                self.db.save_motivation_episode(mot)
                discrepancies.append(f"connection_hold_requested:{event_id}")

        return ExperienceView(
            event_id=event.event_id,
            timestamp=event.timestamp,
            actor_scope=actor_scope,
            raw_content=event.raw_content,
            source_platform=event.source_platform,
            interpretations=interp_dicts,
            pending_intents=intent_dicts,
            discrepancies=discrepancies
        )

    def attach_outcome(
        self,
        expectation_id: str,
        evidence_ids: List[str],
        expected_version: int
    ) -> Dict[str, Any]:
        """绑定执行结果与既有期待，禁止在无期待时伪造历史期待"""
        mot = self.db.get_motivation_episode(expectation_id)
        if not mot:
            return {
                "outcome_status": "unmatched_observation",
                "evidence_ids": evidence_ids,
                "invented_expectation": False
            }

        if mot.version != expected_version:
            return {
                "outcome_status": "version_mismatch",
                "current_version": mot.version,
                "expected_version": expected_version
            }

        # Evidence references and model assertions alone do not prove a goal.
        # Only a host-pinned, independently verified experiment can satisfy
        # this supported predicate. Other predicates remain unresolved.
        expected = mot.expected_outcome or {}
        experiment_id = expected.get('experiment_id')
        if expected.get('predicate_type') != 'verified_experiment' or experiment_id not in evidence_ids:
            return {'outcome_status': 'waiting_verification', 'motivation_id': mot.motivation_id}
        with self.db._get_connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            exists = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='runtime_experiments'").fetchone()
            proof = conn.execute('''SELECT 1 FROM runtime_experiments WHERE experiment_id=?
                AND motivation_id=? AND session_id=? AND state='verified' ''',
                (experiment_id, mot.motivation_id, mot.scope.get('session_id'))).fetchone() if exists else None
            if not proof:
                return {'outcome_status': 'waiting_verification', 'motivation_id': mot.motivation_id}
            if mot.state == 'satisfied':
                current = conn.execute('SELECT version,state FROM motivation_episodes WHERE motivation_id=?',
                                       (mot.motivation_id,)).fetchone()
                if current and current['version'] == expected_version and current['state'] == 'satisfied':
                    return {'outcome_status': 'satisfied', 'motivation_id': mot.motivation_id,
                            'version': expected_version, 'reused': True}
            changed = conn.execute('''UPDATE motivation_episodes SET evidence_refs_json=?,unresolved=0,
                state='satisfied',version=version+1,updated_at=?
                WHERE motivation_id=? AND version=? AND state IN ('active','held')''',
                (json.dumps(sorted(set(mot.evidence_refs + evidence_ids))), time.time(), mot.motivation_id, expected_version)).rowcount
        return {'outcome_status': 'satisfied' if changed else 'version_mismatch',
                'motivation_id': mot.motivation_id, 'version': expected_version + 1 if changed else expected_version}

    def commit(
        self,
        validated: ReflectionProposal,
        expected_versions: Dict[str, int],
        context: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        原子提交经校验的提案：
        expected_versions: {"task_version": int, "epoch": int, ...}
        context: {"task_id": str, "call_id": str, "current_task_version": int, "current_run_epoch": int}
        """
        task_id = context.get("task_id", "adhoc_task")
        call_id = context.get("call_id", f"call_{uuid.uuid4().hex[:8]}")
        commit_id = f"com_{uuid.uuid4().hex[:12]}"

        # 1. 检查版本是否过时 (stale)
        exp_ver = expected_versions.get("task_version")
        cur_ver = context.get("current_task_version")
        if exp_ver is not None and cur_ver is not None and exp_ver != cur_ver:
            audit = {
                "commit_id": commit_id,
                "task_id": task_id,
                "call_id": call_id,
                "status": "stale",
                "rejection_code": "STALE_TASK_VERSION",
                "expected_task_version": exp_ver,
                "expected_run_epoch": expected_versions.get("epoch"),
                "created_at": time.time()
            }
            self.db.save_reflection_commit(audit)
            return {"status": "stale", "rejection_code": "STALE_TASK_VERSION"}

        exp_epoch = expected_versions.get("epoch")
        cur_epoch = context.get("current_run_epoch")
        if exp_epoch is not None and cur_epoch is not None and exp_epoch != cur_epoch:
            audit = {
                "commit_id": commit_id,
                "task_id": task_id,
                "call_id": call_id,
                "status": "stale",
                "rejection_code": "STALE_RUN_EPOCH",
                "expected_task_version": exp_ver,
                "expected_run_epoch": exp_epoch,
                "created_at": time.time()
            }
            self.db.save_reflection_commit(audit)
            return {"status": "stale", "rejection_code": "STALE_RUN_EPOCH"}

        # 2. 事务化执行业务写入
        changed_versions = {}

        # 处理 revise 决策：失效旧解释/关联并记录反证
        if validated.decision.kind == "revise" and validated.decision.target_ref:
            target_id = validated.decision.target_ref
            # 尝试作为 interpretation 处理
            interp = self.db.get_interpretation(target_id)
            if interp:
                interp.status = "refuted"
                interp.validity_reason = validated.decision.concise_reason
                interp.version = getattr(interp, "version", 1) + 1
                self.db.save_interpretation(interp)
                changed_versions[target_id] = interp.version

        # 3. 记录 commit 审计
        referenced_ids = list(validated.decision.evidence_ids)
        for h in validated.hypotheses:
            referenced_ids.extend(h.support_ids)
            referenced_ids.extend(h.counter_ids)

        commit_record = {
            "commit_id": commit_id,
            "task_id": task_id,
            "call_id": call_id,
            "input_snapshot_hash": context.get("input_snapshot_hash", ""),
            "proposal_hash": hashlib.sha256(validated.model_dump_json().encode("utf-8")).hexdigest()[:16],
            "expected_task_version": exp_ver,
            "expected_run_epoch": exp_epoch,
            "status": "committed",
            "rejection_code": None,
            "referenced_ids": list(set(referenced_ids)),
            "changed_record_versions": changed_versions,
            "created_at": time.time()
        }
        self.db.save_reflection_commit(commit_record)

        return {
            "status": "committed",
            "commit_id": commit_id,
            "changed_record_versions": changed_versions
        }

    def delete_event_and_invalidate_derivatives(self, event_id: str, scope: Dict[str, Any]) -> bool:
        """删除事件并失效衍生记录 (A16)"""
        # 清除内存去重缓存
        self._observed_idempotency_keys = {
            k for k in self._observed_idempotency_keys if not k.startswith(f"{event_id}:")
        }
        return self.db.delete_event_and_invalidate_derivatives(event_id, scope)
