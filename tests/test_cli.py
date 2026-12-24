"""
tests/test_cli.py - 命令行接口 (CLI) 全功能覆盖自动化验收测试套件
验证 cli.py 对 Web UI (psyche_console.html / server.py) 100% 功能矩阵覆盖与命令解析
"""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from cli import PsycheCLI, create_client, LocalPsycheClient, HttpPsycheClient
from config import RunMode, LLMConfig, DynamicHyperparams
from orchestrator import Orchestrator
from api import PsycheAgentAPI


class TestPsycheCLI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ts = int(time.time() * 1000)
        cls.state_file = f"tests/temp_test_cli_state_{cls.ts}.json"
        cls.db_file = f"tests/temp_test_cli_db_{cls.ts}.db"
        llm_cfg = LLMConfig(run_mode=RunMode.MOCK)
        dyn_params = DynamicHyperparams()
        cls.orch = Orchestrator(
            dyn_params=dyn_params,
            llm_config=llm_cfg,
            state_file=cls.state_file,
            db_file=cls.db_file,
            auto_load=False
        )
        cls.api = PsycheAgentAPI(cls.orch)
        cls.client = LocalPsycheClient(agent_api=cls.api)
        cls.cli = PsycheCLI(client=cls.client, is_remote=False)

    @classmethod
    def tearDownClass(cls):
        for f in [cls.state_file, cls.db_file]:
            if os.path.exists(f):
                try:
                    os.remove(f)
                except Exception:
                    pass

    def test_01_status_and_dashboard(self):
        """1. 状态与动力学看板功能"""
        st = self.client.get_state()
        self.assertIn("state", st)
        self.assertIn("config", st)
        rt = self.client.get_runtime_status()
        self.assertIn("build_id", rt)
        # 验证 execute_command 执行 /status 不报错
        res = self.cli.execute_command("/status")
        self.assertTrue(res)

    def test_02_chat_interaction_and_speaker(self):
        """2. 对话交互、意识流、发言人切换"""
        self.cli.execute_command("/speaker 测试研究员")
        self.assertEqual(self.cli.current_speaker, "测试研究员")
        # 发起对话
        res = self.client.chat("你好，请做个简短的自我介绍", speaker="测试研究员")
        self.assertIn("speech", res)
        self.assertIn("monologue", res)
        self.assertIn("pulse", res)
        self.assertTrue(len(res["speech"]) > 0)
        # 终端命令执行 /chat
        ok = self.cli.execute_command("/chat 你现在心情如何？")
        self.assertTrue(ok)

    def test_03_logs_filtering_and_clear(self):
        """3. 认知日志查看、分类过滤与清空"""
        logs = self.client.get_logs(limit=10)
        self.assertIsInstance(logs, list)
        # 过滤分类
        t_logs = self.client.get_logs(category="thought")
        self.assertIsInstance(t_logs, list)
        # CLI 指令执行
        ok1 = self.cli.execute_command("/logs -n 5")
        self.assertTrue(ok1)
        ok2 = self.cli.execute_command("/logs thought -n 3")
        self.assertTrue(ok2)

    def test_04_personality_workshop(self):
        """4. 人格卡工坊、身份自知与存档"""
        ident = self.client.get_identity()
        self.assertIn("program", ident)
        prompts = self.client.get_prompts()
        self.assertIn("personality", prompts)
        # 存档与恢复
        save_res = self.client.save_personality_archive("arc_test_cli", "测试人格存档")
        self.assertTrue(save_res.get("status") == "success" or save_res.get("success", False) or "id" in save_res)
        archives = self.client.list_personality_archives()
        self.assertTrue(len(archives) >= 1)
        arc_id = archives[0]["id"]
        restore_res = self.client.restore_personality_archive(arc_id)
        self.assertTrue(isinstance(restore_res, dict) and len(restore_res) > 0)

    def test_05_dynamics_override_and_hyperparams(self):
        """5. 内核驱力即时覆写与超参调控"""
        self.cli.execute_command("/dynamics override --libido 0.85 --aggression 0.25 --tension 0.45")
        st = self.client.get_state()["state"]["id_state"]
        self.assertAlmostEqual(st["drives"]["eros_connection"], 0.85, places=2)
        self.assertAlmostEqual(st["drives"]["aggression"], 0.25, places=2)
        self.assertAlmostEqual(st["total_tension"], 0.45, places=2)
        # 超参调控
        self.cli.execute_command("/dynamics config --eta 0.05 --lambda 0.04")
        self.assertAlmostEqual(self.orch.dyn_params.eta_hebb, 0.05, places=2)

    def test_06_laws_management(self):
        """6. 大他者道德律令管理"""
        laws_before = self.client.get_state()["state"]["superego_state"]["laws"]
        count_before = len(laws_before)
        # 注入新律令
        self.cli.execute_command("/laws add 测试新律令:保持实事求是 0.95 CLI_TEST")
        laws_after = self.client.get_state()["state"]["superego_state"]["laws"]
        self.assertEqual(len(laws_after), count_before + 1)
        # 删除律令
        self.cli.execute_command(f"/laws del {len(laws_after)}")
        laws_deleted = self.client.get_state()["state"]["superego_state"]["laws"]
        self.assertEqual(len(laws_deleted), count_before)

    def test_07_debug_and_breaker(self):
        """7. 精神调试: 创伤注入、休眠模拟与熔断"""
        ok1 = self.cli.execute_command("/debug trauma 遭受严重挫折与代码编译失败")
        self.assertTrue(ok1)
        ok2 = self.cli.execute_command("/debug sleep 120")
        self.assertTrue(ok2)
        ok3 = self.cli.execute_command("/debug breaker")
        self.assertTrue(ok3)

    def test_08_llm_settings_and_test(self):
        """8. LLM 模式切换与连通性自测"""
        self.cli.execute_command("/llm mode mock")
        self.assertEqual(self.client.api.orchestrator.llm_config.run_mode.value, "mock")
        res = self.client.test_llm_connection({})
        self.assertTrue(res.get("status") == "success" or res.get("success", False))

    def test_09_terminal_command_and_tools(self):
        """9. 系统命令执行与实用工具链"""
        res = self.client.execute_cmd("echo CLI_VERIFY_SUCCESS")
        self.assertIn("CLI_VERIFY_SUCCESS", res.get("result", {}).get("stdout", ""))
        # 工具清单
        tools_data = self.client.get_tools()
        self.assertIn("available_tools", tools_data)
        # 工具配置
        self.cli.execute_command("/tools config read_file true")

    def test_10_memory_hippocampal_vault(self):
        """10. 海马体记忆库: 增删查与画像"""
        res = self.client.add_memory_trace("2026年11月11日完成全功能CLI研发并验收", trace_type="explicit")
        tid = res.get("trace_id")
        self.assertIsNotNone(tid)
        traces = self.client.get_memory_traces(limit=10)
        self.assertTrue(any(t["trace_id"] == tid for t in traces))
        # 删除
        self.client.delete_memory_trace(tid)

    def test_11_deliberation_and_runtime(self):
        """11. 连续沉思工作器与持续运行接口"""
        dst = self.client.get_deliberation_status()
        self.assertIn("turns_executed", dst)
        # 单步 Tick
        tick_res = self.client.tick_deliberation()
        self.assertIsInstance(tick_res, dict)
        # 开关切换
        self.cli.execute_command("/delib disable")
        self.assertFalse(self.client.get_deliberation_status()["enabled"])
        self.cli.execute_command("/delib enable")
        self.assertTrue(self.client.get_deliberation_status()["enabled"])

    def test_12_proactive_contacts_agy_embodied(self):
        """12. 主动行动、社交联系人、AGY工单与具身状态"""
        # 主动巡检
        p_res = self.client.tick_proactive_tasks()
        self.assertIsInstance(p_res, list)
        # 社交联系人
        contacts = self.client.list_contacts()
        self.assertIsInstance(contacts, list)
        # AGY 工单创建与解决
        agy_res = self.client.create_agy_task("测试CLI协同工单", "验证CLI能够提交AGY协同请求")
        agy_tid = agy_res.get("task_id")
        self.assertIsNotNone(agy_tid)
        self.client.resolve_agy_task(agy_tid, "CLI自动化测试验证通过")
        # 具身状态
        emb = self.client.get_embodied_status()
        self.assertIn("autonomous_surf", emb)


if __name__ == "__main__":
    unittest.main()
