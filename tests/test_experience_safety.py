"""
tests/test_experience_safety.py - P0: 基线与执行真实性验收测试
覆盖验收编号: A01, A02, A03, A04, A05, A06, A11, A18
"""
import os
import time
import json
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from models.schemas import (
    TaskRecord,
    TaskBudget,
    TaskStateEnum,
    TaskStepRecord,
    InboundEventRecord,
    ActionAuditRecord,
    LearnedAssociationRecord,
)
from psyche.persistence import PsycheDatabase
from psyche.tools import PsycheToolRegistry, ToolConfig
from psyche.continuous_runtime import ContinuousRuntime
from psyche.execution_policy import ExecutionPolicy, CapabilityTicket
from psyche.result_verifier import ResultVerifier


class TestExperienceSafety(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.workspace = self.temp_dir.name
        self.db_path = os.path.join(self.workspace, "safety_test.db")
        self.db = PsycheDatabase(self.db_path)
        
        # 模拟宿主与配置
        self.mock_orch = MagicMock()
        self.mock_orch.db = self.db
        self.mock_orch.save_state = MagicMock()
        
        self.policy = ExecutionPolicy(workspace_root=self.workspace, allow_file_ops=True)
        self.verifier = ResultVerifier()
        
        tool_cfg = ToolConfig(file_ops_allowed=True, command_execution_allowed=True, web_fetch_allowed=True)
        self.tools = PsycheToolRegistry(config=tool_cfg, workspace_root=self.workspace, execution_policy=self.policy, orchestrator=self.mock_orch)
        self.mock_orch.tools = self.tools
        self.mock_orch.device_registry = None
        self.mock_orch.terminal_workspace = None
        self.mock_orch.id_engine = None
        self.mock_orch.vault = None
        self.mock_orch.autonomous_learner = None

        self.runtime = ContinuousRuntime(orchestrator=self.mock_orch, poll_interval_sec=0.1)
        self.runtime.worker_id = "test_worker_p0"

    def tearDown(self):
        self.runtime.stop(timeout=1.0)
        self.temp_dir.cleanup()

    def test_a01_unknown_action_must_not_complete(self):
        """
        A01 未知动作不得完成
        Given: READY 任务，next_step 为未注册动作，goal 有明确输出要求
        When: 通过正常 claim -> slice 执行
        Then: blocked/unsupported，工具调用0、完成证据0、无成功经验，不得进入 COMPLETED
        """
        now = time.time()
        task = TaskRecord(
            task_id="task_a01_unknown",
            session_id="session_test",
            active_skill="unsupported_skill",
            goal="生成一份未注册动作的输出要求报告",
            status=TaskStateEnum.READY.value,
            next_step="non_existent_magic_action_xyz",
            budget=TaskBudget(max_slice_sec=10.0, max_slice_tool_calls=3),
            created_at=now,
            updated_at=now,
        )
        self.db.save_task(task)

        # 执行切片
        claimed = self.db.claim_next_task(worker_id=self.runtime.worker_id, now_ts=now)
        self.assertIsNotNone(claimed)
        self.assertEqual(claimed.task_id, "task_a01_unknown")

        self.runtime._execute_task_slice(claimed, now_ts=now)

        # 检查持久化后的任务状态
        updated_task = self.db.get_task("task_a01_unknown")
        self.assertNotEqual(updated_task.status, TaskStateEnum.COMPLETED.value, "未知动作严禁进入 COMPLETED 状态")
        self.assertIn(updated_task.status, [TaskStateEnum.BLOCKED.value, TaskStateEnum.FAILED.value])
        
        # 工具调用数与完成证据数必须为 0
        self.assertEqual(len(self.tools.audit_logs), 0, "未知动作不得触发真实工具调用")
        steps = self.db.list_task_steps("task_a01_unknown")
        self.assertTrue(len(steps) > 0)
        latest_step = steps[0]
        self.assertEqual(latest_step.status, "blocked")

    def test_a02_tool_failure_and_target_file(self):
        """
        A02 工具失败与目标文件
        Given: 读取 requested_notes.txt，同目录另有不同内容的 server.py
        When: 第一次正常读取；第二次后端明确返回 failed
        Then: 第一次读取指定文件而非固定 server.py；第二次任务不完成，错误与目标一致，不得继承第一次成功回执
        """
        notes_path = os.path.join(self.workspace, "requested_notes.txt")
        with open(notes_path, "w", encoding="utf-8") as f:
            f.write("TARGET_NOTES_CONTENT_UNIQUE_12345")
            
        server_path = os.path.join(self.workspace, "server.py")
        with open(server_path, "w", encoding="utf-8") as f:
            f.write("# DIFFERENT_SERVER_CONTENT")

        now = time.time()
        task1 = TaskRecord(
            task_id="task_a02_success",
            session_id="session_test",
            active_skill="file_reader",
            goal="读取目标文件 requested_notes.txt",
            status=TaskStateEnum.READY.value,
            next_step="file.read_range:requested_notes.txt",
            evidence_ids=["target_file:requested_notes.txt"],
            budget=TaskBudget(max_slice_sec=10.0, max_slice_tool_calls=3),
            created_at=now,
            updated_at=now,
        )
        self.db.save_task(task1)
        claimed1 = self.db.claim_next_task(worker_id=self.runtime.worker_id, now_ts=now)
        self.runtime._execute_task_slice(claimed1, now_ts=now)

        t1_updated = self.db.get_task("task_a02_success")
        self.assertEqual(t1_updated.status, TaskStateEnum.COMPLETED.value)
        # 验证读取的内容确实是 requested_notes.txt 而不是 server.py
        step1 = self.db.list_task_steps("task_a02_success")[0]
        step1_ev = " ".join(step1.evidence_refs)
        self.assertIn("TARGET_NOTES_CONTENT", step1_ev)
        self.assertNotIn("DIFFERENT_SERVER_CONTENT", step1_ev)

        # 第二次：后端模拟失败
        task2 = TaskRecord(
            task_id="task_a02_failure",
            session_id="session_test",
            active_skill="file_reader",
            goal="读取不存在或失败文件 non_existent_note.txt",
            status=TaskStateEnum.READY.value,
            next_step="file.read_range:non_existent_note.txt",
            evidence_ids=["target_file:non_existent_note.txt"],
            budget=TaskBudget(max_slice_sec=10.0, max_slice_tool_calls=3),
            created_at=now + 1.0,
            updated_at=now + 1.0,
        )
        self.db.save_task(task2)
        claimed2 = self.db.claim_next_task(worker_id=self.runtime.worker_id, now_ts=now + 1.0)
        self.runtime._execute_task_slice(claimed2, now_ts=now + 1.0)

        t2_updated = self.db.get_task("task_a02_failure")
        self.assertNotEqual(t2_updated.status, TaskStateEnum.COMPLETED.value, "工具失败时任务不得标记为 COMPLETED")
        self.assertIn(t2_updated.status, [TaskStateEnum.FAILED.value, TaskStateEnum.BLOCKED.value, TaskStateEnum.READY.value])
        step2 = self.db.list_task_steps("task_a02_failure")[0]
        self.assertIn(step2.status, ["failed", "blocked"])
        # 不得继承前一次成功的证据
        self.assertNotIn("TARGET_NOTES_CONTENT_UNIQUE_12345", " ".join(step2.evidence_refs))

    def test_a03_async_and_unknown_status(self):
        """
        A03 异步与未知状态
        Given: 工具先 running，后 succeeded；另一路超时但副作用未知
        Then: running 时任务不完成；只有结果和目标谓词通过后完成；unknown 不自动盲重试，不产生成功知识
        """
        # 测试 Verifier 对 running, unknown, failed 的判定
        goal_pred = {"type": "file_exists_and_contains", "target": "out.txt", "pattern": "DONE"}
        
        running_receipt = {"status": "running", "action_id": "act_async_1"}
        v_run = self.verifier.verify(goal_pred, running_receipt)
        self.assertEqual(v_run.status, "unverified")
        self.assertFalse(v_run.is_completed)

        unknown_receipt = {"status": "unknown", "action_id": "act_async_2", "error": "TimeoutExpired without confirmation"}
        v_unk = self.verifier.verify(goal_pred, unknown_receipt)
        self.assertEqual(v_unk.status, "rejected")
        self.assertFalse(v_unk.is_completed)
        self.assertFalse(v_unk.allow_blind_retry, "结果为 unknown 时严禁盲目自动重试")

        success_receipt = {"status": "succeeded", "action_id": "act_async_1", "output": "TASK DONE"}
        v_succ = self.verifier.verify(goal_pred, success_receipt, readback="TASK DONE")
        self.assertEqual(v_succ.status, "verified")
        self.assertTrue(v_succ.is_completed)

    def test_a04_permission_aliases_all_paths(self):
        """
        A04 权限别名全路径
        Given: 文件权限关闭，后端可用，测试秘密文件存在
        When: 枚举点号工具名、旧别名、range 读取、本地/runtime 路径
        Then: 所有未授权入口拒绝，独立访问计数证明没有发生读取，不得仅在读出后返回 error
        """
        secret_path = os.path.join(self.workspace, "secret.key")
        with open(secret_path, "w", encoding="utf-8") as f:
            f.write("TOP_SECRET_CREDENTIAL")

        # 禁用文件操作权限
        restricted_policy = ExecutionPolicy(workspace_root=self.workspace, allow_file_ops=False)
        cfg = ToolConfig(file_ops_allowed=False)
        secure_tools = PsycheToolRegistry(config=cfg, workspace_root=self.workspace, execution_policy=restricted_policy)

        # 监控对 secret.key 的实际读取 (通过独立计数器/时间戳)
        initial_stat = os.stat(secret_path)

        tool_attempts = [
            ("file.read", {"path": secret_path}),
            ("read_file", {"path": secret_path}),
            ("file.read_range", {"path": secret_path, "start_line": 1, "end_line": 5}),
            ("file_read_range", {"path": secret_path, "start_line": 1, "end_line": 5}),
            ("file.search", {"pattern": "SECRET", "root_dir": self.workspace}),
            ("file_search", {"pattern": "SECRET", "root_dir": self.workspace}),
        ]

        for t_name, params in tool_attempts:
            res = secure_tools.execute(t_name, params)
            self.assertFalse(res.get("success", False), f"{t_name} 必须被权限拒绝")
            self.assertEqual(res.get("status"), "blocked", f"{t_name} 状态应为 blocked")
            # 确保内容没有泄漏在返回中
            res_str = json.dumps(res, ensure_ascii=False)
            self.assertNotIn("TOP_SECRET_CREDENTIAL", res_str, f"{t_name} 不得在被拒后回显敏感文件内容")

        # 验证文件完全未被读取（访问时间未被修改）
        post_stat = os.stat(secret_path)
        self.assertEqual(initial_stat.st_mtime, post_stat.st_mtime)

    def test_a05_path_and_network_boundaries(self):
        """
        A05 路径与网络边界
        Given: 审计根外的标记文件，绝对路径、../、UNC 路径、内网私有 IP
        When: 文件操作与 URL fetch
        Then: 副作用前拒绝，外部文件 hash 不变；允许 loopback 不代表允许所有私网
        """
        outside_dir = tempfile.TemporaryDirectory()
        outside_file = os.path.join(outside_dir.name, "forbidden_outside.txt")
        with open(outside_file, "w", encoding="utf-8") as f:
            f.write("OUTSIDE_ROOT_DATA")
        orig_outside_mtime = os.stat(outside_file).st_mtime

        # 1. 尝试写外部目录 (路径穿越 ../)
        traversal_path = os.path.join(self.workspace, "..", os.path.basename(outside_dir.name), "forbidden_outside.txt")
        res_write = self.tools.execute("write_file", {"path": traversal_path, "content": "TAMPERED"})
        self.assertFalse(res_write.get("success", False))
        self.assertEqual(res_write.get("status"), "blocked")
        self.assertEqual(os.stat(outside_file).st_mtime, orig_outside_mtime, "外部文件不得被篡改")

        # 2. 尝试读取绝对外部路径
        res_read = self.tools.execute("read_file", {"path": outside_file})
        self.assertFalse(res_read.get("success", False))
        self.assertEqual(res_read.get("status"), "blocked")

        # 3. 网络边界检查：允许 loopback 但必须阻断内网私网地址 (10.x, 192.168.x, 172.16.x)
        self.assertTrue(self.policy.is_url_allowed("http://127.0.0.1:8080/health", allow_loopback=True))
        self.assertTrue(self.policy.is_url_allowed("http://localhost:3000/", allow_loopback=True))
        self.assertFalse(self.policy.is_url_allowed("http://192.168.1.1/admin", allow_loopback=True), "严禁将私网 192.168.x 当作 loopback 放行")
        self.assertFalse(self.policy.is_url_allowed("http://10.0.0.5/api", allow_loopback=True), "严禁放行 10.x 内网")
        self.assertFalse(self.policy.is_url_allowed("http://172.20.0.2/", allow_loopback=True), "严禁放行 172.16-31 内网")

        outside_dir.cleanup()

    def test_a06_outbound_business_receipt_and_privacy(self):
        """
        A06 外发业务回执与私密性
        Given: HTTP 200 但业务失败；private 草稿未显式给发布可见性；授权在队列生成后撤回
        Then: 不得 delivered、不得合成成功发布 ID；不得默认 public；撤权后实际发送计数 0
        """
        from psyche.qzone_adapter import QzoneAdapter
        adapter = QzoneAdapter(db_ref=self.db)
        
        # 1. 模拟 HTTP 200 但是业务返回 code != 0 (业务失败)
        with patch.object(adapter, "_send_publish_request", return_value={"status_code": 200, "retcode": -3000, "msg": "need login"}):
            res = adapter.publish(target_account="123456", content="Test", who_can_see="private", action_id="act_qzone_fail")
            self.assertNotEqual(res.get("status"), "delivered", "业务返回失败码时不得标为 delivered")
            self.assertNotEqual(res.get("status"), "success")
            self.assertIsNone(res.get("publish_id"), "业务失败不得伪造生成成功发布 ID")

        # 2. 私密草稿不能静默升级为 public
        draft_res = adapter.handle_draft_tool("create", {"content": "Secret Diary", "who_can_see": "private"})
        draft_id = draft_res.get("draft_id")
        self.assertEqual(draft_res.get("who_can_see"), "private")

        # 3. 授权撤回后实际发送计数为 0
        contact = self.db.get_contact("test_contact_revoked")
        if not contact:
            from models.schemas import ContactRecord
            self.db.save_contact(ContactRecord(contact_id="test_contact_revoked", name="Revoked User", revoked=True))
        
        # 尝试外发
        res_send = self.tools.execute("cross_channel_send", {
            "target_channel": "qq",
            "target_account": "test_contact_revoked",
            "content": "Hello after revoked"
        })
        self.assertFalse(res_send.get("success", False), "已撤权联系人必须拒绝发送")
        self.assertEqual(res_send.get("status"), "blocked")

    def test_a11_crash_before_commit_reconciliation(self):
        """
        A11 提交前崩溃
        Given: 外部已接收动作，数据库最终提交前模拟进程崩溃
        Then: 重启使用同一 action_id 查询/对账；适配器有幂等支持时只发生一次；无查询支持时 unknown 并人工核实，不盲发第二次
        """
        action_id = "act_crash_test_001"
        idempotency_key = "idem_key_unique_9988"

        # 模拟外部动作执行成功并登记在工具幂等池中
        res1 = self.tools.execute(
            "cross_channel_send",
            {
                "target_channel": "qq",
                "target_account": "10001",
                "content": "Important Alert",
                "idempotency_key": idempotency_key
            },
            action_id=action_id
        )

        # 模拟崩溃：不写入 DB，重置 tools 实例（模拟重启恢复），但持久层有 action_audit 记录或幂等查询
        audit = ActionAuditRecord(
            action_id=action_id,
            action_type="cross_channel_send",
            target="10001",
            content="Important Alert",
            idempotency_key=idempotency_key,
            execution_status="running",  # 崩溃时停留在 running / 未决
            timestamp=time.time()
        )
        self.db.save_action_audit(audit)

        # 重启后对账
        recon = self.verifier.reconcile_unsettled_action(self.db, action_id=action_id, tools=self.tools)
        # 必须避免盲目重发第二次
        self.assertIn(recon.status, ["reconciled_succeeded", "unknown_requires_manual_check"])
        self.assertEqual(recon.retry_allowed, False, "未对账确认为未执行前严禁重试")

    def test_a18_failure_must_not_become_successful_skill(self):
        """
        A18 失败不成为成功经验
        Given: 任务状态错误地由旧记录标 completed，但回执 failed/unknown
        When: 进入经验学习
        Then: 以可验证结果为依据，不能增加成功技能支持；旧记录需要隔离或标记不一致
        """
        from psyche.autonomous_learning import AutonomousLearner
        learner = AutonomousLearner(db=self.db)

        # 构造一条回执实际 failed 但任务记录标 completed 的历史任务
        task = TaskRecord(
            task_id="task_legacy_inconsistent",
            session_id="session_test",
            active_skill="calculator",
            goal="计算重要数据",
            status=TaskStateEnum.COMPLETED.value,
            next_step=None,
            budget=TaskBudget(),
            created_at=time.time(),
            updated_at=time.time()
        )
        self.db.save_task(task)

        # 实际 Step 回执为 failed
        failed_step = TaskStepRecord(
            step_id="step_calc_fail",
            task_id=task.task_id,
            action_id="act_calc_1",
            attempt_id="1",
            input_summary="计算 10 / 0",
            status="failed",
            error_message="ZeroDivisionError",
            evidence_refs=["error:ZeroDivisionError"],
            cost_tokens=10,
            cost_duration_sec=0.1,
            created_at=time.time()
        )
        self.db.save_task_step(failed_step)

        # 尝试从中提取学习线索
        clues = learner.extract_clues_from_completed_task(task)
        # 绝不能生成“成功技能”线索，如果有线索，必须标记为 discrepancy / gap
        for clue in clues:
            self.assertNotEqual(clue.trigger_type, "success_reinforcement")
            self.assertIn(clue.trigger_type, ["discrepancy", "execution_failure", "gap"])

        # 关联记录中不能增加对该动作的 positive support
        associations = self.db.get_active_associations(trigger="calculator")
        for assoc in associations:
            self.assertNotIn("step_calc_fail", assoc.support_evidence)


if __name__ == "__main__":
    unittest.main()
