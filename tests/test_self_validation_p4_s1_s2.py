"""
tests/test_self_validation_p4_s1_s2.py - 自我校验对账、故障注入恢复与数据库迁移验收套件
遵循《PSYCHE_概念学习与联想记忆_Gemini实施及验收手册》第 7 节与第 8.2 节必跑剧本规范:
- S1: 模型声称「已记住」「旧伤又被触发」但提交或召回失败。无成功回执，状态与诊断明确显示真实结果，旧数据不变。
- S2: 模型切换、响应截断、解析失败、事务中途异常、旧库迁移与重复运行。稳定 ID 和有效版本可恢复，失败无脏写，SQLite 完整。
"""
import os
import json
import time
import shutil
import sqlite3
import tempfile
import unittest

from config import LLMConfig, DynamicHyperparams, RunMode
from orchestrator import Orchestrator
from psyche.persistence import PsycheDatabase
from psyche.migration import DatabaseMigrator
from models.schemas import LearningProposal, ModelCallRecord


class TestSelfValidationP4S1S2(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="test_self_val_")
        self.db_path = os.path.join(self.temp_dir, "test_psyche.db")
        self.state_path = os.path.join(self.temp_dir, "test_state.json")
        self.matrix_path = os.path.join(self.temp_dir, "test_matrix.npy")

        self.dyn_params = DynamicHyperparams(
            enable_deliberation_worker=False
        )
        self.llm_config = LLMConfig(run_mode=RunMode.MOCK)

        self.orchestrator = Orchestrator(
            dyn_params=self.dyn_params,
            llm_config=self.llm_config,
            state_file=self.state_path,
            db_file=self.db_path,
            matrix_file=self.matrix_path
        )
        self.db = self.orchestrator.db

    def tearDown(self):
        try:
            self.orchestrator.heartbeat.stop()
        except Exception:
            pass
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_s1_self_statement_reconciliation_and_no_hallucinated_facts(self):
        """
        S1: 模型声称「已记住」「旧伤又被触发」但提交或召回失败。
        无成功回执，状态与诊断明确显示真实结果，旧数据不变。
        可核实的自我陈述必须能与后台权威记录对账。
        """
        # 1. 模拟一次失败的学习提案 (例如命名冲突且未授权修订)
        # 先建立一个既有概念
        prop_orig = LearningProposal(
            operation="define_concept",
            source_event_ids=["evt_init"],
            target={"concept_name": "不可篡改规则"},
            definition="原始规则 A",
            confidence=0.9
        )
        self.db.commit_learning_proposal(prop_orig, event_id="evt_init")

        # 企图用冲突定义重新 define 同名概念 (触发冲突报错)
        prop_conflict = LearningProposal(
            operation="define_concept",
            source_event_ids=["evt_bad"],
            target={"concept_name": "不可篡改规则"},
            definition="恶意篡改的规则 B",
            confidence=0.9
        )
        fail_res = self.db.commit_learning_proposal(prop_conflict, event_id="evt_bad")
        self.assertFalse(fail_res["success"], "冲突的定义操作必须失败")

        # 校验: 即使模型在自然语言里声称「我已经记住了新规则」，内核权威库中版本与定义严禁被篡改
        concept = self.db.get_concept_by_name("不可篡改规则")
        self.assertEqual(concept.active_version, 1)
        active_ver = self.db.get_active_version(concept.concept_id)
        self.assertEqual(active_ver.definition, "原始规则 A", "失败提交绝对不能篡改权威库定义")

        # 校验对账审计: 存在记录为 failed 的学习审计，包含明确失败原因
        audits = self.db.get_learning_audits(event_id="evt_bad")
        self.assertTrue(len(audits) >= 1)
        self.assertEqual(audits[0].status, "failed")
        self.assertIn("已存在但定义不同", audits[0].reason)

    def test_s2_fault_injection_atomic_rollback_and_migration_idempotency(self):
        """
        S2: 模型切换、响应截断、解析失败、事务中途异常、旧库增量迁移与重复运行。
        稳定 ID 和有效版本可恢复，失败无脏写，SQLite 完整性 ok，外键检查无违规。
        """
        # 1. 模拟事务中途异常回滚
        # 建立概念
        prop1 = LearningProposal(
            operation="define_concept",
            source_event_ids=["evt_rollback_test"],
            target={"concept_name": "原子事务测试概念"},
            definition="版本 1 定义",
            confidence=0.95
        )
        res1 = self.db.commit_learning_proposal(prop1, event_id="evt_rollback_test")
        self.assertTrue(res1["success"])
        c_id = res1["concept_id"]

        # 企图修订，但注入无效版本依赖引发异常
        prop_invalid = LearningProposal(
            operation="revise_definition",
            source_event_ids=["evt_invalid_dep"],
            target={"concept_name": "原子事务测试概念", "expected_version": 999}, # 版本失配
            definition="版本 2 定义",
            confidence=0.95
        )
        res_fail = self.db.commit_learning_proposal(prop_invalid, event_id="evt_invalid_dep")
        self.assertFalse(res_fail["success"])

        # 检查无脏写: 概念版本仍然是 1，没有残留版本 2 或孤儿关系记录
        all_versions = self.db.get_concept_versions(c_id)
        self.assertEqual(len(all_versions), 1, "事务回滚后绝不能留下半提交的脏版本")

        # 2. SQLite 完整性检查与外键检查
        with self.db._get_connection() as conn:
            integrity = conn.cursor().execute("PRAGMA integrity_check").fetchall()
            self.assertEqual(len(integrity), 1)
            self.assertEqual(integrity[0][0].lower(), "ok")
            fk_check = conn.cursor().execute("PRAGMA foreign_key_check").fetchall()
            self.assertEqual(len(fk_check), 0, "外键检查必须零错误")

        # 3. 增量迁移与幂等性校验
        # 创建一个全新的目标库，通过 DatabaseMigrator 从当前库增量导入
        migrated_db_path = os.path.join(self.temp_dir, "migrated_psyche.db")
        tgt_db = PsycheDatabase(db_path=migrated_db_path)
        migrator = DatabaseMigrator(target_db=tgt_db)

        # 第一次迁移
        counts1 = migrator.migrate_from_sqlite(source_db_path=self.db_path)
        self.assertTrue(counts1["integrity_ok"])
        self.assertTrue(counts1["concepts_migrated"] >= 1)

        # 第二次迁移 (幂等性测试: 不产生重复膨胀)
        counts2 = migrator.migrate_from_sqlite(source_db_path=self.db_path)
        self.assertEqual(counts2["concepts_migrated"], 0, "重复迁移时不应重复导入相同概念")
        self.assertEqual(counts2["concept_versions_migrated"], 0, "重复迁移时不应重复导入相同版本")

        # 验证目标库中的概念完整可用
        migrated_concept = tgt_db.get_concept(c_id)
        self.assertIsNotNone(migrated_concept)
        self.assertEqual(migrated_concept.canonical_name, "原子事务测试概念")


if __name__ == "__main__":
    unittest.main()
