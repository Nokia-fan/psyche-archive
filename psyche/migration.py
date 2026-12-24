"""
psyche/migration.py - 认知内核数据库增量迁移与灾难恢复工具 (DatabaseMigrator)
=============================================================================
遵循实施手册第 10 节规范:
1. 增量迁移: 保留原主键、时间戳与关联关系，按业务唯一键防重复导入；
2. 缺失来源的历史数据保留为历史记录并标注来源未知 (source_platform='unknown')；
3. 验证幂等导入 (迁移两次无数据膨胀)、重启恢复、失败原子回滚及 SQLite 完整性；
4. 遗留后台任务恢复策略: 将遗留的 executing/in_progress 任务安全置为 waiting/reclaimed。
=============================================================================
"""
import os
import time
import json
import sqlite3
from typing import Dict, Any, List, Optional
from models.schemas import EventRecord, PendingIntentRecord, IntentStatus, ActionAuditRecord
from psyche.persistence import PsycheDatabase


class DatabaseMigrator:
    def __init__(self, target_db: PsycheDatabase):
        self.target_db = target_db

    def check_sqlite_integrity(self, db_path: Optional[str] = None) -> bool:
        """检查 SQLite 数据库文件完整性"""
        path = db_path or self.target_db.db_path
        if not os.path.exists(path):
            return False
        try:
            conn = sqlite3.connect(f"file:{os.path.abspath(path)}?mode=ro", uri=True)
            cursor = conn.cursor()
            cursor.execute("PRAGMA integrity_check")
            res = cursor.fetchall()
            conn.close()
            return len(res) == 1 and res[0][0].lower() == "ok"
        except Exception:
            return False

    def migrate_from_sqlite(self, source_db_path: str) -> Dict[str, Any]:
        """
        从历史版本 SQLite 库执行安全增量迁移
        """
        if not os.path.exists(source_db_path):
            raise FileNotFoundError(f"源数据库不存在: {source_db_path}")

        # 1. 前置完整性校验
        if not self.check_sqlite_integrity(source_db_path):
            raise ValueError(f"源数据库文件损坏，未通过 PRAGMA integrity_check: {source_db_path}")

        src_conn = sqlite3.connect(f"file:{os.path.abspath(source_db_path)}?mode=ro", uri=True)
        src_conn.row_factory = sqlite3.Row
        src_cursor = src_conn.cursor()

        # 检查源数据库中的表名
        src_cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
        source_tables = set(r["name"] for r in src_cursor.fetchall())

        counts = {
            "events_migrated": 0,
            "intents_migrated": 0,
            "actions_migrated": 0,
            "tasks_reclaimed": 0,
            "legacy_messages_migrated": 0,
            "concepts_migrated": 0,
            "concept_versions_migrated": 0,
            "concept_relations_migrated": 0
        }

        # 2. 目标数据库开启事务原子导入
        with self.target_db._get_connection() as tgt_conn:
            tgt_cursor = tgt_conn.cursor()

            # 2.1 迁移 inbound_events -> events
            if "inbound_events" in source_tables:
                src_cursor.execute("SELECT * FROM inbound_events")
                inbounds = src_cursor.fetchall()
                for row in inbounds:
                    event_id = row["event_id"]
                    # 检查是否已存在
                    tgt_cursor.execute("SELECT 1 FROM events WHERE event_id = ?", (event_id,))
                    if tgt_cursor.fetchone():
                        continue

                    raw_meta = {}
                    if row["raw_data_json"]:
                        try:
                            raw_meta = json.loads(row["raw_data_json"])
                        except Exception:
                            pass
                    raw_meta["migrated_from"] = "inbound_events"

                    tgt_cursor.execute("""
                    INSERT OR IGNORE INTO events
                    (event_id, owner_id, session_id, source_platform, source_account, source_message_id, target_object_id, timestamp, raw_content, raw_reference_id, version, metadata_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                    """, (
                        event_id,
                        "psyche",
                        row["sender_id"],
                        row["channel"] or "unknown",
                        row["bot_account"] or "unknown",
                        row["platform_message_id"] or event_id,
                        row["sender_id"],
                        row["timestamp"],
                        row["content"],
                        None,
                        json.dumps(raw_meta, ensure_ascii=False)
                    ))
                    if tgt_cursor.rowcount > 0:
                        counts["events_migrated"] += 1

            # 2.2 迁移历史消息 (messages 表中缺失平台来源的记录标记为 unknown)
            if "messages" in source_tables:
                src_cursor.execute("SELECT * FROM messages")
                msgs = src_cursor.fetchall()
                for m in msgs:
                    m_id = m["message_id"]
                    synthetic_event_id = f"evt_mig_{m_id}"
                    tgt_cursor.execute("SELECT 1 FROM events WHERE event_id = ?", (synthetic_event_id,))
                    if tgt_cursor.fetchone():
                        continue

                    meta = {"migrated_from": "legacy_messages", "seq": m["seq"], "source_unverified": True}
                    tgt_cursor.execute("""
                    INSERT OR IGNORE INTO events
                    (event_id, owner_id, session_id, source_platform, source_account, source_message_id, target_object_id, timestamp, raw_content, raw_reference_id, version, metadata_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                    """, (
                        synthetic_event_id,
                        "psyche",
                        m["session_id"],
                        "unknown",  # 实施手册明确: 缺来源的历史数据标注来源未知
                        m["role"],
                        m_id,
                        m["session_id"],
                        m["timestamp"],
                        m["content"],
                        None,
                        json.dumps(meta, ensure_ascii=False)
                    ))
                    if tgt_cursor.rowcount > 0:
                        counts["legacy_messages_migrated"] += 1

            # 2.3 迁移 proactive_tasks -> pending_intents
            if "proactive_tasks" in source_tables:
                src_cursor.execute("SELECT * FROM proactive_tasks")
                tasks = src_cursor.fetchall()
                for t in tasks:
                    t_id = t["trigger_id"]
                    tgt_cursor.execute("SELECT 1 FROM pending_intents WHERE intent_id = ?", (t_id,))
                    if tgt_cursor.fetchone():
                        continue

                    st_str = t["status"]
                    intent_st = IntentStatus.OPEN
                    if st_str == "executed":
                        intent_st = IntentStatus.DONE
                    elif st_str in ("cancelled", "expired"):
                        intent_st = IntentStatus.CANCELLED

                    tgt_cursor.execute("""
                    INSERT OR IGNORE INTO pending_intents
                    (intent_id, kind, scope, target_object, origin_motivation, topic_or_draft, evidence_ids_json, next_review_ts, action_condition, status, version, session_id, created_at, updated_at, metadata_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)
                    """, (
                        t_id,
                        t["task_type"] or "reminder",
                        "direct",
                        t["contact_id"],
                        "迁移历史计划",
                        t["content"],
                        json.dumps([]),
                        t["due_time"],
                        None,
                        intent_st.value if hasattr(intent_st, "value") else str(intent_st),
                        t["session_id"],
                        t["created_at"],
                        t["updated_at"],
                        json.dumps({"migrated_from": "proactive_tasks", "channel": t["channel"]}, ensure_ascii=False)
                    ))
                    if tgt_cursor.rowcount > 0:
                        counts["intents_migrated"] += 1

            # 2.4 迁移 outbound_messages -> action_audits
            if "outbound_messages" in source_tables:
                src_cursor.execute("SELECT * FROM outbound_messages")
                outbounds = src_cursor.fetchall()
                for o in outbounds:
                    act_id = o["outbound_id"]
                    tgt_cursor.execute("SELECT 1 FROM action_audits WHERE action_id = ?", (act_id,))
                    if tgt_cursor.fetchone():
                        continue

                    # 映射历史状态
                    raw_st = o["status"]
                    exec_st = "delivered" if raw_st == "sent" else (
                        "failed" if raw_st == "failed" else "pending"
                    )
                    receipt_data = {"platform_id": o["platform_id"], "migrated": True}

                    tgt_cursor.execute("""
                    INSERT OR IGNORE INTO action_audits
                    (action_id, intent_id, intent_version, action_type, target, content, rule_verdict_json, execution_status, platform_receipt_json, feedback_ref, is_mock, idempotency_key, timestamp)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                    """, (
                        act_id,
                        o["trigger_task_id"],
                        1,
                        "outreach_send",
                        o["contact_id"],
                        o["content"],
                        json.dumps({"channel": o["channel"]}, ensure_ascii=False),
                        exec_st,
                        json.dumps(receipt_data, ensure_ascii=False),
                        None,
                        act_id,
                        o["created_at"]
                    ))
                    if tgt_cursor.rowcount > 0:
                        counts["actions_migrated"] += 1

            
            # 2.4.1 迁移认知概念与规则 (cognitive_concepts, concept_versions, concept_relations)
            if "cognitive_concepts" in source_tables:
                src_cursor.execute("SELECT * FROM cognitive_concepts")
                for c in src_cursor.fetchall():
                    tgt_cursor.execute("""
                    INSERT OR IGNORE INTO cognitive_concepts
                    (concept_id, canonical_name, aliases_json, scope_id, active_version, status, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """, (
                        c["concept_id"], c["canonical_name"], c["aliases_json"], c["scope_id"],
                        c["active_version"], c["status"], c["created_at"], c["updated_at"]
                    ))
                    if tgt_cursor.rowcount > 0:
                        counts["concepts_migrated"] += 1

            if "concept_versions" in source_tables:
                src_cursor.execute("SELECT * FROM concept_versions")
                for v in src_cursor.fetchall():
                    tgt_cursor.execute("""
                    INSERT OR IGNORE INTO concept_versions
                    (version_id, concept_id, version, definition, condition_json, positive_examples_json, negative_examples_json, source_event_id, replaces_version, status, change_reason, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, (
                        v["version_id"], v["concept_id"], v["version"], v["definition"],
                        v["condition_json"], v["positive_examples_json"], v["negative_examples_json"],
                        v["source_event_id"], v["replaces_version"], v["status"], v["change_reason"], v["created_at"]
                    ))
                    if tgt_cursor.rowcount > 0:
                        counts["concept_versions_migrated"] += 1

            if "concept_relations" in source_tables:
                src_cursor.execute("SELECT * FROM concept_relations")
                for r in src_cursor.fetchall():
                    tgt_cursor.execute("""
                    INSERT OR IGNORE INTO concept_relations
                    (relation_id, source_concept_id, source_version, relation_type, target_concept_id, target_version, condition_json, source_event_id, status, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, (
                        r["relation_id"], r["source_concept_id"], r["source_version"], r["relation_type"],
                        r["target_concept_id"], r["target_version"], r["condition_json"],
                        r["source_event_id"], r["status"], r["created_at"]
                    ))
                    if tgt_cursor.rowcount > 0:
                        counts["concept_relations_migrated"] += 1

            if "cognitive_learning_audit" in source_tables:
                src_cursor.execute("SELECT * FROM cognitive_learning_audit")
                for a in src_cursor.fetchall():
                    tgt_cursor.execute("""
                    INSERT OR IGNORE INTO cognitive_learning_audit
                    (audit_id, event_id, concept_id, version, operation, proposer, status, reason, idempotency_key, metadata_json, timestamp)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, (
                        a["audit_id"], a["event_id"], a["concept_id"], a["version"],
                        a["operation"], a["proposer"], a["status"], a["reason"],
                        a["idempotency_key"], a["metadata_json"], a["timestamp"]
                    ))

            # 2.5 遗留后台任务恢复 (Deliberation tasks / P1 tasks reclamation)
            tgt_cursor.execute("""
            UPDATE deliberation_tasks
            SET status = 'waiting',
                claimed_by = NULL,
                claim_expires_at = NULL,
                updated_at = ?
            WHERE status = 'in_progress' AND (claim_expires_at IS NULL OR claim_expires_at < ?)
            """, (time.time(), time.time()))
            counts["tasks_reclaimed"] += tgt_cursor.rowcount

        src_conn.close()

        # 3. 后置完整性校验
        post_ok = self.check_sqlite_integrity()
        counts["integrity_ok"] = post_ok

        return counts
