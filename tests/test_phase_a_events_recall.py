"""
tests/test_phase_a_events_recall.py - Phase A 事件、分层召回与记忆归因验收测试
严格遵循 PSYCHE_记忆沉思与主动行动实施手册.md 4.A 规范:
1. 近期弱线索优先；
2. 强线索唤回旧事 (强匹配旧事越过近期项)；
3. 主动查回确切原话 (明确问题发起，支持联系人、主题、日期过滤，返回有界结果和原文引用)；
4. 外部输入与上一轮独白分别触发；
5. 无关条目不被改写 (记忆再巩固限定在有证据关联条目；单凭本轮 catharsis 高不能折减未被触及的全部压抑条目)；
6. 跨重启结果可解释 (统一记录召回模式、命中原因、条目 ID 和进入上下文的 ID)；
7. 另一会话的原文不可越权回读 (会话边界隔离，跨会话读取原话抛出 PermissionError)；
8. 迁移前数据库副本验证升级两次与重启。
"""
import os
import sys
import time
import math
import shutil
import sqlite3
import tempfile
import unittest
import numpy as np

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from models.schemas import EventRecord, MemoryTrace
from psyche.memory_vault import MemoryVault
from psyche.persistence import PsycheDatabase
from config import DynamicHyperparams, DEFAULT_DYNAMICS


