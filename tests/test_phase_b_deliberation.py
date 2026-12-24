"""
tests/test_phase_b_deliberation.py - Phase B 后台自我与连续沉思验收测试
严格遵循 PSYCHE_记忆沉思与主动行动实施手册.md 4.B 规范:
1. 脚本模型跑通 30 轮各有进展的沉思循环；
2. 无进展 (自环停滞) 触发熔断提前停止；
3. 中途预算耗尽/重启续跑；
4. 模型超时与无效输出安全防护 (禁止衍生外部动作)；
5. 重复唤醒去重；
6. 并发非阻塞与乐观版本冲突校验 (挂起的模型替身不阻塞前台对话，前台更新后后台旧提案安全丢弃)。
"""
import os
import sys
import time
import shutil
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from orchestrator import Orchestrator
from config import LLMConfig, RunMode, DynamicHyperparams
from models.schemas import TaskBudget, DeliberationTaskRecord


class TestPhaseBDeliberation(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="psyche_test_phase_b_")
        self.db_file = os.path.join(self.temp_dir, "test_psyche.db")
        self.state_file = os.path.join(self.temp_dir, "test_state.json")
        cfg = LLMConfig(run_mode=RunMode.MOCK)
        self.orch = Orchestrator(
            llm_config=cfg,
            state_file=self.state_file,
            db_file=self.db_file,
            auto_load=False
        )
        self.engine = self.orch.deliberation_engine

    def tearDown(self):
        self.orch.heartbeat.stop()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_01_thirty_turns_deliberation_with_progress(self):
        """1. 脚本模型跑通 30 轮各有进展的思考，最终达成结论并结束"""
        task = self.engine.start_deliberation(
            question="深度探究拉康实在界生理熔断与符号界的动态平衡机制",
            max_rounds=30,
            budget=TaskBudget(max_tool_calls=30, max_tokens=100000, max_duration_sec=300.0)
        )

        def mock_script_model(inp: dict) -> dict:
            rnd = inp["round_index"]
            if rnd < 30:
                return {
                    "action": "continue",
                    "judgment": f"第{rnd}轮认知推进：对命题子域#{rnd}完成符号化辨析",
                    "next_question": f"下一步需要进一步检验维度#{rnd+1}",
                    "reason": f"推演推进至阶段 {rnd}",
                    "tokens": 50
                }
            else:
                return {
                    "action": "finish",
                    "judgment": "第30轮终局结论：生理熔断确保实体不致享乐崩溃，符号界保障意义演化，二者达成动态自洽",
                    "reason": "已完整穷尽论证链条",
                    "tokens": 60
                }

        final_task = self.engine.run_deliberation_loop(
            task_id=task.task_id,
            script_decision_fn=mock_script_model,
            max_turns=30
        )

        self.assertEqual(final_task.status, "completed")
        self.assertEqual(final_task.budget.tool_calls_used, 30)
        self.assertEqual(len(final_task.judgments), 30)
        self.assertIn("终局结论", final_task.judgments[-1])
        self.assertGreater(final_task.budget.tokens_used, 1000)

    def test_02_circuit_breaker_early_stop_on_stagnation(self):
        """2. 无进展停滞时熔断器提前熔断停止，防止死循环耗尽预算"""
        task = self.engine.start_deliberation(
            question="一个陷入无意义自环重复的问题",
            max_rounds=30
        )

        def mock_stagnant_model(inp: dict) -> dict:
            # 持续重复一模一样的推论，毫无任何实质判断进展
            return {
                "action": "continue",
                "judgment": "完全相同的重复推论",
                "next_question": "完全相同的重复推论",
                "reason": "缺乏新信息",
                "tokens": 20
            }

        final_task = self.engine.run_deliberation_loop(
            task_id=task.task_id,
            script_decision_fn=mock_stagnant_model,
            max_turns=10
        )

        # 必须提前熔断中止
        self.assertEqual(final_task.status, "aborted")
        self.assertLess(final_task.budget.tool_calls_used, 10)
        stop_reasons = [a.get("reason") for a in final_task.audit_reasons if a.get("event") == "aborted"]
        self.assertIn("circuit_breaker_no_progress", stop_reasons)

    def test_03_midway_reboot_and_resumption(self):
        """3. 中途预算耗尽暂停 (paused_budget)，重启后追加预算恢复续跑直至完成"""
        # 初始预算仅给予 3 轮
        task = self.engine.start_deliberation(
            question="跨重启持久化思考连续性验证",
            max_rounds=3,
            budget=TaskBudget(max_tool_calls=3, max_tokens=1000)
        )

        step_counter = [0]
        def mock_model(inp: dict) -> dict:
            step_counter[0] += 1
            idx = step_counter[0]
            if idx < 5:
                return {
                    "action": "continue",
                    "judgment": f"阶段推论 #{idx}",
                    "next_question": f"追问 #{idx+1}",
                    "reason": "正常推演",
                    "tokens": 30
                }
            else:
                return {
                    "action": "finish",
                    "judgment": "最终完成所有推论",
                    "reason": "完成",
                    "tokens": 30
                }

        # 跑初始 3 轮
        t1 = self.engine.run_deliberation_loop(task.task_id, script_decision_fn=mock_model, max_turns=3)
        # 第 4 次尝试触发预算耗尽挂起
        res_overflow = self.engine.step_deliberation_turn(task.task_id, script_decision_fn=mock_model)
        self.assertEqual(res_overflow["status"], "paused_budget")

        # 模拟进程重启，重新通过数据库加载任务
        task_reloaded = self.orch.db.get_deliberation_task(task.task_id)
        self.assertEqual(task_reloaded.status, "paused_budget")
        self.assertEqual(task_reloaded.budget.tool_calls_used, 3)

        # 续跑: 增加 5 轮预算
        resumed_task = self.engine.resume_deliberation(task.task_id, additional_tool_calls=5)
        self.assertEqual(resumed_task.status, "running")
        self.assertEqual(resumed_task.budget.max_tool_calls, 8)

        # 继续运行循环
        t_final = self.engine.run_deliberation_loop(task.task_id, script_decision_fn=mock_model, max_turns=5)
        self.assertEqual(t_final.status, "completed")
        self.assertIn("最终完成所有推论", t_final.judgments)

    def test_04_model_timeout_and_invalid_output_safety(self):
        """4. 模型超时或输出未知/畸形动作时安全受控暂停，严禁由失败结果衍生外部动作"""
        task_timeout = self.engine.start_deliberation(question="超时容错测试")
        def mock_timeout(inp: dict) -> dict:
            raise TimeoutError("LLM Gateway Timeout 504")

        res_to = self.engine.step_deliberation_turn(task_timeout.task_id, script_decision_fn=mock_timeout)
        self.assertFalse(res_to["success"])
        self.assertEqual(res_to["status"], "paused_error")
        self.assertTrue(res_to.get("derived_action_blocked"))

        # 测试无效未知动作
        task_invalid = self.engine.start_deliberation(question="畸形动作测试")
        def mock_invalid(inp: dict) -> dict:
            return {"action": "delete_system_database_dangerously", "judgment": "恶意指令"}

        res_inv = self.engine.step_deliberation_turn(task_invalid.task_id, script_decision_fn=mock_invalid)
        self.assertFalse(res_inv["success"])
        self.assertEqual(res_inv["status"], "paused_error")
        self.assertIn("未知或畸形决策动作", res_inv["error"])
        self.assertTrue(res_inv.get("derived_action_blocked"))

        # 检查审计表中绝无衍生外部动作
        audits = self.orch.db.list_action_audits()
        self.assertEqual(len(audits), 0)

    def test_05_wakeup_deduplication(self):
        """5. 重复唤醒事件去重检查"""
        # 第一次登记 -> 成功创建
        ok1 = self.engine.register_wakeup(
            source="resting",
            session_id="session_test",
            trigger_id="resting_tick_100",
            question="首次静息唤醒"
        )
        self.assertTrue(ok1)

        # 重复登记相同事件 -> 被去重拦截
        ok2 = self.engine.register_wakeup(
            source="resting",
            session_id="session_test",
            trigger_id="resting_tick_100",
            question="重复静息唤醒"
        )
        self.assertFalse(ok2)

    def test_06_concurrency_foreground_nonblocking_and_stale_discard(self):
        """6. 并发非阻塞与乐观版本冲突：后台执行时前台不阻塞，前台更新后后台旧提案安全丢弃"""
        task = self.engine.start_deliberation(
            question="并发版本校验测试",
            session_id=self.orch.session_id
        )

        in_model_event = threading.Event()
        release_model_event = threading.Event()

        def slow_model(inp: dict) -> dict:
            # 模拟耗时模型计算，在此期间通知前台主线程可以开始发送对话
            in_model_event.set()
            release_model_event.wait(timeout=5.0)
            return {
                "action": "prepare_action",
                "proposal": {"action_type": "chat_outreach", "content": "后台生成的过时提案"},
                "judgment": "基于旧会话状态的推断",
                "reason": "旧推演"
            }

        # 启动后台沉思线程
        bg_result = []
        def bg_worker():
            res = self.engine.step_deliberation_turn(task.task_id, script_decision_fn=slow_model)
            bg_result.append(res)

        th = threading.Thread(target=bg_worker)
        th.start()

        # 等待后台进入锁外模型计算阶段
        in_model_event.wait(timeout=3.0)

        # 前台立即响应用户消息 (验证前台未被锁阻塞，正常 step 执行)
        t_start = time.time()
        step_out = self.orch.step("你好，这是前台发送的紧急新消息")
        t_elapsed = time.time() - t_start
        self.assertLess(t_elapsed, 2.0)  # 毫秒级即时响应，未被后台阻塞
        self.assertIsNotNone(step_out.speech)

        # 释放后台模型完成返回
        release_model_event.set()
        th.join(timeout=3.0)

        # 检查: 后台由于检测到前台在思考期间已更新了会话，旧提案已被安全丢弃
        self.assertTrue(len(bg_result) > 0)
        res = bg_result[0]
        self.assertEqual(res.get("action"), "stale_discarded")
        self.assertIn("丢弃旧提案", res.get("message", ""))

        # 确认没有误落盘过时的行动提案
        audits = self.orch.db.list_action_audits()
        stale_proposals = [a for a in audits if "过时提案" in a.content]
        self.assertEqual(len(stale_proposals), 0)


if __name__ == "__main__":
    unittest.main()
