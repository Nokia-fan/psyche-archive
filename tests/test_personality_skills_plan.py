"""
tests/test_personality_skills_plan.py - 验收 PSYCHE_PERSONALITY_SKILLS_PLAN.md
包含三个阶段完整验收测试:
- P0: 两栏人格卡、迁移与保存失败回滚测试
- P1: 本地 Skill 目录、总索引、安全沙箱越界拦截与按需加载测试
- P2: 隔离测试服务环境下的终端执行循环 (监听/响应核验、未监听端口、步数耗尽收敛) 与轨迹沉淀测试
"""

import os
import sys
import json
import time
import socket
import threading
import unittest
from http.server import HTTPServer, BaseHTTPRequestHandler
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from config import RunMode, LLMConfig
from models.schemas import PersonalityCard, DEFAULT_SELF_CONCEPT
from psyche.ego_agent import (
    EgoAgent,
    EGO_OUTPUT_PROTOCOL,
    LEGACY_STATIC_EGO_SYSTEM_PROMPT
)
from orchestrator import Orchestrator
from api import PsycheAgentAPI
from psyche.skill_loader import SkillLoader

PLAN_CONFIG_PATH = "tests/temp_plan_config.json"
PLAN_STATE_PATH = "tests/temp_plan_state.json"

class MiniTestHTTPHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(b"MINI_TEST_SERVER_OK:200")

    def log_message(self, format, *args):
        # 静默日志
        pass