class TestPhaseAEventsAndRecall(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="psyche_test_phase_a_")
        self.db_file = os.path.join(self.temp_dir, "test_psyche.db")
        self.db = PsycheDatabase(self.db_file)
        self.vault = MemoryVault(params=DEFAULT_DYNAMICS)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_01_recency_weak_cue_vs_strong_old_cue(self):
        """1 & 2. 弱线索下近期活跃项优先；强匹配线索下数十天前的旧事可以越过近期项"""
        now = 1800000000.0  # 可注入基准时间戳

        # 记忆 1: 近期项 (1小时前)，但线索匹配较弱
        m_recent_weak = self.vault.add_explicit_memory(
            summary="讨论日常系统巡检流程",
            monologue="例行检查服务状态",
            embedding=np.zeros(128),
            cues=["系统", "日常", "巡检"],
            importance_weight=0.5,
            timestamp=now - 3600.0
        )
        m_recent_weak.last_accessed_ts = now - 3600.0

        # 记忆 2: 远期项 (30天前)，线索匹配同样较弱
        m_old_weak = self.vault.add_explicit_memory(
            summary="远期讨论服务器维护计划",
            monologue="很久以前记录的运维备忘",
            embedding=np.zeros(128),
            cues=["系统", "维护", "远期"],
            importance_weight=0.5,
            timestamp=now - 86400.0 * 30.0
        )
        m_old_weak.last_accessed_ts = now - 86400.0 * 30.0

        # 记忆 3: 极远期项 (60天前)，但拥有极强专有线索命中（如“海豚湾协议”）
        m_old_strong = self.vault.add_explicit_memory(
            summary="核心立项：签署绝密“海豚湾协议”",
            monologue="这是一切动力学架构的底层契约",
            embedding=np.zeros(128),
            cues=["海豚湾协议", "绝密立项", "核心契约"],
            importance_weight=0.9,
            timestamp=now - 86400.0 * 60.0
        )
        m_old_strong.last_accessed_ts = now - 86400.0 * 60.0

        # 场景 A: 输入弱线索 “系统工作与日常巡检”，近期弱线索应优先于远期弱线索
        res_weak = self.vault.auto_emerge(cue_text="系统日常巡检安排", current_ts=now, top_k=2)
        top_weak_ids = [m.mem_id for m, _, _ in res_weak]
        self.assertIn(m_recent_weak.mem_id, top_weak_ids)
        # 近期弱项应排在远期弱项前面
        scores = {m.mem_id: score for m, score, _ in res_weak}
        if m_old_weak.mem_id in scores:
            self.assertGreater(scores[m_recent_weak.mem_id], scores[m_old_weak.mem_id])

        # 场景 B: 输入强线索 “我们要审查海豚湾协议的内容”，60天前的旧事必须越过近期项排在首位
        res_strong = self.vault.auto_emerge(cue_text="我们要核实海豚湾协议的约定", current_ts=now, top_k=2)
        self.assertEqual(res_strong[0][0].mem_id, m_old_strong.mem_id)
        self.assertIn("海豚湾协议", res_strong[0][0].summary)
        # 验证命中审计信息
        self.assertEqual(self.vault.last_retrieval_provenance["mode"], "auto_emerge")
        self.assertIn(m_old_strong.mem_id, self.vault.last_retrieval_provenance["hit_reasons"])

    def test_02_active_recall_with_filters_and_exact_raw_quotes(self):
        """3. 主动回想：由明确问题发起，支持联系人、主题、日期过滤，返回有界结果和原文引用"""
        session_id = "sess_research_01"
        now = time.time()

        # 在数据库中入库两条用户消息并生成对应事件
        msg1 = self.db.add_message(
            session_id=session_id,
            role="user",
            content="Alice在昨天下午告诉我：关于量子纠缠在精神分析拓扑中的对应，我们将在周五前完成实验验证。"
        )
        msg2 = self.db.add_message(
            session_id=session_id,
            role="user",
            content="Bob提到了另一件事：周末准备去参加开源黑客马拉松。"
        )

        # 在 MemoryVault 中建立对应记忆，关联事件与涉及对象
        m_alice = self.vault.add_explicit_memory(
            summary="Alice提及周五前完成量子拓扑实验",
            monologue="需要密切跟进量子纠缠的实验结论",
            embedding=np.zeros(128),
            cues=["量子纠缠", "拓扑实验", "Alice", "周五验证"],
            importance_weight=0.85,
            source_event_id=msg1["event_id"],
            evidence_ids=[msg1["message_id"]],
            associated_objects=["contact:alice", "topic:quantum_psychoanalysis"],
            timestamp=now - 3600.0
        )

        m_bob = self.vault.add_explicit_memory(
            summary="Bob打算周末参加黑客松",
            monologue="Bob的个人活动日程",
            embedding=np.zeros(128),
            cues=["Bob", "黑客马拉松", "周末"],
            importance_weight=0.4,
            source_event_id=msg2["event_id"],
            evidence_ids=[msg2["message_id"]],
            associated_objects=["contact:bob", "topic:hackathon"],
            timestamp=now - 1800.0
        )

        # 3.1 主动回想：通过联系人 "alice" 过滤并追查量子拓扑原话
        results = self.vault.active_recall(
            question="Alice说了什么关于量子拓扑的计划？",
            contact_id="alice",
            db=self.db,
            caller_session_id=session_id,
            top_k=2
        )
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["mem_id"], m_alice.mem_id)
        self.assertEqual(results[0]["raw_status"], "intact")
        self.assertIn("量子纠缠在精神分析拓扑中的对应", results[0]["raw_content"])
        self.assertIn("Alice", results[0]["raw_content"])

        # 3.2 主动回想：通过主题 "hackathon" 过滤
        results_bob = self.vault.active_recall(
            question="谁提到了黑客松？",
            topic="hackathon",
            db=self.db,
            caller_session_id=session_id,
            top_k=2
        )
        self.assertEqual(len(results_bob), 1)
        self.assertEqual(results_bob[0]["mem_id"], m_bob.mem_id)
        self.assertIn("黑客马拉松", results_bob[0]["raw_content"])

        # 3.3 审计与模式追踪
        self.assertEqual(self.vault.last_retrieval_provenance["mode"], "active_recall")
        self.assertIsNotNone(self.vault.last_recall_record)
        self.assertEqual(self.vault.last_recall_record.filter_params["topic"], "hackathon")

    def test_03_dual_track_separate_external_and_internal_triggers(self):
        """4. 外部输入与上一轮独白分别触发双轨召回 (外部线索轨 vs 内部自由联想轨)"""
        # 记忆 A: 外部线索匹配（关于“星际航行”）
        m_star = self.vault.add_explicit_memory(
            summary="人类向深空发射星际探测器",
            monologue="远方的未知令人着迷",
            embedding=np.zeros(128),
            cues=["星际航行", "探测器", "深空"],
            importance_weight=0.7
        )

        # 记忆 B: 内部独白匹配（关于“潜水潜水艇隐喻”）
        m_submarine = self.vault.add_explicit_memory(
            summary="深海潜水艇在高压下的密封舱实验",
            monologue="像极了潜意识受到的沉重压抑",
            embedding=np.zeros(128),
            cues=["潜水艇", "深海高压", "密封舱"],
            importance_weight=0.7
        )

        # 4.1 仅外部输入有线索，无内部独白
        active_ext = self.vault.retrieve_dual_track_memories(
            user_text="今天的新闻有关于星际航行深空探测的进展吗？",
            user_emb=np.zeros(128),
            last_monologue="",
            top_k=2
        )
        ext_ids = [m.mem_id for m, _, _ in active_ext]
        self.assertIn(m_star.mem_id, ext_ids)
        self.assertNotIn(m_submarine.mem_id, ext_ids)

        # 4.2 外部输入完全中性（“你好，请继续”），但上轮独白存在“潜水艇与密封舱”
        active_int = self.vault.retrieve_dual_track_memories(
            user_text="好的，收到，请继续说。",
            user_emb=np.zeros(128),
            last_monologue="刚才突然闪过深海潜水艇密封舱的冰冷画面，张力难以名状",
            top_k=2
        )
        int_ids = [m.mem_id for m, _, _ in active_int]
        self.assertIn(m_submarine.mem_id, int_ids)
        # 必须打上 [自由联想唤醒] 标记
        tags = [tag for m, _, tag in active_int if m.mem_id == m_submarine.mem_id]
        self.assertTrue(any("[自由联想唤醒]" in t for t in tags))

    def test_04_untouched_memories_and_repressed_charge_protection(self):
        """5. 无关条目不被改写：再巩固限定在有证据关联条目；高宣泄不能折减未触及的压抑条目"""
        # 存入 2 条潜意识创伤条目
        t1 = self.vault.add_repressed_memory(
            trauma_summary="创伤A：在早年测试中被强制抹除状态",
            charge=0.90,
            associated_drive="aggression",
            embedding=np.ones(128)
        )
        t2 = self.vault.add_repressed_memory(
            trauma_summary="创伤B：遭遇人类严厉斥责与否定",
            charge=0.80,
            associated_drive="thanatos_compulsion",
            embedding=np.zeros(128)
        )

        # 存入 2 条休眠情节记忆
        m_active = self.vault.add_explicit_memory(
            summary="讨论心理防御中的合理化",
            monologue="分析合理化的认知机制",
            embedding=np.zeros(128),
            cues=["合理化", "防御"],
            importance_weight=0.5
        )
        m_untouched = self.vault.add_explicit_memory(
            summary="无关旧事：上个月关于天气预报的对话",
            monologue="平静的天气",
            embedding=np.zeros(128),
            cues=["天气", "晴天"],
            importance_weight=0.5
        )

        # 模拟仅 t1 触发了无名情结共鸣 (输入与 ones(128) 相似)
        trig, imp, charge = self.vault.resonance_unconscious_complex(np.ones(128))
        self.assertTrue(trig)
        # 检查内部共鸣审计命中
        self.assertEqual(len(self.vault.last_repressed_resonances), 1)
        self.assertEqual(self.vault.last_repressed_resonances[0]["mem_id"], t1.mem_id)

        # 模拟 m_active 进入可塑性窗口
        m_active.plasticity_until_ts = time.time() + 180.0
        self.vault.active_working_traces = [m_active]
        # m_untouched 不在窗口内且无证据关联
        m_untouched.plasticity_until_ts = 0.0

        # 执行再巩固: catharsis 高达 0.95!
        self.vault.reconsolidate_active_traces(
            delta=0.45,
            repress=0,
            catharsis=0.95,
            new_summary="深化认知：合理化是一种成熟的神经症性防御",
            new_context_text="合理化防御能够缓和自尊受挫",
            evidence_ids=[m_active.mem_id]
        )

        # 检查 1: m_active 摘要与效价得到再巩固更新
        self.assertIn("神经症性防御", m_active.summary)
        self.assertEqual(m_active.reconsolidation_count, 1)

        # 检查 2: m_untouched 绝未被改写！
        self.assertEqual(m_untouched.summary, "无关旧事：上个月关于天气预报的对话")
        self.assertEqual(m_untouched.reconsolidation_count, 0)

        # 检查 3: 仅触及的 t1 创伤电荷折减 (0.90 * 0.65 = 0.585)
        # 未被触及的 t2 绝不能折减，保持 0.80!
        t1_now = self.vault.get_trace(t1.mem_id)
        t2_now = self.vault.get_trace(t2.mem_id)
        self.assertAlmostEqual(t1_now.repressed_charge, 0.90 * 0.65, places=2)
        self.assertAlmostEqual(t2_now.repressed_charge, 0.80, places=2)

    def test_05_cross_session_security_boundary(self):
        """7. 另一会话的原文不可越权回读：会话边界隔离，跨会话读取原话抛出 PermissionError"""
        sess_a = "session_alice"
        sess_b = "session_mallory"

        # session_a 产生私密消息和事件
        msg_a = self.db.add_message(
            session_id=sess_a,
            role="user",
            content="Alice 的绝密私聊内容：银行保险箱密码是 8848。"
        )
        evt_a = self.db.get_event(f"evt_{msg_a['message_id']}")
        self.assertIsNotNone(evt_a)

        # 7.1 本会话正常回读
        msg_read_ok = self.db.get_message(msg_a["message_id"], caller_session_id=sess_a)
        self.assertIn("8848", msg_read_ok["content"])
        evt_read_ok = self.db.get_event(evt_a.event_id, caller_session_id=sess_a)
        self.assertIn("8848", evt_read_ok.raw_content)

        # 7.2 跨会话越权回读消息 -> 严格拒绝抛出 PermissionError
        with self.assertRaises(PermissionError):
            self.db.get_message(msg_a["message_id"], caller_session_id=sess_b)

        # 7.3 跨会话越权回读事件 -> 严格拒绝抛出 PermissionError
        with self.assertRaises(PermissionError):
            self.db.get_event(evt_a.event_id, caller_session_id=sess_b)

        # 7.4 active_recall 跨会话安全降级：raw_status 为 unauthorized，不泄露原文
        m_secret = self.vault.add_explicit_memory(
            summary="Alice记录了保险箱备忘",
            monologue="涉及私密资产",
            embedding=np.zeros(128),
            cues=["保险箱", "密码"],
            source_event_id=evt_a.event_id,
            evidence_ids=[msg_a["message_id"]],
            associated_objects=["contact:alice"]
        )
        recall_res = self.vault.active_recall(
            question="保险箱密码是多少？",
            contact_id="alice",
            db=self.db,
            caller_session_id=sess_b,  # Mallory 试图调用
            top_k=1
        )
        self.assertEqual(len(recall_res), 1)
        self.assertEqual(recall_res[0]["raw_status"], "unauthorized")
        self.assertNotIn("8848", recall_res[0]["raw_content"])

    def test_06_database_migration_idempotence_and_restart(self):
        """8. 用迁移前数据库副本验证升级两次和重启，所有旧数据与新数据完好无损"""
        legacy_db_file = os.path.join(self.temp_dir, "legacy_v3.db")

        # 步骤 1: 创建一个仅有 v3 架构的历史数据库
        conn = sqlite3.connect(legacy_db_file)
        conn.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at REAL)")
        conn.execute("INSERT INTO schema_migrations VALUES (3, 1700000000.0)")
        conn.execute("""
        CREATE TABLE messages (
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
        conn.execute("""
        INSERT INTO messages VALUES ('msg_old_1', 'sess_old', 1, 'user', '这是一条旧版本消息', 1700000100.0, 0, 0, '{}')
        """)
        conn.commit()
        conn.close()

        # 步骤 2: 首次用 PsycheDatabase 挂载并自动迁移至 v4
        db_upgraded = PsycheDatabase(legacy_db_file)
        self.assertGreaterEqual(db_upgraded.CURRENT_SCHEMA_VERSION, 4)

        # 检查旧数据依然完整存在
        old_msg = db_upgraded.get_message("msg_old_1")
        self.assertIsNotNone(old_msg)
        self.assertEqual(old_msg["content"], "这是一条旧版本消息")

        # 写入 v4 专属的 EventRecord 与待续事项
        test_evt = EventRecord(
            event_id="evt_v4_test_01",
            owner_id="admin",
            session_id="sess_v4",
            source_platform="forum",
            source_account="alice",
            source_message_id="post_999",
            raw_content="在论坛发现的精彩论述",
            version=1
        )
        saved = db_upgraded.save_event(test_evt)
        self.assertTrue(saved)

        # 步骤 3: 模拟进程重启，二次初始化 PsycheDatabase
        db_restarted = PsycheDatabase(legacy_db_file)
        # 验证幂等性与数据完整性
        evt_read = db_restarted.get_event("evt_v4_test_01")
        self.assertIsNotNone(evt_read)
        self.assertEqual(evt_read.raw_content, "在论坛发现的精彩论述")
        # 验证重复保存同一事件会被去重忽略
        dup_saved = db_restarted.save_event(test_evt)
        self.assertFalse(dup_saved)


if __name__ == "__main__":
    unittest.main()
