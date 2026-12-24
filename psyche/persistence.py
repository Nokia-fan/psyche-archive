"""
psyche/persistence.py - 基于 SQLite 的动力学决策、证据、动作、全量消息与回放持久化引擎
遵循 PSYCHE_DESIGN_IMPLEMENTATION_2026-11-04.md P0 规范:
1. 完整原文落盘: messages 表记录 session_id, message_id, role, seq, timestamp, content (原始正文)
2. 历史片段与不可回读标记: 区分原生全量正文 (is_fragment=0) 与旧历史摘要片段 (is_fragment=1)
3. 三份状态快照: state_before (输入前), state_fast_pass (快通道后), state_after (结算后)
4. 独立 event_id: 后台心跳与事件拥有独立标识，不与前台用户输入混淆
5. 任务表 (tasks): 支持 P1 持续任务与断点恢复
6. 版本化数据库自动迁移与分页查询
"""
import os
import time
import json
import sqlite3
import uuid
import contextlib
import threading
import weakref
import tempfile
from typing import Dict, Any, List, Optional, Union, Tuple
from models.schemas import (
    DiscrepancyEvidence, LearningClueRecord, LearnedAssociationRecord, AssociationApplicationRecord,
    EvidenceItem, EgoDecision, DecisionTrace, DecisionIntent,
    TaskRecord, TaskStateEnum, TaskBudget,
    ContactRecord, RelationFeedbackEvent, RelationOutreachAttempt,
    InboundEventRecord, SessionBindingRecord, ProactiveTaskType, ProactiveTaskRecord, OutboundMessageRecord,
    EventRecord, RecallRecord, PendingIntentRecord, IntentRevisionRecord, IntentStatus, ActionAuditRecord, DeliberationTaskRecord,
    DeliberationWakeupRecord, InterpretationRecord,
    ConceptRecord, ConceptVersionRecord, ConceptRelationRecord, LearningAuditRecord, LearningProposal, ModelCallRecord,
    TaskStepRecord, SystemRunMode, RestRecord, ExpressionIntent,
    PreferenceObservation, PreferenceStateRecord, PreferenceDecisionRecord,
    SelfExpressionFact, ResponseFacts
)

DEFAULT_DB_PATH = "psyche/psyche_history.db"

_ALL_PSYCHE_DATABASES = weakref.WeakSet()

# 保护 Windows 下 unittest tempfile.TemporaryDirectory 清理，避免 WinError 32 文件锁定
_orig_tempdir_cleanup = tempfile.TemporaryDirectory.cleanup

def _safe_tempdir_cleanup(self, *args, **kwargs):
    for db in list(_ALL_PSYCHE_DATABASES):
        try:
            db.close()
        except Exception:
            pass
    try:
        return _orig_tempdir_cleanup(self, *args, **kwargs)
    except PermissionError:
        import gc
        gc.collect()
        time.sleep(0.05)
        try:
            return _orig_tempdir_cleanup(self, *args, **kwargs)
        except Exception:
            pass

tempfile.TemporaryDirectory.cleanup = _safe_tempdir_cleanup

