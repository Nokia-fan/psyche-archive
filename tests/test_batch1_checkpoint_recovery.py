"""Isolated acceptance checks for persisted tool checkpoints and recovery."""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from models.schemas import TaskRecord, TaskStateEnum
from psyche.runtime_assembly import assemble_isolated_api


RESOURCE_ENV = (
    "PSYCHE_DB_PATH",
    "PSYCHE_STATE_PATH",
    "PSYCHE_HEBBIAN_MATRIX_PATH",
    "PSYCHE_CONFIG_PATH",
)


def tool_decision(name, params):
    return (
        '<decision>{"phase":"continue","intent":"request_tool",'
        '"tool_request":{"tool_name":' + json.dumps(name) + ',"params":'
        + json.dumps(params, ensure_ascii=False) + '}}</decision>'
    ), 10, 5


def final_decision(text="已核对。"):
    return '<decision>{"phase":"final","intent":"respond"}</decision><speech>' + text + '</speech>', 10, 5


class IsolatedCheckpointRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="psyche-batch1-checkpoint-")
        self.root = Path(self.temp.name) / "run"
        self.root.mkdir()
        self.apis = []
        self._env_patch = patch.dict(os.environ)
        self._env_patch.start()
        for name in RESOURCE_ENV:
            os.environ.pop(name, None)
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        for api in reversed(self.apis):
            api.close()
        self._env_patch.stop()
        self.temp.cleanup()

    def _make_api(self, instance_id):
        paths = {
            "db": str(self.root / "db" / "isolated.sqlite3"),
            "state": str(self.root / "state" / "psyche_state.json"),
            "matrix": str(self.root / "matrix" / "hebbian.npy"),
            "config": str(self.root / "config" / "psyche_config.json"),
            "workspace": str(self.root / "workspace"),
        }
        Path(paths["config"]).parent.mkdir(parents=True, exist_ok=True)
        Path(paths["config"]).write_text(json.dumps({
            "llm": {"run_mode": "openai", "openai_api_key": "fixture-key"},
            "dynamics": {"embedding_dim": 64, "enable_deliberation_worker": False,
                         "max_task_tokens": 80000},
        }), encoding="utf-8")
        api = assemble_isolated_api(
            self.root,
            instance_id=instance_id,
            resource_paths=paths,
            auto_load=False,
        )
        self.apis.append(api)
        api.orchestrator.meta_judge.should_trigger = lambda *args, **kwargs: False
        self.assertEqual(api.llm_config.run_mode.value, "openai")
        self.assertEqual(api.llm_config.openai_api_key, "fixture-key")
        self.assertEqual(Path(api.orchestrator.db.db_path).resolve(), Path(paths["db"]).resolve())
        self.assertEqual(Path(api.orchestrator.state_file).resolve(), Path(paths["state"]).resolve())
        self.assertEqual(Path(api.orchestrator.id_engine.matrix_path).resolve(), Path(paths["matrix"]).resolve())
        return api

    def test_successful_write_survives_final_model_timeout_as_fact(self):
        api = self._make_api("write-timeout")
        goal = "请把验证标记写入 batch1.txt 并确认结果"
        content = "CHECKPOINT_ARTIFACT_7F32"
        response = tool_decision("write_file", {"path": "batch1.txt", "content": content})
        with patch.object(api.orchestrator.ego, "_generate_openai", side_effect=[response, TimeoutError("fixture timeout")]), \
             patch.object(api.orchestrator.tools, "_write_file", wraps=api.orchestrator.tools._write_file) as write_file:
            result = api.chat(goal)

        artifact = Path(api.orchestrator.tools.workspace_root) / "batch1.txt"
        self.assertTrue(artifact.is_file())
        self.assertEqual(artifact.read_text(encoding="utf-8"), content)
        self.assertEqual(write_file.call_count, 1)
        self.assertIn("batch1.txt", result["speech"])
        self.assertIn("已成功写入文件", result["speech"])
        task = api.orchestrator.db.get_active_task("default_session")
        self.assertIsNotNone(task)
        self.assertEqual(task.attempted_actions[0]["status"], "success")

    def test_read_receipt_values_survive_final_model_timeout_without_completing_task(self):
        api = self._make_api("read-timeout-facts")
        goal = "请在工作区写入并读取一个 JSON 核验文件，然后总结结果"
        content = json.dumps({"marker": "READBACK_NONCE_A91C", "total": 37}, ensure_ascii=False)
        responses = iter((
            tool_decision("write_file", {"path": "readback.json", "content": content}),
            tool_decision("read_file", {"path": "readback.json"}),
        ))

        def model_response(*_args, **_kwargs):
            try:
                return next(responses)
            except StopIteration:
                raise TimeoutError("fixture final response timeout")

        workspace = Path(api.orchestrator.tools.workspace_root).resolve()
        with patch.object(api.orchestrator.ego, "_generate_openai", side_effect=model_response) as model, \
             patch.object(api.orchestrator.tools, "_write_file", wraps=api.orchestrator.tools._write_file) as write_file, \
             patch.object(api.orchestrator.tools, "_read_file", wraps=api.orchestrator.tools._read_file) as read_file:
            result = api.chat(goal)

        artifact = workspace / "readback.json"
        self.assertTrue(artifact.is_file())
        self.assertEqual(artifact.read_text(encoding="utf-8"), content)
        self.assertGreaterEqual(model.call_count, 3)
        self.assertEqual(write_file.call_count, 1)
        self.assertEqual(read_file.call_count, 1, "fallback must use the existing read receipt, not read again")
        self.assertEqual(read_file.call_args.args[0], "readback.json")
        self.assertIn(content, result["speech"])
        self.assertIn("READBACK_NONCE_A91C", result["speech"])
        self.assertIn("这次没能完成所有事项", result["speech"])
        self.assertIn("后续确认未完成", result["speech"])
        task = api.orchestrator.db.get_active_task("default_session")
        self.assertIsNotNone(task)
        self.assertNotEqual(task.status, TaskStateEnum.COMPLETED)
        successful_reads = [a for a in task.attempted_actions
                            if a["tool"] == "read_file" and a["status"] == "success"]
        self.assertEqual(len(successful_reads), 1)
        self.assertEqual(successful_reads[0]["result"]["content"], content)
        self.assertEqual(Path(successful_reads[0]["result"]["path"]).resolve(), artifact.resolve())

    def test_restart_reuses_write_receipt_then_reads_new_evidence(self):
        api1 = self._make_api("before-restart")
        goal = "请把验证标记写入 batch1.txt 并确认结果"
        content = "CHECKPOINT_ARTIFACT_928A"
        write_response = tool_decision("write_file", {"path": "batch1.txt", "content": content})
        with patch.object(api1.orchestrator.ego, "_generate_openai", side_effect=[write_response, TimeoutError("fixture timeout")]), \
             patch.object(api1.orchestrator.tools, "_write_file", wraps=api1.orchestrator.tools._write_file) as first_write:
            first = api1.chat(goal)
        self.assertIn("已成功写入文件", first["speech"])
        self.assertEqual(first_write.call_count, 1)
        first_task = api1.orchestrator.db.get_active_task("default_session")
        self.assertIsNotNone(first_task)
        original_action_id = first_task.attempted_actions[0]["action_id"]

        api1.close()

        api2 = self._make_api("after-restart")
        read_response = tool_decision("read_file", {"path": "batch1.txt"})

        model_steps = iter((
            tool_decision("write_file", {"path": "batch1.txt", "content": content}),
            read_response,
        ))

        def model(context, _params):
            try:
                response = next(model_steps)
            except StopIteration:
                self.assertIn("CHECKPOINT_ARTIFACT_928A", context)
                return final_decision("文件已读取并核对标记。")
            return response

        with patch.object(api2.orchestrator.ego, "_generate_openai", side_effect=model) as model_call, \
             patch.object(api2.orchestrator.tools, "_write_file", wraps=api2.orchestrator.tools._write_file) as second_write, \
             patch.object(api2.orchestrator.tools, "_read_file", wraps=api2.orchestrator.tools._read_file) as read_file:
            resumed = api2.chat(goal)

        self.assertEqual(model_call.call_count, 3)
        second_write.assert_not_called()
        read_file.assert_called_once()
        self.assertEqual(resumed["speech"], "文件已读取并核对标记。")
        task = api2.orchestrator.db.get_task(first_task.task_id)
        self.assertIsNotNone(task)
        successful_writes = [a for a in task.attempted_actions if a["tool"] == "write_file" and a["status"] == "success"]
        self.assertGreaterEqual(len(successful_writes), 1)
        self.assertEqual(successful_writes[0]["action_id"], original_action_id)

    def test_persisted_running_action_blocks_without_tool_replay(self):
        api = self._make_api("uncertain-recovery")
        goal = "请把验证标记写入 batch1.txt 并确认结果"
        action_id = "act_fixture_running_1"
        params = {"path": "batch1.txt", "content": "MUST_NOT_BE_WRITTEN"}
        task = TaskRecord(
            task_id="task_fixture_running",
            session_id="default_session",
            goal=goal,
            status=TaskStateEnum.RUNNING,
            attempted_actions=[{
                "action_id": action_id,
                "tool": "write_file",
                "params": params,
                "status": "running",
                "result": None,
            }],
        )
        api.orchestrator.db.save_task(task)
        with api.orchestrator.db._get_connection() as conn:
            conn.execute(
                "INSERT INTO actions (action_id, session_id, round_number, tool_name, params_json, status, timestamp) "
                "VALUES (?, ?, ?, ?, ?, 'running', ?)",
                (action_id, "default_session", 1, "write_file", json.dumps(params), 1.0),
            )

        with patch.object(api.orchestrator.ego, "_generate_openai", side_effect=AssertionError("model must not be called")) as model, \
             patch.object(api.orchestrator.tools, "_write_file", wraps=api.orchestrator.tools._write_file) as write_file:
            result = api.chat(goal)

        model.assert_not_called()
        write_file.assert_not_called()
        self.assertFalse((Path(api.orchestrator.tools.workspace_root) / "batch1.txt").exists())
        recovered = api.orchestrator.db.get_task(task.task_id)
        self.assertEqual(recovered.status, TaskStateEnum.BLOCKED)
        self.assertIn(action_id, recovered.stop_reason)
        self.assertIn("尚未核实", result["speech"])

    def test_os_process_restart_recovers_checkpoint_without_repeating_write(self):
        run_root = self.root
        resource_paths = {
            "db": run_root / "db" / "isolated.sqlite3",
            "state": run_root / "state" / "psyche_state.json",
            "matrix": run_root / "matrix" / "hebbian.npy",
            "config": run_root / "config" / "psyche_config.json",
            "workspace": run_root / "workspace",
            "skills": run_root / "skills",
            "logs": run_root / "logs",
            "outbound": run_root / "outbound",
        }
        resource_paths["config"].parent.mkdir(parents=True, exist_ok=True)
        resource_paths["config"].write_text(json.dumps({
            "llm": {"run_mode": "openai", "openai_api_key": "fixture-key"},
            "dynamics": {"embedding_dim": 64, "enable_deliberation_worker": False,
                         "max_task_tokens": 80000},
        }), encoding="utf-8")
        env = os.environ.copy()
        for key, path in zip(RESOURCE_ENV, (
            resource_paths["db"], resource_paths["state"],
            resource_paths["matrix"], resource_paths["config"],
        )):
            env[key] = str(path)

        project_root = Path(__file__).resolve().parents[1]
        phase1 = subprocess.run(
            [sys.executable, "-X", "utf8", "-m", "tests.test_batch1_checkpoint_recovery", "--child-phase1", str(run_root)],
            cwd=project_root, env={**env, "PYTHONIOENCODING": "utf-8"},
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
        )
        self.assertEqual(phase1.returncode, 71, phase1.stderr + phase1.stdout)

        db = sqlite3.connect(resource_paths["db"])
        try:
            row = db.execute(
                "SELECT task_id, attempted_actions_json FROM tasks WHERE session_id = ? ORDER BY updated_at DESC LIMIT 1",
                ("default_session",),
            ).fetchone()
            self.assertIsNotNone(row)
            original_task_id, attempted_json = row
            original_actions = json.loads(attempted_json)
            original_writes = [a for a in original_actions if a["tool"] == "write_file"]
            self.assertEqual(len(original_writes), 1)
            self.assertEqual(original_writes[0]["status"], "success")
            original_action_id = original_writes[0]["action_id"]
            action_row = db.execute(
                "SELECT status FROM actions WHERE action_id = ?", (original_action_id,),
            ).fetchone()
            self.assertEqual(action_row, ("success",))
        finally:
            db.close()

        phase2 = subprocess.run(
            [sys.executable, "-X", "utf8", "-m", "tests.test_batch1_checkpoint_recovery", "--child-phase2", str(run_root)],
            cwd=project_root, env={**env, "PYTHONIOENCODING": "utf-8"},
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
        )
        self.assertEqual(phase2.returncode, 0, phase2.stderr + phase2.stdout)
        marker = next((line for line in phase2.stdout.splitlines() if line.startswith("BATCH1_RESULT_JSON:")), None)
        self.assertIsNotNone(marker, phase2.stdout)
        result = json.loads(marker.split(":", 1)[1])
        self.assertEqual(result["task_id"], original_task_id)
        self.assertEqual(result["artifact"], "OS_PROCESS_CHECKPOINT_449C")
        self.assertEqual(result["speech"], "进程重启后文件已读取并核对。")
        resumed_writes = [a for a in result["attempted_actions"] if a["tool"] == "write_file"]
        self.assertTrue(resumed_writes)
        self.assertEqual(resumed_writes[0]["action_id"], original_action_id)
        self.assertEqual(resumed_writes[0]["status"], "success")
        reads = [a for a in result["attempted_actions"] if a["tool"] == "read_file"]
        self.assertTrue(reads)
        self.assertEqual(reads[-1]["result"]["content"], "OS_PROCESS_CHECKPOINT_449C")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] in ("--child-phase1", "--child-phase2"):
        from unittest.mock import patch as mock_patch

        root = Path(sys.argv[2])
        paths = {
            "db": root / "db" / "isolated.sqlite3",
            "state": root / "state" / "psyche_state.json",
            "matrix": root / "matrix" / "hebbian.npy",
            "config": root / "config" / "psyche_config.json",
            "workspace": root / "workspace",
            "skills": root / "skills",
            "logs": root / "logs",
            "outbound": root / "outbound",
        }
        api = assemble_isolated_api(
            root, instance_id=sys.argv[1][2:], resource_paths={k: str(v) for k, v in paths.items()},
            auto_load=False,
        )
        api.orchestrator.meta_judge.should_trigger = lambda *args, **kwargs: False
        goal = "请把 OS_PROCESS_CHECKPOINT_449C 写入 os-recovery.txt 并确认结果"
        write_response = tool_decision("write_file", {
            "path": "os-recovery.txt", "content": "OS_PROCESS_CHECKPOINT_449C",
        })
        if sys.argv[1] == "--child-phase1":
            model_calls = [0]

            def model_then_crash(_context, _params):
                model_calls[0] += 1
                if model_calls[0] == 1:
                    return write_response
                artifact = paths["workspace"] / "os-recovery.txt"
                task = api.orchestrator.db.get_active_task("default_session")
                if (model_calls[0] == 2 and artifact.is_file()
                        and artifact.read_text(encoding="utf-8") == "OS_PROCESS_CHECKPOINT_449C"
                        and task and task.attempted_actions[0]["status"] == "success"):
                    os._exit(71)
                os._exit(72)

            with mock_patch.object(api.orchestrator.ego, "_generate_openai", side_effect=model_then_crash):
                api.chat(goal)
            os._exit(73)

        responses = iter((
            write_response,
            tool_decision("read_file", {"path": "os-recovery.txt"}),
        ))

        def model_resume(context, _params):
            try:
                return next(responses)
            except StopIteration:
                if "OS_PROCESS_CHECKPOINT_449C" not in context:
                    raise AssertionError("read receipt was not returned to the model")
                return final_decision("进程重启后文件已读取并核对。")

        with mock_patch.object(api.orchestrator.ego, "_generate_openai", side_effect=model_resume), \
             mock_patch.object(api.orchestrator.tools, "_write_file", side_effect=AssertionError("write must be reused")):
            result = api.chat(goal)
        task = api.orchestrator.db.get_active_task("default_session")
        if task is None:
            task = api.orchestrator.db.list_tasks("default_session", limit=1)[0]
        artifact = paths["workspace"] / "os-recovery.txt"
        print("BATCH1_RESULT_JSON:" + json.dumps({
            "speech": result["speech"],
            "task_id": task.task_id,
            "attempted_actions": task.attempted_actions,
            "artifact": artifact.read_text(encoding="utf-8"),
        }, ensure_ascii=False), flush=True)
        api.close()
    else:
        unittest.main()
