"""
tests/test_personality_handoff.py - 落实 PSYCHE_PERSONALITY_HANDOFF.md 完整验收测试套件
覆盖清单：
1. 新会话默认人格卡纯净度（仅自然语言，无内部协议）与空白卡回退默认
2. 自定义人格保存与读回、重启持久化，验证无连带改写驱力/规则/记忆
3. 隔离存档三种情况迁移（旧默认模板、带已知协议后缀旧自定义文本、纯自定义文本、异常混杂待复核保护）及近期对话/记忆核对
4. OpenAI 与 Gemini 请求构造拦截桩验证（自定义人格与固定协议共存，协议严格只出现一次）
5. 接口协议字段防篡改与状态/导出无有效提示全文
6. Mock 对话与无副作用终端命令执行全链路检查
"""
import os
import sys
import json
import time
import unittest
from unittest.mock import patch, MagicMock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from config import RunMode, LLMConfig, DynamicHyperparams
from psyche.ego_agent import (
    EgoAgent,
    DEFAULT_PERSONALITY_TEXT,
    LEGACY_STATIC_EGO_SYSTEM_PROMPT,
    EGO_OUTPUT_PROTOCOL
)
from orchestrator import Orchestrator
from api import PsycheAgentAPI

TEMP_CONFIG_PATH = "tests/temp_test_personality_config.json"
TEMP_STATE_PATH = "tests/temp_test_personality_state.json"

