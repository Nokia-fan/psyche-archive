"""Review and reuse evidence through normal QQ input and the background worker."""
import json
import secrets
import unittest
from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

from config import RunMode
from tests.situational_fixtures import TempPsyche, USER_A, USER_B, day_ts
from tests.test_qq_episodes_and_terminal import finish


USER_C = "20003"
ZONE = ZoneInfo("Asia/Ulaanbaatar")


def final(text, **fields):
    return finish(text, **fields)


def call_reminder(due_at, association_id):
    decision = {"phase": "continue", "intent": "request_tool", "association_uses": [
        {"id": association_id, "effect": "以当前时刻确定下一次符合线索的时间"}]}
    params = {"due_at": due_at, "content": "记得查看这条提醒。"}
    decision["tool_request"] = {"name": "schedule_reminder", "arguments": params}
    return f'<decision>{json.dumps(decision)}</decision>', 10, 5


def proposal(materials, **fields):
    linked = materials["previously_linked_event"] or materials["prior_experiences"][0]["source_event_id"]
    original = next((p for p in materials["prior_experiences"] if p["source_event_id"] == linked), None)
    ids = [materials["new_evidence"][0]["id"]]
    if original:
        ids.append(original["evidence"][0]["id"])
    return {
        "decision": "propose", "source_event_id": linked, "scope": "contact",
        "cue": "普通线索", "context": "本次讨论", "inference": "核对后理解",
        "applies_when": "符合上下文", "exceptions": "当前输入明确给出不同解释",
        "support_ids": ids, "counter_ids": [], **fields,
    }


