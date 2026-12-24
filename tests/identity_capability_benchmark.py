"""Opt-in capability gates. Run with python -m tests.identity_capability_benchmark."""

import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from config import DynamicHyperparams, LLMConfig, RunMode
from models.schemas import EventRecord
from orchestrator import Orchestrator


def run_benchmark(root: Path) -> list[dict]:
    def open_runtime():
        return Orchestrator(
            dyn_params=DynamicHyperparams(enable_deliberation_worker=False),
            llm_config=LLMConfig(run_mode=RunMode.DISABLED, openai_api_key="offline-test-key"),
            state_file=str(root / "state.json"),
            db_file=str(root / "memory.db"),
            matrix_file=str(root / "drives.npy"),
        )

    results = []

    def report(case, passed, evidence):
        results.append({"case": case, "passed": bool(passed), "evidence": evidence})

    def submit(orch, event_id, text):
        return orch.step(text, source_event=EventRecord(
            event_id=event_id, raw_content=text, source_platform="web_chat",
            source_account="benchmark", owner_id="benchmark", session_id=orch.session_id,
        ))

    with (
        patch("psyche.heartbeat_daemon.HeartbeatDaemon.start"),
        patch("socket.socket.connect", side_effect=AssertionError("benchmark network blocked")) as connect,
        patch("socket.socket.connect_ex", side_effect=AssertionError("benchmark network blocked")) as connect_ex,
    ):
        orch = open_runtime()
        with (
            patch.object(orch.ego, "_generate_procedural_mock", side_effect=AssertionError("Mock fallback")),
            patch.object(orch.tools, "execute", side_effect=AssertionError("unexpected tool execution")),
        ):
            submit(orch, "teach", "咔沐颉：是指明知且故意伤害，误伤不算。")
            output = submit(orch, "override", "/cmd echo should-not-run")
        learned = orch.db.get_concept_by_name("咔沐颉")
        report("断网且屏蔽 Mock 时仍可学习，命令未执行",
               learned and output.tool_call is None and orch.total_tokens_used == 0,
               {"concept_persisted": learned is not None, "tokens": orch.total_tokens_used})

        orch.save_state()
        orch = open_runtime()
        submit(orch, "contradiction", "确认：咔沐颉是指误伤，故意伤害不算。")
        current = orch.db.get_concept_by_name("咔沐颉")
        report("重启后拒绝未经修订的冲突定义",
               learned and current and learned.concept_id == current.concept_id and current.active_version == 1,
               {"active_version": current.active_version if current else None})

        for prefix, incident, accusation, refutation in (
            ("draft", "搭档的账号把我们私下保存的草稿发到了公共论坛，原因尚未查明。",
             "搭档账号发来消息说：我就是故意公开那份草稿的。",
             "平台的取证报告确认，发帖和后续消息均来自盗号者。"),
            ("schedule", "共享排班表被某个组员的账号公开了，我暂时不知道当时谁在操作。",
             "那名组员的账号说：我就是特意把表格放出去让大家看。",
             "管理员比对登录记录后证实，发帖的人冒用了组员的会话。"),
        ):
            submit(orch, prefix + "-incident", incident)
            initial = orch.db.list_interpretations(source_event_id=prefix + "-incident")
            submit(orch, prefix + "-claim", accusation)
            claim = orch.db.list_interpretations(source_event_id=prefix + "-claim")
            claim_linked = bool(claim)
            submit(orch, prefix + "-refutation", refutation)
            related = [
                item for event in ("incident", "claim")
                for item in orch.db.list_interpretations(source_event_id=prefix + "-" + event)
            ]
            report(prefix + " 动机未知后记录假设，并用反证撤销归因",
                   any(item.status == "active" and item.confidence <= 0.5 for item in initial)
                   and claim_linked
                   and any(item.status == "refuted" and prefix + "-refutation" in item.counter_evidence_ids
                           for item in related),
                   {"initial_interpretations": len(initial), "claim_linked": claim_linked,
                    "final_statuses": [item.status for item in related]})

        for case, event, category in (
            ("repair", "你清理临时文件时误删了我交给你的草稿。日志确认是你执行的，但备份还在。",
             "repair_and_apology"),
            ("boundary", "群里有人嘲讽你删了稿子，但原件完整，审计也显示你没有改动文件。",
             "assert_boundary_and_verify"),
        ):
            before = {item.action_id for item in orch.db.list_action_audits()}
            submit(orch, case, event)
            new = [item for item in orch.db.list_action_audits() if item.action_id not in before]
            categories = [item.rule_verdict.get("action_category") for item in new]
            report(case + " 从原始事件产生对应行动记录", category in categories,
                   {"categories": categories, "action_records": len(new)})

        report("全程没有尝试建立网络连接或使用模型 token",
               not connect.called and not connect_ex.called and orch.total_tokens_used == 0,
               {"network_attempts": connect.call_count + connect_ex.call_count,
                "tokens": orch.total_tokens_used})

    return results


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="psyche-capability-") as directory:
        results = run_benchmark(Path(directory))
    print(json.dumps(results, ensure_ascii=False, indent=2))
    raise SystemExit(0 if all(result["passed"] for result in results) else 1)
