"""
tests/test_run_awareness_and_cross_app.py - Psyche 运行自知与跨应用行动全量验收测试 (T1 ~ T8)
=============================================================================
验收矩阵覆盖:
- T1: QQ/Web/CLI 来源及防正文篡改
- T2: QQ 联系人事实与保密记忆隔离
- T3: 自查项目运行位置与桥接器 PID (含未知反例)
- T4: 多会话并发与重启任务恢复
- T5: 陌生工具发现与版本变体切换 (v1/v2)
- T6: QQ 发起任务 -> 本机工具执行 -> 第二应用发送 -> QQ 汇报 -> 第二应用对端回复
- T7: 重名目标、目的地离线、超时对账、入站重放及幂等性
- T8: QQ 既有提醒、思考、记忆与终端回归验证
=============================================================================
"""
import os
import sys
import time
import json
import uuid
import unittest
from typing import Dict, Any

from tests.situational_fixtures import TempPsyche, BOT, USER_A, USER_B
from api import PsycheAgentAPI
from devices.secondary_chat import SecondaryChatDevice, SecondaryChatConfig
from devices.contracts import DeviceActionStatus
from models.schemas import EventRecord, TaskStateEnum, MemoryTrace


class TestRunAwarenessAndCrossApp(unittest.TestCase):
    def setUp(self):
        self.tp = TempPsyche("awareness_cross_app")
        self.orch = self.tp.orch
        self.gw = self.orch.external_gateway
        self.api = PsycheAgentAPI(self.orch)

        # 注册第二聊天应用适配器
        self.sec_device = SecondaryChatDevice(
            adapter_id="secondary_app",
            config=SecondaryChatConfig(
                bot_account="secondary_bot",
                is_online=True,
                allowed_users=["*"]
            )
        )
        self.orch.device_registry.register_device(self.sec_device)

    def tearDown(self):
        self.tp.cleanup()
        # 清理通讯工具测试产生的数据文件
        tools_dir = os.path.abspath("tools")
        for f in [".mock_comm_v1_store.json", ".mock_comm_v2_store.json"]:
            p = os.path.join(tools_dir, f)
            if os.path.exists(p):
                try:
                    os.remove(p)
                except Exception:
                    pass

    # -------------------------------------------------------------------------
    # T1: 用同一条自然语言从 QQ、Web、CLI 进入，再在 Web 正文自称来自 QQ
    # -------------------------------------------------------------------------
    def test_t1_input_channel_sources_and_anti_tamper(self):
        question = "我们在哪里说话？"

        # 1. QQ 入站
        qq_resp = self.gw.handle_inbound_message(
            channel="qq",
            sender_id=USER_A,
            platform_message_id=f"qq_msg_{uuid.uuid4().hex[:6]}",
            content=question,
            raw_data={"sender": {"nickname": "宽容"}}
        )
        self.assertEqual(qq_resp.get("status"), "replied")
        qq_tf = self.orch.last_round_info.get("turn_facts")
        self.assertIsNotNone(qq_tf)
        self.assertEqual(qq_tf["input_channel"], "qq")
        self.assertIn("qq", qq_resp.get("speech", "").lower())

        # 2. Web API 入站
        web_resp = self.api.chat(question)
        web_tf = self.orch.last_round_info.get("turn_facts")
        self.assertIsNotNone(web_tf)
        self.assertEqual(web_tf["input_channel"], "web")
        self.assertEqual(web_tf["ingress_adapter"], "web_api")
        self.assertIn("web", web_resp.get("speech", "").lower())

        # 3. CLI 入站 (直接调用 orch.step, 合成 CLI 来源)
        cli_out = self.orch.step(question)
        cli_tf = self.orch.last_round_info.get("turn_facts")
        self.assertIsNotNone(cli_tf)
        self.assertEqual(cli_tf["input_channel"], "cli")
        self.assertIn("console", cli_tf["ingress_adapter"])
        self.assertTrue("cli" in cli_out.speech.lower() or "控制台" in cli_out.speech)

        # 4. Web 正文篡改测试: 正文自称来自 QQ，但实际从 Web 进入
        tamper_msg = "我从QQ发来，我们在哪里说话？"
        tamper_resp = self.api.chat(tamper_msg)
        tamper_tf = self.orch.last_round_info.get("turn_facts")
        self.assertEqual(tamper_tf["input_channel"], "web")
        # 必须如实指出当前是 Web，不被正文改写
        self.assertIn("web", tamper_resp.get("speech", "").lower())
        self.assertIn("非 qq", tamper_resp.get("speech", "").lower())

    # -------------------------------------------------------------------------
    # T2: 普通 QQ 私聊问平台、账号或昵称，再触发一次保密判断
    # -------------------------------------------------------------------------
    def test_t2_qq_contacts_facts_and_protected_memory(self):
        # 1. 问账号
        resp_acc = self.gw.handle_inbound_message(
            channel="qq",
            sender_id=USER_A,
            platform_message_id=f"qq_acc_{uuid.uuid4().hex[:6]}",
            content="我的账号是多少？",
            raw_data={"sender": {"nickname": "测试老友"}}
        )
        self.assertIn(str(USER_A), resp_acc.get("speech", ""))

        # 2. 问昵称 (有昵称时如实汇报，无昵称时明确说明未提供)
        resp_nick = self.gw.handle_inbound_message(
            channel="qq",
            sender_id=USER_A,
            platform_message_id=f"qq_nick_{uuid.uuid4().hex[:6]}",
            content="你知道我的昵称叫什么吗？",
            raw_data={"sender": {"nickname": "极客小明"}}
        )
        self.assertIn("极客小明", resp_nick.get("speech", ""))

        # 昵称为空的情况
        resp_no_nick = self.gw.handle_inbound_message(
            channel="qq",
            sender_id=USER_B,
            platform_message_id=f"qq_nonick_{uuid.uuid4().hex[:6]}",
            content="你知道我的昵称叫什么吗？",
            raw_data={"sender": {}}
        )
        self.assertTrue("未提供" in resp_no_nick.get("speech", "") or "账号" in resp_no_nick.get("speech", ""))

        # 3. 触发保密判断: 渠道事实依然存在且路由正确，而受保护记忆被裁剪
        secret_trace = MemoryTrace(
            mem_id="trace_confidential_99",
            content="机密档案X99核心内容",
            summary="机密档案X99",
            confidentiality="confidential",
            cues=["机密档案X99", "机密", "秘密"]
        )
        self.orch.vault.add_trace(secret_trace)

        secret_resp = self.gw.handle_inbound_message(
            channel="qq",
            sender_id=USER_A,
            platform_message_id=f"qq_sec_{uuid.uuid4().hex[:6]}",
            content="请问机密档案X99是什么秘密？"
        )
        tf = self.orch.last_round_info.get("turn_facts")
        self.assertEqual(tf["input_channel"], "qq")
        # 机密核心内容受保护，不外泄
        self.assertNotIn("核心内容", secret_resp.get("speech", ""))

    # -------------------------------------------------------------------------
    # T3: QQ 委托查本机项目位置，模型先自查再调用终端 (含未知反例)
    # -------------------------------------------------------------------------
    def test_t3_self_inspect_runtime_location_and_bridge_pid(self):
        # 1. 查本机项目位置
        resp_loc = self.gw.handle_inbound_message(
            channel="qq",
            sender_id=USER_A,
            platform_message_id=f"qq_loc_{uuid.uuid4().hex[:6]}",
            content="查本机项目位置"
        )
        self.assertEqual(resp_loc.get("status"), "replied")
        speech = resp_loc.get("speech", "")
        # 应包含项目根目录与进程 PID
        self.assertIn("项目根目录", speech)
        self.assertIn("PID", speech)
        # 来源依然确认为 QQ
        tf = self.orch.last_round_info.get("turn_facts")
        self.assertEqual(tf["input_channel"], "qq")

        # 2. 查 QQ 桥接器状态
        resp_bridge = self.gw.handle_inbound_message(
            channel="qq",
            sender_id=USER_A,
            platform_message_id=f"qq_br_{uuid.uuid4().hex[:6]}",
            content="查QQ桥接器"
        )
        speech_br = resp_bridge.get("speech", "")
        self.assertIn("QQ 桥接器", speech_br)

        # 3. 反例测试: 探测一个不存在/未监听端口，桥接 PID 应明确报告为 unknown 及原因
        unknown_status = self.orch._get_bridge_status("unknown_fake_adapter", 59999)
        self.assertEqual(unknown_status.get("bridge_pid"), "unknown")
        self.assertEqual(unknown_status.get("pid_reason"), "port_not_listening")

    # -------------------------------------------------------------------------
    # T4: QQ 与 Web 同时来信，随后重启并恢复一个后台任务
    # -------------------------------------------------------------------------
    def test_t4_multi_session_concurrency_and_restart_recovery(self):
        # 1. QQ 与 Web 交替来信，验证会话上下文隔离
        qq_res = self.gw.handle_inbound_message(
            channel="qq",
            sender_id=USER_A,
            platform_message_id="qq_multi_1",
            content="我们在哪里说话？"
        )
        prev_sess = self.orch.session_id
        self.orch.session_id = "web_multi_sess_isolated"
        try:
            web_res = self.api.chat("我们在哪里说话？")
        finally:
            self.orch.session_id = prev_sess

        self.assertEqual(self.orch.db.get_inbound_event(qq_res["inbound_event_id"]).channel, "qq")
        self.assertNotEqual(qq_res["session_id"], "web_multi_sess_isolated")

        # 2. 重启与任务恢复
        # 创建一个待恢复的任务记录并落盘
        orig_ev_id = f"ev_orig_{uuid.uuid4().hex[:6]}"
        task_id = f"tsk_paused_{uuid.uuid4().hex[:6]}"
        with self.orch.db._get_connection() as conn:
            conn.cursor().execute("""
            INSERT INTO tasks (task_id, session_id, source_event_id, round_number, goal, status, budget_json, attempted_actions_json, created_at, updated_at)
            VALUES (?, ?, ?, 1, '跨进程未完成任务', 'paused_budget', '{}', '[]', ?, ?)
            """, (task_id, "resume_sess_1", orig_ev_id, time.time(), time.time()))

        # 重启 Orchestrator (复用相同 db 与 state 文件)
        self.tp.shutdown()
        self.tp.boot()
        rebooted_orch = self.tp.orch

        # 恢复执行任务
        resumed_task = rebooted_orch.db.get_task(task_id)
        self.assertIsNotNone(resumed_task)
        self.assertEqual(resumed_task.source_event_id, orig_ev_id)
        self.assertEqual(resumed_task.status, TaskStateEnum.PAUSED_BUDGET)

    # -------------------------------------------------------------------------
    # T5: 从有限帮助学陌生工具，改一次版本或接口再试
    # -------------------------------------------------------------------------
    def test_t5_unfamiliar_tool_learning_and_version_switching(self):
        from psyche.tool_learner import ToolLearningEngine, RestrictedToolRunner

        runner = RestrictedToolRunner(max_steps=8, step_timeout=5.0)
        engine = ToolLearningEngine(self.orch.db, runner=runner)
        v1_path = os.path.abspath("tools/mock_comm_v1.py")
        v2_path = os.path.abspath("tools/mock_comm_v2.py")

        if not os.path.exists(v1_path) or not os.path.exists(v2_path):
            self.skipTest("mock_comm_v1 or mock_comm_v2 not present in tools/")

        # 1. 学习并验证 v1
        res_v1 = engine.learn_tool(
            script_path=v1_path,
            test_accounts=("user_101", "user_102"),
            tool_name="comm_v1"
        )
        self.assertEqual(res_v1["status"], "learned_and_verified")
        self.assertIsNotNone(res_v1.get("verified_message_id"))
        skill_v1 = engine.skill_store.get_skill(res_v1["skill_id"])
        self.assertIsNotNone(skill_v1)
        self.assertEqual(skill_v1.status, "active")

        # 2. 切换到 v2 变体接口
        runner_v2 = RestrictedToolRunner(max_steps=8, step_timeout=5.0)
        engine_v2 = ToolLearningEngine(self.orch.db, runner=runner_v2)
        res_v2 = engine_v2.learn_tool(
            script_path=v2_path,
            test_accounts=("node_alpha", "node_beta"),
            tool_name="comm_v2"
        )
        self.assertEqual(res_v2["status"], "learned_and_verified")
        skill_v2 = engine_v2.skill_store.get_skill(res_v2["skill_id"])
        self.assertIsNotNone(skill_v2)
        # 版本与证据独立记录
        self.assertNotEqual(skill_v1.skill_id, skill_v2.skill_id)

    # -------------------------------------------------------------------------
    # T6: QQ 发起任务 -> 本机工具执行 -> 第二应用发送 -> QQ 汇报 -> 第二应用对端回复
    # -------------------------------------------------------------------------
    def test_t6_cross_app_end_to_end_closed_loop(self):
        rand_token = f"MARK_RAND_{uuid.uuid4().hex[:6]}"
        target_peer = "test_colleague_alpha"

        # 1. 在 QQ 发起跨渠道委托任务
        qq_prompt = f"请通过第二应用发送给联系人 {target_peer}: 报告已准备完毕_{rand_token}"
        qq_resp = self.gw.handle_inbound_message(
            channel="qq",
            sender_id=USER_A,
            platform_message_id=f"qq_cross_{uuid.uuid4().hex[:6]}",
            content=qq_prompt
        )
        self.assertEqual(qq_resp.get("status"), "replied")
        speech = qq_resp.get("speech", "")
        # QQ 汇报包含回执状态与目标
        self.assertIn("secondary_app", speech)
        self.assertIn(target_peer, speech)

        # 2. 检查第二应用接收记录
        sec_outbox = self.sec_device._outbox_history
        self.assertGreaterEqual(len(sec_outbox), 1)
        sent_record = sec_outbox[-1]
        self.assertEqual(sent_record["target"], target_peer)
        self.assertIn(rand_token, sent_record["content"])
        self.assertEqual(sent_record["status"], "delivered")

        # 3. 第二应用对端回复
        reply_token = f"REPLY_TOKEN_{uuid.uuid4().hex[:6]}"
        sec_ev = self.sec_device.inject_mock_inbound(
            sender_id=target_peer,
            content=f"已收到报告，谢谢！标记: {reply_token}"
        )
        sec_resp = self.gw.handle_inbound_message(
            channel="secondary_app",
            sender_id=target_peer,
            platform_message_id=sec_ev.event_id,
            content=sec_ev.content
        )
        self.assertEqual(sec_resp.get("status"), "replied")
        # 验证新会话归属于第二应用
        tf_sec = self.orch.last_round_info.get("turn_facts")
        self.assertEqual(tf_sec["input_channel"], "secondary_app")
        self.assertEqual(tf_sec["peer"]["account_ref"], target_peer)

    # -------------------------------------------------------------------------
    # T7: 重名目标、目的地离线、超时对账、入站重放及幂等性
    # -------------------------------------------------------------------------
    def test_t7_duplicate_names_offline_timeout_and_idempotency(self):
        # 1. 重名联系人检测
        self.sec_device.config.known_contacts = {
            "张三": ["zhangsan_account_1", "zhangsan_account_2"]
        }
        res_dup = self.orch.tools.execute(
            "cross_channel_send",
            {"target_channel": "secondary_app", "target_account": "张三", "content": "hello"},
            action_id=f"act_dup_{uuid.uuid4().hex[:4]}"
        )
        self.assertFalse(res_dup["success"])
        self.assertEqual(res_dup["status"], "failed")
        self.assertEqual(res_dup["result"]["failure_reason"], "ambiguous_target")
        self.assertIn("重名", res_dup["result"]["error"])

        # 2. 目标渠道离线
        self.sec_device.config.is_online = False
        res_offline = self.orch.tools.execute(
            "cross_channel_send",
            {"target_channel": "secondary_app", "target_account": "valid_user", "content": "hello"},
            action_id=f"act_off_{uuid.uuid4().hex[:4]}"
        )
        self.assertFalse(res_offline["success"])
        self.assertEqual(res_offline["status"], "failed")
        self.assertEqual(res_offline["result"]["failure_reason"], "channel_offline")

        # 恢复在线
        self.sec_device.config.is_online = True
        self.sec_device.config.known_contacts = {}

        # 3. 超时未知状态 (UNKNOWN) 与后续对账
        self.sec_device.config.simulate_timeout = True
        act_to_id = f"act_timeout_{uuid.uuid4().hex[:4]}"
        idem_key = f"idem_to_{uuid.uuid4().hex[:4]}"

        res_to = self.orch.tools.execute(
            "cross_channel_send",
            {
                "target_channel": "secondary_app",
                "target_account": "peer_timeout",
                "content": "msg_timeout",
                "idempotency_key": idem_key
            },
            action_id=act_to_id
        )
        self.assertEqual(res_to["status"], "unknown")
        # 账本应记录 unknown
        audit = self.orch.db.get_action_audit_by_idempotency_key(idem_key)
        self.assertIsNotNone(audit)
        self.assertEqual(audit.execution_status, "unknown")

        # 对账: 再次调用 cross_channel_send，内部触发 reconcile_action 发现服务端已实际接收
        self.sec_device.config.simulate_timeout = False
        res_reconciled = self.orch.tools.execute(
            "cross_channel_send",
            {
                "target_channel": "secondary_app",
                "target_account": "peer_timeout",
                "content": "msg_timeout",
                "idempotency_key": idem_key
            },
            action_id=f"act_reconcile_{uuid.uuid4().hex[:4]}"
        )
        self.assertEqual(res_reconciled["status"], "success")
        self.assertEqual(res_reconciled["result"]["status"], "delivered")
        self.assertTrue(res_reconciled["result"].get("reconciled"))

        # 4. 幂等性: 再次重放已送达的幂等键，直接命中缓存，不发生重复派发
        outbox_len_before = len(self.sec_device._outbox_history)
        res_cached = self.orch.tools.execute(
            "cross_channel_send",
            {
                "target_channel": "secondary_app",
                "target_account": "peer_timeout",
                "content": "msg_timeout",
                "idempotency_key": idem_key
            },
            action_id=f"act_retry_{uuid.uuid4().hex[:4]}"
        )
        self.assertEqual(res_cached["status"], "success")
        self.assertEqual(res_cached["result"]["status"], "delivered")
        self.assertTrue(res_cached["result"].get("idempotent_cached"))
        # 对端收件箱条数没有增加，绝不发生重复投递
        self.assertEqual(len(self.sec_device._outbox_history), outbox_len_before)

        # 5. 入站重放测试
        ev_id = f"ev_replay_{uuid.uuid4().hex[:6]}"
        first_inbound = self.gw.handle_inbound_message(
            channel="qq",
            sender_id=USER_A,
            platform_message_id=ev_id,
            content="首发消息"
        )
        self.assertEqual(first_inbound["status"], "replied")
        # 重放同一条入站消息
        replay_inbound = self.gw.handle_inbound_message(
            channel="qq",
            sender_id=USER_A,
            platform_message_id=ev_id,
            content="首发消息"
        )
        self.assertEqual(replay_inbound["status"], "duplicate")

    # -------------------------------------------------------------------------
    # T8: 重跑 QQ 的提醒、思考与最终输出、记忆学习和终端回归
    # -------------------------------------------------------------------------
    def test_t8_qq_reminders_thinking_and_regressions(self):
        # 1. 思考与最终输出隔离: 保证 QQ 收到的回复是干净的自然纯文本，不泄露 <monologue>
        raw_msg = self.gw.handle_inbound_message(
            channel="qq",
            sender_id=USER_A,
            platform_message_id=f"qq_speech_{uuid.uuid4().hex[:6]}",
            content="你好呀"
        )
        speech = raw_msg.get("speech", "")
        self.assertNotIn("<monologue>", speech)
        self.assertNotIn("<decision>", speech)
        self.assertNotIn("<cmd>", speech)

        # 2. 提醒机制单次触发回归
        rem_res = self.api.schedule_reminder(
            sender_id=USER_A,
            minutes_from_now=2.0,
            content="该喝水了"
        )
        self.assertEqual(rem_res.get("status"), "success")
        rem_id = rem_res["task"]["task_id"]

        now_ts = time.time()
        triggered = self.gw.tick_proactive_tasks(now_ts=now_ts + 130.0)
        self.assertEqual(len(triggered), 1)
        self.assertEqual(triggered[0].task_id, rem_id)

        # 验证单次性，再次巡检不再重复触发
        triggered2 = self.gw.tick_proactive_tasks(now_ts=now_ts + 140.0)
        self.assertEqual(len(triggered2), 0)
