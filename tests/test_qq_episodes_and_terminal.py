"""Verify scoped concept recall and actual subprocess receipts through the QQ flow."""

import json
import re
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from config import RunMode
from models.schemas import InboundEventRecord
from psyche.terminal_workspace import TerminalWorkspace
from tests.situational_fixtures import BOT, USER_A, USER_B, TempPsyche, day_ts


def finish(text, **data):
    decision = {"phase": "final", "intent": "respond", **data}
    return f"<decision>{json.dumps(decision, ensure_ascii=False)}</decision><speech>{text}</speech>", 10, 5


def call_tool(name, **params):
    return ('<decision>{"phase":"continue","intent":"request_tool","tool_request":"provider shorthand"}</decision>'
            f'<tool_call name="{name}">{json.dumps(params, ensure_ascii=False)}</tool_call>', 10, 5)


class TestQQEpisodesAndTerminal(unittest.TestCase):
    def setUp(self):
        self.env = TempPsyche(self._testMethodName)
        self.addCleanup(self.env.cleanup)
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.configure()

    def configure(self):
        orch = self.env.orch
        self.terminal = orch.terminal_workspace = TerminalWorkspace(
            self.root / "files", self.root / "skills", db=orch.db, bot_account=BOT,
            contact_id=USER_A, reserved_ids={"terminal-learning"})
        orch.ego.config.run_mode = RunMode.OPENAI
        orch.ego.config.openai_api_key = "fixture"
        self.ego = orch.ego

    def test_concepts_and_typed_link_are_learned_in_chat_and_recalled_after_restart(self):
        original = "我把每周五傍晚走过石桥当作整理一周心绪的习惯。"
        proposal = {"quote": "每周五傍晚走过石桥", "summary": "对方每周五散步整理一周心绪",
                    "concepts": ["散步仪式"], "links": [{"from": "散步仪式", "type": "related", "to": "心理复盘"}]}
        with patch.object(self.ego, "_generate_openai", return_value=finish("知道了。", episode_memory=proposal)):
            old = self.env.inbound(USER_A, original, day_ts(10, 0))
        self.assertTrue(self.env.orch.last_round_info["qq_episodic_memory"]["stored"])
        for i in range(1, 12):
            ts = day_ts(10, i)
            self.env.orch.db.add_message(old["session_id"], "user", f"后续话题 {i}")
            self.env.orch.db.save_inbound_event(InboundEventRecord(
                event_id=f"later-{i}", channel="qq", bot_account=BOT, session_type="private",
                sender_id=USER_A, platform_message_id=f"later-{i}", content=f"后续话题 {i}",
                timestamp=ts, status="received"))
        self.assertNotIn(original, str(self.env.orch.get_recent_chat(old["session_id"])))
        self.env.restart()
        self.configure()
        # A different phrase, absent from the old raw text, takes the persisted graph edge.
        with patch.object(self.ego, "_generate_openai", side_effect=AssertionError("recall should not need model")):
            related = self.env.inbound(USER_A, "还记得我之前关于心理复盘的事吗", day_ts(11, 0))
        self.assertIn(original, related["speech"])
        self.assertEqual(self.env.orch.last_round_info["qq_episodic_memory"]["matches"][0]["path"],
                         ("心理复盘", "reverse:related", "散步仪式"))
        with patch.object(self.ego, "_generate_openai", return_value=finish("新的话题。")) as model:
            self.env.inbound(USER_A, "心理复盘可以有什么帮助", day_ts(11, 1))
        self.assertIn("散步仪式", model.call_args.args[0])
        self.assertIn(original, model.call_args.args[0])
        with patch.object(self.ego, "_generate_openai", return_value=finish("新的话题。")) as model:
            self.env.inbound(USER_B, "心理复盘可以有什么帮助", day_ts(11, 2))
        self.assertNotIn(original, model.call_args.args[0])
        self.assertNotIn("散步仪式", model.call_args.args[0])

    def test_model_cannot_invent_a_source_quote(self):
        proposal = {"quote": "用户没说过的话", "summary": "伪造总结", "concepts": ["伪造概念"], "links": []}
        with patch.object(self.ego, "_generate_openai", return_value=finish("收到。", episode_memory=proposal)):
            self.env.inbound(USER_A, "我还没决定这周的安排。", day_ts(13, 0))
        self.assertFalse(self.env.orch.last_round_info["qq_episodic_memory"]["stored"])

    def test_real_python_write_validate_and_save_skill_in_one_qq_turn(self):
        passes = iter([
            call_tool("terminal_write", path="notes/demo.json", content='{"ok":true}'),
            call_tool("terminal_run", program="python", operation="validate-json", path="notes/demo.json"),
        ])
        ids = []

        def model(context, params):
            if '"version": 1' in context:
                return finish("JSON 已实际验证，技能已保存。")
            if "valid JSON" in context:
                action = re.search(r"\[terminal_run\] success action_id=(\S+):", context)[1]
                ids.append(action)
                return call_tool("skill_save", skill_id="verify-json", description="验证工作区的 JSON",
                                 instructions="用 terminal_run 的 python:validate-json 检查相对路径。",
                                 evidence_action_id=action)
            return next(passes)

        with patch.object(self.ego, "_generate_openai", side_effect=model):
            output = self.env.inbound(USER_A, "请实际验证一个 JSON 文件并写成技能。", day_ts(13, 0))
        self.assertIn("技能已保存", output["speech"])
        self.assertEqual(len(self.env.device_sends("reply")), 1)
        self.assertEqual((self.terminal.root / "notes/demo.json").read_text(), '{"ok":true}')
        self.env.restart()
        self.configure()
        self.assertEqual(self.terminal.load_skill("verify-json")["evidence_action_id"], ids[0])
        with patch.object(self.ego, "_generate_openai", return_value=finish("技能已加载。")) as model:
            self.env.inbound(USER_A, "请加载 verify-json", day_ts(13, 1))
        self.assertIn("用 terminal_run 的 python:validate-json", model.call_args.args[0])
        with patch.object(self.ego, "_generate_openai", return_value=finish("知道了。")) as model:
            self.env.inbound(USER_B, "请加载 verify-json", day_ts(13, 2))
        self.assertNotIn("用 terminal_run 的 python:validate-json", model.call_args.args[0])

    def test_workspace_boundaries_and_windows_shells(self):
        for path in ("../outside.txt", "C:/outside.txt", "notes/CON.txt", "notes/a.txt:stream"):
            result = self.terminal.execute("terminal_write", {"path": path, "content": "x"}, "test", 5)
            self.assertFalse(result["success"], path)
        if sys.platform == "win32":
            for program, op in (("cmd", "version"), ("powershell", "date")):
                result = self.terminal.execute("terminal_run", {"program": program, "operation": op}, "test", 5)
                self.assertTrue(result["success"], result)
                self.assertTrue(result["result"]["stdout"])

    def test_unpaired_sender_cannot_execute_even_if_model_requests_it(self):
        with patch.object(self.ego, "_generate_openai", side_effect=[
            call_tool("terminal_write", path="no.txt", content="x"), finish("不可执行。"),
        ]):
            self.env.inbound(USER_B, "请写文件。", day_ts(13, 0))
        self.assertFalse((self.terminal.root / "no.txt").exists())

    def test_operator_terminal_command_uses_real_process_without_model(self):
        with patch.object(self.ego, "_generate_openai", side_effect=AssertionError("unexpected model call")):
            output = self.env.inbound(USER_A, '/terminal {"program":"python","operation":"version"}', day_ts(13, 0))
        self.assertIn("Python ", output["speech"])
        with self.env.orch.db._get_connection() as db:
            row = db.execute("SELECT tool_name,status FROM actions").fetchone()
        self.assertEqual(tuple(row), ("terminal_run", "success"))

    @unittest.skipUnless(sys.platform == "win32", "uses actual Windows PowerShell and CMD")
    def test_paired_qq_runs_commands_outside_workspace_and_only_sends_final_reply(self):
        self.terminal.allow_host_shell = True
        host_dir = self.root / "host-area"
        host_dir.mkdir()
        command = "Set-Content -LiteralPath proof.txt -Value 'HOST_SHELL_OK'; Get-Content -LiteralPath proof.txt"

        def model(context, _):
            self.assertEqual(self.env.device_sends("reply"), [])
            if "[terminal_shell] success" in context:
                self.assertIn('"stdout": "HOST_SHELL_OK"', context)
                return finish("已写入并读回文件。")
            self.assertIn('"terminal_shell"', context)
            return call_tool("terminal_shell", shell="powershell", command=command, cwd=str(host_dir))

        with patch.object(self.ego, "_generate_openai", side_effect=model):
            self.env.inbound(USER_A, "请在外面的目录创建测试文件并验证。", day_ts(13, 0))
        self.assertEqual((host_dir / "proof.txt").read_text().strip(), "HOST_SHELL_OK")
        self.assertEqual([x["content"] for x in self.env.device_sends("reply")], ["已写入并读回文件。"])

        cmd = "/terminal " + json.dumps({"shell": "cmd", "command": 'type "proof.txt" & echo HOST_CMD_OK',
                                         "cwd": str(host_dir)})
        with patch.object(self.ego, "_generate_openai", side_effect=AssertionError("unexpected model call")):
            result = self.env.inbound(USER_A, cmd, day_ts(13, 1))
        self.assertIn("HOST_SHELL_OK", result["speech"])
        self.assertIn("HOST_CMD_OK", result["speech"])

    @unittest.skipUnless(sys.platform == "win32", "uses actual Windows PowerShell")
    def test_raw_shell_alias_and_actual_nonzero_exit_code(self):
        self.terminal.allow_host_shell = True
        with patch.object(self.ego, "_generate_openai", side_effect=[
            call_tool("execute_command", cmd="cmd.exe /c exit 7"),
            finish("命令返回了退出码 7。"),
        ]):
            self.env.inbound(USER_A, "运行这个命令。", day_ts(13, 0))
        with self.env.orch.db._get_connection() as db:
            row = db.execute("SELECT tool_name,status,result_json FROM actions").fetchone()
        self.assertEqual((row["tool_name"], row["status"]), ("terminal_shell", "failed"))
        self.assertEqual(json.loads(row["result_json"])["exit_code"], 7)

    def test_unpaired_qq_cannot_use_host_shell_granted_to_owner(self):
        self.terminal.allow_host_shell = True
        with patch.object(self.terminal, "execute") as execute, patch.object(
            self.ego, "_generate_openai", side_effect=[call_tool("terminal_shell", command="Get-Location"), finish("未执行。")],
        ) as model:
            self.env.inbound(USER_B, "请查询本机路径。", day_ts(13, 0))
        execute.assert_not_called()
        self.assertNotIn("【当前实际可用的终端】", model.call_args_list[0].args[0])

    def test_model_can_retry_volume_without_direct_disk_phrase(self):
        self.terminal.volumes = {"project": self.root}
        (self.root / "listed-here").touch()
        with patch.object(self.ego, "_generate_openai", side_effect=[
            call_tool("terminal_volume", volume="project", list_root=True), finish("已经查到。"),
        ]) as model:
            self.env.inbound(USER_A, "你再去试试", day_ts(13, 0))
        self.assertIn("[terminal_volume] success", model.call_args.args[0])
        self.assertIn("listed-here", model.call_args.args[0])

    def configure_project_location(self):
        project = self.root / "本我，自我，超我"
        project.mkdir(exist_ok=True)
        for name in ("run_live_qq.py", "orchestrator.py"):
            (project / name).touch()
        orch = self.env.orch
        self.terminal = orch.terminal_workspace = TerminalWorkspace(
            self.root / "files", self.root / "skills", db=orch.db, bot_account=BOT,
            contact_id=USER_A, reserved_ids={"terminal-learning"}, project_path=project,
            project_entrypoint=project / "run_live_qq.py", allow_host_shell=True)
        return project

    def test_project_location_followups_reuse_verified_task_across_restart(self):
        project = self.configure_project_location()
        first = "你被我放在硬盘G里面，ABCDEFGG可以尝试一下你自己"
        with patch.object(self.ego, "_generate_openai", side_effect=AssertionError("the location is directly verifiable")):
            reply = self.env.inbound(USER_A, first, day_ts(13, 0))
        self.assertIn(str(project), reply["speech"])
        session = reply["session_id"]
        original = self.env.orch.db.list_tasks(session)[0]
        self.assertEqual(original.attempted_actions[0]["result"]["project_path"], str(project))

        self.env.restart()
        self.configure()
        self.configure_project_location()
        with patch.object(self.ego, "_generate_openai", return_value=finish("你刚才那句还没说完。")) as model:
            self.env.inbound(USER_A, "没关系，我只是单纯找一", day_ts(13, 1))
            model.assert_called_once()
        prompts = [
            "所以说你有没有成功找到你自己的？",
            "你应该是在g盘的本我自我超我里面",
            "也许在f盘",
            "反正肯定叫本我自我超我这个名字，你去找一找吧，具体哪个盘你自己翻一下",
        ]
        with patch.object(self.ego, "_generate_openai", side_effect=AssertionError("no broad scan or model required")):
            for i, text in enumerate(prompts, 2):
                reply = self.env.inbound(USER_A, text, day_ts(13, i))
                self.assertIn(str(project), reply["speech"])
                self.assertIn("run_live_qq.py", reply["speech"])
                self.assertIn("orchestrator.py", reply["speech"])
        persisted = self.env.orch.db.get_task(original.task_id)
        self.assertEqual(persisted.status, "completed")
        self.assertEqual(len(persisted.attempted_actions), 5)
        self.assertEqual({a["tool"] for a in persisted.attempted_actions}, {"terminal_project"})
        self.assertEqual(len({a["action_id"] for a in persisted.attempted_actions}), 5)
        self.assertEqual(len(self.env.device_sends("reply")), 5)  # One public reply per post-restart message.

    def test_project_check_does_not_swallow_identity_chat_or_arbitrary_search(self):
        self.configure_project_location()
        with patch.object(self.ego, "_generate_openai", return_value=finish("走普通对话。")) as model:
            for i, phrase in enumerate(("也许在f盘", "你能找到你自己的意识吗？",
                                        "找一找 F 盘的 backup 文件夹", "你在F盘找照片")):
                reply = self.env.inbound(USER_A, phrase, day_ts(13, i))
                self.assertEqual(reply["speech"], "走普通对话。")
        self.assertEqual(model.call_count, 4)

    @unittest.skipUnless(sys.platform == "win32", "uses actual Windows PowerShell")
    def test_retry_retains_verified_project_and_does_not_replay_shell_or_publish_raw_output(self):
        project = self.configure_project_location()
        with patch.object(self.ego, "_generate_openai", side_effect=[
            call_tool("terminal_project"),
            call_tool("terminal_shell", command="Write-Output 'RAW_UNRELATED_DIRECTORY_DUMP'"),
            TimeoutError(), TimeoutError(), TimeoutError(),
        ]), patch("psyche.ego_agent.time.sleep"):
            result = self.env.inbound(USER_A, "定位你的项目，然后实际检查另一个事项。", day_ts(13, 0))
        self.assertIn(str(project), result["speech"])
        self.assertNotIn("RAW_UNRELATED_DIRECTORY_DUMP", result["speech"])
        previous = self.env.orch.db.list_tasks(result["session_id"])[0]
        self.assertEqual(previous.status, "blocked")
        self.assertEqual(previous.blocked_reason, "model_unavailable")

        def model(context, _):
            self.assertIn("定位你的项目，然后实际检查另一个事项", context)
            self.assertIn("project_path", context)
            return finish("我保留了已核实的路径。")

        with patch.object(self.ego, "_generate_openai", side_effect=model):
            self.env.inbound(USER_A, "你再去试试", day_ts(13, 1))
        updated = self.env.orch.db.list_tasks(result["session_id"])[0]
        self.assertEqual(updated.task_id, previous.task_id)
        self.assertEqual(updated.attempted_actions, previous.attempted_actions)
        self.assertEqual(updated.status, "completed")

    def test_last_tool_slot_still_allows_one_private_finalization_pass(self):
        def model(context, _):
            self.assertEqual(self.env.device_sends("reply"), [])
            i = model_mock.call_count
            if i <= 5:
                return call_tool("terminal_write", path=f"part-{i}.txt", content=f"内容 {i}")
            self.assertIn("已达到本轮工具调用上限", context)
            self.assertIn("part-5.txt", context)
            return finish("五份文件均已写入。")

        with patch.object(self.ego, "_generate_openai", side_effect=model) as model_mock:
            result = self.env.inbound(USER_A, "请写五份工作区文件，然后再答复。", day_ts(13, 0))
        self.assertEqual(model_mock.call_count, 6)
        self.assertEqual(len(list(self.terminal.root.glob("part-*.txt"))), 5)
        self.assertEqual([r["content"] for r in self.env.device_sends("reply")], [result["speech"]])
        self.assertEqual(result["speech"], "五份文件均已写入。")

    def test_provider_failure_keeps_verified_successes_but_not_progress(self):
        with patch.object(self.ego, "_generate_openai", side_effect=[
            call_tool("terminal_write", path="first.txt", content="甲"),
            call_tool("terminal_write", path="second.txt", content="乙"),
            TimeoutError(), TimeoutError(), TimeoutError(),
        ]), patch("psyche.ego_agent.time.sleep"):
            result = self.env.inbound(USER_A, "做完再给我结论。", day_ts(13, 0))
        self.assertIn("没能完成所有事项", result["speech"])
        self.assertIn("first.txt", result["speech"])
        self.assertIn("second.txt", result["speech"])
        self.assertEqual(len(self.env.device_sends("reply")), 1)

    def _old_exchange(self):
        question = "你懂爱吗，你具有爱这个能力吗"
        reply = "当时我的回答是：我会在意你的感受，但不能确定这种在意是否就是爱。"
        proposal = {"quote": question, "summary": "对方问我是否懂爱", "concepts": ["爱"],
                    "links": [{"from": "爱", "type": "related", "to": "情感能力"}]}
        with patch.object(self.ego, "_generate_openai", return_value=finish(reply, episode_memory=proposal)):
            self.env.inbound(USER_A, question, day_ts(11, 1))
        return question, reply

    def test_actual_test_message_returns_disk_and_both_sides_of_old_conversation(self):
        old_question, old_reply = self._old_exchange()
        root = self.root / "project-volume-fixture"
        root.mkdir()
        (root / "真实目录").mkdir()
        (root / "真实目录" / "不递归.txt").touch()
        self.terminal.volumes = {"project": root}
        request = ("刚才我对你进行了修复，你现在要做两件事，第一件事是检查一下在这这个硬盘里它的存储空间如何"
                   "根不录下有什么东西，接下来呢你要详细我们之前聊过的问题，比如说还记不记得我们之前聊过的情感能力")
        with patch.object(self.ego, "_generate_openai", side_effect=AssertionError("no model needed")) as model:
            first = self.env.inbound(USER_A, request, day_ts(12, 1))
            retry = self.env.inbound(USER_A, "如上", day_ts(12, 2))
        model.assert_not_called()
        for output in (first, retry):
            self.assertIn("总容量", output["speech"])
            self.assertIn("真实目录", output["speech"])
            self.assertNotIn("不递归.txt", output["speech"])
            self.assertIn(old_question, output["speech"])
            self.assertIn(old_reply, output["speech"])
        with self.env.orch.db._get_connection() as db:
            actions = db.execute("SELECT tool_name,status FROM actions").fetchall()
        self.assertEqual([tuple(row) for row in actions], [("terminal_volume", "success")] * 2)

    @unittest.skipUnless(sys.platform == "win32", "uses actual Windows PowerShell")
    def test_repeated_list_keeps_verified_workspace_and_recalled_reply(self):
        _, old_reply = self._old_exchange()
        with patch.object(self.ego, "_generate_openai", side_effect=[
            call_tool("terminal_run", program={"powershell": ["list"]}, operation="list"),
            call_tool("terminal_run", program="powershell", operation="list", path="."),
        ]) as model:
            result = self.env.inbound(USER_A, "请用终端列工作区，再说还记得我们之前聊过的情感能力吗", day_ts(13, 0))
        self.assertEqual(model.call_count, 2)
        self.assertIn("工作区当前为空", result["speech"])
        self.assertIn(old_reply, result["speech"])
        self.assertNotIn("状态: failed", result["speech"])
        with self.env.orch.db._get_connection() as db:
            actions = db.execute("SELECT status,params_json FROM actions").fetchall()
        self.assertEqual(len(actions), 1)
        self.assertEqual(actions[0]["status"], "success")
        self.assertEqual(json.loads(actions[0]["params_json"])["program"], "powershell")