class TestAutonomousLearningAToF(unittest.TestCase):
    def setUp(self):
        self.env = TempPsyche(self._testMethodName, allowed_users=[USER_A, USER_B, USER_C])
        self.addCleanup(self.env.cleanup)
        self.attach()

    def attach(self):
        self.orch = self.env.orch
        self.orch.ego.config.run_mode = RunMode.OPENAI
        self.orch.ego.config.openai_api_key = "fixture"

    def inbound(self, user, text, ts, reply=None, **fields):
        with patch.object(self.orch.ego, "_generate_openai", return_value=final(reply or "收到。", **fields)), patch.object(
            self.orch.meta_judge, "should_trigger", return_value=False,
        ):
            return self.env.inbound(user, text, ts)

    def clarified(self, user, initial, correction, at):
        original = self.inbound(user, initial, at, "具体指什么？", intent="question", pending_question="具体指什么")
        feedback = self.inbound(user, correction, at + 35)
        return original, feedback

    def review(self, fn):
        def provider(context, params):
            self.assertIn("复盘自己经历", params["system_prompt"])
            return json.dumps(fn(json.loads(context)), ensure_ascii=False), 17, 11
        with patch.object(self.orch.ego, "_generate_openai", side_effect=provider) as call:
            result = self.orch.deliberation_worker.run_single_turn()["turn_result"]
        call.assert_called_once()
        return result["review"]

    def test_a_general_method_registered_once_and_applied_after_restart(self):
        a, b = self.clarified(USER_A, "05 提醒我", "8:05。这条通用做法可以用于其他联系人。", day_ts(8, 2))
        def learn(materials):
            self.assertEqual(materials["previously_linked_event"], a["inbound_event_id"])
            return proposal(materials, cue="提醒我", context="口语省略小时",
                            inference="用当前时间确定最近尚未来到的指定分钟",
                            applies_when="用户要设提醒并只说了分钟", exceptions="明确说的是日期或完整时间",
                            scope="general", general_key="resolve_omitted_clock_hour",
                            general_authorization_id=materials["new_evidence"][0]["id"])
        outcome = self.review(learn)
        self.assertTrue(outcome["shared_id"], outcome)
        clue = next(c for c in self.orch.db.list_deliberation_tasks() if c.trigger_event_id)
        stored = self.orch.db.get_learning_clue(clue.trigger_event_id)
        self.assertEqual((stored.source_event_id, stored.feedback_event_id),
                         (a["inbound_event_id"], b["inbound_event_id"]))
        self.env.restart()
        self.attach()

        for i, (hour, minute, next_hour) in enumerate([(9, 10, 9), (17, 50, 18)]):
            ts = day_ts(hour, minute)
            due = datetime.fromtimestamp(ts, ZONE).replace(hour=next_hour, minute=20).isoformat()
            def apply(context, _):
                self.assertIn(outcome["shared_id"], context)
                self.assertNotIn("这条通用做法可以用于其他联系人", context)
                progress = context.split("<task_progress>", 1)[-1].split("</task_progress>", 1)[0]
                if "<task_progress>" in context and '"registered": true' in progress:
                    return final(f"已登记 {next_hour:02}:20。")
                return call_reminder(due, outcome["shared_id"])
            with patch.object(self.orch.ego, "_generate_openai", side_effect=apply), patch.object(
                self.orch.meta_judge, "should_trigger", return_value=False,
            ):
                sent = self.env.inbound(USER_B, "20 提醒我一下", ts)
            reminder_id = f"reminder_{sent['inbound_event_id']}"
            row = self.orch.db.get_proactive_task(reminder_id)
            self.assertIsNotNone(row, (sent.get("speech"), self.orch.last_round_info.get("tool_logs"),
                                      self.orch.last_round_info.get("decision")))
            self.assertEqual(row["due_time"], datetime.fromisoformat(due).timestamp())
            self.assertEqual(row["contact_id"], USER_B)
            app = next(a for a in self.orch.db.get_association_applications(association_id=outcome["shared_id"])
                       if a.input_event_id == sent["inbound_event_id"])
            self.assertEqual(json.loads(app.actual_outcome)["reminder_id"], reminder_id)
            duplicate = self.env.inbound(USER_B, "20 提醒我一下", ts)
            self.assertEqual(duplicate["status"], "duplicate")
            self.assertEqual(len(self.orch.db.list_proactive_tasks()), i + 1)

        self.inbound(USER_B, "20 号提醒我", day_ts(18, 1), "20 号几点？", intent="question")
        self.assertEqual(len(self.orch.db.list_proactive_tasks()), 2)
        self.assertEqual(len(self.orch.db.get_association_applications(association_id=outcome["shared_id"])), 2)
        before = len(self.env.device_sends(target=USER_B))
        self.env.gw.tick_proactive_tasks(now_ts=day_ts(18, 20))
        self.env.gw.tick_proactive_tasks(now_ts=day_ts(18, 21))
        delivered = self.env.device_sends(target=USER_B)[before:]
        self.assertEqual(len(delivered), 1, delivered)

    def test_b_random_shorthand_scopes_and_ephemeral_reference(self):
        term = "pin" + secrets.token_hex(3)
        keys = ["物件" + secrets.token_hex(3), "物件" + secrets.token_hex(3)]
        for user, item in zip((USER_A, USER_B), keys):
            self.clarified(user, f"{term} 放哪了", f"我说的是 {item}", day_ts(9, 0))
            outcome = self.review(lambda m: proposal(m, cue=term, inference=item))
            self.assertTrue(outcome["association_id"], outcome)
        self.env.restart()
        self.attach()
        for user, item, absent in ((USER_A, keys[0], keys[1]), (USER_B, keys[1], keys[0]), (USER_C, "", keys[0])):
            def apply(context, _):
                self.assertNotIn(absent, context)
                if item:
                    self.assertIn(item, context)
                else:
                    self.assertNotIn(keys[1], context)
                return final(item or "你说的是哪件东西？")
            with patch.object(self.orch.ego, "_generate_openai", side_effect=apply), patch.object(
                self.orch.meta_judge, "should_trigger", return_value=False,
            ):
                self.env.inbound(user, f"你还认得 {term} 吗？", day_ts(10, 0))
        self.clarified(USER_A, "拿那个", "我是说桌上刚放的东西", day_ts(10, 4))
        self.assertEqual(self.review(lambda m: {"decision": "episode_only"})["error"], "clarification_recheck")
        self.assertEqual(self.review(lambda m: {"decision": "episode_only"})["status"], "processed")
        self.assertEqual(len(self.orch.db.list_learning_candidates(USER_A)), 1)

    def test_c_real_outcome_discrepancy_and_no_claim_for_unused_association(self):
        raw = '<decision>{"phase":"continue","intent":"request_tool"}</decision><tool_call name="schedule_reminder">{"due_at":"invalid","content":"模拟提醒"}</tool_call>'
        with patch.object(self.orch.ego, "_generate_openai", side_effect=[(raw, 3, 2), final("未登记。")]), patch.object(
            self.orch.meta_judge, "should_trigger", return_value=False,
        ):
            reply = self.env.inbound(USER_A, "帮我登记检查时间", day_ts(11, 0))
        def learn(m):
            receipt = next(e for e in m["new_evidence"] if e["type"] == "tool_verified")
            self.assertEqual(json.loads(receipt["text"])["status"], "failed")
            return proposal(m, source_event_id=reply["inbound_event_id"], cue="登记",
                            inference="确认收到登记回执后才报告成功", support_ids=[receipt["id"]])
        learned = self.review(learn)
        self.inbound(USER_A, "登记这词是什么意思？", day_ts(11, 2))
        self.assertEqual(self.orch.db.get_association_applications(association_id=learned["association_id"]), [])

    def test_d_delayed_feedback_can_choose_original_and_foreign_reference_is_denied(self):
        prior = self.inbound(USER_A, "请找我那件皮质工具包", day_ts(8, 0))
        self.inbound(USER_A, "午饭聊点别的", day_ts(8, 10))
        self.env.restart()
        self.attach()
        feedback = self.inbound(USER_A, "结果皮质工具包其实已经拿到了", day_ts(8, 20))
        outcome = self.review(lambda m: proposal(m, source_event_id=prior["inbound_event_id"], cue="工具包"))
        self.assertTrue(outcome["association_id"])
        work = next(c for c in self.orch.db.list_deliberation_tasks() if c.status == "completed")
        clue = self.orch.db.get_learning_clue(work.trigger_event_id)
        self.assertEqual((clue.source_event_id, clue.feedback_event_id),
                         (prior["inbound_event_id"], feedback["inbound_event_id"]))
        self.inbound(USER_B, "其实是事件 " + prior["inbound_event_id"], day_ts(8, 21))
        self.assertEqual(self.orch.db.get_pending_learning_clues(), [])

    def test_e_versioned_revision_requires_real_counterevidence_and_leaves_old_version(self):
        self.clarified(USER_A, "你知道铅灰签是什么吗", "我是说我自己用的标签", day_ts(8, 0))
        first = self.review(lambda m: proposal(m, cue="标签", inference="用于所有文件"))
        self.clarified(USER_A, "这个标签是不是所有文件都用", "不对，只用于图片文件", day_ts(8, 4))
        new = self.review(lambda m: proposal(m, cue="标签", inference="只用于图片文件", decision="revise",
                                           replaces_id=first["association_id"], expected_version=1,
                                           counter_ids=[m["new_evidence"][0]["id"]]))
        self.assertEqual(self.orch.db.get_learned_association(first["association_id"]).state, "refuted")
        self.assertEqual(self.orch.db.get_learned_association(new["association_id"]).version, 2)

    def test_f_transient_failure_retries_and_forged_evidence_cannot_publish(self):
        self.clarified(USER_A, "这个东西是什么", "我说的是文档图标", day_ts(8, 0))
        with patch.object(self.orch.ego, "_try_model", return_value=(None, ["timeout"])):
            first = self.orch.deliberation_worker.run_single_turn()["turn_result"]
        self.assertEqual(first["status"], "ready")
        pending = self.orch.db.get_pending_learning_clues()
        self.assertEqual((pending[0].status, pending[0].retry_count), ("retryable", 1))
        self.env.restart()
        self.attach()
        outcome = self.review(lambda m: proposal(m, scope="general", general_key="forged_method",
                                                support_ids=[], counter_ids=["not_a_real_evidence_id"]))
        self.assertEqual(outcome["status"], "failed")
        self.assertFalse(self.orch.db.list_learning_candidates(USER_A))

    def test_two_independent_scopes_can_corroborate_a_sanitized_method(self):
        for i, user in enumerate((USER_A, USER_B)):
            self.clarified(user, "怎么确认文件写好了", "我是说写入后要重新读取", day_ts(8, i * 2))
            result = self.review(lambda m: proposal(
                m, cue="确认文件", context="写入之后", inference="重新读取验证内容",
                applies_when="刚写入本地文件", exceptions="当前只有提交回执，无法访问内容",
                scope="general", general_key="verify_write_readback",
            ))
            self.assertEqual(bool(result["shared_id"]), bool(i))
        shared = self.orch.db.list_learning_candidates(USER_C)[0]
        self.assertEqual(shared.scope, "general")


if __name__ == "__main__":
    unittest.main()