class TestPersonalityHandoff(unittest.TestCase):

    def setUp(self):
        # 清理临时测试文件
        for p in [TEMP_CONFIG_PATH, TEMP_STATE_PATH, TEMP_STATE_PATH + ".tmp"]:
            if os.path.exists(p):
                try:
                    os.remove(p)
                except Exception:
                    pass

    def tearDown(self):
        for p in [TEMP_CONFIG_PATH, TEMP_STATE_PATH, TEMP_STATE_PATH + ".tmp"]:
            if os.path.exists(p):
                try:
                    os.remove(p)
                except Exception:
                    pass

    # =========================================================================
    # 验收项 1: 新会话打开人格卡，默认文本只有自然语言人格描述，页面与读取响应中无内置协议
    # =========================================================================
    def test_01_default_personality_is_pure_natural_language(self):
        api = PsycheAgentAPI(config_path=TEMP_CONFIG_PATH, state_path=TEMP_STATE_PATH, auto_load=False)
        prompts = api.get_prompts()

        # 检查返回的新字段 personality_text 与兼容字段 system_prompt
        self.assertIn("personality_text", prompts)
        self.assertIn("system_prompt", prompts)
        self.assertEqual(prompts["personality_text"], prompts["system_prompt"])
        self.assertEqual(prompts["personality_text"], DEFAULT_PERSONALITY_TEXT)

        # 严格验证响应中绝无任何内置协议标签或协议头
        forbidden_protocol_markers = [
            "【输出格式规范】",
            "<monologue>",
            "</monologue>",
            "<decision>",
            "</decision>",
            "<speech>",
            "</speech>",
            "<pulse",
            "<cmd>",
            "catharsis=",
            "delta=",
            "repress="
        ]
        for marker in forbidden_protocol_markers:
            self.assertNotIn(marker, prompts["personality_text"], f"默认人格卡泄漏了内部协议标记: {marker}")

        # 验证空白卡行为：传入空白字符串或全空格，统一约定为使用内置默认人格
        update_res = api.update_prompts({"personality_text": "   \n\t  "})
        self.assertEqual(update_res["status"], "success")
        self.assertEqual(update_res["personality_text"], DEFAULT_PERSONALITY_TEXT)

        reloaded_prompts = api.get_prompts()
        self.assertEqual(reloaded_prompts["personality_text"], DEFAULT_PERSONALITY_TEXT)

    # =========================================================================
    # 验收项 2: 保存自定义人格，切换/刷新/重启后均可读回，且不连带改写驱力/规则/记忆
    # =========================================================================
    def test_02_custom_personality_save_and_reload_persistence(self):
        api = PsycheAgentAPI(config_path=TEMP_CONFIG_PATH, state_path=TEMP_STATE_PATH, auto_load=False)
        
        # 记录初始的驱力、超我律令数量和记忆计数
        initial_state = api.get_state()
        init_drives = initial_state["id_state"]["drives"].copy()
        init_laws_count = len(initial_state["superego_state"]["laws"])
        init_mem_count = initial_state["memory_vault"]["explicit_count"]

        custom_text = "你是一名冷峻敏锐的数字探案顾问，崇尚客观证据，以逻辑严密的短句表达。"
        res = api.update_prompts({"personality_text": custom_text})
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["personality_text"], custom_text)

        # 内存中立即可读回
        current_prompts = api.get_prompts()
        self.assertEqual(current_prompts["personality_text"], custom_text)
        self.assertEqual(current_prompts["system_prompt"], custom_text)

        # 重启实例（模拟刷新或进程重启）
        rebooted_api = PsycheAgentAPI(config_path=TEMP_CONFIG_PATH, state_path=TEMP_STATE_PATH, auto_load=True)
        rebooted_prompts = rebooted_api.get_prompts()
        self.assertEqual(rebooted_prompts["personality_text"], custom_text)

        # 验证未连带改写驱力、超我律令与记忆
        rebooted_state = rebooted_api.get_state()
        self.assertEqual(rebooted_state["id_state"]["drives"], init_drives)
        self.assertEqual(len(rebooted_state["superego_state"]["laws"]), init_laws_count)
        self.assertEqual(rebooted_state["memory_vault"]["explicit_count"], init_mem_count)

    # =========================================================================
    # 验收项 3: 用隔离存档验证三种情况（旧默认模板、带协议后缀旧自定义、纯自定义）
    # =========================================================================
    def test_03_legacy_archive_three_cases_migration(self):
        # 构造一份包含测试会话与记忆的基准存档数据
        def create_mock_archive(ego_prompt_field: str):
            return {
                "version": "1.0",
                "saved_at": 1700000000.0,
                "round_count": 5,
                "total_tokens_used": 1280,
                "session_id": "test_migration_session",
                "chat_history": [
                    {"role": "user", "content": "你好"},
                    {"role": "assistant", "content": "你好，伙伴。"}
                ],
                "ego_system_prompt": ego_prompt_field,
                "id_state": {
                    "drives": {"eros_connection": 0.42, "eros_curiosity": 0.55, "aggression": 0.12, "thanatos_compulsion": 0.08, "thanatos_nirvana": 0.05},
                    "base_drives": {"eros_connection": 0.4, "eros_curiosity": 0.5, "aggression": 0.1, "thanatos_compulsion": 0.1, "thanatos_nirvana": 0.1},
                    "total_tension": 0.31,
                    "last_update_ts": 1700000000.0
                },
                "superego_state": {
                    "severity": 0.45,
                    "guilt_tension": 0.18,
                    "laws": [{"law_id": "law_legacy_1", "content": "诚实回应现实证据", "source": "constitutional", "weight": 0.8}]
                },
                "memory_vault": {
                    "profile": {"self_identity": "测试主体", "user_relationship": "探索伙伴", "core_bonds": ["真理契约"]},
                    "dormant_traces": [{"mem_id": "mem_001", "summary": "初次相遇的对话", "affect_valence": 0.3}],
                    "explicit_memories": [{"mem_id": "mem_001", "summary": "初次相遇的对话", "affect_valence": 0.3}],
                    "repressed_memories": []
                }
            }

        # -----------------
        # 情况 A: 旧完整默认模板 (包含旧默认文字 + EGO_OUTPUT_PROTOCOL)
        # -----------------
        archive_a = create_mock_archive(LEGACY_STATIC_EGO_SYSTEM_PROMPT)
        with open(TEMP_STATE_PATH, "w", encoding="utf-8") as f:
            json.dump(archive_a, f)

        orch_a = Orchestrator(state_file=TEMP_STATE_PATH, auto_load=True)
        # 验证迁移为人格文本，去掉了协议
        self.assertEqual(orch_a.ego.personality_text, DEFAULT_PERSONALITY_TEXT)
        self.assertNotIn("【输出格式规范】", orch_a.ego.personality_text)
        # 核对近期对话、记忆与动力学状态
        self.assertEqual(len(orch_a.chat_history), 2)
        self.assertEqual(orch_a.chat_history[0]["content"], "你好")
        self.assertEqual(len(orch_a.vault.dormant_traces), 1)
        self.assertEqual(orch_a.id_engine.state.drives.eros_curiosity, 0.55)

        # -----------------
        # 情况 B: 带已知协议后缀的旧自定义文本 (用户写的人格 + \n\n + EGO_OUTPUT_PROTOCOL)
        # -----------------
        custom_user_part = "你是一个温暖的陪伴者，喜欢用比喻向人类解释复杂科学问题。"
        archive_b_prompt = f"{custom_user_part}\n\n{EGO_OUTPUT_PROTOCOL}"
        archive_b = create_mock_archive(archive_b_prompt)
        with open(TEMP_STATE_PATH, "w", encoding="utf-8") as f:
            json.dump(archive_b, f)

        orch_b = Orchestrator(state_file=TEMP_STATE_PATH, auto_load=True)
        # 验证精准切除协议后缀，完整保留用户文字
        self.assertEqual(orch_b.ego.personality_text, custom_user_part)
        self.assertNotIn("【输出格式规范】", orch_b.ego.personality_text)
        self.assertEqual(len(orch_b.chat_history), 2)

        # -----------------
        # 情况 C: 纯自定义文本 (完全不含协议)
        # -----------------
        pure_custom = "我是纯手工打造的极简人格，绝无附加协议。"
        archive_c = create_mock_archive(pure_custom)
        with open(TEMP_STATE_PATH, "w", encoding="utf-8") as f:
            json.dump(archive_c, f)

        orch_c = Orchestrator(state_file=TEMP_STATE_PATH, auto_load=True)
        self.assertEqual(orch_c.ego.personality_text, pure_custom)
        self.assertEqual(len(orch_c.chat_history), 2)

        # -----------------
        # 情况 D: 无法可靠区分的异常旧文本 (协议夹在中间，保全原文供维护复核，工作台只展示默认/确认值并标记待复核)
        # -----------------
        messy_custom = f"第一段文字\n{EGO_OUTPUT_PROTOCOL}\n第二段重要自定义文字"
        archive_d = create_mock_archive(messy_custom)
        with open(TEMP_STATE_PATH, "w", encoding="utf-8") as f:
            json.dump(archive_d, f)

        orch_d = Orchestrator(state_file=TEMP_STATE_PATH, auto_load=True)
        # 按照新交接单规约: 保全原文到 raw_legacy_backup，工作台展示安全默认值，并标记 needs_review
        self.assertTrue(orch_d.ego.personality.needs_review)
        self.assertEqual(orch_d.ego.personality.raw_legacy_backup, messy_custom)
        self.assertEqual(orch_d.ego.personality.self_concept, DEFAULT_PERSONALITY_TEXT)

        # 验证通过正常保存流程写入新字段 personality_text
        orch_b.save_state()
        with open(TEMP_STATE_PATH, "r", encoding="utf-8") as f:
            saved_json = json.load(f)
        self.assertIn("personality_text", saved_json)
        self.assertEqual(saved_json["personality_text"], custom_user_part)

    # =========================================================================
    # 验收项 4: 检查 OpenAI 兼容与 Gemini 请求构造，确认自定义人格与固定协议都生效，且协议只出现一次
    # =========================================================================
    def test_04_openai_and_gemini_request_construction_mocked(self):
        custom_personality = "你是专业的代码重构专家，专注于高内聚低耦合。"
        ego = EgoAgent(config=LLMConfig(), personality_text=custom_personality)
        
        # 检查有效提示组装
        effective = ego._effective_system_prompt()
        self.assertIn(custom_personality, effective)
        self.assertIn(EGO_OUTPUT_PROTOCOL, effective)
        # 确认协议严格只出现一次
        self.assertEqual(effective.count(EGO_OUTPUT_PROTOCOL), 1)

        # 1. 桩测试 OpenAI 请求构造
        ego.config.run_mode = RunMode.OPENAI
        ego.config.openai_api_key = "sk-test-key"
        captured_openai_payload = {}

        def mock_urllib_open_openai(req, timeout=None):
            nonlocal captured_openai_payload
            captured_openai_payload = json.loads(req.data.decode("utf-8"))
            mock_resp = MagicMock()
            mock_resp.read.return_value = json.dumps({
                "choices": [{
                    "message": {
                        "content": "<monologue>测试内部闪念</monologue>\n<decision>{\"intent\":\"respond\",\"evidence_ids\":[]}</decision>\n<speech>测试回复</speech>\n<pulse catharsis=\"0.5\" delta=\"0.0\" repress=\"0\" law_hint=\"0\"/>"
                    }
                }],
                "usage": {"prompt_tokens": 100, "completion_tokens": 50}
            }).encode("utf-8")
            mock_resp.__enter__.return_value = mock_resp
            return mock_resp

        with patch("urllib.request.urlopen", side_effect=mock_urllib_open_openai):
            ego.generate("动态上下文测试", {"temperature": 0.7})

        openai_system_msg = captured_openai_payload["messages"][0]["content"]
        self.assertIn(custom_personality, openai_system_msg)
        self.assertIn(EGO_OUTPUT_PROTOCOL, openai_system_msg)
        self.assertEqual(openai_system_msg.count(EGO_OUTPUT_PROTOCOL), 1)

        # 2. 桩测试 Gemini 请求构造
        ego.config.run_mode = RunMode.GEMINI
        ego.config.gemini_api_key = "gemini-test-key"
        captured_gemini_payload = {}

        def mock_urllib_open_gemini(req, timeout=None):
            nonlocal captured_gemini_payload
            captured_gemini_payload = json.loads(req.data.decode("utf-8"))
            mock_resp = MagicMock()
            mock_resp.read.return_value = json.dumps({
                "candidates": [{
                    "content": {
                        "parts": [{
                            "text": "<monologue>Gemini内部闪念</monologue>\n<decision>{\"intent\":\"respond\",\"evidence_ids\":[]}</decision>\n<speech>Gemini回复</speech>\n<pulse catharsis=\"0.5\" delta=\"0.0\" repress=\"0\" law_hint=\"0\"/>"
                        }]
                    }
                }],
                "usageMetadata": {"promptTokenCount": 110, "candidatesTokenCount": 55}
            }).encode("utf-8")
            mock_resp.__enter__.return_value = mock_resp
            return mock_resp

        with patch("urllib.request.urlopen", side_effect=mock_urllib_open_gemini):
            ego.generate("动态上下文测试", {"temperature": 0.7})

        gemini_system_instruction = captured_gemini_payload["system_instruction"]["parts"][0]["text"]
        self.assertIn(custom_personality, gemini_system_instruction)
        self.assertIn(EGO_OUTPUT_PROTOCOL, gemini_system_instruction)
        self.assertEqual(gemini_system_instruction.count(EGO_OUTPUT_PROTOCOL), 1)

    # =========================================================================
    # 验收项 5: 验证接口拒绝或忽略协议字段篡改请求，状态与导出中无有效提示全文
    # =========================================================================
    def test_05_protocol_tamper_proofing_and_clean_state_exports(self):
        api = PsycheAgentAPI(config_path=TEMP_CONFIG_PATH, state_path=TEMP_STATE_PATH, auto_load=False)
        
        # 尝试通过 update_prompts 传入恶意伪造的 protocol / effective_system_prompt
        hack_attempt = {
            "personality_text": "合法人格文本",
            "protocol": "HACKED_PROTOCOL_ATTEMPT",
            "output_protocol": "MALICIOUS_PROTOCOL",
            "effective_system_prompt": "MALICIOUS_EFFECTIVE_PROMPT"
        }
        res = api.update_prompts(hack_attempt)
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["personality_text"], "合法人格文本")

        # 验证内部有效提示依然保持官方 EGO_OUTPUT_PROTOCOL，没有被修改
        effective = api.orchestrator.ego._effective_system_prompt()
        self.assertIn(EGO_OUTPUT_PROTOCOL, effective)
        self.assertNotIn("HACKED_PROTOCOL_ATTEMPT", effective)
        self.assertNotIn("MALICIOUS_PROTOCOL", effective)

        # 验证 get_state() 与导出对象中绝无有效提示全文或内部协议全文
        state = api.get_state()
        state_json_str = json.dumps(state, ensure_ascii=False)
        self.assertNotIn("【输出格式规范】", state_json_str)
        self.assertNotIn("<monologue>第一人称内部闪念", state_json_str)
        self.assertNotIn("effective_system_prompt", state_json_str)

    # =========================================================================
    # 验收项 6: 跑一次 Mock 对话和无副作用终端命令，检查现有入口及输出
    # =========================================================================
    def test_06_mock_chat_and_benign_terminal_command(self):
        api = PsycheAgentAPI(config_path=TEMP_CONFIG_PATH, state_path=TEMP_STATE_PATH, auto_load=False)

        # 1. 运行一次 Mock 对话
        chat_res = api.chat("你好，能说明一下你的做事习惯吗？")
        self.assertIn("speech", chat_res)
        self.assertIn("monologue", chat_res)
        self.assertIn("decision", chat_res)
        self.assertIn("pulse", chat_res)
        self.assertTrue(len(chat_res["speech"]) > 0)
        self.assertTrue(len(chat_res["monologue"]) > 0)

        # 2. 运行一次无副作用的终端命令 (echo 测试)
        cmd_res = api.execute_tool("execute_command", {"cmd": "powershell -NoProfile -Command \"Write-Output 'PSYCHE_OK'\""})
        self.assertEqual(cmd_res.get("status"), "success")
        res_info = cmd_res.get("result", {})
        stdout_txt = res_info.get("stdout", "")
        self.assertIn("PSYCHE_OK", stdout_txt)

        # 登记为现实证据
        ev_res = api.register_evidence(f"终端回显: {stdout_txt.strip()}", source="test_runner")
        self.assertEqual(ev_res.get("status"), "success")
        ev_item = ev_res.get("evidence", {})
        self.assertTrue(ev_item.get("evidence_id", "").startswith("ev_"))
        self.assertIn(ev_item.get("evidence_id"), [e["evidence_id"] for e in api.list_evidences()])

if __name__ == "__main__":
    unittest.main()