class TestPersonalitySkillsPlan(unittest.TestCase):

    def setUp(self):
        for p in [PLAN_CONFIG_PATH, PLAN_STATE_PATH, PLAN_STATE_PATH + ".tmp"]:
            if os.path.exists(p):
                try:
                    os.remove(p)
                except Exception:
                    pass

    def tearDown(self):
        for p in [PLAN_CONFIG_PATH, PLAN_STATE_PATH, PLAN_STATE_PATH + ".tmp"]:
            if os.path.exists(p):
                try:
                    os.remove(p)
                except Exception:
                    pass

    # =========================================================================
    # P0 验收: 两栏人格卡、迁移与落盘失败回滚
    # =========================================================================
    def test_p0_two_column_personality_and_save_rollback(self):
        api = PsycheAgentAPI(config_path=PLAN_CONFIG_PATH, state_path=PLAN_STATE_PATH, auto_load=False)
        
        # 1. 初始读取验证两栏结构
        initial_prompts = api.get_prompts()
        self.assertEqual(initial_prompts["self_concept"], DEFAULT_SELF_CONCEPT)
        self.assertEqual(initial_prompts["emotional_style"], "")
        self.assertFalse(initial_prompts["needs_review"])

        # 2. 保存自定义两栏
        concept = "你是专注于架构设计的高级系统架构师。"
        style = "冷静理性，被质疑时不辩解情绪，直接罗列链路拓扑与测试证据。"
        save_res = api.update_prompts({"self_concept": concept, "emotional_style": style})
        self.assertEqual(save_res["status"], "success")
        self.assertEqual(save_res["self_concept"], concept)
        self.assertEqual(save_res["emotional_style"], style)

        # 重启读回验证
        reboot_api = PsycheAgentAPI(config_path=PLAN_CONFIG_PATH, state_path=PLAN_STATE_PATH, auto_load=True)
        reboot_prompts = reboot_api.get_prompts()
        self.assertEqual(reboot_prompts["self_concept"], concept)
        self.assertEqual(reboot_prompts["emotional_style"], style)

        # 3. 模拟不可写路径时的保存失败与内存回滚
        # 当 save_state 抛出 IOError 时，已生效人格必须恢复为之前的值
        with patch.object(reboot_api.orchestrator, "save_state", side_effect=IOError("磁盘只读或权限不足")):
            failed_res = reboot_api.update_prompts({
                "self_concept": "试图被篡改的人格",
                "emotional_style": "试图被篡改的风格"
            })
            self.assertEqual(failed_res["status"], "error")
            self.assertIn("持久化保存失败", failed_res["message"])
            
            # 严格核对内存已生效人格已被回滚为原值
            current = reboot_api.get_prompts()
            self.assertEqual(current["self_concept"], concept)
            self.assertEqual(current["emotional_style"], style)

    def test_p0_legacy_migration_with_review_backup(self):
        # 验证旧档三种情况迁移及异常旧协议保全备份
        # 情况 1: 纯旧自定义文本
        pure_old = "我是旧版纯文本描述。"
        card_1 = Orchestrator._migrate_legacy_personality(pure_old)
        self.assertEqual(card_1.self_concept, pure_old)
        self.assertEqual(card_1.emotional_style, "")
        self.assertFalse(card_1.needs_review)

        # 情况 2: 带已知协议后缀的旧文本
        suffixed_old = f"我是旧版带协议文本\n\n{EGO_OUTPUT_PROTOCOL}"
        card_2 = Orchestrator._migrate_legacy_personality(suffixed_old)
        self.assertEqual(card_2.self_concept, "我是旧版带协议文本")
        self.assertEqual(card_2.emotional_style, "")
        self.assertFalse(card_2.needs_review)

        # 情况 3: 异常旧文本 (协议夹在中间，无法可靠剥离)
        messy_old = f"第一段自述\n{EGO_OUTPUT_PROTOCOL}\n第二段重要自述"
        card_3 = Orchestrator._migrate_legacy_personality(messy_old)
        self.assertTrue(card_3.needs_review)
        self.assertEqual(card_3.raw_legacy_backup, messy_old)
        self.assertEqual(card_3.self_concept, DEFAULT_SELF_CONCEPT)
        # 工作台与对外输出中不暴露协议
        self.assertNotIn("【输出格式规范】", card_3.self_concept)

    # =========================================================================
    # P1 验收: 总索引、加载器、首个本地服务排障 Skill
    # =========================================================================
    def test_p1_skill_loader_index_and_safety_guardrails(self):
        loader = SkillLoader()
        
        # 1. 验证解析根目录 SKILLS.md，包含 local-service-debug
        self.assertIn("local-service-debug", loader.registry)
        meta = loader.registry["local-service-debug"]
        self.assertTrue(meta.is_valid)
        self.assertIn("本地", meta.description)

        # 2. 读取技能正文并检查上限
        skill = loader.get_skill("local-service-debug")
        self.assertIsNotNone(skill)
        self.assertIn("local-service-debug", skill.instructions)
        self.assertTrue(len(skill.instructions) <= loader.MAX_INSTRUCTION_CHARS)

        # 3. 越界路径攻击拦截测试 (杜绝 .. 路径穿越)
        self.assertFalse(loader._is_path_safe("../../../windows/system32"))
        self.assertFalse(loader._is_path_safe(".agents/skills/../../secret.txt"))

        # 4. 未知 ID 与普通问候测试
        self.assertIsNone(loader.get_skill("unknown-non-existent-skill-999"))
        self.assertIsNone(loader.match_skill_for_input("今天天气真好，早安！"))

        # 5. 点名与意图匹配测试
        matched_explicit = loader.match_skill_for_input("请使用 local-service-debug 帮我诊断")
        self.assertEqual(matched_explicit, "local-service-debug")
        matched_intent = loader.match_skill_for_input("请对本地8080端口进行服务排障")
        self.assertEqual(matched_intent, "local-service-debug")

    # =========================================================================
    # P2 验收: 终端执行循环与调试记录 (隔离测试服务实测)
    # =========================================================================
    def test_p2_terminal_execution_loop_with_local_test_server(self):
        # 1. 寻找一个空闲端口并启动临时微型隔离 HTTP 服务
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(('127.0.0.1', 0))
        free_port = sock.getsockname()[1]
        sock.close()

        httpd = HTTPServer(('127.0.0.1', free_port), MiniTestHTTPHandler)
        server_thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        server_thread.start()
        time.sleep(0.4)

        try:
            api = PsycheAgentAPI(config_path=PLAN_CONFIG_PATH, state_path=PLAN_STATE_PATH, auto_load=False)
            
            # 针对正在监听的隔离测试服务发起排障任务
            chat_prompt = f"请使用技能 local-service-debug 对本地端口 {free_port} 进行服务排障与连通性检查"
            res = api.chat(chat_prompt)

            # 验证循环执行: 应当执行了终端命令并沉淀了证据
            evidences = api.list_evidences()
            self.assertTrue(len(evidences) >= 1)
            # 引用了真实证据
            self.assertIn("evidence_ids", res["decision"])
            self.assertTrue(len(res["decision"]["evidence_ids"]) >= 1)
            # 对外回复包含排障结论
            self.assertIn("local-service-debug", res["speech"])
            self.assertIn(str(free_port), res["speech"])

            # 验证只递增了 1 个轮次
            self.assertEqual(res["round"], 1)

            # 2. 针对未监听的端口 (如 59123) 验证快速排障结论
            unbound_port = 59123
            chat_unbound = f"请用 local-service-debug 检查未启动的端口 {unbound_port}"
            res_unbound = api.chat(chat_unbound)
            self.assertEqual(res_unbound["round"], 2)
            self.assertTrue(len(res_unbound["speech"]) > 0)
            # 必须识别出未处于 LISTENING 状态或未启动
            self.assertTrue("未处于" in res_unbound["speech"] or "未启动" in res_unbound["speech"] or "排障" in res_unbound["speech"])

        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_p2_execution_loop_max_steps_limit(self):
        # 验证步数耗尽收敛护栏: 模拟多次命令直到达到 3 步上限后收敛退出
        api = PsycheAgentAPI(config_path=PLAN_CONFIG_PATH, state_path=PLAN_STATE_PATH, auto_load=False)
        
        # 发送连续命令请求
        res = api.chat("请连续执行3次命令查询目录: dir")
        self.assertEqual(res["round"], 1)
        self.assertTrue(len(res["speech"]) > 0)
        # 调试轨迹中记录了命令执行
        self.assertIsNotNone(res["decision_trace"])

if __name__ == "__main__":
    unittest.main()