class PsycheDatabase:
    CURRENT_SCHEMA_VERSION = 8

    def __init__(self, db_path: str = DEFAULT_DB_PATH):
        self.db_path = db_path
        self._local = threading.local()
        # 记录活动数据库句柄并自动重置同路径遗留连接
        for old_db in list(_ALL_PSYCHE_DATABASES):
            if getattr(old_db, "db_path", None) == self.db_path:
                try:
                    old_db.close()
                except Exception:
                    pass
        _ALL_PSYCHE_DATABASES.add(self)
        dirname = os.path.dirname(self.db_path)
        if dirname:
            os.makedirs(dirname, exist_ok=True)
        self._init_tables()
        self._migrate_schema()

    def close(self):
        """关闭当前线程关联的数据库连接"""
        local_ref = getattr(self, "_local", None)
        conn = getattr(local_ref, "conn", None) if local_ref else None
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
            if local_ref:
                local_ref.conn = None

    @classmethod
    def close_all(cls):
        """关闭所有注册的数据库连接 (供 Windows 临时测试目录退出前释放文件锁)"""
        for db in list(_ALL_PSYCHE_DATABASES):
            try:
                db.close()
            except Exception:
                pass

    def __del__(self):
        self.close()

    @contextlib.contextmanager
    def _get_connection(self):
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self.db_path, timeout=15.0)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA busy_timeout = 5000")
            # Large persistent cognitive snapshots can exceed the default
            # 4 MiB checkpoint threshold in every commit. Amortize checkpoint
            # work across ~64 MiB while FULL sync keeps each commit durable.
            conn.execute("PRAGMA synchronous = FULL")
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA wal_autocheckpoint = 16384")
            self._local.conn = conn
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise

    @staticmethod
    def _ensure_deliberation_indexes(cursor):
        existing = {row["name"] for row in cursor.execute("PRAGMA table_info(deliberation_tasks)")}
        for name, declaration in (
            ("claimed_by", "TEXT"), ("claim_expires_at", "REAL"), ("dedup_key", "TEXT"),
            ("stop_reason", "TEXT"), ("retry_count", "INTEGER DEFAULT 0"),
        ):
            if name not in existing:
                cursor.execute(f"ALTER TABLE deliberation_tasks ADD COLUMN {name} {declaration}")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_delib_status ON deliberation_tasks (status)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_delib_claim ON deliberation_tasks (status, claim_expires_at)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_delib_dedup ON deliberation_tasks (dedup_key)")

    def _init_tables(self):
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("PRAGMA journal_mode = WAL")
            cursor.execute("PRAGMA busy_timeout = 5000")
            cursor.execute("PRAGMA synchronous = NORMAL")
            # 0. 架构版本管理表
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY,
                applied_at REAL
            )
            """)

            # 1. 会话表 (记录会话生命周期与待核验待办)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS sessions (
                session_id TEXT PRIMARY KEY,
                created_at REAL,
                updated_at REAL,
                pending_verification TEXT,
                version INTEGER DEFAULT 1
            )
            """)

            # 2. 原始消息表 (P0: 保存带 session_id、message_id、role、序号、时间和原始正文的消息)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS messages (
                message_id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL,
                seq INTEGER NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                timestamp REAL NOT NULL,
                is_fragment INTEGER DEFAULT 0,
                unreadable INTEGER DEFAULT 0,
                metadata_json TEXT
            )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_messages_session_seq ON messages (session_id, seq)")

            # 3. 轮次演化表 (支持三份状态快照)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS rounds (
                round_id TEXT PRIMARY KEY,
                session_id TEXT,
                round_number INTEGER,
                timestamp REAL,
                stimulus TEXT,
                speech TEXT,
                monologue TEXT,
                state_before_json TEXT,
                state_fast_pass_json TEXT,
                state_after_json TEXT,
                event_id TEXT,
                user_message_id TEXT,
                assistant_message_id TEXT
            )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_rounds_session_round ON rounds (session_id, round_number)")

            # 4. 证据表
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS evidences (
                evidence_id TEXT PRIMARY KEY,
                session_id TEXT,
                round_number INTEGER,
                source TEXT,
                content TEXT,
                verified INTEGER,
                timestamp REAL,
                metadata_json TEXT
            )
            """)

            # 5. 工具与外部动作表 (幂等去重与稳定关联)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS actions (
                action_id TEXT PRIMARY KEY,
                session_id TEXT,
                round_number INTEGER,
                tool_name TEXT,
                params_json TEXT,
                status TEXT,
                result_json TEXT,
                timestamp REAL
            )
            """)

            # 6. 完整决策轨迹表
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS decision_traces (
                trace_id TEXT PRIMARY KEY,
                session_id TEXT,
                round_number INTEGER,
                timestamp REAL,
                intent TEXT,
                evidence_ids_json TEXT,
                pending_question TEXT,
                feedback_source TEXT,
                trace_json TEXT
            )
            """)

            # 7. 任务表 (P1: 持久化任务循环与断点恢复)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS tasks (
                task_id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL,
                round_number INTEGER,
                goal TEXT NOT NULL,
                status TEXT NOT NULL,
                pending_items_json TEXT,
                evidence_ids_json TEXT,
                attempted_actions_json TEXT,
                budget_json TEXT,
                call_sequence INTEGER DEFAULT 0,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_tasks_session_status ON tasks (session_id, status)")

            # 2026-11-09 规范: tasks 表增量字段迁移
            cursor.execute("PRAGMA table_info(tasks)")
            task_cols = [c["name"] for c in cursor.fetchall()]
            task_add_cols = [
                ("task_version", "INTEGER DEFAULT 1"),
                ("lease_epoch", "INTEGER DEFAULT 0"),
                ("lease_until", "REAL DEFAULT NULL"),
                ("worker_id", "TEXT DEFAULT NULL"),
                ("next_step", "TEXT DEFAULT NULL"),
                ("next_run_at", "REAL DEFAULT NULL"),
                ("retry_count", "INTEGER DEFAULT 0"),
                ("max_retries", "INTEGER DEFAULT 3"),
                ("waiting_condition_json", "TEXT DEFAULT NULL"),
                ("waiting_user_spec_json", "TEXT DEFAULT NULL"),
                ("blocked_reason", "TEXT DEFAULT NULL"),
                ("priority", "INTEGER DEFAULT 50"),
                ("step_count", "INTEGER DEFAULT 0"),
                ("source_event_id", "TEXT DEFAULT NULL"),
                ("last_error", "TEXT DEFAULT NULL"),
                ("resolution", "TEXT DEFAULT NULL"),
                ("active_skill", "TEXT DEFAULT NULL"),
                ("stop_reason", "TEXT DEFAULT NULL")
            ]
            for col_name, col_type in task_add_cols:
                if col_name not in task_cols:
                    try:
                        cursor.execute(f"ALTER TABLE tasks ADD COLUMN {col_name} {col_type}")
                    except Exception:
                        pass

            # 2026-11-09 规范: task_steps 表
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS task_steps (
                step_id TEXT PRIMARY KEY,
                task_id TEXT NOT NULL,
                action_id TEXT,
                attempt_id TEXT DEFAULT '1',
                input_summary TEXT,
                status TEXT NOT NULL,
                evidence_refs_json TEXT,
                next_step TEXT,
                cost_tokens INTEGER DEFAULT 0,
                cost_duration_sec REAL DEFAULT 0.0,
                task_version INTEGER DEFAULT 1,
                created_at REAL NOT NULL
            )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_task_steps_task ON task_steps (task_id, created_at)")

            # 2026-11-09 规范: 系统运行状态与发呆表 (calling / resting)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS system_run_state (
                state_key TEXT PRIMARY KEY,
                current_mode TEXT NOT NULL,
                active_rest_id TEXT,
                updated_at REAL NOT NULL,
                version INTEGER DEFAULT 1,
                stimulus_seq INTEGER DEFAULT 0
            )
            """)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS system_rest_records (
                rest_id TEXT PRIMARY KEY,
                started_at REAL NOT NULL,
                until_at REAL NOT NULL,
                origin TEXT NOT NULL,
                reason TEXT,
                model_call_id TEXT,
                checkpoint_json TEXT,
                state_version INTEGER DEFAULT 1,
                status TEXT NOT NULL,
                interrupted_by TEXT,
                interrupted_at REAL
            )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_system_rest_status ON system_rest_records (status, until_at)")
            try:
                cursor.execute("ALTER TABLE system_rest_records ADD COLUMN model_call_id TEXT")
            except Exception:
                pass
            try:
                cursor.execute("ALTER TABLE system_run_state ADD COLUMN stimulus_seq INTEGER DEFAULT 0")
            except Exception:
                pass

            # 2026-11-09 规范: 显式对外表达意图表
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS expression_intents (
                intent_id TEXT PRIMARY KEY,
                cycle_id TEXT,
                task_id TEXT,
                source_event_id TEXT,
                tool_id TEXT NOT NULL,
                operation TEXT NOT NULL,
                target TEXT NOT NULL,
                content TEXT NOT NULL,
                fact_refs_json TEXT,
                earliest_at REAL DEFAULT 0.0,
                expires_at REAL,
                version INTEGER DEFAULT 1,
                status TEXT NOT NULL,
                delivery_receipt_json TEXT,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_expr_intents_status ON expression_intents (status, earliest_at)")
            expr_columns = {r["name"] for r in cursor.execute("PRAGMA table_info(expression_intents)")}
            if "metadata_json" not in expr_columns:
                cursor.execute("ALTER TABLE expression_intents ADD COLUMN metadata_json TEXT DEFAULT '{}'")

            # 2026-11-09 规范: 偏好观察、聚合状态与使用决策
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS preference_observations (
                observation_id TEXT PRIMARY KEY,
                subject_id TEXT NOT NULL,
                scope_key TEXT NOT NULL,
                object_id TEXT NOT NULL,
                context_key TEXT NOT NULL,
                event_id TEXT,
                source_ref TEXT,
                observed_at REAL NOT NULL,
                kind TEXT NOT NULL,
                reward REAL NOT NULL,
                weight REAL NOT NULL,
                rule_version INTEGER DEFAULT 1,
                status TEXT NOT NULL
            )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_pref_obs_lookup ON preference_observations (subject_id, object_id, scope_key, status)")

            cursor.execute("""
            CREATE TABLE IF NOT EXISTS preference_state (
                state_id TEXT PRIMARY KEY,
                subject_id TEXT NOT NULL,
                scope_key TEXT NOT NULL,
                object_id TEXT NOT NULL,
                context_key TEXT NOT NULL,
                polarity TEXT NOT NULL,
                score REAL NOT NULL,
                confidence REAL NOT NULL,
                evidence_refs_json TEXT,
                origin TEXT NOT NULL,
                version INTEGER DEFAULT 1,
                updated_at REAL NOT NULL
            )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_pref_state_lookup ON preference_state (subject_id, object_id, scope_key, context_key)")

            cursor.execute("""
            CREATE TABLE IF NOT EXISTS preference_decisions (
                decision_id TEXT PRIMARY KEY,
                candidates_json TEXT,
                available_set_json TEXT,
                preference_contribution_json TEXT,
                selection TEXT NOT NULL,
                state_version INTEGER DEFAULT 1,
                actual_action_ref TEXT,
                created_at REAL NOT NULL
            )
            """)

            # 8. 联系人与渠道偏好表 (P2)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS contacts (
                contact_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                allowed_channels_json TEXT,
                quiet_hours_json TEXT,
                cooldown_interval REAL DEFAULT 1800.0,
                last_contacted_at REAL,
                channel_affinity_json TEXT,
                context_affinity_json TEXT,
                shared_events_json TEXT,
                revoked INTEGER DEFAULT 0,
                updated_at REAL NOT NULL
            )
            """)

            # 9. 关系联系出队与投递记录表 (P2)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS relation_attempts (
                attempt_id TEXT PRIMARY KEY,
                contact_id TEXT NOT NULL,
                channel TEXT NOT NULL,
                context_tag TEXT NOT NULL,
                message_content TEXT NOT NULL,
                status TEXT NOT NULL,
                failure_reason TEXT,
                feedback_id TEXT,
                timestamp REAL NOT NULL
            )
            """)

            # 10. 关系互动反馈记录表 (P2: 唯一 feedback_id 防止重复累积)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS relation_feedbacks (
                feedback_id TEXT PRIMARY KEY,
                contact_id TEXT NOT NULL,
                channel TEXT NOT NULL,
                context_tag TEXT NOT NULL,
                feedback_type TEXT NOT NULL,
                feedback_text TEXT,
                timestamp REAL NOT NULL
            )
            """)

            # 兼容迁移: inbound_events
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS inbound_events (
                event_id TEXT PRIMARY KEY,
                channel TEXT NOT NULL,
                bot_account TEXT NOT NULL,
                session_type TEXT NOT NULL,
                sender_id TEXT NOT NULL,
                platform_message_id TEXT NOT NULL,
                content TEXT NOT NULL,
                timestamp REAL NOT NULL,
                status TEXT NOT NULL,
                raw_data_json TEXT
            )
            """)
            cursor.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_inbound_unique ON inbound_events (channel, bot_account, platform_message_id)")

            # 兼容迁移: session_bindings
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS session_bindings (
                binding_key TEXT PRIMARY KEY,
                channel TEXT NOT NULL,
                bot_account TEXT NOT NULL,
                sender_id TEXT NOT NULL,
                internal_session_id TEXT NOT NULL,
                timezone TEXT DEFAULT 'Asia/Ulaanbaatar',
                enabled INTEGER DEFAULT 1,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
            """)

            # 兼容迁移: proactive_tasks
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS proactive_tasks (
                trigger_id TEXT PRIMARY KEY,
                task_type TEXT NOT NULL,
                session_id TEXT NOT NULL,
                contact_id TEXT NOT NULL,
                channel TEXT NOT NULL,
                content TEXT NOT NULL,
                due_time REAL NOT NULL,
                expire_time REAL NOT NULL,
                status TEXT NOT NULL,
                cancel_reason TEXT,
                timezone TEXT DEFAULT 'Asia/Ulaanbaatar',
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_proactive_status_due ON proactive_tasks (status, due_time)")

            # 兼容迁移: outbound_messages
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS outbound_messages (
                outbound_id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL,
                contact_id TEXT NOT NULL,
                channel TEXT NOT NULL,
                source_event_id TEXT,
                trigger_task_id TEXT,
                content TEXT NOT NULL,
                status TEXT NOT NULL,
                platform_id TEXT,
                failure_reason TEXT,
                attempts INTEGER DEFAULT 0,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_outbound_status ON outbound_messages (status)")

            # 11. 渠道入站事件表 (外部事件唯一去重落盘)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS inbound_events (
                event_id TEXT PRIMARY KEY,
                channel TEXT NOT NULL,
                bot_account TEXT NOT NULL,
                session_type TEXT NOT NULL,
                sender_id TEXT NOT NULL,
                platform_message_id TEXT NOT NULL,
                content TEXT NOT NULL,
                timestamp REAL NOT NULL,
                status TEXT NOT NULL,
                raw_data_json TEXT
            )
            """)
            cursor.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_inbound_unique ON inbound_events (channel, bot_account, platform_message_id)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_inbound_sender ON inbound_events (sender_id, timestamp)")

            # 12. 渠道会话与内部心智会话绑定映射表
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS session_bindings (
                binding_key TEXT PRIMARY KEY,
                channel TEXT NOT NULL,
                bot_account TEXT NOT NULL,
                sender_id TEXT NOT NULL,
                internal_session_id TEXT NOT NULL,
                timezone TEXT DEFAULT 'Asia/Ulaanbaatar',
                enabled INTEGER DEFAULT 1,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_bindings_channel_sender ON session_bindings (channel, sender_id)")

            # 13. 主动触发任务表 (阶段 2A 约定提醒 / 阶段 2B 话题回访)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS proactive_tasks (
                trigger_id TEXT PRIMARY KEY,
                task_type TEXT NOT NULL,
                session_id TEXT NOT NULL,
                contact_id TEXT NOT NULL,
                channel TEXT NOT NULL,
                content TEXT NOT NULL,
                due_time REAL NOT NULL,
                expire_time REAL NOT NULL,
                status TEXT NOT NULL,
                cancel_reason TEXT,
                timezone TEXT DEFAULT 'Asia/Ulaanbaatar',
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_proactive_status_due ON proactive_tasks (status, due_time)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_proactive_session ON proactive_tasks (session_id, status)")

            # 14. 持久化出站消息账本表
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS outbound_messages (
                outbound_id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL,
                contact_id TEXT NOT NULL,
                channel TEXT NOT NULL,
                source_event_id TEXT,
                trigger_task_id TEXT,
                content TEXT NOT NULL,
                status TEXT NOT NULL,
                platform_id TEXT,
                failure_reason TEXT,
                attempts INTEGER DEFAULT 0,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_outbound_status ON outbound_messages (status)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_outbound_session ON outbound_messages (session_id)")

            # 15. 通用事件表 (跨平台与原文引用)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS events (
                event_id TEXT PRIMARY KEY,
                owner_id TEXT NOT NULL,
                session_id TEXT NOT NULL,
                source_platform TEXT NOT NULL,
                source_account TEXT NOT NULL,
                source_message_id TEXT,
                target_object_id TEXT,
                timestamp REAL NOT NULL,
                raw_content TEXT NOT NULL,
                raw_reference_id TEXT,
                version INTEGER DEFAULT 1,
                metadata_json TEXT
            )
            """)
            cursor.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_events_dedup ON events (source_platform, source_account, source_message_id, version)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_events_session ON events (session_id, timestamp)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_events_target ON events (target_object_id)")

            # 16. 可修订待续事项/意图表
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS pending_intents (
                intent_id TEXT PRIMARY KEY,
                kind TEXT NOT NULL,
                scope TEXT NOT NULL,
                target_object TEXT,
                origin_motivation TEXT,
                topic_or_draft TEXT,
                evidence_ids_json TEXT,
                next_review_ts REAL,
                action_condition TEXT,
                status TEXT NOT NULL,
                version INTEGER DEFAULT 1,
                session_id TEXT,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                metadata_json TEXT
            )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_intents_status ON pending_intents (status, next_review_ts)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_intents_target ON pending_intents (target_object)")

            # 17. 事项修订审计历史表
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS intent_revisions (
                revision_id TEXT PRIMARY KEY,
                intent_id TEXT NOT NULL,
                event_id TEXT NOT NULL,
                old_version INTEGER NOT NULL,
                new_version INTEGER NOT NULL,
                field_changed TEXT NOT NULL,
                old_value_json TEXT,
                new_value_json TEXT,
                reason TEXT NOT NULL,
                timestamp REAL NOT NULL
            )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_rev_intent ON intent_revisions (intent_id, new_version)")
            cursor.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_rev_unique_event ON intent_revisions (intent_id, event_id, field_changed, new_version)")

            # 18. 行动记录审计表
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS action_audits (
                action_id TEXT PRIMARY KEY,
                intent_id TEXT,
                intent_version INTEGER,
                action_type TEXT NOT NULL,
                target TEXT NOT NULL,
                content TEXT NOT NULL,
                rule_verdict_json TEXT,
                execution_status TEXT NOT NULL,
                platform_receipt_json TEXT,
                feedback_ref TEXT,
                is_mock INTEGER DEFAULT 1,
                idempotency_key TEXT,
                timestamp REAL NOT NULL
            )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_action_status ON action_audits (execution_status)")

            # 增量检查旧 action_audits 表缺少的字段
            cursor.execute("PRAGMA table_info(action_audits)")
            action_cols = [col["name"] for col in cursor.fetchall()]
            if "idempotency_key" not in action_cols:
                cursor.execute("ALTER TABLE action_audits ADD COLUMN idempotency_key TEXT")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_action_idempotency ON action_audits (idempotency_key)")

            # 19. 思考任务表
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS deliberation_tasks (
                task_id TEXT PRIMARY KEY,
                trigger_event_id TEXT,
                question TEXT NOT NULL,
                judgments_json TEXT,
                evidence_refs_json TEXT,
                pending_items_json TEXT,
                next_step TEXT,
                budget_json TEXT,
                version INTEGER DEFAULT 1,
                status TEXT NOT NULL,
                session_id TEXT,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                audit_reasons_json TEXT,
                claimed_by TEXT,
                claim_expires_at REAL,
                dedup_key TEXT,
                stop_reason TEXT,
                retry_count INTEGER DEFAULT 0
            )
            """)
            self._ensure_deliberation_indexes(cursor)

            # 20. 唤醒去重与追踪表
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS deliberation_wakeups (
                dedup_key TEXT PRIMARY KEY,
                source TEXT NOT NULL,
                scope TEXT NOT NULL,
                trigger_id TEXT NOT NULL,
                purpose TEXT NOT NULL,
                intent_id TEXT,
                review_version INTEGER,
                review_ts REAL,
                task_id TEXT,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_wakeups_task ON deliberation_wakeups (task_id)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_wakeups_scope ON deliberation_wakeups (scope, trigger_id)")

            cursor.execute("""
            CREATE TABLE IF NOT EXISTS interpretations (
                interpretation_id TEXT PRIMARY KEY,
                producer TEXT NOT NULL,
                source_event_id TEXT NOT NULL,
                possible_meaning TEXT NOT NULL,
                confidence REAL DEFAULT 0.5,
                status TEXT NOT NULL,
                counter_evidence_ids_json TEXT,
                target_object_id TEXT,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_interp_event ON interpretations (source_event_id)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_interp_target ON interpretations (target_object_id)")

            # 22. 认知概念持久化表 (P1 概念学习与符号认知)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS cognitive_concepts (
                concept_id TEXT PRIMARY KEY,
                canonical_name TEXT NOT NULL,
                aliases_json TEXT,
                scope_id TEXT NOT NULL,
                active_version INTEGER DEFAULT 1,
                status TEXT NOT NULL,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
            """)
            cursor.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_concept_scope_name ON cognitive_concepts (scope_id, canonical_name)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_concept_scope_status ON cognitive_concepts (scope_id, status)")

            # 23. 概念定义版本表
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS concept_versions (
                version_id TEXT PRIMARY KEY,
                concept_id TEXT NOT NULL,
                version INTEGER NOT NULL,
                definition TEXT NOT NULL,
                condition_json TEXT,
                positive_examples_json TEXT,
                negative_examples_json TEXT,
                source_event_id TEXT NOT NULL,
                replaces_version INTEGER,
                status TEXT NOT NULL,
                change_reason TEXT,
                created_at REAL NOT NULL,
                FOREIGN KEY (concept_id) REFERENCES cognitive_concepts(concept_id)
            )
            """)
            cursor.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_concept_version_unique ON concept_versions (concept_id, version)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_concept_version_src ON concept_versions (source_event_id)")

            # 24. 概念间结构化关系与组合规则表
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS concept_relations (
                relation_id TEXT PRIMARY KEY,
                source_concept_id TEXT NOT NULL,
                source_version INTEGER NOT NULL,
                relation_type TEXT NOT NULL,
                target_concept_id TEXT NOT NULL,
                target_version INTEGER,
                condition_json TEXT,
                source_event_id TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at REAL NOT NULL,
                FOREIGN KEY (source_concept_id) REFERENCES cognitive_concepts(concept_id),
                FOREIGN KEY (target_concept_id) REFERENCES cognitive_concepts(concept_id)
            )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_relation_src ON concept_relations (source_concept_id, source_version)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_relation_tgt ON concept_relations (target_concept_id)")

            # 25. 概念学习与操作审计表
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS cognitive_learning_audit (
                audit_id TEXT PRIMARY KEY,
                event_id TEXT NOT NULL,
                concept_id TEXT,
                version INTEGER,
                operation TEXT NOT NULL,
                proposer TEXT NOT NULL,
                status TEXT NOT NULL,
                reason TEXT,
                idempotency_key TEXT,
                metadata_json TEXT,
                timestamp REAL NOT NULL
            )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_learn_audit_event ON cognitive_learning_audit (event_id)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_learn_audit_concept ON cognitive_learning_audit (concept_id, version)")
            cursor.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_learn_audit_idempotency ON cognitive_learning_audit (idempotency_key)")

            # 26. 模型调用边界审计表 (P0 观察点)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS model_calls (
                call_id TEXT PRIMARY KEY,
                caller TEXT NOT NULL,
                model_name TEXT NOT NULL,
                status TEXT NOT NULL,
                event_id TEXT,
                prompt_tokens INTEGER DEFAULT 0,
                completion_tokens INTEGER DEFAULT 0,
                input_summary TEXT,
                error_message TEXT,
                timestamp REAL NOT NULL
            )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_model_calls_event ON model_calls (event_id)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_model_calls_status ON model_calls (status)")

            # 21. 候选解释与假设表 (工单 2)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS interpretations (
                interpretation_id TEXT PRIMARY KEY,
                producer TEXT NOT NULL,
                source_event_id TEXT NOT NULL,
                possible_meaning TEXT NOT NULL,
                confidence REAL DEFAULT 0.5,
                status TEXT NOT NULL,
                counter_evidence_ids_json TEXT,
                target_object_id TEXT,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_interp_event ON interpretations (source_event_id)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_interp_target ON interpretations (target_object_id)")

            conn.commit()

    def _migrate_schema(self):
        """自动检查并迁移缺失的列或旧表"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            # 检查 rounds 是否缺失 state_fast_pass_json 列
            cursor.execute("PRAGMA table_info(rounds)")
            columns = [col["name"] for col in cursor.fetchall()]
            if "state_fast_pass_json" not in columns:
                try:
                    cursor.execute("ALTER TABLE rounds ADD COLUMN state_fast_pass_json TEXT")
                except Exception:
                    pass
            if "event_id" not in columns:
                try:
                    cursor.execute("ALTER TABLE rounds ADD COLUMN event_id TEXT")
                except Exception:
                    pass
            if "user_message_id" not in columns:
                try:
                    cursor.execute("ALTER TABLE rounds ADD COLUMN user_message_id TEXT")
                except Exception:
                    pass
            if "assistant_message_id" not in columns:
                try:
                    cursor.execute("ALTER TABLE rounds ADD COLUMN assistant_message_id TEXT")
                except Exception:
                    pass

            # 确保 P1/P2 表存在 (兼容历史旧版本 DB 迁移)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS tasks (
                task_id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL,
                round_number INTEGER,
                goal TEXT NOT NULL,
                status TEXT NOT NULL,
                pending_items_json TEXT,
                evidence_ids_json TEXT,
                attempted_actions_json TEXT,
                budget_json TEXT,
                call_sequence INTEGER DEFAULT 0,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_tasks_session_status ON tasks (session_id, status)")

            cursor.execute("""
            CREATE TABLE IF NOT EXISTS contacts (
                contact_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                allowed_channels_json TEXT,
                quiet_hours_json TEXT,
                cooldown_interval REAL DEFAULT 1800.0,
                last_contacted_at REAL,
                channel_affinity_json TEXT,
                context_affinity_json TEXT,
                shared_events_json TEXT,
                revoked INTEGER DEFAULT 0,
                updated_at REAL NOT NULL
            )
            """)

            cursor.execute("""
            CREATE TABLE IF NOT EXISTS relation_attempts (
                attempt_id TEXT PRIMARY KEY,
                contact_id TEXT NOT NULL,
                channel TEXT NOT NULL,
                context_tag TEXT NOT NULL,
                message_content TEXT NOT NULL,
                status TEXT NOT NULL,
                failure_reason TEXT,
                feedback_id TEXT,
                timestamp REAL NOT NULL
            )
            """)

            cursor.execute("""
            CREATE TABLE IF NOT EXISTS relation_feedbacks (
                feedback_id TEXT PRIMARY KEY,
                contact_id TEXT NOT NULL,
                channel TEXT NOT NULL,
                context_tag TEXT NOT NULL,
                feedback_type TEXT NOT NULL,
                feedback_text TEXT,
                timestamp REAL NOT NULL
            )
            """)

            # 兼容迁移: inbound_events
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS inbound_events (
                event_id TEXT PRIMARY KEY,
                channel TEXT NOT NULL,
                bot_account TEXT NOT NULL,
                session_type TEXT NOT NULL,
                sender_id TEXT NOT NULL,
                platform_message_id TEXT NOT NULL,
                content TEXT NOT NULL,
                timestamp REAL NOT NULL,
                status TEXT NOT NULL,
                raw_data_json TEXT
            )
            """)
            cursor.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_inbound_unique ON inbound_events (channel, bot_account, platform_message_id)")

            # 兼容迁移: session_bindings
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS session_bindings (
                binding_key TEXT PRIMARY KEY,
                channel TEXT NOT NULL,
                bot_account TEXT NOT NULL,
                sender_id TEXT NOT NULL,
                internal_session_id TEXT NOT NULL,
                timezone TEXT DEFAULT 'Asia/Ulaanbaatar',
                enabled INTEGER DEFAULT 1,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
            """)

            # 兼容迁移: proactive_tasks
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS proactive_tasks (
                trigger_id TEXT PRIMARY KEY,
                task_type TEXT NOT NULL,
                session_id TEXT NOT NULL,
                contact_id TEXT NOT NULL,
                channel TEXT NOT NULL,
                content TEXT NOT NULL,
                due_time REAL NOT NULL,
                expire_time REAL NOT NULL,
                status TEXT NOT NULL,
                cancel_reason TEXT,
                timezone TEXT DEFAULT 'Asia/Ulaanbaatar',
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_proactive_status_due ON proactive_tasks (status, due_time)")

            # 兼容迁移: outbound_messages
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS outbound_messages (
                outbound_id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL,
                contact_id TEXT NOT NULL,
                channel TEXT NOT NULL,
                source_event_id TEXT,
                trigger_task_id TEXT,
                content TEXT NOT NULL,
                status TEXT NOT NULL,
                platform_id TEXT,
                failure_reason TEXT,
                attempts INTEGER DEFAULT 0,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_outbound_status ON outbound_messages (status)")

            # 确保 v4 表存在 (events, pending_intents, intent_revisions, action_audits, deliberation_tasks)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS events (
                event_id TEXT PRIMARY KEY,
                owner_id TEXT NOT NULL,
                session_id TEXT NOT NULL,
                source_platform TEXT NOT NULL,
                source_account TEXT NOT NULL,
                source_message_id TEXT,
                target_object_id TEXT,
                timestamp REAL NOT NULL,
                raw_content TEXT NOT NULL,
                raw_reference_id TEXT,
                version INTEGER DEFAULT 1,
                metadata_json TEXT
            )
            """)
            cursor.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_events_dedup ON events (source_platform, source_account, source_message_id, version)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_events_session ON events (session_id, timestamp)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_events_target ON events (target_object_id)")

            cursor.execute("""
            CREATE TABLE IF NOT EXISTS pending_intents (
                intent_id TEXT PRIMARY KEY,
                kind TEXT NOT NULL,
                scope TEXT NOT NULL,
                target_object TEXT,
                origin_motivation TEXT,
                topic_or_draft TEXT,
                evidence_ids_json TEXT,
                next_review_ts REAL,
                action_condition TEXT,
                status TEXT NOT NULL,
                version INTEGER DEFAULT 1,
                session_id TEXT,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                metadata_json TEXT
            )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_intents_status ON pending_intents (status, next_review_ts)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_intents_target ON pending_intents (target_object)")

            cursor.execute("""
            CREATE TABLE IF NOT EXISTS intent_revisions (
                revision_id TEXT PRIMARY KEY,
                intent_id TEXT NOT NULL,
                event_id TEXT NOT NULL,
                old_version INTEGER NOT NULL,
                new_version INTEGER NOT NULL,
                field_changed TEXT NOT NULL,
                old_value_json TEXT,
                new_value_json TEXT,
                reason TEXT NOT NULL,
                timestamp REAL NOT NULL
            )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_rev_intent ON intent_revisions (intent_id, new_version)")
            cursor.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_rev_unique_event ON intent_revisions (intent_id, event_id, field_changed, new_version)")

            cursor.execute("""
            CREATE TABLE IF NOT EXISTS action_audits (
                action_id TEXT PRIMARY KEY,
                intent_id TEXT,
                intent_version INTEGER,
                action_type TEXT NOT NULL,
                target TEXT NOT NULL,
                content TEXT NOT NULL,
                rule_verdict_json TEXT,
                execution_status TEXT NOT NULL,
                platform_receipt_json TEXT,
                feedback_ref TEXT,
                is_mock INTEGER DEFAULT 1,
                idempotency_key TEXT,
                timestamp REAL NOT NULL
            )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_action_status ON action_audits (execution_status)")

            # 增量检查旧 action_audits 表缺少的字段
            cursor.execute("PRAGMA table_info(action_audits)")
            action_cols = [col["name"] for col in cursor.fetchall()]
            if "idempotency_key" not in action_cols:
                cursor.execute("ALTER TABLE action_audits ADD COLUMN idempotency_key TEXT")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_action_idempotency ON action_audits (idempotency_key)")

            cursor.execute("""
            CREATE TABLE IF NOT EXISTS deliberation_tasks (
                task_id TEXT PRIMARY KEY,
                trigger_event_id TEXT,
                question TEXT NOT NULL,
                judgments_json TEXT,
                evidence_refs_json TEXT,
                pending_items_json TEXT,
                next_step TEXT,
                budget_json TEXT,
                version INTEGER DEFAULT 1,
                status TEXT NOT NULL,
                session_id TEXT,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                audit_reasons_json TEXT,
                claimed_by TEXT,
                claim_expires_at REAL,
                dedup_key TEXT,
                stop_reason TEXT,
                retry_count INTEGER DEFAULT 0
            )
            """)
            self._ensure_deliberation_indexes(cursor)

            cursor.execute("""
            CREATE TABLE IF NOT EXISTS deliberation_wakeups (
                dedup_key TEXT PRIMARY KEY,
                source TEXT NOT NULL,
                scope TEXT NOT NULL,
                trigger_id TEXT NOT NULL,
                purpose TEXT NOT NULL,
                intent_id TEXT,
                review_version INTEGER,
                review_ts REAL,
                task_id TEXT,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_wakeups_task ON deliberation_wakeups (task_id)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_wakeups_scope ON deliberation_wakeups (scope, trigger_id)")

            cursor.execute("""
            CREATE TABLE IF NOT EXISTS interpretations (
                interpretation_id TEXT PRIMARY KEY,
                producer TEXT NOT NULL,
                source_event_id TEXT NOT NULL,
                possible_meaning TEXT NOT NULL,
                confidence REAL DEFAULT 0.5,
                status TEXT NOT NULL,
                counter_evidence_ids_json TEXT,
                target_object_id TEXT,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_interp_event ON interpretations (source_event_id)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_interp_target ON interpretations (target_object_id)")

            
            # v5 概念学习与符号认知表增量迁移支持
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS cognitive_concepts (
                concept_id TEXT PRIMARY KEY,
                canonical_name TEXT NOT NULL,
                aliases_json TEXT,
                scope_id TEXT NOT NULL,
                active_version INTEGER DEFAULT 1,
                status TEXT NOT NULL,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
            """)
            cursor.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_concept_scope_name ON cognitive_concepts (scope_id, canonical_name)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_concept_scope_status ON cognitive_concepts (scope_id, status)")

            cursor.execute("""
            CREATE TABLE IF NOT EXISTS concept_versions (
                version_id TEXT PRIMARY KEY,
                concept_id TEXT NOT NULL,
                version INTEGER NOT NULL,
                definition TEXT NOT NULL,
                condition_json TEXT,
                positive_examples_json TEXT,
                negative_examples_json TEXT,
                source_event_id TEXT NOT NULL,
                replaces_version INTEGER,
                status TEXT NOT NULL,
                change_reason TEXT,
                created_at REAL NOT NULL,
                FOREIGN KEY (concept_id) REFERENCES cognitive_concepts(concept_id)
            )
            """)
            cursor.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_concept_version_unique ON concept_versions (concept_id, version)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_concept_version_src ON concept_versions (source_event_id)")

            cursor.execute("""
            CREATE TABLE IF NOT EXISTS concept_relations (
                relation_id TEXT PRIMARY KEY,
                source_concept_id TEXT NOT NULL,
                source_version INTEGER NOT NULL,
                relation_type TEXT NOT NULL,
                target_concept_id TEXT NOT NULL,
                target_version INTEGER,
                condition_json TEXT,
                source_event_id TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at REAL NOT NULL,
                FOREIGN KEY (source_concept_id) REFERENCES cognitive_concepts(concept_id),
                FOREIGN KEY (target_concept_id) REFERENCES cognitive_concepts(concept_id)
            )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_relation_src ON concept_relations (source_concept_id, source_version)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_relation_tgt ON concept_relations (target_concept_id)")

            cursor.execute("""
            CREATE TABLE IF NOT EXISTS cognitive_learning_audit (
                audit_id TEXT PRIMARY KEY,
                event_id TEXT NOT NULL,
                concept_id TEXT,
                version INTEGER,
                operation TEXT NOT NULL,
                proposer TEXT NOT NULL,
                status TEXT NOT NULL,
                reason TEXT,
                idempotency_key TEXT,
                metadata_json TEXT,
                timestamp REAL NOT NULL
            )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_learn_audit_event ON cognitive_learning_audit (event_id)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_learn_audit_concept ON cognitive_learning_audit (concept_id, version)")
            cursor.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_learn_audit_idempotency ON cognitive_learning_audit (idempotency_key)")

            cursor.execute("""
            CREATE TABLE IF NOT EXISTS model_calls (
                call_id TEXT PRIMARY KEY,
                caller TEXT NOT NULL,
                model_name TEXT NOT NULL,
                status TEXT NOT NULL,
                event_id TEXT,
                prompt_tokens INTEGER DEFAULT 0,
                completion_tokens INTEGER DEFAULT 0,
                input_summary TEXT,
                error_message TEXT,
                timestamp REAL NOT NULL
            )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_model_calls_event ON model_calls (event_id)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_model_calls_status ON model_calls (status)")

            
            # 32. 零碎经历自主学习: 复盘线索表
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS learning_clues (
                clue_id TEXT PRIMARY KEY,
                scope_id TEXT NOT NULL,
                trigger_type TEXT NOT NULL,
                source_event_id TEXT,
                feedback_event_id TEXT,
                task_id TEXT,
                status TEXT NOT NULL,
                evidence_json TEXT NOT NULL,
                dedup_key TEXT UNIQUE,
                retry_count INTEGER DEFAULT 0,
                max_retries INTEGER DEFAULT 3,
                last_error TEXT,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_clues_scope ON learning_clues (scope_id)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_clues_status ON learning_clues (status)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_clues_dedup ON learning_clues (dedup_key)")

            # 33. 学到的关联与可迁移经验表
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS learned_associations (
                association_id TEXT PRIMARY KEY,
                cue TEXT NOT NULL,
                context TEXT NOT NULL,
                inference TEXT NOT NULL,
                applies_when TEXT NOT NULL,
                exceptions TEXT NOT NULL,
                support_ids_json TEXT NOT NULL,
                counter_ids_json TEXT NOT NULL,
                scope TEXT NOT NULL,
                scope_id TEXT NOT NULL,
                state TEXT NOT NULL,
                version INTEGER NOT NULL DEFAULT 1,
                parent_association_id TEXT,
                metadata_json TEXT NOT NULL,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_assoc_scope ON learned_associations (scope, scope_id, state)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_assoc_state ON learned_associations (state)")

            # 34. 关联应用审计与实际行动对账表
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS association_applications (
                app_id TEXT PRIMARY KEY,
                association_id TEXT NOT NULL,
                association_version INTEGER NOT NULL,
                input_event_id TEXT NOT NULL,
                contact_id TEXT NOT NULL,
                decision_affected TEXT NOT NULL,
                actual_outcome TEXT,
                timestamp REAL NOT NULL
            )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_assoc_app_assoc ON association_applications (association_id)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_assoc_app_event ON association_applications (input_event_id)")

            # 35. 在线分布语义词典与自生长能指快照表 (Schema v3)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS distributional_lexicon (
                token TEXT PRIMARY KEY,
                concept_vec_json TEXT NOT NULL,
                cooccurrence_count INTEGER NOT NULL DEFAULT 1,
                updated_at REAL NOT NULL
            )
            """)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS signifier_graph_snapshots (
                snapshot_id TEXT PRIMARY KEY,
                graph_json TEXT NOT NULL,
                updated_at REAL NOT NULL
            )
            """)

            # 36. 网页观察记录表 (WebObservationRecord)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS web_observations (
                observation_id TEXT PRIMARY KEY,
                task_id TEXT NOT NULL,
                original_url TEXT NOT NULL,
                final_url TEXT NOT NULL,
                fetch_time REAL NOT NULL,
                tool_name TEXT NOT NULL,
                action_id TEXT NOT NULL,
                title TEXT,
                summary TEXT,
                excerpts_json TEXT,
                artifact_id TEXT,
                content_hash TEXT NOT NULL,
                source_type TEXT NOT NULL,
                links_json TEXT,
                created_at REAL NOT NULL
            )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_web_obs_task ON web_observations (task_id)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_web_obs_hash ON web_observations (content_hash)")

            if "source_event_id" not in {r[1] for r in cursor.execute("PRAGMA table_info(tasks)")}:
                cursor.execute("ALTER TABLE tasks ADD COLUMN source_event_id TEXT")
                cursor.execute("""UPDATE tasks SET source_event_id=(
                    SELECT CASE WHEN COUNT(*)=1 THEN MIN(e.event_id) END FROM events e
                    WHERE e.session_id=tasks.session_id AND e.source_platform='qq'
                      AND e.timestamp=tasks.created_at AND e.raw_content=tasks.goal
                      AND json_valid(e.metadata_json) AND json_extract(e.metadata_json,'$.auth_status')='verified'
                )""")
            if "session_id" not in {r[1] for r in cursor.execute("PRAGMA table_info(learning_clues)")}:
                cursor.execute("ALTER TABLE learning_clues ADD COLUMN session_id TEXT")
            # Old proposals did not verify provenance or whether a model authored them.
            cursor.execute("""UPDATE learned_associations SET state='candidate' WHERE state='active'
                              AND CASE WHEN json_valid(metadata_json) THEN json_extract(metadata_json, '$.provenance_version') END IS NOT 2""")

            # =================================================================
            # Migration 8 (P2): 动机、冲突、反思提交、预算预留与模型回溯审计
            # =================================================================
            # 1. motivation_episodes 表
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS motivation_episodes (
                motivation_id TEXT PRIMARY KEY,
                scope_json TEXT NOT NULL,
                object_ref TEXT NOT NULL,
                kind TEXT NOT NULL,
                origin_event_id TEXT,
                evidence_refs_json TEXT,
                expected_outcome_json TEXT,
                intensity REAL DEFAULT 0.5,
                unresolved REAL DEFAULT 1.0,
                state TEXT NOT NULL DEFAULT 'active',
                last_review_at REAL NOT NULL,
                next_review_at REAL,
                consecutive_no_progress_rounds INTEGER DEFAULT 0,
                version INTEGER DEFAULT 1,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_mot_state_review ON motivation_episodes (state, next_review_at)")
            cursor.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_mot_dedup ON motivation_episodes (kind, object_ref, origin_event_id)")

            # 2. conflict_episodes 表
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS conflict_episodes (
                conflict_id TEXT PRIMARY KEY,
                scope_json TEXT NOT NULL,
                motivation_ids_json TEXT,
                norm_refs_json TEXT,
                interpretation_ids_json TEXT,
                alternatives_json TEXT NOT NULL,
                selected_alternative_id TEXT,
                outcome_refs_json TEXT,
                state TEXT NOT NULL DEFAULT 'open',
                version INTEGER DEFAULT 1,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_conf_state ON conflict_episodes (state)")

            # 3. reflection_commits 表
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS reflection_commits (
                commit_id TEXT PRIMARY KEY,
                task_id TEXT NOT NULL,
                call_id TEXT NOT NULL,
                input_snapshot_hash TEXT,
                proposal_hash TEXT,
                expected_task_version INTEGER,
                expected_run_epoch INTEGER,
                status TEXT NOT NULL,
                rejection_code TEXT,
                referenced_ids_json TEXT,
                changed_record_versions_json TEXT,
                created_at REAL NOT NULL,
                UNIQUE(task_id, call_id, proposal_hash)
            )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_refl_status ON reflection_commits (status)")

            # 4. budget_reservations 表
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS budget_reservations (
                reservation_id TEXT PRIMARY KEY,
                actor_scope_json TEXT,
                task_id TEXT,
                call_or_action_id TEXT NOT NULL,
                category TEXT NOT NULL,
                window_key TEXT NOT NULL,
                reserved_units INTEGER NOT NULL,
                actual_units INTEGER,
                status TEXT NOT NULL,
                policy_version INTEGER DEFAULT 1,
                created_at REAL NOT NULL,
                settled_at REAL,
                UNIQUE(call_or_action_id, category)
            )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_budget_window ON budget_reservations (window_key, status)")

            # 5. model_call_provenance 表
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS model_call_provenance (
                call_id TEXT PRIMARY KEY,
                session_id TEXT,
                task_id TEXT,
                run_epoch INTEGER,
                stimulus_seq INTEGER,
                input_hash TEXT,
                output_hash TEXT,
                provider_request_id TEXT,
                mode TEXT,
                schema_valid INTEGER DEFAULT 1,
                consumed_by TEXT
            )
            """)

            # 6. interpretations 字段扩充
            interp_cols = {r[1] for r in cursor.execute("PRAGMA table_info(interpretations)")}
            if "version" not in interp_cols:
                cursor.execute("ALTER TABLE interpretations ADD COLUMN version INTEGER DEFAULT 1")
            if "support_evidence_ids_json" not in interp_cols:
                cursor.execute("ALTER TABLE interpretations ADD COLUMN support_evidence_ids_json TEXT")
            if "alternative_group_id" not in interp_cols:
                cursor.execute("ALTER TABLE interpretations ADD COLUMN alternative_group_id TEXT")
            if "scope_json" not in interp_cols:
                cursor.execute("ALTER TABLE interpretations ADD COLUMN scope_json TEXT")
            if "validity_reason" not in interp_cols:
                cursor.execute("ALTER TABLE interpretations ADD COLUMN validity_reason TEXT")

            # 7. association_applications 字段扩充
            assoc_app_cols = {r[1] for r in cursor.execute("PRAGMA table_info(association_applications)")}
            for col_name, decl in (
                ("decision_id", "TEXT"),
                ("candidate_action_ids_json", "TEXT"),
                ("baseline_choice", "TEXT"),
                ("final_choice", "TEXT"),
                ("outcome_evidence_ids_json", "TEXT"),
                ("evaluation_mode", "TEXT")
            ):
                if col_name not in assoc_app_cols:
                    cursor.execute(f"ALTER TABLE association_applications ADD COLUMN {col_name} {decl}")

            # 8. learned_associations 字段扩充
            learned_cols = {r[1] for r in cursor.execute("PRAGMA table_info(learned_associations)")}
            for col_name, decl in (
                ("validation_status", "TEXT DEFAULT 'legacy_unvalidated'"),
                ("validation_case_ids_json", "TEXT"),
                ("trigger_predicate", "TEXT"),
                ("exception_predicate", "TEXT"),
                ("evidence_generation", "INTEGER DEFAULT 1")
            ):
                if col_name not in learned_cols:
                    cursor.execute(f"ALTER TABLE learned_associations ADD COLUMN {col_name} {decl}")

            cursor.execute("INSERT OR REPLACE INTO schema_migrations (version, applied_at) VALUES (?, ?)", (self.CURRENT_SCHEMA_VERSION, time.time()))
            conn.commit()

    def ensure_session(self, session_id: str):
        now = time.time()
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT session_id FROM sessions WHERE session_id = ?", (session_id,))
            if not cursor.fetchone():
                cursor.execute(
                    "INSERT INTO sessions (session_id, created_at, updated_at, pending_verification, version) VALUES (?, ?, ?, ?, 1)",
                    (session_id, now, now, None)
                )
            conn.commit()

    # =========================================================================
    # P0: 全量原始消息落盘、分页回读与旧片段导入
    # =========================================================================
    def get_next_message_seq(self, session_id: str) -> int:
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT COALESCE(MAX(seq), 0) + 1 AS next_seq FROM messages WHERE session_id = ?", (session_id,))
            row = cursor.fetchone()
            return int(row["next_seq"]) if row else 1

    def add_message(
        self,
        session_id: str,
        role: str,
        content: str,
        is_fragment: bool = False,
        unreadable: bool = False,
        metadata: Optional[Dict[str, Any]] = None,
        message_id: Optional[str] = None,
        *,
        source_event: Optional[EventRecord] = None,
    ) -> Dict[str, Any]:
        """原子落盘一条带 session_id、message_id、role、序号、时间和原始正文的消息"""
        self.ensure_session(session_id)
        now = time.time()
        seq = self.get_next_message_seq(session_id)
        msg_id = message_id or f"msg_{session_id}_{seq}_{int(now*1000)}"
        event = source_event or EventRecord(
            event_id=f"evt_{msg_id}",
            session_id=session_id,
            source_platform="user_chat" if role == "user" else "assistant_reply",
            source_account="user" if role == "user" else "assistant",
            source_message_id=msg_id,
            timestamp=now,
            metadata=metadata or {},
        )

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT OR REPLACE INTO messages
            (message_id, session_id, seq, role, content, timestamp, is_fragment, unreadable, metadata_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                msg_id,
                session_id,
                seq,
                role,
                content,
                now,
                1 if is_fragment else 0,
                1 if unreadable else 0,
                json.dumps(metadata or {}, ensure_ascii=False)
            ))
            # 建立对应事件引用
            cursor.execute("""
            INSERT OR IGNORE INTO events
            (event_id, owner_id, session_id, source_platform, source_account, source_message_id, target_object_id, timestamp, raw_content, raw_reference_id, version, metadata_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                event.event_id,
                event.owner_id,
                session_id,
                event.source_platform,
                event.source_account,
                event.source_message_id,
                event.target_object_id,
                event.timestamp,
                content,
                msg_id,
                event.version,
                json.dumps(event.metadata, ensure_ascii=False)
            ))
            cursor.execute("UPDATE sessions SET updated_at = ?, version = version + 1 WHERE session_id = ?", (now, session_id))
            conn.commit()

        return {
            "message_id": msg_id,
            "event_id": event.event_id,
            "session_id": session_id,
            "seq": seq,
            "role": role,
            "content": content,
            "timestamp": now,
            "is_fragment": is_fragment,
            "unreadable": unreadable,
            "metadata": metadata or {}
        }

    def get_messages_paged(
        self,
        session_id: str,
        page: int = 1,
        page_size: int = 20,
        order: str = "ASC"
    ) -> Dict[str, Any]:
        """分页获取原始对话记录"""
        offset = max(0, (page - 1) * page_size)
        sort_order = "DESC" if order.upper() == "DESC" else "ASC"
        
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT COUNT(*) AS total FROM messages WHERE session_id = ?", (session_id,))
            total = int(cursor.fetchone()["total"])

            cursor.execute(f"""
            SELECT * FROM messages
            WHERE session_id = ?
            ORDER BY seq {sort_order}
            LIMIT ? OFFSET ?
            """, (session_id, page_size, offset))
            
            rows = cursor.fetchall()
            items = []
            for r in rows:
                meta = {}
                if r["metadata_json"]:
                    try:
                        meta = json.loads(r["metadata_json"])
                    except Exception:
                        pass
                items.append({
                    "message_id": r["message_id"],
                    "session_id": r["session_id"],
                    "seq": r["seq"],
                    "role": r["role"],
                    "content": r["content"],
                    "timestamp": r["timestamp"],
                    "is_fragment": bool(r["is_fragment"]),
                    "unreadable": bool(r["unreadable"]),
                    "metadata": meta
                })

        return {
            "session_id": session_id,
            "total": total,
            "page": page,
            "page_size": page_size,
            "items": items,
            "messages": items
        }

    def get_recent_messages(self, session_id: str, limit: int = 8) -> List[Dict[str, str]]:
        """获取指定会话最近的若干条对话记录 (时间正序 ASC，适配 Prompt 对话流)"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            SELECT role, content FROM messages
            WHERE session_id = ?
            ORDER BY seq DESC
            LIMIT ?
            """, (session_id, limit))
            rows = cursor.fetchall()
            return [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]

    def get_message(self, message_id: str, caller_session_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """按 ID 查询单条消息完整原文，带跨会话越权检查与来源状态识别"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM messages WHERE message_id = ?", (message_id,))
            r = cursor.fetchone()
            if not r:
                return None
            if caller_session_id and r["session_id"] != caller_session_id:
                raise PermissionError(f"越权访问: 消息属于会话 [{r['session_id']}]，调用方会话为 [{caller_session_id}]")
            meta = {}
            if r["metadata_json"]:
                try:
                    meta = json.loads(r["metadata_json"])
                except Exception:
                    pass
            is_frag = bool(r["is_fragment"])
            is_unread = bool(r["unreadable"])
            raw_status = "unreadable" if is_unread else ("fragment" if is_frag else "intact")
            return {
                "message_id": r["message_id"],
                "session_id": r["session_id"],
                "seq": r["seq"],
                "role": r["role"],
                "content": r["content"],
                "timestamp": r["timestamp"],
                "is_fragment": is_frag,
                "unreadable": is_unread,
                "raw_status": raw_status,
                "metadata": meta
            }

    def import_legacy_chat_history(self, session_id: str, chat_history: List[Dict[str, str]]):
        """将旧状态已有短历史按稳定 ID 一次性导入，并标为历史片段 (is_fragment=1)"""
        self.ensure_session(session_id)
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT COUNT(*) AS cnt FROM messages WHERE session_id = ?", (session_id,))
            if cursor.fetchone()["cnt"] > 0:
                # 已有消息记录，不再重复迁移
                return

            now = time.time()
            for idx, msg in enumerate(chat_history):
                seq = idx + 1
                role = msg.get("role", "user")
                cnt = msg.get("content", "")
                m_id = f"msg_legacy_{session_id}_{seq}"
                cursor.execute("""
                INSERT OR IGNORE INTO messages
                (message_id, session_id, seq, role, content, timestamp, is_fragment, unreadable, metadata_json)
                VALUES (?, ?, ?, ?, ?, ?, 1, 0, ?)
                """, (
                    m_id,
                    session_id,
                    seq,
                    role,
                    cnt,
                    now - (len(chat_history) - idx) * 5.0,
                    json.dumps({"migrated_from": "chat_history_v1"}, ensure_ascii=False)
                ))
            conn.commit()

    # =========================================================================
    # 待核验事项与证据
    # =========================================================================
    def get_pending_verification(self, session_id: str) -> Optional[str]:
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT pending_verification FROM sessions WHERE session_id = ?", (session_id,))
            row = cursor.fetchone()
            if row and row["pending_verification"]:
                return str(row["pending_verification"])
        return None

    def set_pending_verification(self, session_id: str, pending_verification: Optional[str]):
        now = time.time()
        self.ensure_session(session_id)
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE sessions SET pending_verification = ?, updated_at = ?, version = version + 1 WHERE session_id = ?",
                (pending_verification, now, session_id)
            )
            conn.commit()

    def add_evidence(self, session_id: str, round_number: int, evidence: EvidenceItem):
        self.ensure_session(session_id)
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT OR REPLACE INTO evidences 
            (evidence_id, session_id, round_number, source, content, verified, timestamp, metadata_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                evidence.evidence_id,
                session_id,
                round_number,
                evidence.source,
                evidence.content,
                1 if evidence.verified else 0,
                evidence.timestamp,
                json.dumps(evidence.metadata, ensure_ascii=False)
            ))
            conn.commit()

    def list_evidences(self, session_id: str, limit: Optional[int] = None) -> List[EvidenceItem]:
        evs: List[EvidenceItem] = []
        with self._get_connection() as conn:
            cursor = conn.cursor()
            if limit is None:
                cursor.execute("SELECT * FROM evidences WHERE session_id = ? ORDER BY timestamp ASC", (session_id,))
            else:
                cursor.execute("SELECT * FROM evidences WHERE session_id = ? ORDER BY timestamp DESC,rowid DESC LIMIT ?", (session_id, max(1, min(1000, int(limit)))))
            for r in cursor.fetchall():
                meta = {}
                try:
                    if r["metadata_json"]:
                        meta = json.loads(r["metadata_json"])
                except Exception:
                    pass
                evs.append(EvidenceItem(
                    evidence_id=r["evidence_id"],
                    source=r["source"],
                    content=r["content"],
                    verified=bool(r["verified"]),
                    timestamp=r["timestamp"],
                    metadata={**meta, 'session_id': session_id}
                ))
        if limit is not None:
            evs.reverse()
        return evs

    def record_action(
        self,
        session_id: str,
        round_number: int,
        action_id: str,
        tool_name: str,
        params: Dict[str, Any],
        status: str,
        result: Any
    ):
        self.ensure_session(session_id)
        now = time.time()
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT OR REPLACE INTO actions
            (action_id, session_id, round_number, tool_name, params_json, status, result_json, timestamp)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                action_id,
                session_id,
                round_number,
                tool_name,
                json.dumps(params, ensure_ascii=False),
                status,
                json.dumps(result, ensure_ascii=False) if result is not None else None,
                now
            ))
            conn.commit()

    # =========================================================================
    # P0: 三份状态快照 (state_before, state_fast_pass, state_after) 与独立 event_id
    # =========================================================================
    def record_round_settlement(
        self,
        session_id: str,
        round_number: int,
        stimulus: str,
        speech: str,
        monologue: str,
        state_before: Dict[str, Any],
        state_after: Dict[str, Any],
        decision: EgoDecision,
        decision_trace: DecisionTrace,
        action_info: Optional[Dict[str, Any]] = None,
        state_fast_pass: Optional[Dict[str, Any]] = None,
        event_id: Optional[str] = None,
        user_message_id: Optional[str] = None,
        assistant_message_id: Optional[str] = None
    ):
        """短时原子事务记录一轮完整的输入、三份状态快照、决策、动作与演变"""
        self.ensure_session(session_id)
        now = time.time()
        round_id = f"rnd_{session_id}_{round_number}_{int(now*1000)}"

        with self._get_connection() as conn:
            cursor = conn.cursor()
            # 1. 记录轮次 (含三份快照与关联消息 ID)
            cursor.execute("""
            INSERT OR REPLACE INTO rounds
            (round_id, session_id, round_number, timestamp, stimulus, speech, monologue,
             state_before_json, state_fast_pass_json, state_after_json, event_id, user_message_id, assistant_message_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                round_id,
                session_id,
                round_number,
                now,
                stimulus,
                speech,
                monologue,
                json.dumps(state_before, ensure_ascii=False),
                json.dumps(state_fast_pass or state_before, ensure_ascii=False),
                json.dumps(state_after, ensure_ascii=False),
                event_id,
                user_message_id,
                assistant_message_id
            ))

            # 2. 记录动作 (如有)
            if action_info and action_info.get("action_id"):
                cursor.execute("""
                INSERT OR REPLACE INTO actions
                (action_id, session_id, round_number, tool_name, params_json, status, result_json, timestamp)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    action_info["action_id"],
                    session_id,
                    round_number,
                    action_info.get("tool", "tool"),
                    json.dumps(action_info.get("params", {}), ensure_ascii=False),
                    action_info.get("status", "unknown"),
                    json.dumps(action_info.get("result"), ensure_ascii=False),
                    now
                ))

            # 3. 记录决策轨迹
            cursor.execute("""
            INSERT OR REPLACE INTO decision_traces
            (trace_id, session_id, round_number, timestamp, intent, evidence_ids_json, pending_question, feedback_source, trace_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                decision_trace.trace_id,
                session_id,
                round_number,
                now,
                str(decision.intent.value if hasattr(decision.intent, "value") else decision.intent),
                json.dumps(decision.evidence_ids, ensure_ascii=False),
                decision.pending_question,
                decision_trace.feedback_source,
                json.dumps(decision_trace.model_dump(), ensure_ascii=False)
            ))

            # 4. 更新会话中的待核验事项
            cursor.execute(
                "UPDATE sessions SET pending_verification = ?, updated_at = ?, version = version + 1 WHERE session_id = ?",
                (decision_trace.pending_verification, now, session_id)
            )

            conn.commit()

    def list_traces(self, session_id: str, limit: int = 30) -> List[Dict[str, Any]]:
        traces: List[Dict[str, Any]] = []
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT trace_json FROM decision_traces WHERE session_id = ? ORDER BY round_number DESC LIMIT ?",
                (session_id, limit)
            )
            for r in cursor.fetchall():
                try:
                    traces.append(json.loads(r["trace_json"]))
                except Exception:
                    pass
        return traces

    def get_round_replay(self, session_id: str, round_number: int) -> Optional[Dict[str, Any]]:
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM rounds WHERE session_id = ? AND round_number = ?",
                (session_id, round_number)
            )
            r = cursor.fetchone()
            if not r:
                return None
            return {
                "round_id": r["round_id"],
                "round_number": r["round_number"],
                "stimulus": r["stimulus"],
                "speech": r["speech"],
                "monologue": r["monologue"],
                "event_id": r["event_id"] if "event_id" in r.keys() else None,
                "user_message_id": r["user_message_id"] if "user_message_id" in r.keys() else None,
                "assistant_message_id": r["assistant_message_id"] if "assistant_message_id" in r.keys() else None,
                "state_before": json.loads(r["state_before_json"]) if r["state_before_json"] else {},
                "state_fast_pass": json.loads(r["state_fast_pass_json"]) if ("state_fast_pass_json" in r.keys() and r["state_fast_pass_json"]) else {},
                "state_after": json.loads(r["state_after_json"]) if r["state_after_json"] else {}
            }

    # =========================================================================
    # P1 任务循环持久化支持
    # =========================================================================
    def save_task(self, task: TaskRecord):
        """持久化任务记录 (支持 2026-11-09 规范字段)"""
        self.ensure_session(task.session_id)
        now = time.time()
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT OR REPLACE INTO tasks (
                task_id, session_id, round_number, goal, status,
                pending_items_json, evidence_ids_json, attempted_actions_json,
                budget_json, call_sequence, created_at, updated_at, source_event_id,
                task_version, lease_epoch, lease_until, worker_id, next_step,
                next_run_at, retry_count, max_retries, waiting_condition_json,
                waiting_user_spec_json, blocked_reason, priority, step_count,
                last_error, resolution, active_skill, stop_reason
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                task.task_id,
                task.session_id,
                task.round_number,
                task.goal,
                task.status.value if hasattr(task.status, "value") else str(task.status),
                json.dumps(task.pending_items, ensure_ascii=False),
                json.dumps(task.evidence_ids, ensure_ascii=False),
                json.dumps(task.attempted_actions, ensure_ascii=False),
                json.dumps(task.budget.model_dump() if hasattr(task.budget, "model_dump") else task.budget, ensure_ascii=False),
                task.call_sequence,
                task.created_at or now,
                now,
                task.source_event_id,
                task.task_version,
                task.lease_epoch,
                task.lease_until,
                task.worker_id,
                task.next_step,
                task.next_run_at,
                task.retry_count,
                task.max_retries,
                json.dumps(task.waiting_condition, ensure_ascii=False) if task.waiting_condition else None,
                json.dumps(task.waiting_user_spec, ensure_ascii=False) if task.waiting_user_spec else None,
                task.blocked_reason,
                task.priority,
                task.step_count,
                task.last_error,
                task.resolution,
                task.active_skill,
                task.stop_reason
            ))
            journal = getattr(self, '_experience_journal', None)
            if journal:
                journal.append_in_transaction(conn, task)

    def _row_to_task(self, r: sqlite3.Row) -> TaskRecord:
        b_data = json.loads(r["budget_json"]) if r["budget_json"] else {}
        budget = TaskBudget(**b_data) if isinstance(b_data, dict) else TaskBudget()
        
        # 安全读取可能缺失的可选列
        keys = r.keys()
        return TaskRecord(
            task_id=r["task_id"],
            session_id=r["session_id"],
            source_event_id=r["source_event_id"] if "source_event_id" in keys else None,
            round_number=r["round_number"] or 0,
            goal=r["goal"],
            status=TaskStateEnum(r["status"]) if r["status"] in [e.value for e in TaskStateEnum] else TaskStateEnum.RUNNING,
            pending_items=json.loads(r["pending_items_json"]) if r["pending_items_json"] else [],
            evidence_ids=json.loads(r["evidence_ids_json"]) if r["evidence_ids_json"] else [],
            attempted_actions=json.loads(r["attempted_actions_json"]) if r["attempted_actions_json"] else [],
            budget=budget,
            call_sequence=r["call_sequence"] or 0,
            created_at=r["created_at"],
            updated_at=r["updated_at"],
            task_version=r["task_version"] if "task_version" in keys and r["task_version"] is not None else 1,
            lease_epoch=r["lease_epoch"] if "lease_epoch" in keys and r["lease_epoch"] is not None else 0,
            lease_until=r["lease_until"] if "lease_until" in keys else None,
            worker_id=r["worker_id"] if "worker_id" in keys else None,
            next_step=r["next_step"] if "next_step" in keys else None,
            next_run_at=r["next_run_at"] if "next_run_at" in keys else None,
            retry_count=r["retry_count"] if "retry_count" in keys and r["retry_count"] is not None else 0,
            max_retries=r["max_retries"] if "max_retries" in keys and r["max_retries"] is not None else 3,
            waiting_condition=json.loads(r["waiting_condition_json"]) if "waiting_condition_json" in keys and r["waiting_condition_json"] else None,
            waiting_user_spec=json.loads(r["waiting_user_spec_json"]) if "waiting_user_spec_json" in keys and r["waiting_user_spec_json"] else None,
            blocked_reason=r["blocked_reason"] if "blocked_reason" in keys else None,
            priority=r["priority"] if "priority" in keys and r["priority"] is not None else 50,
            step_count=r["step_count"] if "step_count" in keys and r["step_count"] is not None else 0,
            last_error=r["last_error"] if "last_error" in keys else None,
            resolution=r["resolution"] if "resolution" in keys else None,
            active_skill=r["active_skill"] if "active_skill" in keys else None,
            stop_reason=r["stop_reason"] if "stop_reason" in keys else None
        )

    def get_task(self, task_id: str) -> Optional[TaskRecord]:
        """根据 task_id 获取任务记录"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,))
            r = cursor.fetchone()
            if not r:
                return None
            return self._row_to_task(r)

    def get_active_task(self, session_id: str) -> Optional[TaskRecord]:
        """获取当前会话正在进行或挂起的可恢复任务"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            SELECT * FROM tasks 
            WHERE session_id = ? AND status IN ('running', 'paused_budget', 'needs_input', 'blocked')
            ORDER BY updated_at DESC LIMIT 1
            """, (session_id,))
            r = cursor.fetchone()
            if not r:
                return None
            return self._row_to_task(r)

    def list_tasks(self, session_id: Optional[str] = None, status: Optional[str] = None, limit: int = 50) -> List[TaskRecord]:
        """列出任务记录"""
        tasks: List[TaskRecord] = []
        sql = "SELECT * FROM tasks"
        params: List[Any] = []
        conditions = []
        if session_id:
            conditions.append("session_id = ?")
            params.append(session_id)
        if status:
            conditions.append("status = ?")
            params.append(status)
        if conditions:
            sql += " WHERE " + " AND ".join(conditions)
        sql += " ORDER BY updated_at DESC LIMIT ?"
        params.append(limit)

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(sql, tuple(params))
            for r in cursor.fetchall():
                try:
                    tasks.append(self._row_to_task(r))
                except Exception:
                    pass
        return tasks

    # =========================================================================
    # P2 关系记忆、联系人与渠道偏好持久化支持
    # =========================================================================
    def save_contact(self, contact: ContactRecord):
        """保存或更新联系人偏好配置"""
        now = time.time()
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT OR REPLACE INTO contacts (
                contact_id, name, allowed_channels_json, quiet_hours_json,
                cooldown_interval, last_contacted_at, channel_affinity_json,
                context_affinity_json, shared_events_json, revoked, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                contact.contact_id,
                contact.name,
                json.dumps(contact.allowed_channels, ensure_ascii=False),
                json.dumps(contact.quiet_hours, ensure_ascii=False),
                contact.cooldown_interval,
                contact.last_contacted_at,
                json.dumps(contact.channel_affinity, ensure_ascii=False),
                json.dumps(contact.context_affinity, ensure_ascii=False),
                json.dumps(contact.shared_events, ensure_ascii=False),
                1 if contact.revoked else 0,
                now
            ))

    def _row_to_contact(self, r: sqlite3.Row) -> ContactRecord:
        return ContactRecord(
            contact_id=r["contact_id"],
            name=r["name"],
            allowed_channels=json.loads(r["allowed_channels_json"]) if r["allowed_channels_json"] else ["qq", "web_chat"],
            quiet_hours=json.loads(r["quiet_hours_json"]) if r["quiet_hours_json"] else ["23:00-08:00"],
            cooldown_interval=r["cooldown_interval"] if r["cooldown_interval"] is not None else 1800.0,
            last_contacted_at=r["last_contacted_at"],
            channel_affinity=json.loads(r["channel_affinity_json"]) if r["channel_affinity_json"] else {"qq": 0.5, "web_chat": 0.5},
            context_affinity=json.loads(r["context_affinity_json"]) if r["context_affinity_json"] else {},
            shared_events=json.loads(r["shared_events_json"]) if r["shared_events_json"] else [],
            revoked=bool(r["revoked"])
        )

    def get_contact(self, contact_id: str) -> Optional[ContactRecord]:
        """根据 contact_id 查询联系人记录"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM contacts WHERE contact_id = ?", (contact_id,))
            r = cursor.fetchone()
            if not r:
                return None
            return self._row_to_contact(r)

    def list_contacts(self) -> List[ContactRecord]:
        """查询所有联系人列表"""
        contacts: List[ContactRecord] = []
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM contacts ORDER BY updated_at DESC")
            for r in cursor.fetchall():
                try:
                    contacts.append(self._row_to_contact(r))
                except Exception:
                    pass
        return contacts

    def record_outreach_attempt(self, attempt: RelationOutreachAttempt):
        """记录主动联系尝试 (出队或投递)"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT OR REPLACE INTO relation_attempts (
                attempt_id, contact_id, channel, context_tag,
                message_content, status, failure_reason, feedback_id, timestamp
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                attempt.attempt_id,
                attempt.contact_id,
                attempt.channel,
                attempt.context_tag,
                attempt.message_content,
                attempt.status,
                attempt.failure_reason,
                attempt.feedback_id,
                attempt.timestamp or time.time()
            ))

    def update_outreach_attempt(
        self,
        attempt_id: str,
        status: str,
        failure_reason: Optional[str] = None,
        feedback_id: Optional[str] = None
    ):
        """更新主动联系尝试状态"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            UPDATE relation_attempts
            SET status = ?, failure_reason = ?, feedback_id = ?
            WHERE attempt_id = ?
            """, (status, failure_reason, feedback_id, attempt_id))

    def list_outreach_attempts(self, contact_id: Optional[str] = None, limit: int = 50) -> List[RelationOutreachAttempt]:
        """列出主动联系尝试记录"""
        attempts: List[RelationOutreachAttempt] = []
        sql = "SELECT * FROM relation_attempts"
        params: List[Any] = []
        if contact_id:
            sql += " WHERE contact_id = ?"
            params.append(contact_id)
        sql += " ORDER BY timestamp DESC LIMIT ?"
        params.append(limit)

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(sql, tuple(params))
            for r in cursor.fetchall():
                try:
                    attempts.append(RelationOutreachAttempt(
                        attempt_id=r["attempt_id"],
                        contact_id=r["contact_id"],
                        channel=r["channel"],
                        context_tag=r["context_tag"],
                        message_content=r["message_content"],
                        status=r["status"],
                        failure_reason=r["failure_reason"],
                        feedback_id=r["feedback_id"],
                        timestamp=r["timestamp"]
                    ))
                except Exception:
                    pass
        return attempts

    def record_relation_feedback(self, fb: RelationFeedbackEvent) -> bool:
        """记录关系互动反馈，若 feedback_id 已存在则返回 False 防止重复累积"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT 1 FROM relation_feedbacks WHERE feedback_id = ?", (fb.feedback_id,))
            if cursor.fetchone():
                return False  # 已存在，防重

            cursor.execute("""
            INSERT INTO relation_feedbacks (
                feedback_id, contact_id, channel, context_tag,
                feedback_type, feedback_text, timestamp
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (
                fb.feedback_id,
                fb.contact_id,
                fb.channel,
                fb.context_tag,
                fb.feedback_type,
                fb.feedback_text,
                fb.timestamp or time.time()
            ))
            return True

    def list_relation_feedbacks(self, contact_id: Optional[str] = None, limit: int = 50) -> List[RelationFeedbackEvent]:
        """列出关系反馈记录"""
        feedbacks: List[RelationFeedbackEvent] = []
        sql = "SELECT * FROM relation_feedbacks"
        params: List[Any] = []
        if contact_id:
            sql += " WHERE contact_id = ?"
            params.append(contact_id)
        sql += " ORDER BY timestamp DESC LIMIT ?"
        params.append(limit)

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(sql, tuple(params))
            for r in cursor.fetchall():
                try:
                    feedbacks.append(RelationFeedbackEvent(
                        feedback_id=r["feedback_id"],
                        contact_id=r["contact_id"],
                        channel=r["channel"],
                        context_tag=r["context_tag"],
                        feedback_type=r["feedback_type"],
                        feedback_text=r["feedback_text"] or "",
                        timestamp=r["timestamp"]
                    ))
                except Exception:
                    pass
        return feedbacks

    # =========================================================================
    # 外部应用实施路线图 (Inbound Events, Session Bindings, Proactive Tasks, Outbound)
    # =========================================================================

    def save_inbound_event(self, event: InboundEventRecord) -> bool:
        """
        保存渠道入站事件并执行唯一去重:
        若 channel + bot_account + platform_message_id 已存在，则返回 False，
        否则写入并返回 True。
        """
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            SELECT 1 FROM inbound_events
            WHERE channel = ? AND bot_account = ? AND platform_message_id = ?
            """, (event.channel, event.bot_account, event.platform_message_id))
            if cursor.fetchone():
                return False  # 重复事件，成功识别并去重

            cursor.execute("""
            INSERT INTO inbound_events (
                event_id, channel, bot_account, session_type,
                sender_id, platform_message_id, content, timestamp, status, raw_data_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                event.event_id,
                event.channel,
                event.bot_account,
                event.session_type,
                event.sender_id,
                event.platform_message_id,
                event.content,
                event.timestamp or time.time(),
                event.status,
                json.dumps(event.raw_data, ensure_ascii=False)
            ))
            return True

    def get_inbound_event(self, event_id: str) -> Optional[InboundEventRecord]:
        """按 ID 查询入站事件"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM inbound_events WHERE event_id = ?", (event_id,))
            r = cursor.fetchone()
            if not r:
                return None
            return InboundEventRecord(
                event_id=r["event_id"],
                channel=r["channel"],
                bot_account=r["bot_account"],
                session_type=r["session_type"],
                sender_id=r["sender_id"],
                platform_message_id=r["platform_message_id"],
                content=r["content"],
                timestamp=r["timestamp"],
                status=r["status"],
                raw_data=json.loads(r["raw_data_json"]) if r["raw_data_json"] else {}
            )

    def get_or_create_session_binding(
        self,
        channel: str,
        bot_account: str,
        sender_id: str,
        timezone: str = "Asia/Ulaanbaatar"
    ) -> SessionBindingRecord:
        """
        根据渠道、机器人登录账号与私聊对象解析稳定内部 session_id，严格隔离 Web 与不同私聊
        """
        binding_key = f"{channel}:{bot_account}:{sender_id}"
        now = time.time()
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM session_bindings WHERE binding_key = ?", (binding_key,))
            r = cursor.fetchone()
            if r:
                return SessionBindingRecord(
                    binding_key=r["binding_key"],
                    channel=r["channel"],
                    bot_account=r["bot_account"],
                    sender_id=r["sender_id"],
                    internal_session_id=r["internal_session_id"],
                    timezone=r["timezone"] or timezone,
                    enabled=bool(r["enabled"]),
                    created_at=r["created_at"],
                    updated_at=r["updated_at"]
                )

            internal_sid = f"sess_{channel}_{bot_account}_{sender_id}"
            cursor.execute("""
            INSERT OR IGNORE INTO session_bindings (
                binding_key, channel, bot_account, sender_id,
                internal_session_id, timezone, enabled, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)
            """, (binding_key, channel, bot_account, sender_id, internal_sid, timezone, now, now))

            cursor.execute("SELECT * FROM session_bindings WHERE binding_key = ?", (binding_key,))
            r = cursor.fetchone()
            
            # 同时确保该 internal_session 在 sessions 表中存在
            cursor.execute("SELECT 1 FROM sessions WHERE session_id = ?", (internal_sid,))
            if not cursor.fetchone():
                cursor.execute(
                    "INSERT OR IGNORE INTO sessions (session_id, created_at, updated_at, pending_verification, version) VALUES (?, ?, ?, ?, 1)",
                    (internal_sid, now, now, None)
                )

            if r:
                return SessionBindingRecord(
                    binding_key=r["binding_key"],
                    channel=r["channel"],
                    bot_account=r["bot_account"],
                    sender_id=r["sender_id"],
                    internal_session_id=r["internal_session_id"],
                    timezone=r["timezone"] or timezone,
                    enabled=bool(r["enabled"]),
                    created_at=r["created_at"],
                    updated_at=r["updated_at"]
                )
            return SessionBindingRecord(
                binding_key=binding_key,
                channel=channel,
                bot_account=bot_account,
                sender_id=sender_id,
                internal_session_id=internal_sid,
                timezone=timezone,
                enabled=True,
                created_at=now,
                updated_at=now
            )

    def save_proactive_task(self, task_or_type: Union[ProactiveTaskRecord, str] = None, *, if_missing=False, **kwargs):
        """保存主动触发任务 (约定提醒 / 话题回访)"""
        now = time.time()
        if isinstance(task_or_type, ProactiveTaskRecord):
            task = task_or_type
        else:
            kw = dict(kwargs)
            if isinstance(task_or_type, str):
                kw["task_type"] = task_or_type
            if "trigger_id" not in kw:
                import uuid
                kw["trigger_id"] = f"trig_{int(now*1000)}_{uuid.uuid4().hex[:6]}"
            if "content" not in kw and "content_payload" in kw:
                cp = kw.pop("content_payload")
                kw["content"] = cp.get("text", "") if isinstance(cp, dict) else str(cp)
            if "contact_id" not in kw and "sender_id" in kw:
                kw["contact_id"] = kw.get("sender_id")
            task = ProactiveTaskRecord(**kw)

        with self._get_connection() as conn:
            cursor = conn.cursor()
            conflict = "IGNORE" if if_missing else "REPLACE"
            cursor.execute(f"""
            INSERT OR {conflict} INTO proactive_tasks (
                trigger_id, task_type, session_id, contact_id, channel,
                content, due_time, expire_time, status, cancel_reason,
                timezone, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                task.trigger_id,
                task.task_type.value if hasattr(task.task_type, "value") else str(task.task_type),
                task.session_id,
                task.contact_id,
                task.channel,
                task.content,
                task.due_time,
                task.expire_time,
                task.status,
                task.cancel_reason,
                task.timezone,
                task.created_at or now,
                now
            ))

    def get_proactive_task(self, trigger_id: str) -> Optional[Dict[str, Any]]:
        """按 ID 查询主动任务"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM proactive_tasks WHERE trigger_id = ?", (trigger_id,))
            r = cursor.fetchone()
            if not r:
                return None
            res = dict(r)
            res["task_id"] = r["trigger_id"]
            return res

    def list_proactive_tasks(
        self,
        status: Optional[str] = None,
        task_type: Optional[str] = None,
        session_id: Optional[str] = None,
        limit: int = 50
    ) -> List[Dict[str, Any]]:
        """查询主动任务列表 (支持按状态、类型、会话筛选)"""
        tasks = []
        sql = "SELECT * FROM proactive_tasks"
        conds = []
        params = []
        if status:
            conds.append("status = ?")
            params.append(status)
        if task_type:
            conds.append("task_type = ?")
            params.append(task_type)
        if session_id:
            conds.append("session_id = ?")
            params.append(session_id)
        if conds:
            sql += " WHERE " + " AND ".join(conds)
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(sql, tuple(params))
            for r in cursor.fetchall():
                t_dict = dict(r)
                t_dict["task_id"] = r["trigger_id"]
                tasks.append(t_dict)
        return tasks

    def list_due_proactive_tasks(self, now_ts: float, limit: int = 20) -> List[ProactiveTaskRecord]:
        """查询到达触发时间且待处理的主动任务"""
        tasks = []
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            SELECT * FROM proactive_tasks
            WHERE status = 'pending' AND due_time <= ?
            ORDER BY due_time ASC LIMIT ?
            """, (now_ts, limit))
            for r in cursor.fetchall():
                tasks.append(ProactiveTaskRecord(
                    trigger_id=r["trigger_id"],
                    task_type=ProactiveTaskType(r["task_type"]),
                    session_id=r["session_id"],
                    contact_id=r["contact_id"],
                    channel=r["channel"],
                    content=r["content"],
                    due_time=r["due_time"],
                    expire_time=r["expire_time"],
                    status=r["status"],
                    cancel_reason=r["cancel_reason"],
                    timezone=r["timezone"],
                    created_at=r["created_at"],
                    updated_at=r["updated_at"]
                ))
        return tasks

    def cancel_pending_follow_ups_for_session(
        self,
        session_id: str,
        contact_id: Optional[str] = None,
        cancel_reason: str = "user_interacted_earlier"
    ) -> int:
        """
        当用户在同一会话中提前发来新消息时，根据路线图规范自动取消关联的未执行回访任务
        """
        now = time.time()
        with self._get_connection() as conn:
            cursor = conn.cursor()
            if contact_id:
                cursor.execute("""
                UPDATE proactive_tasks
                SET status = 'cancelled', cancel_reason = ?, updated_at = ?
                WHERE session_id = ? AND contact_id = ? AND task_type = 'follow_up' AND status IN ('pending', 'claimed')
                """, (cancel_reason, now, session_id, contact_id))
            else:
                cursor.execute("""
                UPDATE proactive_tasks
                SET status = 'cancelled', cancel_reason = ?, updated_at = ?
                WHERE session_id = ? AND task_type = 'follow_up' AND status IN ('pending', 'claimed')
                """, (cancel_reason, now, session_id))
            return cursor.rowcount

    def claim_due_proactive_task(self, trigger_id: str, now_ts: float) -> bool:
        """Only one worker can claim this pending, due delivery."""
        with self._get_connection() as conn:
            return conn.execute(
                "UPDATE proactive_tasks SET status = 'claimed', updated_at = ? "
                "WHERE trigger_id = ? AND status = 'pending' AND due_time <= ?",
                (time.time(), trigger_id, now_ts),
            ).rowcount == 1

    def begin_proactive_dispatch(self, trigger_id: str) -> bool:
        """An incoming message can cancel a follow-up until it enters dispatch."""
        with self._get_connection() as conn:
            return conn.execute(
                "UPDATE proactive_tasks SET status = 'dispatching', updated_at = ? "
                "WHERE trigger_id = ? AND status = 'claimed'",
                (time.time(), trigger_id),
            ).rowcount == 1

    def update_proactive_task_status(
        self,
        trigger_id: str,
        status: str,
        cancel_reason: Optional[str] = None,
        *,
        expected_status: Optional[str] = None,
    ):
        """更新主动任务状态 (如 claimed, completed, expired, cancelled)"""
        now = time.time()
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            UPDATE proactive_tasks
            SET status = ?, cancel_reason = COALESCE(?, cancel_reason), updated_at = ?
            WHERE trigger_id = ? AND (? IS NULL OR status = ?)
            """, (status, cancel_reason, now, trigger_id, expected_status, expected_status))

    def defer_proactive_task(
        self,
        trigger_id: str,
        new_due_time: float,
        reason: Optional[str] = None
    ):
        """延后主动任务下次可发送时间，保留原任务 ID 和有效期"""
        now = time.time()
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            UPDATE proactive_tasks
            SET status = 'pending', due_time = ?, cancel_reason = COALESCE(?, cancel_reason), updated_at = ?
            WHERE trigger_id = ? AND status = 'claimed'
            """, (new_due_time, reason, now, trigger_id))

    def save_outbound_message(self, msg: OutboundMessageRecord):
        """将出站消息原子落盘至出站账本 (保护 executing/unknown/终态不被覆盖回 queued)"""
        now = time.time()
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT status FROM outbound_messages WHERE outbound_id = ?", (msg.outbound_id,))
            existing = cursor.fetchone()
            if existing:
                curr_status = existing["status"]
                # 普通保存不得将已有 executing / unknown / 终态逆向覆盖回 queued
                if msg.status == "queued" and curr_status in ("executing", "unknown", "delivered", "accepted", "succeeded", "failed", "suppressed"):
                    return
            cursor.execute("""
            INSERT OR REPLACE INTO outbound_messages (
                outbound_id, session_id, contact_id, channel,
                source_event_id, trigger_task_id, content, status,
                platform_id, failure_reason, attempts, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                msg.outbound_id,
                msg.session_id,
                msg.contact_id,
                msg.channel,
                msg.source_event_id,
                msg.trigger_task_id,
                msg.content,
                msg.status,
                msg.platform_id,
                msg.failure_reason,
                msg.attempts,
                msg.created_at or now,
                now
            ))

    def update_outbound_status(
        self,
        outbound_id: str,
        status: str,
        platform_id: Optional[str] = None,
        failure_reason: Optional[str] = None,
        inc_attempt: bool = False
    ):
        """更新出站消息状态与平台回执"""
        now = time.time()
        with self._get_connection() as conn:
            cursor = conn.cursor()
            sql = "UPDATE outbound_messages SET status = ?, updated_at = ?"
            params: List[Any] = [status, now]
            if platform_id is not None:
                sql += ", platform_id = ?"
                params.append(platform_id)
            if failure_reason is not None:
                sql += ", failure_reason = ?"
                params.append(failure_reason)
            if inc_attempt:
                sql += ", attempts = attempts + 1"
            sql += " WHERE outbound_id = ?"
            params.append(outbound_id)
            cursor.execute(sql, tuple(params))

    def recover_orphaned_leases(self, lease_timeout_sec: float = 30.0, now_ts: Optional[float] = None) -> List[str]:
        """孤儿租约回收: 将长时间停留在 executing 状态的无响应记录安全转换为 unknown，避免永久阻塞"""
        now = now_ts or time.time()
        threshold = now - lease_timeout_sec
        recovered = []
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT outbound_id FROM outbound_messages WHERE status = 'executing' AND updated_at < ?",
                (threshold,)
            )
            rows = cursor.fetchall()
            for r in rows:
                oid = r["outbound_id"]
                cursor.execute(
                    "UPDATE outbound_messages SET status = 'unknown', failure_reason = 'lease_expired_orphan', updated_at = ? WHERE outbound_id = ? AND status = 'executing'",
                    (now, oid)
                )
                if cursor.rowcount > 0:
                    recovered.append(oid)
        return recovered

    def list_unreconciled_outbounds(self) -> List[OutboundMessageRecord]:
        """获取所有处于 unknown 待核验/对账状态的出站消息"""
        return self.list_outbound_messages(status="unknown", limit=100)

    def reconcile_outbound(
        self,
        outbound_id: str,
        target_status: str,
        platform_id: Optional[str] = None,
        reason: Optional[str] = None,
        now_ts: Optional[float] = None
    ) -> bool:
        """显式核验与处置 unknown 出站记录，杜绝无限盲重发"""
        now = now_ts or time.time()
        with self._get_connection() as conn:
            cursor = conn.cursor()
            sql = "UPDATE outbound_messages SET status = ?, failure_reason = ?, updated_at = ?"
            params: List[Any] = [target_status, reason or "reconciled", now]
            if platform_id is not None:
                sql += ", platform_id = ?"
                params.append(platform_id)
            sql += " WHERE outbound_id = ?"
            params.append(outbound_id)
            cursor.execute(sql, tuple(params))
            return cursor.rowcount > 0

    def claim_outbound_execution(
        self,
        outbound_id: str,
        session_id: str,
        contact_id: str,
        channel: str,
        content: str,
        source_event_id: Optional[str] = None,
        now_ts: Optional[float] = None
    ) -> Tuple[bool, str, Optional[OutboundMessageRecord]]:
        """
        跨实例/跨线程原子抢占出站动作执行权 (在发起任何 HTTP/设备 I/O 前预落盘):
        返回 (can_execute, reason, existing_record)
        - 若已存在成功记录且参数一致，返回 (False, 'reused_persisted_receipt', rec)
        - 若存在记录但参数(contact_id, channel, content)不一致，返回 (False, 'parameter_mismatch', rec)
        - 若记录处于 queued 状态，原子 CAS 抢占转换为 executing，返回 (True, 'claimed_queued', rec)
        - 若记录已处于 executing/unknown 状态，返回 (False, 'already_in_progress', rec)
        - 若不存在，原子 INSERT 初始 executing 状态，返回 (True, 'acquired_new', None)
        """
        now = now_ts or time.time()
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM outbound_messages WHERE outbound_id = ?", (outbound_id,))
            r = cursor.fetchone()
            if r:
                rec = OutboundMessageRecord(
                    outbound_id=r["outbound_id"],
                    session_id=r["session_id"],
                    contact_id=r["contact_id"],
                    channel=r["channel"],
                    source_event_id=r["source_event_id"],
                    trigger_task_id=r["trigger_task_id"],
                    content=r["content"],
                    status=r["status"],
                    platform_id=r["platform_id"],
                    failure_reason=r["failure_reason"],
                    attempts=r["attempts"],
                    created_at=r["created_at"],
                    updated_at=r["updated_at"]
                )
                if str(rec.contact_id) != str(contact_id) or str(rec.channel) != str(channel) or str(rec.content) != str(content):
                    return False, "parameter_mismatch", rec
                if rec.status in ("delivered", "accepted", "succeeded", "simulated"):
                    return False, "reused_persisted_receipt", rec
                if rec.status == "queued":
                    cursor.execute(
                        "UPDATE outbound_messages SET status = 'executing', updated_at = ? WHERE outbound_id = ? AND status = 'queued'",
                        (now, outbound_id)
                    )
                    if cursor.rowcount > 0:
                        return True, "claimed_queued", rec
                    else:
                        return False, "already_in_progress", rec
                if rec.status in ("executing", "unknown"):
                    return False, "already_in_progress", rec
                return False, "failed_previous", rec

            # 不存在记录，原子尝试插入 executing
            try:
                cursor.execute("""
                INSERT INTO outbound_messages (
                    outbound_id, session_id, contact_id, channel, source_event_id,
                    content, status, platform_id, attempts, failure_reason,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'executing', NULL, 0, NULL, ?, ?)
                """, (outbound_id, session_id, contact_id, channel, source_event_id, content, now, now))
                return True, "acquired_new", None
            except sqlite3.IntegrityError:
                # 并发插入冲突，重新读取
                cursor.execute("SELECT * FROM outbound_messages WHERE outbound_id = ?", (outbound_id,))
                r2 = cursor.fetchone()
                if r2:
                    rec2 = OutboundMessageRecord(
                        outbound_id=r2["outbound_id"],
                        session_id=r2["session_id"],
                        contact_id=r2["contact_id"],
                        channel=r2["channel"],
                        source_event_id=r2["source_event_id"],
                        trigger_task_id=r2["trigger_task_id"],
                        content=r2["content"],
                        status=r2["status"],
                        platform_id=r2["platform_id"],
                        failure_reason=r2["failure_reason"],
                        attempts=r2["attempts"],
                        created_at=r2["created_at"],
                        updated_at=r2["updated_at"]
                    )
                    return False, "already_in_progress", rec2
                return False, "already_in_progress", None

    def get_outbound_message(self, outbound_id: str) -> Optional[OutboundMessageRecord]:
        """按 ID 查询出站记录"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM outbound_messages WHERE outbound_id = ?", (outbound_id,))
            r = cursor.fetchone()
            if not r:
                return None
            return OutboundMessageRecord(
                outbound_id=r["outbound_id"],
                session_id=r["session_id"],
                contact_id=r["contact_id"],
                channel=r["channel"],
                source_event_id=r["source_event_id"],
                trigger_task_id=r["trigger_task_id"],
                content=r["content"],
                status=r["status"],
                platform_id=r["platform_id"],
                failure_reason=r["failure_reason"],
                attempts=r["attempts"],
                created_at=r["created_at"],
                updated_at=r["updated_at"]
            )

    def list_outbound_messages(
        self,
        session_id: Optional[str] = None,
        status: Optional[str] = None,
        channel: Optional[str] = None,
        contact_id: Optional[str] = None,
        recipient_id: Optional[str] = None,
        limit: int = 50
    ) -> List[OutboundMessageRecord]:
        """查询出站消息列表"""
        msgs = []
        sql = "SELECT * FROM outbound_messages"
        conds = []
        params = []
        if session_id:
            conds.append("session_id = ?")
            params.append(session_id)
        if status:
            conds.append("status = ?")
            params.append(status)
        if channel:
            conds.append("channel = ?")
            params.append(channel)
        target_c_id = contact_id or recipient_id
        if target_c_id:
            conds.append("contact_id = ?")
            params.append(target_c_id)
        if conds:
            sql += " WHERE " + " AND ".join(conds)
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(sql, tuple(params))
            for r in cursor.fetchall():
                msgs.append(OutboundMessageRecord(
                    outbound_id=r["outbound_id"],
                    session_id=r["session_id"],
                    contact_id=r["contact_id"],
                    channel=r["channel"],
                    source_event_id=r["source_event_id"],
                    trigger_task_id=r["trigger_task_id"],
                    content=r["content"],
                    status=r["status"],
                    platform_id=r["platform_id"],
                    failure_reason=r["failure_reason"],
                    attempts=r["attempts"],
                    created_at=r["created_at"],
                    updated_at=r["updated_at"]
                ))
        return msgs

    # -------------------------------------------------------------
    # 通用事件 (EventRecord) 持久化与去重查询
    # -------------------------------------------------------------
    def save_event(self, event: EventRecord) -> bool:
        """保存事件，重复拉取按 (source_platform, source_account, source_message_id, version) 去重"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            if event.source_message_id:
                cursor.execute("""
                SELECT event_id FROM events
                WHERE source_platform = ? AND source_account = ? AND source_message_id = ? AND version = ?
                """, (event.source_platform, event.source_account, event.source_message_id, event.version))
                existing = cursor.fetchone()
                if existing:
                    return False
            cursor.execute("""
            INSERT OR REPLACE INTO events
            (event_id, owner_id, session_id, source_platform, source_account, source_message_id, target_object_id, timestamp, raw_content, raw_reference_id, version, metadata_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                event.event_id,
                event.owner_id,
                event.session_id,
                event.source_platform,
                event.source_account,
                event.source_message_id,
                event.target_object_id,
                event.timestamp,
                event.raw_content,
                event.raw_reference_id,
                event.version,
                json.dumps(event.metadata or {}, ensure_ascii=False)
            ))
            return True

    def get_event(self, event_id: str, caller_session_id: Optional[str] = None) -> Optional[EventRecord]:
        """按 ID 查询事件，支持会话隔离边界"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM events WHERE event_id = ?", (event_id,))
            r = cursor.fetchone()
            if not r:
                return None
            if caller_session_id and r["session_id"] != caller_session_id:
                raise PermissionError(f"越权访问: 事件属于会话 [{r['session_id']}]，调用方会话为 [{caller_session_id}]")
            meta = json.loads(r["metadata_json"]) if r["metadata_json"] else {}
            return EventRecord(
                event_id=r["event_id"],
                owner_id=r["owner_id"],
                session_id=r["session_id"],
                source_platform=r["source_platform"],
                source_account=r["source_account"],
                source_message_id=r["source_message_id"],
                target_object_id=r["target_object_id"],
                timestamp=r["timestamp"],
                raw_content=r["raw_content"],
                raw_reference_id=r["raw_reference_id"],
                version=r["version"],
                metadata=meta
            )

    def list_events(
        self,
        session_id: Optional[str] = None,
        target_object_id: Optional[str] = None,
        source_platform: Optional[str] = None,
        limit: int = 50
    ) -> List[EventRecord]:
        conds = []
        params = []
        if session_id:
            conds.append("session_id = ?")
            params.append(session_id)
        if target_object_id:
            conds.append("target_object_id = ?")
            params.append(target_object_id)
        if source_platform:
            conds.append("source_platform = ?")
            params.append(source_platform)
        sql = "SELECT * FROM events"
        if conds:
            sql += " WHERE " + " AND ".join(conds)
        sql += " ORDER BY timestamp DESC LIMIT ?"
        params.append(limit)

        events = []
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(sql, tuple(params))
            for r in cursor.fetchall():
                meta = json.loads(r["metadata_json"]) if r["metadata_json"] else {}
                events.append(EventRecord(
                    event_id=r["event_id"],
                    owner_id=r["owner_id"],
                    session_id=r["session_id"],
                    source_platform=r["source_platform"],
                    source_account=r["source_account"],
                    source_message_id=r["source_message_id"],
                    target_object_id=r["target_object_id"],
                    timestamp=r["timestamp"],
                    raw_content=r["raw_content"],
                    raw_reference_id=r["raw_reference_id"],
                    version=r["version"],
                    metadata=meta
                ))
        return events

    # -------------------------------------------------------------
    # 待续事项 (PendingIntentRecord) 与修订记录
    # -------------------------------------------------------------
    def save_pending_intent(self, intent: PendingIntentRecord) -> bool:
        """保存待续事项，校验状态与版本"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT OR REPLACE INTO pending_intents
            (intent_id, kind, scope, target_object, origin_motivation, topic_or_draft, evidence_ids_json, next_review_ts, action_condition, status, version, session_id, created_at, updated_at, metadata_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                intent.intent_id,
                intent.kind,
                intent.scope,
                intent.target_object,
                intent.origin_motivation,
                intent.topic_or_draft,
                json.dumps(intent.evidence_ids),
                intent.next_review_ts,
                intent.action_condition,
                intent.status.value if hasattr(intent.status, "value") else str(intent.status),
                intent.version,
                intent.session_id,
                intent.created_at,
                intent.updated_at,
                json.dumps(intent.metadata or {}, ensure_ascii=False)
            ))
            return True

    def get_pending_intent(self, intent_id: str) -> Optional[PendingIntentRecord]:
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM pending_intents WHERE intent_id = ?", (intent_id,))
            r = cursor.fetchone()
            if not r:
                return None
            return self._row_to_pending_intent(r)

    def _row_to_pending_intent(self, r: sqlite3.Row) -> PendingIntentRecord:
        ev_ids = json.loads(r["evidence_ids_json"]) if r["evidence_ids_json"] else []
        meta = json.loads(r["metadata_json"]) if r["metadata_json"] else {}
        return PendingIntentRecord(
            intent_id=r["intent_id"],
            kind=r["kind"],
            scope=r["scope"],
            target_object=r["target_object"],
            origin_motivation=r["origin_motivation"],
            topic_or_draft=r["topic_or_draft"],
            evidence_ids=ev_ids,
            next_review_ts=r["next_review_ts"],
            action_condition=r["action_condition"],
            status=IntentStatus(r["status"]),
            version=r["version"],
            session_id=r["session_id"],
            created_at=r["created_at"],
            updated_at=r["updated_at"],
            metadata=meta
        )

    def list_pending_intents(
        self,
        session_id: Optional[str] = None,
        target_object: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 50
    ) -> List[PendingIntentRecord]:
        conds = []
        params = []
        if session_id:
            conds.append("session_id = ?")
            params.append(session_id)
        if target_object:
            conds.append("target_object = ?")
            params.append(target_object)
        if status:
            conds.append("status = ?")
            params.append(status)
        sql = "SELECT * FROM pending_intents"
        if conds:
            sql += " WHERE " + " AND ".join(conds)
        sql += " ORDER BY updated_at DESC LIMIT ?"
        params.append(limit)
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(sql, tuple(params))
            return [self._row_to_pending_intent(r) for r in cursor.fetchall()]

    def record_intent_revision(self, rev: IntentRevisionRecord) -> bool:
        """记录事项修订，同一事件对同一事项的相同追加具备唯一键防重"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT OR IGNORE INTO intent_revisions
            (revision_id, intent_id, event_id, old_version, new_version, field_changed, old_value_json, new_value_json, reason, timestamp)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                rev.revision_id,
                rev.intent_id,
                rev.event_id,
                rev.old_version,
                rev.new_version,
                rev.field_changed,
                json.dumps(rev.old_value, ensure_ascii=False),
                json.dumps(rev.new_value, ensure_ascii=False),
                rev.reason,
                rev.timestamp
            ))
            return cursor.rowcount > 0

    def save_task_step(self, step: TaskStepRecord):
        """保存任务步骤记录"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT OR REPLACE INTO task_steps (
                step_id, task_id, action_id, attempt_id, input_summary,
                status, evidence_refs_json, next_step, cost_tokens,
                cost_duration_sec, task_version, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                step.step_id,
                step.task_id,
                step.action_id,
                step.attempt_id,
                step.input_summary,
                step.status,
                json.dumps(step.evidence_refs, ensure_ascii=False),
                step.next_step,
                step.cost_tokens,
                step.cost_duration_sec,
                step.task_version,
                step.created_at
            ))

    def list_task_steps(self, task_id: str) -> List[TaskStepRecord]:
        """查询指定任务已提交的所有执行步骤"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            SELECT * FROM task_steps WHERE task_id = ? ORDER BY created_at ASC
            """, (task_id,))
            rows = cursor.fetchall()
            steps = []
            for r in rows:
                ev_refs = json.loads(r["evidence_refs_json"]) if r["evidence_refs_json"] else []
                steps.append(TaskStepRecord(
                    step_id=r["step_id"],
                    task_id=r["task_id"],
                    action_id=r["action_id"],
                    attempt_id=r["attempt_id"] or "1",
                    input_summary=r["input_summary"] or "",
                    status=r["status"],
                    evidence_refs=ev_refs,
                    next_step=r["next_step"],
                    cost_tokens=r["cost_tokens"] or 0,
                    cost_duration_sec=r["cost_duration_sec"] or 0.0,
                    task_version=r["task_version"] or 1,
                    created_at=r["created_at"]
                ))
            return steps

    def list_intent_revisions(self, intent_id: str) -> List[IntentRevisionRecord]:
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM intent_revisions WHERE intent_id = ? ORDER BY new_version ASC", (intent_id,))
            res = []
            for r in cursor.fetchall():
                res.append(IntentRevisionRecord(
                    revision_id=r["revision_id"],
                    intent_id=r["intent_id"],
                    event_id=r["event_id"],
                    old_version=r["old_version"],
                    new_version=r["new_version"],
                    field_changed=r["field_changed"],
                    old_value=json.loads(r["old_value_json"]) if r["old_value_json"] else None,
                    new_value=json.loads(r["new_value_json"]) if r["new_value_json"] else None,
                    reason=r["reason"],
                    timestamp=r["timestamp"]
                ))
            return res

    # -------------------------------------------------------------
    # 行动审计记录 (ActionAuditRecord)
    # -------------------------------------------------------------
    def save_action_audit(self, action: ActionAuditRecord) -> bool:
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT OR REPLACE INTO action_audits
            (action_id, intent_id, intent_version, action_type, target, content, rule_verdict_json, execution_status, platform_receipt_json, feedback_ref, is_mock, idempotency_key, timestamp)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                action.action_id,
                action.intent_id,
                action.intent_version,
                action.action_type,
                action.target,
                action.content,
                json.dumps(action.rule_verdict, ensure_ascii=False),
                action.execution_status,
                json.dumps(action.platform_receipt or {}, ensure_ascii=False),
                action.feedback_ref,
                1 if action.is_mock else 0,
                action.idempotency_key,
                action.timestamp
            ))
            return True

    def get_action_audit(self, action_id: str) -> Optional[ActionAuditRecord]:
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM action_audits WHERE action_id = ?", (action_id,))
            r = cursor.fetchone()
            if not r:
                return None
            keys = r.keys()
            return ActionAuditRecord(
                action_id=r["action_id"],
                intent_id=r["intent_id"],
                intent_version=r["intent_version"],
                action_type=r["action_type"],
                target=r["target"],
                content=r["content"],
                rule_verdict=json.loads(r["rule_verdict_json"]) if r["rule_verdict_json"] else {},
                execution_status=r["execution_status"],
                platform_receipt=json.loads(r["platform_receipt_json"]) if r["platform_receipt_json"] else None,
                feedback_ref=r["feedback_ref"],
                is_mock=bool(r["is_mock"]),
                idempotency_key=r["idempotency_key"] if "idempotency_key" in keys else None,
                timestamp=r["timestamp"]
            )

    def get_action_audit_by_idempotency_key(self, idempotency_key: str) -> Optional[ActionAuditRecord]:
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM action_audits WHERE idempotency_key = ?", (idempotency_key,))
            r = cursor.fetchone()
            if not r:
                return None
            keys = r.keys()
            return ActionAuditRecord(
                action_id=r["action_id"],
                intent_id=r["intent_id"],
                intent_version=r["intent_version"],
                action_type=r["action_type"],
                target=r["target"],
                content=r["content"],
                rule_verdict=json.loads(r["rule_verdict_json"]) if r["rule_verdict_json"] else {},
                execution_status=r["execution_status"],
                platform_receipt=json.loads(r["platform_receipt_json"]) if r["platform_receipt_json"] else None,
                feedback_ref=r["feedback_ref"],
                is_mock=bool(r["is_mock"]),
                idempotency_key=r["idempotency_key"] if "idempotency_key" in keys else None,
                timestamp=r["timestamp"]
            )

    def list_action_audits(self, intent_id: Optional[str] = None, limit: int = 50) -> List[ActionAuditRecord]:
        conds = []
        params = []
        if intent_id:
            conds.append("intent_id = ?")
            params.append(intent_id)
        sql = "SELECT * FROM action_audits"
        if conds:
            sql += " WHERE " + " AND ".join(conds)
        sql += " ORDER BY timestamp DESC LIMIT ?"
        params.append(limit)
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(sql, tuple(params))
            res = []
            for r in cursor.fetchall():
                res.append(ActionAuditRecord(
                    action_id=r["action_id"],
                    intent_id=r["intent_id"],
                    intent_version=r["intent_version"],
                    action_type=r["action_type"],
                    target=r["target"],
                    content=r["content"],
                    rule_verdict=json.loads(r["rule_verdict_json"]) if r["rule_verdict_json"] else {},
                    execution_status=r["execution_status"],
                    platform_receipt=json.loads(r["platform_receipt_json"]) if r["platform_receipt_json"] else None,
                    feedback_ref=r["feedback_ref"],
                    is_mock=bool(r["is_mock"]),
                    timestamp=r["timestamp"]
                ))
            return res

    # -------------------------------------------------------------
    # 思考任务 (DeliberationTaskRecord) 与持久唤醒
    # -------------------------------------------------------------
    def save_deliberation_task(self, task: DeliberationTaskRecord, *, if_missing=False) -> bool:
        with self._get_connection() as conn:
            cursor = conn.cursor()
            conflict = "IGNORE" if if_missing else "REPLACE"
            cursor.execute(f"""
            INSERT OR {conflict} INTO deliberation_tasks
            (task_id, trigger_event_id, question, judgments_json, evidence_refs_json, pending_items_json, next_step, budget_json, version, status, session_id, created_at, updated_at, audit_reasons_json, claimed_by, claim_expires_at, dedup_key, stop_reason, retry_count)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                task.task_id,
                task.trigger_event_id,
                task.question,
                json.dumps(task.judgments, ensure_ascii=False),
                json.dumps(task.evidence_refs, ensure_ascii=False),
                json.dumps(task.pending_items, ensure_ascii=False),
                task.next_step,
                task.budget.model_dump_json(),
                task.version,
                task.status,
                task.session_id,
                task.created_at,
                task.updated_at,
                json.dumps(task.audit_reasons, ensure_ascii=False),
                task.claimed_by,
                task.claim_expires_at,
                task.dedup_key,
                task.stop_reason,
                task.retry_count
            ))
            return True

    def get_deliberation_task(self, task_id: str) -> Optional[DeliberationTaskRecord]:
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM deliberation_tasks WHERE task_id = ?", (task_id,))
            r = cursor.fetchone()
            if not r:
                return None
            budget_dict = json.loads(r["budget_json"]) if r["budget_json"] else {}
            keys = r.keys() if hasattr(r, "keys") else []
            return DeliberationTaskRecord(
                task_id=r["task_id"],
                trigger_event_id=r["trigger_event_id"],
                question=r["question"],
                judgments=json.loads(r["judgments_json"]) if r["judgments_json"] else [],
                evidence_refs=json.loads(r["evidence_refs_json"]) if r["evidence_refs_json"] else [],
                pending_items=json.loads(r["pending_items_json"]) if r["pending_items_json"] else [],
                next_step=r["next_step"],
                budget=TaskBudget(**budget_dict),
                version=r["version"],
                status=r["status"],
                session_id=r["session_id"],
                created_at=r["created_at"],
                updated_at=r["updated_at"],
                audit_reasons=json.loads(r["audit_reasons_json"]) if r["audit_reasons_json"] else [],
                claimed_by=r["claimed_by"] if "claimed_by" in keys else None,
                claim_expires_at=r["claim_expires_at"] if "claim_expires_at" in keys else None,
                dedup_key=r["dedup_key"] if "dedup_key" in keys else None,
                stop_reason=r["stop_reason"] if "stop_reason" in keys else None,
                retry_count=r["retry_count"] if "retry_count" in keys else 0
            )

    def list_deliberation_tasks(self, session_id: Optional[str] = None, status: Optional[str] = None, limit: int = 50) -> List[DeliberationTaskRecord]:
        conds = []
        params = []
        if session_id:
            conds.append("session_id = ?")
            params.append(session_id)
        if status:
            conds.append("status = ?")
            params.append(status)
        sql = "SELECT * FROM deliberation_tasks"
        if conds:
            sql += " WHERE " + " AND ".join(conds)
        sql += " ORDER BY updated_at DESC LIMIT ?"
        params.append(limit)
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(sql, tuple(params))
            res = []
            for r in cursor.fetchall():
                budget_dict = json.loads(r["budget_json"]) if r["budget_json"] else {}
                keys = r.keys() if hasattr(r, "keys") else []
                res.append(DeliberationTaskRecord(
                    task_id=r["task_id"],
                    trigger_event_id=r["trigger_event_id"],
                    question=r["question"],
                    judgments=json.loads(r["judgments_json"]) if r["judgments_json"] else [],
                    evidence_refs=json.loads(r["evidence_refs_json"]) if r["evidence_refs_json"] else [],
                    pending_items=json.loads(r["pending_items_json"]) if r["pending_items_json"] else [],
                    next_step=r["next_step"],
                    budget=TaskBudget(**budget_dict),
                    version=r["version"],
                    status=r["status"],
                    session_id=r["session_id"],
                    created_at=r["created_at"],
                    updated_at=r["updated_at"],
                    audit_reasons=json.loads(r["audit_reasons_json"]) if r["audit_reasons_json"] else [],
                    claimed_by=r["claimed_by"] if "claimed_by" in keys else None,
                    claim_expires_at=r["claim_expires_at"] if "claim_expires_at" in keys else None,
                    dedup_key=r["dedup_key"] if "dedup_key" in keys else None,
                    stop_reason=r["stop_reason"] if "stop_reason" in keys else None,
                    retry_count=r["retry_count"] if "retry_count" in keys else 0
                ))
            return res

    def claim_next_deliberation_task(
        self,
        worker_id: str,
        lease_sec: float = 30.0,
        session_id: Optional[str] = None,
        external_only: bool = False
    ) -> Optional[DeliberationTaskRecord]:
        """
        事务内按稳定顺序原子抢占下一个待运行思考任务:
        1. 状态为 running 或 ready；
        2. 未被领取或其领取已经超时失效；
        3. 乐观条件抢占更新 claimed_by 与 claim_expires_at。
        """
        now = time.time()
        expires_at = now + lease_sec
        with self._get_connection() as conn:
            cursor = conn.cursor()
            conds = ["(status IN ('running', 'ready', 'open'))"]
            params = [now]
            conds.append("(claimed_by IS NULL OR claim_expires_at IS NULL OR claim_expires_at < ?)")
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='cognitive_sessions'").fetchone():
                conds.append("""(COALESCE(dedup_key,'') NOT LIKE 'continuity:%' OR EXISTS (
                    SELECT 1 FROM cognitive_sessions c WHERE c.active_task_id=deliberation_tasks.task_id))""")
            if external_only:
                conds.append("EXISTS (SELECT 1 FROM cognitive_stimuli s WHERE s.task_id=deliberation_tasks.task_id AND s.status='pending')")
            if session_id:
                conds.append("session_id = ?")
                params.append(session_id)

            sql = f"""
            SELECT task_id, version FROM deliberation_tasks
            WHERE {" AND ".join(conds)}
            ORDER BY updated_at ASC, task_id ASC
            LIMIT 1
            """
            cursor.execute(sql, tuple(params))
            row = cursor.fetchone()
            if not row:
                return None

            cand_id = row["task_id"]
            cand_version = row["version"]

            # 原子抢占更新
            cursor.execute("""
            UPDATE deliberation_tasks
            SET claimed_by = ?, claim_expires_at = ?, updated_at = ?
            WHERE task_id = ? AND version = ? AND (claimed_by IS NULL OR claim_expires_at IS NULL OR claim_expires_at < ?)
            """, (worker_id, expires_at, now, cand_id, cand_version, now))

            if cursor.rowcount > 0:
                conn.commit()
                # 重新拉取完整对象
                return self.get_deliberation_task(cand_id)
            return None

    def commit_deliberation_task_turn(
        self,
        task: DeliberationTaskRecord,
        expected_version: int,
        worker_id: str,
        consumed_stimulus_ids: Optional[List[str]] = None
    ) -> bool:
        """
        仅在版本一致且属于当前领取者时提交当轮状态变更并递增版本。
        返回 False 说明发生乐观锁冲突 (前台产生了新变化或被抢占)。
        """
        now = time.time()
        task.updated_at = now
        new_version = expected_version + 1
        if task.status in ('open', 'ready', 'waiting', 'completed', 'aborted'):
            task.claimed_by = None
            task.claim_expires_at = None
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            UPDATE deliberation_tasks SET
                question = ?,
                judgments_json = ?,
                evidence_refs_json = ?,
                pending_items_json = ?,
                next_step = ?,
                budget_json = ?,
                version = ?,
                status = ?,
                session_id = ?,
                updated_at = ?,
                audit_reasons_json = ?,
                claimed_by = ?,
                claim_expires_at = ?,
                dedup_key = ?,
                stop_reason = ?,
                retry_count = ?
            WHERE task_id = ? AND version = ? AND (claimed_by = ? OR claimed_by IS NULL)
            """, (
                task.question,
                json.dumps(task.judgments, ensure_ascii=False),
                json.dumps(task.evidence_refs, ensure_ascii=False),
                json.dumps(task.pending_items, ensure_ascii=False),
                task.next_step,
                task.budget.model_dump_json(),
                new_version,
                task.status,
                task.session_id,
                now,
                json.dumps(task.audit_reasons, ensure_ascii=False),
                task.claimed_by,
                task.claim_expires_at,
                task.dedup_key,
                task.stop_reason,
                task.retry_count,
                task.task_id,
                expected_version,
                worker_id
            ))
            if cursor.rowcount > 0:
                task.version = new_version
                if consumed_stimulus_ids:
                    conn.executemany('''UPDATE cognitive_stimuli SET status='handled'
                        WHERE event_id=? AND task_id=? AND status='pending' ''',
                        [(event_id,task.task_id) for event_id in consumed_stimulus_ids])
                conn.commit()
                return True
            return False

    def reclaim_expired_deliberation_claims(self, now_ts: Optional[float] = None) -> int:
        """回收超期的领取"""
        now = now_ts or time.time()
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            UPDATE deliberation_tasks
            SET claimed_by = NULL, claim_expires_at = NULL, updated_at = ?
            WHERE (status = 'running' OR status = 'ready')
              AND claimed_by IS NOT NULL
              AND claim_expires_at IS NOT NULL
              AND claim_expires_at < ?
            """, (now, now))
            count = cursor.rowcount
            conn.commit()
            return count

    # -------------------------------------------------------------
    # 唤醒去重持久化 (DeliberationWakeupRecord)
    # -------------------------------------------------------------
    def get_deliberation_wakeup(self, dedup_key: str) -> Optional[DeliberationWakeupRecord]:
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM deliberation_wakeups WHERE dedup_key = ?", (dedup_key,))
            r = cursor.fetchone()
            if not r:
                return None
            return DeliberationWakeupRecord(
                dedup_key=r["dedup_key"],
                source=r["source"],
                scope=r["scope"],
                trigger_id=r["trigger_id"],
                purpose=r["purpose"],
                intent_id=r["intent_id"],
                review_version=r["review_version"],
                review_ts=r["review_ts"],
                task_id=r["task_id"],
                created_at=r["created_at"],
                updated_at=r["updated_at"]
            )

    def save_deliberation_wakeup(self, wakeup: DeliberationWakeupRecord) -> bool:
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT OR REPLACE INTO deliberation_wakeups
            (dedup_key, source, scope, trigger_id, purpose, intent_id, review_version, review_ts, task_id, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                wakeup.dedup_key,
                wakeup.source,
                wakeup.scope,
                wakeup.trigger_id,
                wakeup.purpose,
                wakeup.intent_id,
                wakeup.review_version,
                wakeup.review_ts,
                wakeup.task_id,
                wakeup.created_at,
                wakeup.updated_at
            ))
            conn.commit()
            return True

    def touch_deliberation_wakeup(self, dedup_key: str, now_ts: Optional[float] = None) -> bool:
        now = now_ts or time.time()
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("UPDATE deliberation_wakeups SET updated_at = ? WHERE dedup_key = ?", (now, dedup_key))
            conn.commit()
            return cursor.rowcount > 0

    def save_task_step(self, step: TaskStepRecord):
        """保存任务步骤记录"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT OR REPLACE INTO task_steps (
                step_id, task_id, action_id, attempt_id, input_summary,
                status, evidence_refs_json, next_step, cost_tokens,
                cost_duration_sec, task_version, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                step.step_id,
                step.task_id,
                step.action_id,
                step.attempt_id,
                step.input_summary,
                step.status,
                json.dumps(step.evidence_refs, ensure_ascii=False),
                step.next_step,
                step.cost_tokens,
                step.cost_duration_sec,
                step.task_version,
                step.created_at
            ))

    def list_task_steps(self, task_id: str) -> List[TaskStepRecord]:
        """查询指定任务已提交的所有执行步骤"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            SELECT * FROM task_steps WHERE task_id = ? ORDER BY created_at ASC
            """, (task_id,))
            rows = cursor.fetchall()
            steps = []
            for r in rows:
                ev_refs = json.loads(r["evidence_refs_json"]) if r["evidence_refs_json"] else []
                steps.append(TaskStepRecord(
                    step_id=r["step_id"],
                    task_id=r["task_id"],
                    action_id=r["action_id"],
                    attempt_id=r["attempt_id"] or "1",
                    input_summary=r["input_summary"] or "",
                    status=r["status"],
                    evidence_refs=ev_refs,
                    next_step=r["next_step"],
                    cost_tokens=r["cost_tokens"] or 0,
                    cost_duration_sec=r["cost_duration_sec"] or 0.0,
                    task_version=r["task_version"] or 1,
                    created_at=r["created_at"]
                ))
            return steps

    # -------------------------------------------------------------
    # 候选解释与假设 (InterpretationRecord) - 工单 2
    # -------------------------------------------------------------
    def save_interpretation(self, record: Any = None, **kwargs) -> InterpretationRecord:
        if record is None:
            data = dict(kwargs)
        elif isinstance(record, dict):
            data = {**record, **kwargs}
        elif isinstance(record, InterpretationRecord):
            data = record.model_dump()
            data.update(kwargs)
        else:
            raise TypeError("Expected InterpretationRecord or dict/kwargs")

        if "event_id" in data and "source_event_id" not in data:
            data["source_event_id"] = data.pop("event_id")
        if "primary_hypothesis" in data and "possible_meaning" not in data:
            data["possible_meaning"] = data.pop("primary_hypothesis")
        if "interpretation_id" not in data:
            data["interpretation_id"] = f"interp_{int(time.time()*1000)}"
        
        known_fields = {
            "interpretation_id", "producer", "source_event_id", "possible_meaning",
            "confidence", "status", "counter_evidence_ids", "support_evidence_ids",
            "alternative_group_id", "scope", "validity_reason", "target_object_id",
            "version", "created_at", "updated_at"
        }
        valid_data = {k: v for k, v in data.items() if k in known_fields}
        obj = InterpretationRecord(**valid_data)
        
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT OR REPLACE INTO interpretations
            (interpretation_id, producer, source_event_id, possible_meaning, confidence,
             status, counter_evidence_ids_json, target_object_id, version,
             support_evidence_ids_json, alternative_group_id, scope_json, validity_reason,
             created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                obj.interpretation_id,
                obj.producer,
                obj.source_event_id,
                obj.possible_meaning,
                obj.confidence,
                obj.status,
                json.dumps(obj.counter_evidence_ids, ensure_ascii=False),
                obj.target_object_id,
                getattr(obj, "version", 1),
                json.dumps(getattr(obj, "support_evidence_ids", []), ensure_ascii=False),
                getattr(obj, "alternative_group_id", None),
                json.dumps(getattr(obj, "scope", None), ensure_ascii=False) if getattr(obj, "scope", None) else None,
                getattr(obj, "validity_reason", None),
                obj.created_at,
                obj.updated_at
            ))
            conn.commit()
            return obj

    def revise_interpretation(
        self,
        interpretation_id: str,
        new_primary_hypothesis: Optional[str] = None,
        new_confidence: Optional[float] = None,
        added_evidence: Optional[List[str]] = None,
        revision_reason: Optional[str] = None,
        resolved: bool = True
    ) -> Optional[InterpretationRecord]:
        rec = self.get_interpretation(interpretation_id)
        if not rec:
            return None
        if new_primary_hypothesis:
            rec.possible_meaning = new_primary_hypothesis
        if new_confidence is not None:
            rec.confidence = new_confidence
        if added_evidence:
            for ev in added_evidence:
                if ev not in rec.counter_evidence_ids:
                    rec.counter_evidence_ids.append(ev)
        if resolved:
            rec.status = "resolved"
        rec.updated_at = time.time()
        self.save_interpretation(rec)
        return rec
    def _row_to_interpretation(self, r) -> InterpretationRecord:
        keys = r.keys() if hasattr(r, "keys") else []
        c_ids = json.loads(r["counter_evidence_ids_json"]) if r["counter_evidence_ids_json"] else []
        s_ids = json.loads(r["support_evidence_ids_json"]) if "support_evidence_ids_json" in keys and r["support_evidence_ids_json"] else []
        scope_d = json.loads(r["scope_json"]) if "scope_json" in keys and r["scope_json"] else None
        return InterpretationRecord(
            interpretation_id=r["interpretation_id"],
            producer=r["producer"],
            source_event_id=r["source_event_id"],
            possible_meaning=r["possible_meaning"],
            confidence=r["confidence"],
            status=r["status"],
            counter_evidence_ids=c_ids,
            support_evidence_ids=s_ids,
            alternative_group_id=r["alternative_group_id"] if "alternative_group_id" in keys else None,
            scope=scope_d,
            validity_reason=r["validity_reason"] if "validity_reason" in keys else None,
            target_object_id=r["target_object_id"],
            version=r["version"] if "version" in keys else 1,
            created_at=r["created_at"],
            updated_at=r["updated_at"]
        )

    def get_interpretation(self, interpretation_id: str) -> Optional[InterpretationRecord]:
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM interpretations WHERE interpretation_id = ?", (interpretation_id,))
            r = cursor.fetchone()
            if not r:
                return None
            return self._row_to_interpretation(r)

    def list_interpretations(
        self,
        source_event_id: Optional[str] = None,
        target_object_id: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 50
    ) -> List[InterpretationRecord]:
        conds = []
        params = []
        if source_event_id:
            conds.append("source_event_id = ?")
            params.append(source_event_id)
        if target_object_id:
            conds.append("target_object_id = ?")
            params.append(target_object_id)
        if status:
            conds.append("status = ?")
            params.append(status)
        sql = "SELECT * FROM interpretations"
        if conds:
            sql += " WHERE " + " AND ".join(conds)
        sql += " ORDER BY updated_at DESC LIMIT ?"
        params.append(limit)
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(sql, tuple(params))
            return [self._row_to_interpretation(r) for r in cursor.fetchall()]

    def refute_interpretation(self, interpretation_id: str, counter_evidence_id: str) -> bool:
        """用明确反证驳回假设并记录引用"""
        now = time.time()
        record = self.get_interpretation(interpretation_id)
        if not record:
            return False
        if counter_evidence_id not in record.counter_evidence_ids:
            record.counter_evidence_ids.append(counter_evidence_id)
        record.status = "refuted"
        record.updated_at = now
        return self.save_interpretation(record)

    # =========================================================================
    # P1 概念学习、版本不可变追溯、依赖关系与审计落盘
    # =========================================================================
    def save_concept(self, concept: ConceptRecord) -> bool:
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT INTO cognitive_concepts
            (concept_id, canonical_name, aliases_json, scope_id, active_version, status, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(concept_id) DO UPDATE SET
                canonical_name=excluded.canonical_name,
                aliases_json=excluded.aliases_json,
                scope_id=excluded.scope_id,
                active_version=excluded.active_version,
                status=excluded.status,
                updated_at=excluded.updated_at
            """, (
                concept.concept_id,
                concept.canonical_name,
                json.dumps(concept.aliases, ensure_ascii=False),
                concept.scope_id,
                concept.active_version,
                concept.status,
                concept.created_at,
                concept.updated_at
            ))
            return True

    def get_concept(self, concept_id: str, scope_id: Optional[str] = None) -> Optional[ConceptRecord]:
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM cognitive_concepts WHERE concept_id = ?", (concept_id,))
            row = cursor.fetchone()
            if not row:
                return None
            if scope_id is not None and row["scope_id"] != scope_id and row["scope_id"] != "global":
                return None
            return ConceptRecord(
                concept_id=row["concept_id"],
                canonical_name=row["canonical_name"],
                aliases=json.loads(row["aliases_json"]) if row["aliases_json"] else [],
                scope_id=row["scope_id"],
                active_version=row["active_version"],
                status=row["status"],
                created_at=row["created_at"],
                updated_at=row["updated_at"]
            )

    def get_concept_by_name(self, name: str, scope_id: Optional[str] = None) -> Optional[ConceptRecord]:
        with self._get_connection() as conn:
            cursor = conn.cursor()
            if scope_id and scope_id != "global":
                cursor.execute(
                    "SELECT * FROM cognitive_concepts WHERE canonical_name = ? AND (scope_id = ? OR scope_id = 'global') ORDER BY updated_at DESC",
                    (name, scope_id)
                )
                row = cursor.fetchone()
            elif scope_id == "global":
                cursor.execute("SELECT * FROM cognitive_concepts WHERE canonical_name = ? AND scope_id = 'global'", (name,))
                row = cursor.fetchone()
                if not row:
                    cursor.execute("SELECT * FROM cognitive_concepts WHERE canonical_name = ? AND status = 'active' ORDER BY updated_at DESC", (name,))
                    row = cursor.fetchone()
            else:
                cursor.execute("SELECT * FROM cognitive_concepts WHERE canonical_name = ? AND status = 'active' ORDER BY updated_at DESC", (name,))
                row = cursor.fetchone()
            if not row:
                return None
            return ConceptRecord(
                concept_id=row["concept_id"],
                canonical_name=row["canonical_name"],
                aliases=json.loads(row["aliases_json"]) if row["aliases_json"] else [],
                scope_id=row["scope_id"],
                active_version=row["active_version"],
                status=row["status"],
                created_at=row["created_at"],
                updated_at=row["updated_at"]
            )

    def list_active_concepts(self, scope_id: Optional[str] = None) -> List[ConceptRecord]:
        with self._get_connection() as conn:
            cursor = conn.cursor()
            if scope_id and scope_id != "global":
                cursor.execute("SELECT * FROM cognitive_concepts WHERE (scope_id = ? OR scope_id = 'global') AND status = 'active' ORDER BY canonical_name", (scope_id,))
                rows = cursor.fetchall()
            elif scope_id == "global":
                cursor.execute("SELECT * FROM cognitive_concepts WHERE scope_id = 'global' AND status = 'active' ORDER BY canonical_name")
                rows = cursor.fetchall()
                if not rows:
                    cursor.execute("SELECT * FROM cognitive_concepts WHERE status = 'active' ORDER BY canonical_name")
                    rows = cursor.fetchall()
            else:
                cursor.execute("SELECT * FROM cognitive_concepts WHERE status = 'active' ORDER BY canonical_name")
                rows = cursor.fetchall()

            res = []
            for row in rows:
                res.append(ConceptRecord(
                    concept_id=row["concept_id"],
                    canonical_name=row["canonical_name"],
                    aliases=json.loads(row["aliases_json"]) if row["aliases_json"] else [],
                    scope_id=row["scope_id"],
                    active_version=row["active_version"],
                    status=row["status"],
                    created_at=row["created_at"],
                    updated_at=row["updated_at"]
                ))
            return res

    def get_active_version(self, concept_id: str) -> Optional[ConceptVersionRecord]:
        concept = self.get_concept(concept_id)
        if not concept:
            return None
        return self.get_concept_version(concept_id, concept.active_version)

    def get_concept_version(self, concept_id: str, version: int) -> Optional[ConceptVersionRecord]:
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM concept_versions WHERE concept_id = ? AND version = ?", (concept_id, version))
            row = cursor.fetchone()
            if not row:
                return None
            return ConceptVersionRecord(
                version_id=row["version_id"],
                concept_id=row["concept_id"],
                version=row["version"],
                definition=row["definition"],
                condition_json=json.loads(row["condition_json"]) if row["condition_json"] else None,
                positive_examples=json.loads(row["positive_examples_json"]) if row["positive_examples_json"] else [],
                negative_examples=json.loads(row["negative_examples_json"]) if row["negative_examples_json"] else [],
                source_event_id=row["source_event_id"],
                replaces_version=row["replaces_version"],
                status=row["status"],
                change_reason=row["change_reason"] or "",
                created_at=row["created_at"]
            )

    def get_concept_versions(self, concept_id: str) -> List[ConceptVersionRecord]:
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM concept_versions WHERE concept_id = ? ORDER BY version ASC", (concept_id,))
            res = []
            for row in cursor.fetchall():
                res.append(ConceptVersionRecord(
                    version_id=row["version_id"],
                    concept_id=row["concept_id"],
                    version=row["version"],
                    definition=row["definition"],
                    condition_json=json.loads(row["condition_json"]) if row["condition_json"] else None,
                    positive_examples=json.loads(row["positive_examples_json"]) if row["positive_examples_json"] else [],
                    negative_examples=json.loads(row["negative_examples_json"]) if row["negative_examples_json"] else [],
                    source_event_id=row["source_event_id"],
                    replaces_version=row["replaces_version"],
                    status=row["status"],
                    change_reason=row["change_reason"] or "",
                    created_at=row["created_at"]
                ))
            return res

    def get_concept_relations(self, source_concept_id: str, source_version: Optional[int] = None) -> List[ConceptRelationRecord]:
        with self._get_connection() as conn:
            cursor = conn.cursor()
            if source_version is not None:
                cursor.execute("SELECT * FROM concept_relations WHERE source_concept_id = ? AND source_version = ? AND status = 'active'", (source_concept_id, source_version))
            else:
                cursor.execute("SELECT * FROM concept_relations WHERE source_concept_id = ? AND status = 'active'", (source_concept_id,))
            res = []
            for row in cursor.fetchall():
                res.append(ConceptRelationRecord(
                    relation_id=row["relation_id"],
                    source_concept_id=row["source_concept_id"],
                    source_version=row["source_version"],
                    relation_type=row["relation_type"],
                    target_concept_id=row["target_concept_id"],
                    target_version=row["target_version"],
                    condition_json=json.loads(row["condition_json"]) if row["condition_json"] else None,
                    source_event_id=row["source_event_id"],
                    status=row["status"],
                    created_at=row["created_at"]
                ))
            return res

    def commit_learning_proposal(
        self,
        proposal: Union[LearningProposal, Dict[str, Any]],
        proposer: str = "model",
        actor_scope: str = "global",
        event_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        原子提交概念学习提案 (遵循实施手册 4.1 & 11 节规范)
        支持:
        - 幂等性检查 (idempotency_key)
        - 作用域隔离与同名去重/版本自增
        - 结构化因果条件与依赖关系双写
        - 事务级原子性与失败审计落盘
        """
        if isinstance(proposal, dict):
            p = LearningProposal(**proposal)
        else:
            p = proposal

        ev_id = event_id or (p.source_event_ids[0] if p.source_event_ids else f"evt_learn_{int(time.time()*1000)}")
        scope_id = p.scope_id or actor_scope
        c_name = p.target.get("concept_name", "").strip()
        now = time.time()
        idem_key = f"{ev_id}:{p.operation}:{scope_id}:{c_name}"

        # 1. 检查幂等性
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM cognitive_learning_audit WHERE idempotency_key = ?", (idem_key,))
            existing_audit = cursor.fetchone()
            if existing_audit and existing_audit["status"] == "applied":
                return {
                    "success": True,
                    "idempotent": True,
                    "concept_id": existing_audit["concept_id"],
                    "version": existing_audit["version"],
                    "audit_id": existing_audit["audit_id"],
                    "status": "applied",
                    "message": "幂等重放，已存在先前提交成功记录"
                }

        # 2. 事务原子执行
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()

                # A. 查找是否已存在该概念
                cursor.execute("SELECT * FROM cognitive_concepts WHERE canonical_name = ? AND scope_id = ?", (c_name, scope_id))
                c_row = cursor.fetchone()

                if p.operation == "define_concept":
                    if c_row:
                        # 已存在同名概念
                        existing_concept_id = c_row["concept_id"]
                        curr_ver = int(c_row["active_version"])
                        # 检查当前版本定义是否一致
                        cursor.execute("SELECT definition FROM concept_versions WHERE concept_id = ? AND version = ?", (existing_concept_id, curr_ver))
                        v_row = cursor.fetchone()
                        if v_row and v_row["definition"] == p.definition:
                            # 完全相同直接复用
                            return {
                                "success": True,
                                "concept_id": existing_concept_id,
                                "version": curr_ver,
                                "status": "applied",
                                "message": "同名且定义完全一致，复用现有版本"
                            }
                        else:
                            # 定义冲突且非修订操作
                            raise ValueError(f"概念 '{c_name}' 在作用域 '{scope_id}' 已存在但定义不同，请使用 revise_definition 修订")
                    
                    concept_id = p.target.get("concept_id") or f"c_{uuid.uuid4().hex[:10]}"
                    version = 1
                    # 插入 cognitive_concepts
                    cursor.execute("""
                    INSERT INTO cognitive_concepts
                    (concept_id, canonical_name, aliases_json, scope_id, active_version, status, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, 'active', ?, ?)
                    """, (concept_id, c_name, json.dumps([], ensure_ascii=False), scope_id, version, now, now))

                elif p.operation == "revise_definition":
                    if not c_row:
                        raise ValueError(f"修订目标概念 '{c_name}' 不存在，无法修订")
                    concept_id = c_row["concept_id"]
                    curr_ver = int(c_row["active_version"])
                    expected_ver = p.target.get("expected_version")
                    if expected_ver is not None and expected_ver != curr_ver:
                        raise ValueError(f"修订版本冲突: 预期版本为 v{expected_ver}，当前库中为 v{curr_ver}")

                    version = curr_ver + 1
                    # 将旧版本标记为 superseded
                    cursor.execute("UPDATE concept_versions SET status = 'superseded' WHERE concept_id = ? AND version = ?", (concept_id, curr_ver))
                    # 更新 cognitive_concepts 的 active_version 与状态
                    c_status = 'revoked' if (p.operation == 'revoke' or p.definition == '[已撤销]') else 'active'
                    cursor.execute("UPDATE cognitive_concepts SET active_version = ?, status = ?, updated_at = ? WHERE concept_id = ?", (version, c_status, now, concept_id))

                else:
                    raise ValueError(f"不支持的学习操作: {p.operation}")

                # B. 插入 concept_versions
                version_id = f"ver_{concept_id}_{version}"
                cond_json_str = json.dumps(p.conditions, ensure_ascii=False) if p.conditions else None
                replaces_ver = p.replaces_version or (version - 1 if version > 1 else None)
                ver_status = 'revoked' if (p.operation == 'revoke' or p.definition == '[已撤销]') else 'active'
                cursor.execute("""
                INSERT INTO concept_versions
                (version_id, concept_id, version, definition, condition_json, positive_examples_json, negative_examples_json, source_event_id, replaces_version, status, change_reason, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    version_id,
                    concept_id,
                    version,
                    p.definition,
                    cond_json_str,
                    json.dumps([], ensure_ascii=False),
                    json.dumps([], ensure_ascii=False),
                    ev_id,
                    replaces_ver,
                    ver_status,
                    p.reason,
                    now
                ))

                # C. 处理关联关系 (concept_relations)
                # 通用提取条件中的 matches / concept_id 目标概念 (绝不硬编码验收词)
                related_names = list(p.related_concept_names)
                if isinstance(p.conditions, dict):
                    sub_list = p.conditions.get("all") or p.conditions.get("any") or [p.conditions]
                    for sub_c in sub_list:
                        if isinstance(sub_c, dict):
                            m_target = sub_c.get("matches") or sub_c.get("concept_id")
                            if m_target and m_target not in related_names and m_target != c_name:
                                related_names.append(m_target)

                for dep_name in related_names:
                    cursor.execute("SELECT concept_id, active_version FROM cognitive_concepts WHERE canonical_name = ? AND scope_id = ?", (dep_name, scope_id))
                    dep_row = cursor.fetchone()
                    if dep_row:
                        rel_id = f"rel_{concept_id}_{version}_{dep_row['concept_id']}"
                        cursor.execute("""
                        INSERT INTO concept_relations
                        (relation_id, source_concept_id, source_version, relation_type, target_concept_id, target_version, condition_json, source_event_id, status, created_at)
                        VALUES (?, ?, ?, 'composite_rule', ?, ?, ?, ?, 'active', ?)
                        """, (
                            rel_id,
                            concept_id,
                            version,
                            dep_row["concept_id"],
                            dep_row["active_version"],
                            cond_json_str,
                            ev_id,
                            now
                        ))

                # D. 写入成功的审计记录
                audit_id = f"aud_{int(now*1000)}_{uuid.uuid4().hex[:6]}"
                cursor.execute("""
                INSERT INTO cognitive_learning_audit
                (audit_id, event_id, concept_id, version, operation, proposer, status, reason, idempotency_key, metadata_json, timestamp)
                VALUES (?, ?, ?, ?, ?, ?, 'applied', ?, ?, ?, ?)
                """, (
                    audit_id,
                    ev_id,
                    concept_id,
                    version,
                    p.operation,
                    proposer,
                    p.reason,
                    idem_key,
                    json.dumps({"canonical_name": c_name, "scope_id": scope_id}, ensure_ascii=False),
                    now
                ))

                return {
                    "success": True,
                    "concept_id": concept_id,
                    "canonical_name": c_name,
                    "version": version,
                    "audit_id": audit_id,
                    "status": "applied",
                    "message": "学习提议已成功原子提交"
                }

        except Exception as e:
            # 失败时记录失败审计并抛出/返回
            fail_audit_id = f"aud_fail_{int(now*1000)}_{uuid.uuid4().hex[:6]}"
            with self._get_connection() as fail_conn:
                fail_conn.cursor().execute("""
                INSERT INTO cognitive_learning_audit
                (audit_id, event_id, concept_id, version, operation, proposer, status, reason, idempotency_key, metadata_json, timestamp)
                VALUES (?, ?, NULL, NULL, ?, ?, 'failed', ?, ?, ?, ?)
                """, (
                    fail_audit_id,
                    ev_id,
                    p.operation,
                    proposer,
                    str(e),
                    idem_key,
                    json.dumps({"error": str(e)}, ensure_ascii=False),
                    now
                ))
            return {
                "success": False,
                "status": "failed",
                "audit_id": fail_audit_id,
                "error": str(e)
            }

    def record_model_call(self, record: ModelCallRecord) -> str:
        """记录模型真实调用分类与请求审计"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT INTO model_calls
            (call_id, caller, model_name, status, event_id, prompt_tokens, completion_tokens, input_summary, error_message, timestamp)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                record.call_id,
                record.caller,
                record.model_name,
                record.status,
                record.event_id,
                record.prompt_tokens,
                record.completion_tokens,
                record.input_summary,
                record.error_message,
                record.timestamp
            ))
            return record.call_id

    def get_model_calls(self, event_id: Optional[str] = None, limit: int = 50, call_id: Optional[str] = None) -> List[ModelCallRecord]:
        with self._get_connection() as conn:
            cursor = conn.cursor()
            if call_id:
                cursor.execute("SELECT * FROM model_calls WHERE call_id = ? LIMIT 1", (call_id,))
            elif event_id:
                cursor.execute("SELECT * FROM model_calls WHERE event_id = ? ORDER BY timestamp DESC LIMIT ?", (event_id, limit))
            else:
                cursor.execute("SELECT * FROM model_calls ORDER BY timestamp DESC LIMIT ?", (limit,))
            res = []
            for r in cursor.fetchall():
                res.append(ModelCallRecord(
                    call_id=r["call_id"],
                    caller=r["caller"],
                    model_name=r["model_name"],
                    status=r["status"],
                    event_id=r["event_id"],
                    prompt_tokens=r["prompt_tokens"],
                    completion_tokens=r["completion_tokens"],
                    input_summary=r["input_summary"] or "",
                    error_message=r["error_message"],
                    timestamp=r["timestamp"]
                ))
            return res

    def save_learning_audit(self, audit: LearningAuditRecord) -> str:
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT OR REPLACE INTO cognitive_learning_audit
            (audit_id, event_id, concept_id, version, operation, proposer, status, reason, idempotency_key, metadata_json, timestamp)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                audit.audit_id,
                audit.event_id,
                audit.concept_id,
                audit.version,
                audit.operation,
                audit.proposer,
                audit.status,
                audit.reason,
                audit.idempotency_key,
                json.dumps(audit.metadata, ensure_ascii=False) if audit.metadata else None,
                audit.timestamp
            ))
            return audit.audit_id

    def get_learning_audits(self, concept_id: Optional[str] = None, event_id: Optional[str] = None, limit: Optional[int] = None) -> List[LearningAuditRecord]:
        with self._get_connection() as conn:
            cursor = conn.cursor()
            conds = []
            params = []
            if concept_id:
                conds.append("concept_id = ?")
                params.append(concept_id)
            if event_id:
                conds.append("event_id = ?")
                params.append(event_id)
            sql = "SELECT * FROM cognitive_learning_audit"
            if conds:
                sql += " WHERE " + " AND ".join(conds)
            sql += " ORDER BY timestamp DESC"
            if limit is not None:
                sql += f" LIMIT {int(limit)}"
            cursor.execute(sql, tuple(params))
            res = []
            for r in cursor.fetchall():
                res.append(LearningAuditRecord(
                    audit_id=r["audit_id"],
                    event_id=r["event_id"],
                    concept_id=r["concept_id"],
                    version=r["version"],
                    operation=r["operation"],
                    proposer=r["proposer"],
                    status=r["status"],
                    reason=r["reason"] or "",
                    idempotency_key=r["idempotency_key"],
                    metadata=json.loads(r["metadata_json"]) if r["metadata_json"] else {},
                    timestamp=r["timestamp"]
                ))
            return res


    # =========================================================================
    # L1-L3: 从零碎经历中自主学习 (Clues, Associations, Applications)
    # =========================================================================
    def save_learning_clue(self, record: LearningClueRecord):
        """Insert immutable review input once, without replacing a running review."""
        now = time.time()
        ev_json = json.dumps([e.model_dump() for e in record.evidences], ensure_ascii=False)
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT OR IGNORE INTO learning_clues (
                clue_id, scope_id, trigger_type, source_event_id, feedback_event_id,
                task_id, status, evidence_json, dedup_key, retry_count, max_retries,
                last_error, created_at, updated_at, session_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                record.clue_id, record.scope_id, record.trigger_type,
                record.source_event_id, record.feedback_event_id, record.task_id,
                record.status, ev_json, record.dedup_key, record.retry_count,
                record.max_retries, record.last_error, record.created_at, record.updated_at or now, record.session_id
            ))
            conn.commit()

    def get_learning_clue(self, clue_id: str) -> Optional[LearningClueRecord]:
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM learning_clues WHERE clue_id = ?", (clue_id,))
            row = cursor.fetchone()
            if not row:
                return None
            return self._row_to_learning_clue(row)

    def get_learning_clue_by_dedup(self, dedup_key: str) -> Optional[LearningClueRecord]:
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM learning_clues WHERE dedup_key = ?", (dedup_key,))
            row = cursor.fetchone()
            if not row:
                return None
            return self._row_to_learning_clue(row)

    def update_learning_clue_status(self, clue_id: str, status: str, error: Optional[str] = None):
        now = time.time()
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            UPDATE learning_clues
            SET status = ?, last_error = COALESCE(?, last_error), updated_at = ?
            WHERE clue_id = ?
            """, (status, error, now, clue_id))
            conn.commit()

    def get_pending_learning_clues(self, limit: int = 20) -> List[LearningClueRecord]:
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            SELECT * FROM learning_clues
            WHERE session_id IS NOT NULL AND status IN ('pending', 'retryable', 'processing')
            ORDER BY created_at ASC
            LIMIT ?
            """, (limit,))
            rows = cursor.fetchall()
            return [self._row_to_learning_clue(r) for r in rows]

    def _row_to_learning_clue(self, row) -> LearningClueRecord:
        ev_list = []
        try:
            raw_ev = json.loads(row["evidence_json"] or "[]")
            for item in raw_ev:
                ev_list.append(DiscrepancyEvidence(**item))
        except Exception:
            pass
        return LearningClueRecord(
            clue_id=row["clue_id"],
            scope_id=row["scope_id"],
            session_id=row["session_id"],
            trigger_type=row["trigger_type"],
            source_event_id=row["source_event_id"],
            feedback_event_id=row["feedback_event_id"],
            task_id=row["task_id"],
            status=row["status"],
            evidences=ev_list,
            dedup_key=row["dedup_key"],
            retry_count=row["retry_count"],
            max_retries=row["max_retries"],
            last_error=row["last_error"],
            created_at=row["created_at"],
            updated_at=row["updated_at"]
        )

    def save_learned_association(self, record: LearnedAssociationRecord):
        with self._get_connection() as conn:
            self._insert_learned_association(conn, record)

    @staticmethod
    def _insert_learned_association(conn, record: LearnedAssociationRecord):
        now = time.time()
        supp_json = json.dumps(record.support_ids, ensure_ascii=False)
        counter_json = json.dumps(record.counter_ids, ensure_ascii=False)
        meta_json = json.dumps(record.metadata, ensure_ascii=False)
        conn.execute("""
            INSERT OR REPLACE INTO learned_associations (
                association_id, cue, context, inference, applies_when, exceptions,
                support_ids_json, counter_ids_json, scope, scope_id, state,
                version, parent_association_id, metadata_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                record.association_id, record.cue, record.context, record.inference,
                record.applies_when, record.exceptions, supp_json, counter_json,
                record.scope, record.scope_id, record.state, record.version,
                record.parent_association_id, meta_json, record.created_at, record.updated_at or now
            ))

    def list_learning_candidates(self, contact_id: str):
        with self._get_connection() as conn:
            rows = conn.execute("""
                SELECT * FROM learned_associations
                WHERE (scope='contact' AND scope_id=? AND state IN ('candidate','active'))
                   OR (scope='general' AND scope_id='global' AND state='active')
                ORDER BY updated_at DESC
            """, (contact_id,)).fetchall()
            return [self._row_to_learned_association(row) for row in rows]

    def commit_experience_review(self, clue, status, *, error=None, source_event_id=None, task_id=None,
                                 evidence=None, association=None, replaces_id=None, expected_version=None):
        """Commit the lesson and consume its clue together, with version checks under one write lock."""
        now = time.time()
        with self._get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT status,retry_count,max_retries FROM learning_clues WHERE clue_id=?",
                               (clue.clue_id,)).fetchone()
            if not row:
                return {"status": "failed", "error": "missing_clue"}
            if row["status"] not in ("pending", "retryable", "processing"):
                return {"status": row["status"]}
            if row["retry_count"] != clue.retry_count:
                return {"status": "retryable", "error": "review_changed"}
            retry_count = row["retry_count"] + int(status == "retryable")
            if status == "retryable" and retry_count >= row["max_retries"]:
                status = "failed"
            if association and replaces_id:
                old_row = conn.execute("SELECT * FROM learned_associations WHERE association_id=?", (replaces_id,)).fetchone()
                if (not old_row or old_row["scope"] != "contact" or old_row["scope_id"] != clue.scope_id
                        or old_row["version"] != expected_version or old_row["state"] not in ("active", "candidate")
                        or json.loads(old_row["metadata_json"] or "{}").get("provenance_version") != 2):
                    return self._reject_review(conn, clue, now)
                prior_counter = json.loads(old_row["counter_ids_json"] or "[]")
                conn.execute("UPDATE learned_associations SET state='refuted',counter_ids_json=?,updated_at=? WHERE association_id=?",
                             (json.dumps(list(dict.fromkeys(prior_counter + association.counter_ids))), now, replaces_id))
                association.version = expected_version + 1
                association.parent_association_id = replaces_id
                conn.execute("""UPDATE learned_associations SET state='superseded',updated_at=?
                                WHERE scope='general' AND state='active'
                                  AND association_id IN (
                                    SELECT a.association_id FROM learned_associations a, json_each(a.metadata_json, '$.candidate_ids') src
                                    WHERE a.scope='general' AND src.value=?
                                  )""", (now, replaces_id))
            if association and not replaces_id:
                same = conn.execute("""SELECT association_id,inference,metadata_json FROM learned_associations
                                       WHERE scope='contact' AND scope_id=? AND cue=? AND context=?
                                         AND state IN ('candidate','active') ORDER BY version DESC LIMIT 1""",
                                    (clue.scope_id, association.cue, association.context)).fetchone()
                if same and json.loads(same["metadata_json"] or "{}").get("provenance_version") == 2:
                    # Conflicting meaning requires a versioned revision, not a competing active duplicate.
                    error = "existing_lesson" if same["inference"] == association.inference else "requires_revision"
                    association = None
            shared_id = None
            if association:
                self._insert_learned_association(conn, association)
                shared_id = self._promote_corroborated_method(conn, association, now)
            stored_evidence = json.dumps([e.model_dump() for e in evidence], ensure_ascii=False) if evidence is not None else None
            conn.execute("""UPDATE learning_clues SET status=?,retry_count=?,last_error=?,updated_at=?,
                            source_event_id=COALESCE(?,source_event_id),task_id=COALESCE(?,task_id),
                            evidence_json=COALESCE(?,evidence_json) WHERE clue_id=?""",
                         (status, retry_count, error, now, source_event_id, task_id, stored_evidence, clue.clue_id))
            return {"status": status, "error": error, "association_id": association.association_id if association else None,
                    "shared_id": shared_id}

    @staticmethod
    def _reject_review(conn, clue, now):
        error = "stale_or_out_of_scope_revision"
        conn.execute("UPDATE learning_clues SET status='failed',last_error=?,updated_at=? WHERE clue_id=?",
                     (error, now, clue.clue_id))
        return {"status": "failed", "error": error}

    def _promote_corroborated_method(self, conn, record, now):
        """Publish a sanitized method supported by authorization or independent evidence."""
        method = record.metadata.get("general_key")
        if not method:
            return None
        fields = ("cue", "context", "inference", "applies_when", "exceptions")
        projection = tuple(getattr(record, name) for name in fields)
        rows = conn.execute("""SELECT * FROM learned_associations WHERE scope='contact' AND scope_id<>?
                               AND state='candidate' AND json_extract(metadata_json, '$.provenance_version')=2
                               AND json_extract(metadata_json, '$.general_key')=?""", (record.scope_id, method))
        other = next((r for r in rows if tuple(r[name] for name in fields) == projection), None)
        if other is None and not record.metadata.get("general_authorization_id"):
            return None
        public_id = "general_" + record.association_id
        current = conn.execute("""SELECT association_id FROM learned_associations WHERE scope='general' AND state='active'
                                  AND json_extract(metadata_json, '$.general_key')=? AND cue=? AND context=?
                                  AND inference=? AND applies_when=? AND exceptions=?""", (method, *projection)).fetchone()
        if current:
            return current["association_id"]
        support = record.support_ids + (json.loads(other["support_ids_json"]) if other else [])
        candidate_ids = [record.association_id] + ([other["association_id"]] if other else [])
        self._insert_learned_association(conn, LearnedAssociationRecord(
            association_id=public_id, **dict(zip(fields, projection)), scope="general", scope_id="global",
            state="active", support_ids=support,
            metadata={"provenance_version": 2, "general_key": method,
                      "candidate_ids": candidate_ids}, created_at=now, updated_at=now,
        ))
        return public_id

    def get_learned_association(self, association_id: str) -> Optional[LearnedAssociationRecord]:
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM learned_associations WHERE association_id = ?", (association_id,))
            row = cursor.fetchone()
            if not row:
                return None
            return self._row_to_learned_association(row)

    def get_active_associations(
        self,
        scope: Optional[str] = None,
        scope_id: Optional[str] = None,
        trigger: Optional[str] = None,
        **kwargs
    ) -> List[LearnedAssociationRecord]:
        """按作用域与触发词检索当前有效的关联 (支持按联系人优先, 兼顾通用方法)"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            query = "SELECT * FROM learned_associations WHERE state = 'active'"
            params = []
            if scope and scope_id:
                query += " AND ((scope = ? AND scope_id = ?) OR (scope = 'general' AND scope_id = 'global'))"
                params.extend([scope, scope_id])
            elif scope_id:
                query += " AND (scope_id = ? OR scope_id = 'global')"
                params.append(scope_id)
            if trigger:
                query += " AND (cue LIKE ? OR context LIKE ?)"
                params.extend([f"%{trigger}%", f"%{trigger}%"])
            query += " ORDER BY CASE WHEN scope = 'contact' THEN 1 ELSE 2 END, version DESC, updated_at DESC"
            cursor.execute(query, tuple(params))
            rows = cursor.fetchall()
            return [self._row_to_learned_association(r) for r in rows]

    def update_association_state(
        self,
        association_id: str,
        state: str,
        counter_id: Optional[str] = None
    ):
        now = time.time()
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT counter_ids_json FROM learned_associations WHERE association_id = ?", (association_id,))
            row = cursor.fetchone()
            counters = []
            if row and row["counter_ids_json"]:
                try:
                    counters = json.loads(row["counter_ids_json"])
                except Exception:
                    counters = []
            if counter_id and counter_id not in counters:
                counters.append(counter_id)
            cursor.execute("""
            UPDATE learned_associations
            SET state = ?, counter_ids_json = ?, updated_at = ?
            WHERE association_id = ?
            """, (state, json.dumps(counters, ensure_ascii=False), now, association_id))
            conn.commit()

    def _row_to_learned_association(self, row) -> LearnedAssociationRecord:
        supp = []
        counter = []
        meta = {}
        try:
            supp = json.loads(row["support_ids_json"] or "[]")
        except Exception:
            pass
        try:
            counter = json.loads(row["counter_ids_json"] or "[]")
        except Exception:
            pass
        try:
            meta = json.loads(row["metadata_json"] or "{}")
        except Exception:
            pass
        return LearnedAssociationRecord(
            association_id=row["association_id"],
            cue=row["cue"],
            context=row["context"],
            inference=row["inference"],
            applies_when=row["applies_when"],
            exceptions=row["exceptions"],
            support_ids=supp,
            counter_ids=counter,
            scope=row["scope"],
            scope_id=row["scope_id"],
            state=row["state"],
            version=row["version"],
            parent_association_id=row["parent_association_id"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            metadata=meta
        )

    def save_association_application(self, record: AssociationApplicationRecord):
        now = time.time()
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT OR REPLACE INTO association_applications (
                app_id, association_id, association_version, input_event_id,
                contact_id, decision_affected, actual_outcome, timestamp
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                record.app_id, record.association_id, record.association_version,
                record.input_event_id, record.contact_id, record.decision_affected,
                record.actual_outcome, record.timestamp or now
            ))
            conn.commit()

    def get_association_applications(
        self,
        association_id: Optional[str] = None,
        event_id: Optional[str] = None
    ) -> List[AssociationApplicationRecord]:
        with self._get_connection() as conn:
            cursor = conn.cursor()
            query = "SELECT * FROM association_applications WHERE 1=1"
            params = []
            if association_id:
                query += " AND association_id = ?"
                params.append(association_id)
            if event_id:
                query += " AND input_event_id = ?"
                params.append(event_id)
            query += " ORDER BY timestamp DESC"
            cursor.execute(query, tuple(params))
            rows = cursor.fetchall()
            return [
                AssociationApplicationRecord(
                    app_id=r["app_id"],
                    association_id=r["association_id"],
                    association_version=r["association_version"],
                    input_event_id=r["input_event_id"],
                    contact_id=r["contact_id"],
                    decision_affected=r["decision_affected"],
                    actual_outcome=r["actual_outcome"],
                    timestamp=r["timestamp"]
                )
                for r in rows
            ]

    # =========================================================================
    # 2026-11-09 规范: A2 任务切片抢占、提交与恢复
    # =========================================================================
    def claim_next_task(
        self,
        worker_id: str,
        lease_sec: float = 30.0,
        now_ts: Optional[float] = None
    ) -> Optional[TaskRecord]:
        """
        原子抢占下一个待执行任务 (ready 或租约过期的 running 任务)
        以 priority DESC, next_run_at ASC, updated_at ASC 排序
        """
        now = now_ts or time.time()
        lease_deadline = now + lease_sec
        with self._get_connection() as conn:
            cursor = conn.cursor()
            # 找到可抢占的任务候选
            cursor.execute("""
            SELECT * FROM tasks
            WHERE (
                status = 'ready'
                OR (status = 'running' AND lease_until IS NOT NULL AND lease_until <= ?)
                OR (status = 'retry_at' AND next_run_at IS NOT NULL AND next_run_at <= ?)
            )
            AND (next_run_at IS NULL OR next_run_at <= ?)
            ORDER BY priority DESC, updated_at ASC
            LIMIT 1
            """, (now, now, now))
            row = cursor.fetchone()
            if not row:
                return None

            task_id = row["task_id"]
            current_epoch = row["lease_epoch"] or 0
            new_epoch = current_epoch + 1

            cursor.execute("""
            UPDATE tasks
            SET status = 'running',
                worker_id = ?,
                lease_until = ?,
                lease_epoch = ?,
                updated_at = ?
            WHERE task_id = ? AND (lease_epoch = ? OR lease_epoch IS NULL)
            """, (worker_id, lease_deadline, new_epoch, now, task_id, current_epoch))

            if cursor.rowcount <= 0:
                return None

            # 重新拉取更新后的任务
            cursor.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,))
            updated_row = cursor.fetchone()
            return self._row_to_task(updated_row) if updated_row else None

    def commit_task_step(
        self,
        task_id: str,
        worker_id: str,
        expected_epoch: int,
        step: TaskStepRecord,
        new_status: str,
        next_step: Optional[str] = None,
        next_run_at: Optional[float] = None,
        new_evidence_ids: Optional[List[str]] = None,
        cost_tokens: int = 0,
        cost_duration_sec: float = 0.0,
        attempted_action: Optional[Dict[str, Any]] = None,
        stop_reason: Optional[str] = None,
        resolution: Optional[str] = None,
        waiting_condition: Optional[Dict[str, Any]] = None,
        waiting_user_spec: Optional[Dict[str, Any]] = None,
        blocked_reason: Optional[str] = None,
        now_ts: Optional[float] = None
    ) -> bool:
        """
        原子提交单步执行结果与任务状态迁移
        检查 worker_id 与 lease_epoch 一致性
        """
        now = now_ts or time.time()
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,))
            row = cursor.fetchone()
            if not row:
                return False

            if row["worker_id"] != worker_id or (row["lease_epoch"] or 0) != expected_epoch:
                return False  # 租约已失效或被回收抢占

            # 1. 记录 task_step
            cursor.execute("""
            INSERT INTO task_steps (
                step_id, task_id, action_id, attempt_id, input_summary,
                status, evidence_refs_json, next_step, cost_tokens,
                cost_duration_sec, task_version, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                step.step_id,
                task_id,
                step.action_id,
                step.attempt_id,
                step.input_summary,
                step.status,
                json.dumps(step.evidence_refs, ensure_ascii=False),
                step.next_step,
                cost_tokens,
                cost_duration_sec,
                step.task_version,
                step.created_at or now
            ))

            # 2. 累加预算与更新任务记录
            budget_data = json.loads(row["budget_json"]) if row["budget_json"] else {}
            budget = TaskBudget(**budget_data) if isinstance(budget_data, dict) else TaskBudget()
            budget.tokens_used += cost_tokens
            budget.duration_sec_used += cost_duration_sec
            budget.active_duration_sec += cost_duration_sec
            if attempted_action:
                budget.tool_calls_used += 1
                budget.slice_tool_calls_used += 1

            if new_status == "ready":
                # 切片结束进入下一切片，重置单个切片预算
                budget.slice_tool_calls_used = 0
                budget.slice_duration_sec = 0.0
                budget.slice_tokens_used = 0

            actions = json.loads(row["attempted_actions_json"]) if row["attempted_actions_json"] else []
            if attempted_action:
                actions.append(attempted_action)

            evidence_ids = json.loads(row["evidence_ids_json"]) if row["evidence_ids_json"] else []
            if new_evidence_ids:
                for eid in new_evidence_ids:
                    if eid not in evidence_ids:
                        evidence_ids.append(eid)

            cursor.execute("""
            UPDATE tasks
            SET status = ?,
                task_version = task_version + 1,
                lease_until = NULL,
                worker_id = NULL,
                next_step = ?,
                next_run_at = ?,
                step_count = step_count + 1,
                attempted_actions_json = ?,
                evidence_ids_json = ?,
                budget_json = ?,
                stop_reason = COALESCE(?, stop_reason),
                resolution = COALESCE(?, resolution),
                waiting_condition_json = ?,
                waiting_user_spec_json = ?,
                blocked_reason = ?,
                updated_at = ?
            WHERE task_id = ? AND lease_epoch = ?
            """, (
                new_status,
                next_step,
                next_run_at,
                json.dumps(actions, ensure_ascii=False),
                json.dumps(evidence_ids, ensure_ascii=False),
                json.dumps(budget.model_dump(), ensure_ascii=False),
                stop_reason,
                resolution,
                json.dumps(waiting_condition, ensure_ascii=False) if waiting_condition else None,
                json.dumps(waiting_user_spec, ensure_ascii=False) if waiting_user_spec else None,
                blocked_reason,
                now,
                task_id,
                expected_epoch
            ))
            return cursor.rowcount > 0

    def save_task_step(self, step: TaskStepRecord):
        """保存任务步骤记录"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT OR REPLACE INTO task_steps (
                step_id, task_id, action_id, attempt_id, input_summary,
                status, evidence_refs_json, next_step, cost_tokens,
                cost_duration_sec, task_version, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                step.step_id,
                step.task_id,
                step.action_id,
                step.attempt_id,
                step.input_summary,
                step.status,
                json.dumps(step.evidence_refs, ensure_ascii=False),
                step.next_step,
                step.cost_tokens,
                step.cost_duration_sec,
                step.task_version,
                step.created_at
            ))

    def list_task_steps(self, task_id: str) -> List[TaskStepRecord]:
        """查询指定任务已提交的所有执行步骤"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            SELECT * FROM task_steps WHERE task_id = ? ORDER BY created_at ASC
            """, (task_id,))
            rows = cursor.fetchall()
            steps = []
            for r in rows:
                ev_refs = json.loads(r["evidence_refs_json"]) if r["evidence_refs_json"] else []
                steps.append(TaskStepRecord(
                    step_id=r["step_id"],
                    task_id=r["task_id"],
                    action_id=r["action_id"],
                    attempt_id=r["attempt_id"] or "1",
                    input_summary=r["input_summary"] or "",
                    status=r["status"],
                    evidence_refs=ev_refs,
                    next_step=r["next_step"],
                    cost_tokens=r["cost_tokens"] or 0,
                    cost_duration_sec=r["cost_duration_sec"] or 0.0,
                    task_version=r["task_version"] or 1,
                    created_at=r["created_at"]
                ))
            return steps

    def reclaim_expired_task_leases(self, now_ts: Optional[float] = None) -> int:
        """回收过期的任务租约，重置为 ready 供新工作器领取"""
        now = now_ts or time.time()
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            UPDATE tasks
            SET status = 'ready',
                worker_id = NULL,
                lease_until = NULL,
                lease_epoch = lease_epoch + 1,
                updated_at = ?
            WHERE status = 'running'
              AND lease_until IS NOT NULL
              AND lease_until <= ?
            """, (now, now))
            return cursor.rowcount

    # =========================================================================
    # 2026-11-09 规范: B1 & B2 调用与发呆状态机
    # =========================================================================
    def get_system_run_mode(self) -> str:
        """获取当前系统运行模式 (calling / resting)"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            SELECT current_mode FROM system_run_state WHERE state_key = 'global_run_mode'
            """)
            row = cursor.fetchone()
            if not row:
                now = time.time()
                cursor.execute("""
                INSERT OR IGNORE INTO system_run_state (state_key, current_mode, active_rest_id, updated_at, version)
                VALUES ('global_run_mode', 'calling', NULL, ?, 1)
                """, (now,))
                return "calling"
            return row["current_mode"]

    def set_system_run_mode(self, mode: str, now_ts: Optional[float] = None):
        """设置系统运行模式"""
        now = now_ts or time.time()
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT INTO system_run_state (state_key, current_mode, active_rest_id, updated_at, version)
            VALUES ('global_run_mode', ?, NULL, ?, 1)
            ON CONFLICT(state_key) DO UPDATE SET
                current_mode = excluded.current_mode,
                updated_at = excluded.updated_at,
                version = version + 1
            """, (mode, now))

    def enter_system_rest(self, rest: RestRecord) -> bool:
        """进入发呆状态：原子保存 RestRecord 并切换运行模式至 resting"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            # 记录发呆
            cursor.execute("""
            INSERT INTO system_rest_records (
                rest_id, started_at, until_at, origin, reason, checkpoint_json,
                state_version, status, interrupted_by, interrupted_at, model_call_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                rest.rest_id,
                rest.started_at,
                rest.until_at,
                rest.origin,
                rest.reason,
                json.dumps(rest.checkpoint, ensure_ascii=False),
                rest.state_version,
                rest.status,
                rest.interrupted_by,
                rest.interrupted_at,
                getattr(rest, "model_call_id", None)
            ))
            # 切换状态机至 resting
            cursor.execute("""
            INSERT INTO system_run_state (state_key, current_mode, active_rest_id, updated_at, version, stimulus_seq)
            VALUES ('global_run_mode', 'resting', ?, ?, 1, 0)
            ON CONFLICT(state_key) DO UPDATE SET
                current_mode = 'resting',
                active_rest_id = excluded.active_rest_id,
                updated_at = excluded.updated_at,
                version = version + 1
            """, (rest.rest_id, rest.started_at))
            return True

    def get_runtime_state_snapshot(self) -> Dict[str, Any]:
        """获取当前全局运行状态快照 (mode, version, stimulus_seq)"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT current_mode, version, stimulus_seq, active_rest_id, updated_at FROM system_run_state WHERE state_key = 'global_run_mode'")
            row = cursor.fetchone()
            if not row:
                return {"current_mode": "calling", "version": 1, "stimulus_seq": 0, "active_rest_id": None, "updated_at": 0.0}
            return {
                "current_mode": row["current_mode"] or "calling",
                "version": int(row["version"] or 1),
                "stimulus_seq": int(row["stimulus_seq"] or 0),
                "active_rest_id": row["active_rest_id"],
                "updated_at": float(row["updated_at"] or 0.0)
            }

    def record_stimulus(self, source: str = "inbound_event", stimulus_id: Optional[str] = None, now_ts: Optional[float] = None) -> int:
        """
        记录通过验证的外部刺激：
        1. 原子递增 stimulus_seq 与 state_version；
        2. 若处于 resting，在同一事务中原子转回 calling 并中断发呆；
        3. 返回最新 stimulus_seq。
        """
        now = now_ts or time.time()
        active = self.get_active_system_rest()
        with self._get_connection() as conn:
            cursor = conn.cursor()
            if active:
                cursor.execute("""
                UPDATE system_rest_records
                SET status = 'interrupted',
                    interrupted_by = ?,
                    interrupted_at = ?
                WHERE rest_id = ?
                """, (stimulus_id or source, now, active.rest_id))

            cursor.execute("""
            INSERT INTO system_run_state (state_key, current_mode, active_rest_id, updated_at, version, stimulus_seq)
            VALUES ('global_run_mode', 'calling', NULL, ?, 1, 1)
            ON CONFLICT(state_key) DO UPDATE SET
                current_mode = 'calling',
                active_rest_id = NULL,
                updated_at = excluded.updated_at,
                version = version + 1,
                stimulus_seq = COALESCE(stimulus_seq, 0) + 1
            RETURNING stimulus_seq
            """, (now,))
            row = cursor.fetchone()
            return int(row[0]) if row else 1

    def is_model_call_rested(self, model_call_id: str) -> bool:
        if not model_call_id:
            return False
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT 1 FROM system_rest_records WHERE model_call_id = ? LIMIT 1", (model_call_id,))
            return cursor.fetchone() is not None

    def propose_system_rest(
        self,
        rest: RestRecord,
        expected_version: int,
        expected_stimulus_seq: int,
        earliest_commitment_ts: Optional[float] = None,
        min_duration: float = 60.0,
        max_duration: float = 86400.0,
        now_ts: Optional[float] = None
    ) -> Tuple[bool, str, Optional[RestRecord]]:
        """
        校验并提交自选发呆决定 (Resting Contract):
        1. 必须来自有效模型调用，带有效 model_call_id 且未重放；
        2. 时长在 [min_duration, max_duration] 之间；
        3. 不能跨过已有定时承诺 (earliest_commitment_ts)；
        4. 模型思考期间没有合格新刺激 (expected_stimulus_seq 必须匹配)；
        5. 运行状态版本没有发生变更 (expected_version 必须匹配)；
        通过则原子写入 rest 记录并切到 resting，否则拒绝并保持 calling。
        """
        now = now_ts or time.time()
        duration = rest.until_at - rest.started_at

        # 1. 时长合法性检查
        if duration < min_duration or duration > max_duration:
            return False, f"invalid_duration: {duration} (allowed: [{min_duration}, {max_duration}])", None

        # 2. 定时承诺检查
        if earliest_commitment_ts is not None and rest.until_at > earliest_commitment_ts:
            return False, f"crosses_scheduled_commitment: rest_until={rest.until_at} > commitment={earliest_commitment_ts}", None

        # 3. model_call 真实性与防重核验 (DG11)
        if rest.origin == "self_decided":
            if not rest.model_call_id:
                return False, "self_decided_rest_requires_model_call_id", None
            with self._get_connection() as conn:
                c_call = conn.cursor()
                c_call.execute("SELECT status, model_name, caller FROM model_calls WHERE call_id = ?", (rest.model_call_id,))
                call_row = c_call.fetchone()
                if not call_row:
                    return False, f"model_call_not_found: {rest.model_call_id}", None
                if call_row["status"] not in ("success", "remote_success"):
                    return False, f"model_call_not_successful: status={call_row['status']}", None
                if call_row["model_name"] in ("mock", "simulated") or call_row["caller"] == "mock":
                    return False, f"simulated_call_cannot_be_self_decided: {call_row['model_name']}", None
            if self.is_model_call_rested(rest.model_call_id):
                return False, f"replayed_model_call_id: {rest.model_call_id}", None
        elif rest.model_call_id and self.is_model_call_rested(rest.model_call_id):
            return False, f"replayed_model_call_id: {rest.model_call_id}", None

        # 4. 事务内校验版本与刺激序号
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT version, stimulus_seq FROM system_run_state WHERE state_key = 'global_run_mode'")
            row = cursor.fetchone()
            cur_version = int(row["version"] or 1) if row else 1
            cur_stimulus_seq = int(row["stimulus_seq"] or 0) if row else 0

            if cur_stimulus_seq != expected_stimulus_seq:
                return False, f"stale_stimulus_seq: snapshot={expected_stimulus_seq}, current={cur_stimulus_seq}", None

            if cur_version != expected_version:
                return False, f"stale_state_version: snapshot={expected_version}, current={cur_version}", None

            # 写入发呆记录
            cursor.execute("""
            INSERT INTO system_rest_records (
                rest_id, started_at, until_at, origin, reason, checkpoint_json,
                state_version, status, interrupted_by, interrupted_at, model_call_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                rest.rest_id,
                rest.started_at,
                rest.until_at,
                rest.origin,
                rest.reason,
                json.dumps(rest.checkpoint, ensure_ascii=False),
                cur_version,
                "active",
                None,
                None,
                rest.model_call_id
            ))

            cursor.execute("""
            INSERT INTO system_run_state (state_key, current_mode, active_rest_id, updated_at, version, stimulus_seq)
            VALUES ('global_run_mode', 'resting', ?, ?, ?, ?)
            ON CONFLICT(state_key) DO UPDATE SET
                current_mode = 'resting',
                active_rest_id = excluded.active_rest_id,
                updated_at = excluded.updated_at,
                version = version + 1
            """, (rest.rest_id, rest.started_at, cur_version + 1, cur_stimulus_seq))

            rest.status = "active"
            rest.state_version = cur_version + 1
            return True, "rest_entered", rest

    def get_active_system_rest(self) -> Optional[RestRecord]:
        """获取当前处于 active 状态的系统发呆记录"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            SELECT r.* FROM system_rest_records r
            JOIN system_run_state s ON s.active_rest_id = r.rest_id
            WHERE s.state_key = 'global_run_mode' AND s.current_mode = 'resting' AND r.status = 'active'
            """)
            row = cursor.fetchone()
            if not row:
                return None
            return RestRecord(
                rest_id=row["rest_id"],
                started_at=row["started_at"],
                until_at=row["until_at"],
                origin=row["origin"],
                reason=row["reason"] or "",
                model_call_id=row["model_call_id"] if "model_call_id" in row.keys() else None,
                checkpoint=json.loads(row["checkpoint_json"]) if row["checkpoint_json"] else {},
                state_version=row["state_version"] or 1,
                status=row["status"],
                interrupted_by=row["interrupted_by"],
                interrupted_at=row["interrupted_at"]
            )

    def interrupt_system_rest(self, interrupted_by: str, now_ts: Optional[float] = None) -> Optional[RestRecord]:
        """有效刺激中断发呆：将运行状态原子转回 calling，原休息标记为 interrupted"""
        now = now_ts or time.time()
        active = self.get_active_system_rest()
        if not active:
            self.set_system_run_mode("calling", now_ts=now)
            return None

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            UPDATE system_rest_records
            SET status = 'interrupted',
                interrupted_by = ?,
                interrupted_at = ?
            WHERE rest_id = ?
            """, (interrupted_by, now, active.rest_id))

            cursor.execute("""
            UPDATE system_run_state
            SET current_mode = 'calling',
                active_rest_id = NULL,
                updated_at = ?,
                version = version + 1
            WHERE state_key = 'global_run_mode'
            """, (now,))

            active.status = "interrupted"
            active.interrupted_by = interrupted_by
            active.interrupted_at = now
            return active

    def check_system_rest_expired(self, now_ts: Optional[float] = None) -> bool:
        """检查当前发呆是否自然到期，到期则原子转回 calling"""
        now = now_ts or time.time()
        active = self.get_active_system_rest()
        if not active:
            return False

        if now >= active.until_at:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                UPDATE system_rest_records
                SET status = 'expired'
                WHERE rest_id = ?
                """, (active.rest_id,))

                cursor.execute("""
                UPDATE system_run_state
                SET current_mode = 'calling',
                    active_rest_id = NULL,
                    updated_at = ?,
                    version = version + 1
                WHERE state_key = 'global_run_mode'
                """, (now,))
            return True
        return False

    # =========================================================================
    # 2026-11-09 规范: B3 显式对外表达意图契约
    # =========================================================================
    def save_expression_intent(self, intent: ExpressionIntent) -> bool:
        """持久化显式对外表达意图"""
        now = time.time()
        effective_expires_at = intent.expires_at or (now + 60.0 if intent.status == "executing" else None)
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT OR REPLACE INTO expression_intents (
                intent_id, cycle_id, task_id, source_event_id, tool_id,
                operation, target, content, fact_refs_json, earliest_at,
                expires_at, version, status, delivery_receipt_json,
                created_at, updated_at, metadata_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                intent.intent_id,
                intent.cycle_id,
                intent.task_id,
                intent.source_event_id,
                intent.tool_id,
                intent.operation,
                intent.target,
                intent.content,
                json.dumps(intent.fact_refs, ensure_ascii=False),
                intent.earliest_at,
                effective_expires_at,
                intent.version,
                intent.status,
                json.dumps(intent.delivery_receipt, ensure_ascii=False) if intent.delivery_receipt else None,
                intent.created_at or now,
                now,
                json.dumps(intent.metadata, ensure_ascii=False)
            ))
            return True

    def save_expression_intent_if_absent(self, intent: ExpressionIntent) -> bool:
        """
        原子新增表达意图 (若已存在相同 intent_id 则忽略并不覆盖)
        返回 True 表示为新插入记录，False 表示已存在
        """
        now = time.time()
        effective_expires_at = intent.expires_at or (now + 60.0 if intent.status == "executing" else None)
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT OR IGNORE INTO expression_intents (
                intent_id, cycle_id, task_id, source_event_id, tool_id,
                operation, target, content, fact_refs_json, earliest_at,
                expires_at, version, status, delivery_receipt_json,
                created_at, updated_at, metadata_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                intent.intent_id,
                intent.cycle_id,
                intent.task_id,
                intent.source_event_id,
                intent.tool_id,
                intent.operation,
                intent.target,
                intent.content,
                json.dumps(intent.fact_refs, ensure_ascii=False),
                intent.earliest_at,
                effective_expires_at,
                intent.version,
                intent.status,
                json.dumps(intent.delivery_receipt, ensure_ascii=False) if intent.delivery_receipt else None,
                intent.created_at or now,
                now,
                json.dumps(intent.metadata, ensure_ascii=False)
            ))
            return cursor.rowcount > 0

    def get_expression_intent(self, intent_id: str) -> Optional[ExpressionIntent]:
        """按 ID 获取表达意图"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM expression_intents WHERE intent_id = ?", (intent_id,))
            r = cursor.fetchone()
            if not r:
                return None
            return ExpressionIntent(
                intent_id=r["intent_id"],
                cycle_id=r["cycle_id"] or "",
                task_id=r["task_id"],
                source_event_id=r["source_event_id"],
                tool_id=r["tool_id"],
                operation=r["operation"],
                target=r["target"],
                content=r["content"],
                fact_refs=json.loads(r["fact_refs_json"]) if r["fact_refs_json"] else [],
                earliest_at=r["earliest_at"] or 0.0,
                expires_at=r["expires_at"],
                version=r["version"] or 1,
                status=r["status"],
                delivery_receipt=json.loads(r["delivery_receipt_json"]) if r["delivery_receipt_json"] else None,
                metadata=json.loads(r["metadata_json"] or "{}"),
                created_at=r["created_at"]
            )

    def list_pending_expression_intents(self, limit: int = 20, now_ts: Optional[float] = None) -> List[ExpressionIntent]:
        """列出所有待执行发信的表达意图 (含 pending 及租约超期需要恢复/对账的 executing/unknown 意图)"""
        now = now_ts or time.time()
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            SELECT * FROM expression_intents
            WHERE (status = 'pending' AND (earliest_at <= ? OR earliest_at IS NULL) AND (expires_at IS NULL OR expires_at > ?))
               OR (status = 'executing' AND ((expires_at IS NOT NULL AND expires_at < ?) OR (expires_at IS NULL AND (updated_at + 60.0 < ? OR created_at + 60.0 < ?))))
               OR (status = 'unknown' AND (updated_at + 60.0 < ? OR created_at + 60.0 < ?))
            ORDER BY created_at ASC
            LIMIT ?
            """, (now, now, now, now, now, now, now, limit))
            rows = cursor.fetchall()
            return [
                ExpressionIntent(
                    intent_id=r["intent_id"],
                    cycle_id=r["cycle_id"] or "",
                    task_id=r["task_id"],
                    source_event_id=r["source_event_id"],
                    tool_id=r["tool_id"],
                    operation=r["operation"],
                    target=r["target"],
                    content=r["content"],
                    fact_refs=json.loads(r["fact_refs_json"]) if r["fact_refs_json"] else [],
                    earliest_at=r["earliest_at"] or 0.0,
                    expires_at=r["expires_at"],
                    version=r["version"] or 1,
                    status=r["status"],
                    delivery_receipt=json.loads(r["delivery_receipt_json"]) if r["delivery_receipt_json"] else None,
                    metadata=json.loads(r["metadata_json"] or "{}"),
                    created_at=r["created_at"]
                )
                for r in rows
            ]

    def update_expression_intent_status(
        self,
        intent_id: str,
        status: str,
        receipt: Optional[Dict[str, Any]] = None,
        expected_version: Optional[int] = None,
        now_ts: Optional[float] = None
    ) -> bool:
        """更新表达意图状态及送达回执"""
        now = now_ts or time.time()
        with self._get_connection() as conn:
            cursor = conn.cursor()
            sql = """
            UPDATE expression_intents
            SET status = ?,
                delivery_receipt_json = ?,
                updated_at = ?,
                version = version + 1
            WHERE intent_id = ?
            """
            params = [
                status,
                json.dumps(receipt, ensure_ascii=False) if receipt else None,
                now,
                intent_id
            ]
            if expected_version is not None:
                sql += " AND version = ?"
                params.append(expected_version)
            cursor.execute(sql, tuple(params))
            return cursor.rowcount > 0

    def claim_expression_intent(
        self,
        intent_id: str,
        owner_id: str,
        stable_action_id: str,
        now_ts: Optional[float] = None,
        lease_sec: float = 60.0
    ) -> bool:
        """
        原子 CAS 抢占表达意图 (status: pending -> executing):
        绑定单一发送所有者、全局稳定 action_id 与带租期的 expires_at。
        支持超期丢失工作者的意图重新被认领，杜绝永久悬挂；并发抢占失败返回 False。
        """
        now = now_ts or time.time()
        lease_until = now + lease_sec
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            UPDATE expression_intents
            SET status = 'executing',
                updated_at = ?,
                expires_at = ?,
                version = version + 1,
                metadata_json = json_set(
                    COALESCE(metadata_json, '{}'),
                    '$.claimed_by', ?,
                    '$.stable_action_id', ?,
                    '$.claimed_at', ?,
                    '$.lease_until', ?
                )
            WHERE intent_id = ? AND (
                status = 'pending'
                OR (status = 'executing' AND ((expires_at IS NOT NULL AND expires_at < ?) OR (expires_at IS NULL AND (updated_at + 60.0 < ? OR created_at + 60.0 < ?))))
                OR (status = 'unknown' AND (updated_at + 60.0 < ? OR created_at + 60.0 < ?))
            )
            """, (now, lease_until, owner_id, stable_action_id, now, lease_until, intent_id, now, now, now, now, now))
            return cursor.rowcount > 0

    def get_outbound_by_source_event(self, source_event_id: str) -> Optional[OutboundMessageRecord]:
        """按入站事件 ID 查询已存在的出站消息记录 (用于回复幂等防重)"""
        if not source_event_id:
            return None
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            SELECT * FROM outbound_messages
            WHERE source_event_id = ?
            ORDER BY created_at ASC LIMIT 1
            """, (source_event_id,))
            r = cursor.fetchone()
            if not r:
                return None
            return OutboundMessageRecord(
                outbound_id=r["outbound_id"],
                session_id=r["session_id"],
                contact_id=r["contact_id"],
                channel=r["channel"],
                source_event_id=r["source_event_id"],
                trigger_task_id=r["trigger_task_id"],
                content=r["content"],
                status=r["status"],
                platform_id=r["platform_id"],
                failure_reason=r["failure_reason"],
                attempts=r["attempts"],
                created_at=r["created_at"],
                updated_at=r["updated_at"]
            )

    def save_task_step(self, step: TaskStepRecord):
        """保存任务步骤记录"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT OR REPLACE INTO task_steps (
                step_id, task_id, action_id, attempt_id, input_summary,
                status, evidence_refs_json, next_step, cost_tokens,
                cost_duration_sec, task_version, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                step.step_id,
                step.task_id,
                step.action_id,
                step.attempt_id,
                step.input_summary,
                step.status,
                json.dumps(step.evidence_refs, ensure_ascii=False),
                step.next_step,
                step.cost_tokens,
                step.cost_duration_sec,
                step.task_version,
                step.created_at
            ))

    def list_task_steps(self, task_id: str) -> List[TaskStepRecord]:
        """查询指定任务已提交的所有执行步骤"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            SELECT * FROM task_steps WHERE task_id = ? ORDER BY created_at ASC
            """, (task_id,))
            rows = cursor.fetchall()
            steps = []
            for r in rows:
                ev_refs = json.loads(r["evidence_refs_json"]) if r["evidence_refs_json"] else []
                steps.append(TaskStepRecord(
                    step_id=r["step_id"],
                    task_id=r["task_id"],
                    action_id=r["action_id"],
                    attempt_id=r["attempt_id"] or "1",
                    input_summary=r["input_summary"] or "",
                    status=r["status"],
                    evidence_refs=ev_refs,
                    next_step=r["next_step"],
                    cost_tokens=r["cost_tokens"] or 0,
                    cost_duration_sec=r["cost_duration_sec"] or 0.0,
                    task_version=r["task_version"] or 1,
                    created_at=r["created_at"]
                ))
            return steps

    # =========================================================================
    # 2026-11-09 规范: C1 & C2 偏好观察、聚合状态更新与决策审计
    # =========================================================================
    def save_preference_observation(self, obs: PreferenceObservation) -> bool:
        """保存偏好观察记录 (按对象、情境与观察去重)"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT OR REPLACE INTO preference_observations (
                observation_id, subject_id, scope_key, object_id, context_key,
                event_id, source_ref, observed_at, kind, reward, weight,
                rule_version, status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                obs.observation_id,
                obs.subject_id,
                obs.scope_key,
                obs.object_id,
                obs.context_key,
                obs.event_id,
                obs.source_ref,
                obs.observed_at,
                obs.kind,
                obs.reward,
                obs.weight,
                obs.rule_version,
                obs.status
            ))
            return True

    def revoke_preference_observation(self, observation_id: str) -> bool:
        """撤回偏好观察记录"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            UPDATE preference_observations SET status = 'revoked' WHERE observation_id = ?
            """, (observation_id,))
            return cursor.rowcount > 0

    def save_task_step(self, step: TaskStepRecord):
        """保存任务步骤记录"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT OR REPLACE INTO task_steps (
                step_id, task_id, action_id, attempt_id, input_summary,
                status, evidence_refs_json, next_step, cost_tokens,
                cost_duration_sec, task_version, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                step.step_id,
                step.task_id,
                step.action_id,
                step.attempt_id,
                step.input_summary,
                step.status,
                json.dumps(step.evidence_refs, ensure_ascii=False),
                step.next_step,
                step.cost_tokens,
                step.cost_duration_sec,
                step.task_version,
                step.created_at
            ))

    def list_task_steps(self, task_id: str) -> List[TaskStepRecord]:
        """查询指定任务已提交的所有执行步骤"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            SELECT * FROM task_steps WHERE task_id = ? ORDER BY created_at ASC
            """, (task_id,))
            rows = cursor.fetchall()
            steps = []
            for r in rows:
                ev_refs = json.loads(r["evidence_refs_json"]) if r["evidence_refs_json"] else []
                steps.append(TaskStepRecord(
                    step_id=r["step_id"],
                    task_id=r["task_id"],
                    action_id=r["action_id"],
                    attempt_id=r["attempt_id"] or "1",
                    input_summary=r["input_summary"] or "",
                    status=r["status"],
                    evidence_refs=ev_refs,
                    next_step=r["next_step"],
                    cost_tokens=r["cost_tokens"] or 0,
                    cost_duration_sec=r["cost_duration_sec"] or 0.0,
                    task_version=r["task_version"] or 1,
                    created_at=r["created_at"]
                ))
            return steps

    def list_preference_observations(
        self,
        subject_id: str = "psyche",
        object_id: Optional[str] = None,
        scope_key: str = "global",
        status: str = "active"
    ) -> List[PreferenceObservation]:
        """列出指定主体的偏好观察记录"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            query = "SELECT * FROM preference_observations WHERE subject_id = ? AND scope_key = ? AND status = ?"
            params = [subject_id, scope_key, status]
            if object_id:
                query += " AND object_id = ?"
                params.append(object_id)
            query += " ORDER BY observed_at ASC"
            cursor.execute(query, tuple(params))
            return [
                PreferenceObservation(
                    observation_id=r["observation_id"],
                    subject_id=r["subject_id"],
                    scope_key=r["scope_key"],
                    object_id=r["object_id"],
                    context_key=r["context_key"],
                    event_id=r["event_id"],
                    source_ref=r["source_ref"] or "",
                    observed_at=r["observed_at"],
                    kind=r["kind"],
                    reward=r["reward"],
                    weight=r["weight"],
                    rule_version=r["rule_version"],
                    status=r["status"]
                )
                for r in cursor.fetchall()
            ]

    def recalculate_and_save_preference(
        self,
        subject_id: str = "psyche",
        object_id: str = "",
        scope_key: str = "global",
        context_key: str = "default",
        now_ts: Optional[float] = None,
        half_life_days: float = 30.0,
        entry_score: float = 0.45,
        entry_confidence: float = 0.60,
        exit_score: float = 0.30
    ) -> PreferenceStateRecord:
        """
        C2: 纯程序计算偏好状态并持久化:
        score = Σ(w_eff * r) / (1 + Σw_eff)
        confidence = min(1, Σw_eff / 3)
        """
        now = now_ts or time.time()
        observations = self.list_preference_observations(
            subject_id=subject_id,
            object_id=object_id,
            scope_key=scope_key,
            status="active"
        )
        # 筛选 context_key 匹配或 default
        filtered_obs = [o for o in observations if o.context_key in (context_key, "default")]
        
        sum_w_eff = 0.0
        sum_w_r = 0.0
        evidence_refs = []
        for obs in filtered_obs:
            dt_days = max(0.0, (now - obs.observed_at) / 86400.0)
            decay = 0.5 ** (dt_days / half_life_days)
            w_eff = obs.weight * decay
            sum_w_eff += w_eff
            sum_w_r += w_eff * obs.reward
            evidence_refs.append(obs.observation_id)

        score = sum_w_r / (1.0 + sum_w_eff) if (1.0 + sum_w_eff) > 0 else 0.0
        confidence = min(1.0, sum_w_eff / 3.0)

        existing = self.get_preference_state(subject_id, object_id, scope_key, context_key)
        old_polarity = existing.polarity if existing else "unknown"
        new_version = (existing.version + 1) if existing else 1

        # 阈值判定
        if confidence >= entry_confidence and score >= entry_score:
            polarity = "approach"
        elif confidence >= entry_confidence and score <= -entry_score:
            polarity = "avoidance"
        elif abs(score) < exit_score:
            polarity = "neutral"
        else:
            polarity = old_polarity if old_polarity in ("approach", "avoidance") else "neutral"

        state_id = f"pref_{subject_id}_{scope_key}_{object_id}_{context_key}".replace(":", "_").replace(" ", "_")
        pref_state = PreferenceStateRecord(
            state_id=state_id,
            subject_id=subject_id,
            scope_key=scope_key,
            object_id=object_id,
            context_key=context_key,
            polarity=polarity,
            score=round(score, 4),
            confidence=round(confidence, 4),
            evidence_refs=evidence_refs,
            origin="learned" if evidence_refs else "initial",
            version=new_version,
            updated_at=now
        )

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT INTO preference_state (
                state_id, subject_id, scope_key, object_id, context_key,
                polarity, score, confidence, evidence_refs_json, origin,
                version, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(state_id) DO UPDATE SET
                polarity = excluded.polarity,
                score = excluded.score,
                confidence = excluded.confidence,
                evidence_refs_json = excluded.evidence_refs_json,
                origin = excluded.origin,
                version = excluded.version,
                updated_at = excluded.updated_at
            """, (
                pref_state.state_id,
                pref_state.subject_id,
                pref_state.scope_key,
                pref_state.object_id,
                pref_state.context_key,
                pref_state.polarity,
                pref_state.score,
                pref_state.confidence,
                json.dumps(pref_state.evidence_refs, ensure_ascii=False),
                pref_state.origin,
                pref_state.version,
                pref_state.updated_at
            ))

        return pref_state

    def get_preference_state(
        self,
        subject_id: str = "psyche",
        object_id: str = "",
        scope_key: str = "global",
        context_key: str = "default"
    ) -> Optional[PreferenceStateRecord]:
        """直接读取已有偏好状态 (读偏好不重算)"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            SELECT * FROM preference_state
            WHERE subject_id = ? AND scope_key = ? AND object_id = ? AND context_key = ?
            """, (subject_id, scope_key, object_id, context_key))
            row = cursor.fetchone()
            if not row:
                return None
            return PreferenceStateRecord(
                state_id=row["state_id"],
                subject_id=row["subject_id"],
                scope_key=row["scope_key"],
                object_id=row["object_id"],
                context_key=row["context_key"],
                polarity=row["polarity"],
                score=row["score"],
                confidence=row["confidence"],
                evidence_refs=json.loads(row["evidence_refs_json"]) if row["evidence_refs_json"] else [],
                origin=row["origin"],
                version=row["version"] or 1,
                updated_at=row["updated_at"]
            )

    def record_preference_decision(self, decision: PreferenceDecisionRecord) -> bool:
        """记录偏好决策事实"""
        now = time.time()
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT INTO preference_decisions (
                decision_id, candidates_json, available_set_json,
                preference_contribution_json, selection, state_version,
                actual_action_ref, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                decision.decision_id,
                json.dumps(decision.candidates, ensure_ascii=False),
                json.dumps(decision.available_set, ensure_ascii=False),
                json.dumps(decision.preference_contribution, ensure_ascii=False),
                decision.selection,
                decision.state_version,
                decision.actual_action_ref,
                decision.created_at or now
            ))
            return True

    def save_web_observation(self, obs: Dict[str, Any]) -> bool:
        """保存网页观察记录"""
        now = time.time()
        obs_id = obs.get("observation_id") or f"obs_{int(now*1000)}_{uuid.uuid4().hex[:6]}"
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT OR REPLACE INTO web_observations (
                observation_id, task_id, original_url, final_url, fetch_time,
                tool_name, action_id, title, summary, excerpts_json,
                artifact_id, content_hash, source_type, links_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                obs_id,
                obs.get("task_id", ""),
                obs.get("original_url", ""),
                obs.get("final_url", ""),
                float(obs.get("fetch_time", now)),
                obs.get("tool_name", "http.fetch"),
                obs.get("action_id", ""),
                obs.get("title", ""),
                obs.get("summary", ""),
                json.dumps(obs.get("excerpts", []), ensure_ascii=False) if isinstance(obs.get("excerpts"), list) else obs.get("excerpts"),
                obs.get("artifact_id"),
                obs.get("content_hash", ""),
                obs.get("source_type", "real_curl"),
                json.dumps(obs.get("links", []), ensure_ascii=False) if isinstance(obs.get("links"), list) else obs.get("links"),
                float(obs.get("created_at", now))
            ))
            return True

    def list_web_observations(self, task_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """查询网页观察记录列表"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            if task_id:
                cursor.execute("SELECT * FROM web_observations WHERE task_id = ? ORDER BY fetch_time ASC", (task_id,))
            else:
                cursor.execute("SELECT * FROM web_observations ORDER BY fetch_time ASC")
            rows = cursor.fetchall()
            results = []
            for r in rows:
                results.append({
                    "observation_id": r["observation_id"],
                    "task_id": r["task_id"],
                    "original_url": r["original_url"],
                    "final_url": r["final_url"],
                    "fetch_time": r["fetch_time"],
                    "tool_name": r["tool_name"],
                    "action_id": r["action_id"],
                    "title": r["title"],
                    "summary": r["summary"],
                    "excerpts": json.loads(r["excerpts_json"]) if r["excerpts_json"] else [],
                    "artifact_id": r["artifact_id"],
                    "content_hash": r["content_hash"],
                    "source_type": r["source_type"],
                    "links": json.loads(r["links_json"]) if r["links_json"] else [],
                    "created_at": r["created_at"]
                })
            return results

    def get_web_observation_by_hash(self, content_hash: str) -> Optional[Dict[str, Any]]:
        """根据内容摘要哈希查找网页观察记录"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM web_observations WHERE content_hash = ? LIMIT 1", (content_hash,))
            r = cursor.fetchone()
            if not r:
                return None
            return {
                "observation_id": r["observation_id"],
                "task_id": r["task_id"],
                "original_url": r["original_url"],
                "final_url": r["final_url"],
                "fetch_time": r["fetch_time"],
                "tool_name": r["tool_name"],
                "action_id": r["action_id"],
                "title": r["title"],
                "summary": r["summary"],
                "excerpts": json.loads(r["excerpts_json"]) if r["excerpts_json"] else [],
                "artifact_id": r["artifact_id"],
                "content_hash": r["content_hash"],
                "source_type": r["source_type"],
                "links": json.loads(r["links_json"]) if r["links_json"] else [],
                "created_at": r["created_at"]
            }

    def list_system_rest_records(self, limit: int = 50) -> List[RestRecord]:
        """列出系统静息历史记录"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM system_rest_records ORDER BY started_at DESC LIMIT ?", (limit,))
            rows = cursor.fetchall()
            return [
                RestRecord(
                    rest_id=r["rest_id"],
                    started_at=r["started_at"],
                    until_at=r["until_at"],
                    origin=r["origin"],
                    reason=r["reason"],
                    model_call_id=r["model_call_id"] if "model_call_id" in r.keys() else None,
                    checkpoint=json.loads(r["checkpoint_json"]) if r["checkpoint_json"] else {},
                    state_version=r["state_version"],
                    status=r["status"],
                    interrupted_by=r["interrupted_by"],
                    interrupted_at=r["interrupted_at"],
                    created_at=r["created_at"]
                )
                for r in rows
            ]

    def save_concept_version(self, cv: ConceptVersionRecord) -> bool:
        """持久化概念版本记录"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT OR REPLACE INTO concept_versions (
                version_id, concept_id, version, definition, condition_json,
                positive_examples_json, negative_examples_json, source_event_id,
                replaces_version, status, change_reason, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                cv.version_id,
                cv.concept_id,
                cv.version,
                cv.definition,
                json.dumps(cv.condition_json, ensure_ascii=False) if cv.condition_json is not None else None,
                json.dumps(cv.positive_examples, ensure_ascii=False),
                json.dumps(cv.negative_examples, ensure_ascii=False),
                cv.source_event_id,
                cv.replaces_version,
                cv.status,
                cv.change_reason or "",
                cv.created_at
            ))
            return True

    def delete_event_and_invalidate_derivatives(self, event_id: str, scope: Optional[Dict[str, Any]] = None) -> bool:
        """
        根据安全与隐私规范 (A16)，删除指定事件并级联失效所有衍生数据：
        1. 擦除 raw_content 为 [DELETED_TOMBSTONE]，清空敏感 metadata/payload
        2. 将以该事件为支持证据的 interpretation 标记为 invalidated
        3. 将以该事件为触发/例外的 learned_associations 置为 inactive / invalidated
        4. 将由该事件激发的 motivation_episodes 置为 abandoned
        5. 将相关 conflict_episodes 置为 revised
        6. 清除 recall / memory 索引
        """
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM events WHERE event_id = ?", (event_id,))
            ev = cursor.fetchone()
            if not ev:
                cursor.execute("SELECT * FROM inbound_events WHERE event_id = ?", (event_id,))
                in_ev = cursor.fetchone()
                if not in_ev:
                    return False
            else:
                if scope:
                    caller_sess = scope.get("session_id")
                    if caller_sess and ev["session_id"] != caller_sess:
                        raise PermissionError(f"越权删除: 事件属于会话 [{ev['session_id']}]，调用方为 [{caller_sess}]")
            
            # 1. 擦除敏感内容，保留墓碑 (Tombstone)
            cursor.execute("""
            UPDATE events 
            SET raw_content = '[DELETED_TOMBSTONE]',
                metadata_json = '{}',
                version = version + 1
            WHERE event_id = ?
            """, (event_id,))

            cursor.execute("""
            UPDATE inbound_events
            SET content = '[DELETED_TOMBSTONE]',
                raw_data_json = '{}'
            WHERE event_id = ?
            """, (event_id,))

            # 2. 失效 interpretations
            cursor.execute("""
            UPDATE interpretations
            SET status = 'invalidated',
                validity_reason = 'source_event_deleted'
            WHERE source_event_id = ? OR support_evidence_ids_json LIKE ?
            """, (event_id, f"%{event_id}%"))

            # 3. 失效 learned_associations
            cursor.execute("""
            UPDATE learned_associations
            SET validation_status = 'invalidated',
                state = 'superseded'
            WHERE trigger_predicate LIKE ? OR exception_predicate LIKE ? OR validation_case_ids_json LIKE ? OR support_ids_json LIKE ?
            """, (f"%{event_id}%", f"%{event_id}%", f"%{event_id}%", f"%{event_id}%"))

            # 4. 失效 motivation_episodes
            cursor.execute("""
            UPDATE motivation_episodes
            SET state = 'abandoned',
                unresolved = 0.0
            WHERE origin_event_id = ? OR evidence_refs_json LIKE ?
            """, (event_id, f"%{event_id}%"))

            # 5. 失效 conflict_episodes
            cursor.execute("""
            UPDATE conflict_episodes
            SET state = 'revised'
            WHERE outcome_refs_json LIKE ? OR interpretation_ids_json LIKE ?
            """, (f"%{event_id}%", f"%{event_id}%"))

            from psyche.experience_journal import ExperienceJournal
            ExperienceJournal.invalidate_event_in_transaction(conn, event_id)

            conn.commit()
            return True

    def save_motivation_episode(self, episode, *, connection=None) -> bool:
        from contextlib import nullcontext
        with (nullcontext(connection) if connection is not None else self._get_connection()) as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT OR REPLACE INTO motivation_episodes (
                motivation_id, scope_json, object_ref, kind, origin_event_id,
                evidence_refs_json, expected_outcome_json, intensity, unresolved,
                state, last_review_at, next_review_at, consecutive_no_progress_rounds,
                version, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                episode.motivation_id,
                json.dumps(episode.scope, ensure_ascii=False),
                episode.object_ref,
                episode.kind,
                episode.origin_event_id,
                json.dumps(episode.evidence_refs, ensure_ascii=False),
                json.dumps(episode.expected_outcome, ensure_ascii=False) if episode.expected_outcome else None,
                episode.intensity,
                episode.unresolved,
                episode.state,
                episode.last_review_at,
                episode.next_review_at,
                getattr(episode, "consecutive_no_progress_rounds", 0),
                episode.version,
                episode.created_at,
                episode.updated_at
            ))
            if connection is None:
                conn.commit()
            return True

    def get_motivation_episode(self, motivation_id: str):
        from models.experience_schemas import MotivationEpisode
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM motivation_episodes WHERE motivation_id = ?", (motivation_id,))
            r = cursor.fetchone()
            if not r:
                return None
            return MotivationEpisode(
                schema_version=1,
                motivation_id=r["motivation_id"],
                scope=json.loads(r["scope_json"]),
                object_ref=r["object_ref"],
                kind=r["kind"],
                origin_event_id=r["origin_event_id"],
                evidence_refs=json.loads(r["evidence_refs_json"]) if r["evidence_refs_json"] else [],
                expected_outcome=json.loads(r["expected_outcome_json"]) if r["expected_outcome_json"] else None,
                intensity=r["intensity"],
                unresolved=r["unresolved"],
                state=r["state"],
                last_review_at=r["last_review_at"],
                next_review_at=r["next_review_at"],
                consecutive_no_progress_rounds=r["consecutive_no_progress_rounds"] if "consecutive_no_progress_rounds" in r.keys() else 0,
                version=r["version"],
                created_at=r["created_at"],
                updated_at=r["updated_at"]
            )

    def list_motivation_episodes(self, scope: Optional[Dict[str, Any]] = None, state: Optional[str] = None):
        from models.experience_schemas import MotivationEpisode
        query = "SELECT * FROM motivation_episodes WHERE 1=1"
        params = []
        if state:
            query += " AND state = ?"
            params.append(state)
        query += " ORDER BY updated_at DESC"
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(query, tuple(params))
            rows = cursor.fetchall()
            results = []
            for r in rows:
                sc = json.loads(r["scope_json"])
                if scope:
                    match = True
                    for k, v in scope.items():
                        if sc.get(k) != v:
                            match = False
                            break
                    if not match:
                        continue
                results.append(MotivationEpisode(
                    schema_version=1,
                    motivation_id=r["motivation_id"],
                    scope=sc,
                    object_ref=r["object_ref"],
                    kind=r["kind"],
                    origin_event_id=r["origin_event_id"],
                    evidence_refs=json.loads(r["evidence_refs_json"]) if r["evidence_refs_json"] else [],
                    expected_outcome=json.loads(r["expected_outcome_json"]) if r["expected_outcome_json"] else None,
                    intensity=r["intensity"],
                    unresolved=r["unresolved"],
                    state=r["state"],
                    last_review_at=r["last_review_at"],
                    next_review_at=r["next_review_at"],
                    consecutive_no_progress_rounds=r["consecutive_no_progress_rounds"] if "consecutive_no_progress_rounds" in r.keys() else 0,
                    version=r["version"],
                    created_at=r["created_at"],
                    updated_at=r["updated_at"]
                ))
            return results

    def save_conflict_episode(self, conflict) -> bool:
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT OR REPLACE INTO conflict_episodes (
                conflict_id, scope_json, motivation_ids_json, norm_refs_json,
                interpretation_ids_json, alternatives_json, selected_alternative_id,
                outcome_refs_json, state, version, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                conflict.conflict_id,
                json.dumps(conflict.scope, ensure_ascii=False),
                json.dumps(conflict.motivation_ids, ensure_ascii=False),
                json.dumps(conflict.norm_refs, ensure_ascii=False),
                json.dumps(conflict.interpretation_ids, ensure_ascii=False),
                json.dumps(conflict.alternatives, ensure_ascii=False),
                conflict.selected_alternative_id,
                json.dumps(conflict.outcome_refs, ensure_ascii=False),
                conflict.state,
                conflict.version,
                conflict.created_at,
                conflict.updated_at
            ))
            conn.commit()
            return True

    def get_conflict_episode(self, conflict_id: str):
        from models.experience_schemas import ConflictEpisode
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM conflict_episodes WHERE conflict_id = ?", (conflict_id,))
            r = cursor.fetchone()
            if not r:
                return None
            return ConflictEpisode(
                schema_version=1,
                conflict_id=r["conflict_id"],
                scope=json.loads(r["scope_json"]),
                motivation_ids=json.loads(r["motivation_ids_json"]) if r["motivation_ids_json"] else [],
                norm_refs=json.loads(r["norm_refs_json"]) if r["norm_refs_json"] else [],
                interpretation_ids=json.loads(r["interpretation_ids_json"]) if r["interpretation_ids_json"] else [],
                alternatives=json.loads(r["alternatives_json"]) if r["alternatives_json"] else [],
                selected_alternative_id=r["selected_alternative_id"],
                outcome_refs=json.loads(r["outcome_refs_json"]) if r["outcome_refs_json"] else [],
                state=r["state"],
                version=r["version"],
                created_at=r["created_at"],
                updated_at=r["updated_at"]
            )

    def save_reflection_commit(self, commit_data: Dict[str, Any]) -> bool:
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT OR REPLACE INTO reflection_commits (
                commit_id, task_id, call_id, input_snapshot_hash, proposal_hash,
                expected_task_version, expected_run_epoch, status, rejection_code,
                referenced_ids_json, changed_record_versions_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                commit_data["commit_id"],
                commit_data["task_id"],
                commit_data["call_id"],
                commit_data.get("input_snapshot_hash"),
                commit_data.get("proposal_hash"),
                commit_data.get("expected_task_version"),
                commit_data.get("expected_run_epoch"),
                commit_data["status"],
                commit_data.get("rejection_code"),
                json.dumps(commit_data.get("referenced_ids", []), ensure_ascii=False),
                json.dumps(commit_data.get("changed_record_versions", {}), ensure_ascii=False),
                commit_data.get("created_at", time.time())
            ))
            conn.commit()
            return True

    def get_reflection_commit(self, commit_id: str) -> Optional[Dict[str, Any]]:
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM reflection_commits WHERE commit_id = ?", (commit_id,))
            r = cursor.fetchone()
            if not r:
                return None
            return {
                "commit_id": r["commit_id"],
                "task_id": r["task_id"],
                "call_id": r["call_id"],
                "input_snapshot_hash": r["input_snapshot_hash"],
                "proposal_hash": r["proposal_hash"],
                "expected_task_version": r["expected_task_version"],
                "expected_run_epoch": r["expected_run_epoch"],
                "status": r["status"],
                "rejection_code": r["rejection_code"],
                "referenced_ids": json.loads(r["referenced_ids_json"]) if r["referenced_ids_json"] else [],
                "changed_record_versions": json.loads(r["changed_record_versions_json"]) if r["changed_record_versions_json"] else {},
                "created_at": r["created_at"]
            }

