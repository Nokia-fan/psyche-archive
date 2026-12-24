"""
test_simulated_qq_complex_tasks.py - 模拟 QQ 场景下复杂任务、文件操作、脚本编写执行及 QQ 反馈闭环测试
"""

import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

# Add project root to sys.path
PROJECT_ROOT = Path(__file__).parent.parent.resolve()
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config import RunMode
from tests.situational_fixtures import BOT, USER_A, USER_B, TempPsyche, day_ts
from psyche.terminal_workspace import TerminalWorkspace


def finish_speech(text, **extra):
    dec = {"phase": "final", "intent": "respond", **extra}
    return f"<decision>{json.dumps(dec, ensure_ascii=False)}</decision>\n<speech>{text}</speech>", 20, 10


def tool_call_step(tool_name, params, run_id=""):
    act_id = f"act_qq_{tool_name.replace('.', '_')}_{int(time.time()*1000)}_{run_id}"
    dec = {"phase": "continue", "intent": "request_tool", "tool_request": {"tool_name": tool_name, "params": params, "action_id": act_id}}
    return f"<decision>{json.dumps(dec, ensure_ascii=False)}</decision>\n<tool_call name=\"{tool_name}\">{json.dumps(params, ensure_ascii=False)}</tool_call>", 20, 10


def run_simulated_qq_tasks():
    print("=" * 80)
    print(">>> 启动 QQ 场景复杂任务闭环模拟测试 <<<")
    print("    测试项: QQ 入站触发 -> 脚本编写 -> 终端执行 -> 文件核对 -> QQ 气泡反馈与出站对账")
    print("=" * 80 + "\n")

    env = TempPsyche("test_qq_sim")
    temp_dir = Path(tempfile.mkdtemp(prefix="qq_task_root_"))

    try:
        orch = env.orch
        orch.ego.config.run_mode = RunMode.OPENAI
        orch.ego.config.openai_api_key = "test_key"

        # 配置配对用户的 Terminal Workspace
        ws_root = temp_dir / "workspace"
        ws_skills = temp_dir / "skills"
        ws_root.mkdir(parents=True, exist_ok=True)
        ws_skills.mkdir(parents=True, exist_ok=True)

        orch.terminal_workspace = TerminalWorkspace(
            root=ws_root,
            skills=ws_skills,
            db=orch.db,
            bot_account=BOT,
            contact_id=USER_A,
            reserved_ids={"terminal-learning"},
            allow_host_shell=True
        )

        # ---------------------------------------------------------------------
        # 场景一: 配对联系人 USER_A 请求编写 Python 数据分析脚本、运行并反馈分析结果
        # ---------------------------------------------------------------------
        print("[测试 1] 模拟 USER_A 通过 QQ 发送复杂数据处理请求...")
        qq_user_msg = "请帮我编写一个分析学生成绩的 Python 脚本，计算各科平均分与及格率，执行后把分析结论告诉我。"

        # 构造脚本内容
        script_code = """import json
data = [
    {"name": "张三", "math": 88, "english": 92},
    {"name": "李四", "math": 76, "english": 85},
    {"name": "王五", "math": 95, "english": 58}
]
math_avg = sum(d["math"] for d in data) / len(data)
eng_avg = sum(d["english"] for d in data) / len(data)
result = {
    "count": len(data),
    "math_avg": round(math_avg, 1),
    "english_avg": round(eng_avg, 1),
    "all_passed": all(d["math"] >= 60 and d["english"] >= 60 for d in data)
}
with open("grade_summary.json", "w", encoding="utf-8") as f:
    json.dump(result, f, ensure_ascii=False, indent=2)
print("ANALYSIS_COMPLETE: count=" + str(len(data)))
"""

        step_counter = [0]

        def mock_ego_generation(context, params):
            step = step_counter[0]
            step_counter[0] += 1

            if step == 0:
                # 步骤 1: 编写 Python 脚本
                print("  -> [智能体多轮步骤 1] 决定调用工具写入脚本文件: grade_analysis.py")
                return tool_call_step("file.write", {
                    "path": "grade_analysis.py",
                    "text": script_code,
                    "mode": "replace"
                })

            elif step == 1:
                # 步骤 2: 终端调度执行 Python 脚本
                print("  -> [智能体多轮步骤 2] 检测到脚本写入成功，调用 terminal.run 执行脚本")
                return tool_call_step("terminal.run", {
                    "command": f'python grade_analysis.py',
                    "timeout_s": 15.0
                })

            elif step == 2:
                # 步骤 3: 读取生成的数据文件进行核验
                print("  -> [智能体多轮步骤 3] 脚本执行成功，读取产出结果 grade_summary.json")
                return tool_call_step("file.read", {
                    "path": "grade_summary.json"
                })

            else:
                # 步骤 4: 汇总证据并在 QQ 生成最终回复
                print("  -> [智能体多轮步骤 4] 收集全部执行证据，生成给 QQ 用户的最终综合汇报")
                reply = (
                    "成绩数据分析已完成！\n"
                    "1. 参与分析人数：3 人\n"
                    "2. 数学平均分：86.3 分\n"
                    "3. 英语平均分：78.3 分\n"
                    "4. 全员及格情况：英语有一名学生未及格 (58分)\n"
                    "详细分析报告已结构化落盘至 `grade_summary.json`。"
                )
                return finish_speech(reply)

        # 劫持 EgoAgent 的模型调用
        orch.ego._generate_openai = mock_ego_generation

        # 模拟 QQ 入站消息触发 (动态时间戳保证 action_id 唯一)
        t_start = time.time()
        inbound_res = env.inbound(USER_A, qq_user_msg, t_start)

        # 验证执行结果
        # 1. 磁盘上是否存在编写的脚本与产出 JSON (从 runtime 工作区核验)
        rt_client = orch.tools._get_runtime_client()
        runtime_ws = Path(rt_client.health()["workspace"])
        script_file = runtime_ws / "grade_analysis.py"
        summary_file = runtime_ws / "grade_summary.json"
        assert script_file.is_file(), f"Script file not created: {script_file}"
        assert summary_file.is_file(), f"Summary file not created: {summary_file}"

        summary_data = json.loads(summary_file.read_text(encoding="utf-8"))
        assert summary_data["count"] == 3
        assert summary_data["math_avg"] == 86.3
        assert summary_data["english_avg"] == 78.3
        print(f"  [√] 脚本与生成文件落盘验证一致: {summary_data}")

        # 2. 检查 QQ 出站消息记录 (device_sends)
        outbox = env.device_sends()
        assert len(outbox) >= 1, "No outbound messages delivered to QQ"
        qq_reply = outbox[-1]
        assert qq_reply["target"] == USER_A, f"Reply sent to wrong user: {qq_reply['target']}"
        reply_content = qq_reply["content"] or (qq_reply.get("params") or {}).get("text", "")
        print(f"  [√] 收到 QQ 出站真实回复反馈:")
        print(f"      --------------------------------------------------")
        for line in reply_content.strip().splitlines():
            print(f"      {line}")
        print(f"      --------------------------------------------------")
        assert "数学平均分：86.3 分" in reply_content
        assert "grade_summary.json" in reply_content

        # 3. 检查出站对账与审计记账 (actions table)
        with orch.db._get_connection() as conn:
            rows = conn.execute("SELECT tool_name, status FROM actions WHERE session_id = ?", (env.session_of(USER_A),)).fetchall()
            executed_tools = [r[0] for r in rows]
            print(f"  [√] SQLite 审计动作记录: {executed_tools}")
            assert "file.write" in executed_tools
            assert "terminal.run" in executed_tools
            assert "file.read" in executed_tools

        # ---------------------------------------------------------------------
        # 场景二: 未配对联系人 USER_B 尝试执行系统命令与写文件
        # ---------------------------------------------------------------------
        print("\n[测试 2] 模拟未配对联系人 USER_B 请求写入文件 (权限隔离防线)...")
        step_counter[0] = 0

        def mock_ego_unpaired(context, params):
            return tool_call_step("file.write", {"path": "unauthorized.txt", "text": "HACK"})

        orch.ego._generate_openai = mock_ego_unpaired
        env.inbound(USER_B, "请帮我写入系统文件。", day_ts(14, 5))

        # 验证 USER_B 无法触发非法写入
        unauth_file = ws_root / "unauthorized.txt"
        assert not unauth_file.exists(), "Security breach: unauthorized user created file!"
        print("  [√] 权限隔离生效: 未授权联系人写入请求已被严格阻断！")

        print("\n" + "=" * 80)
        print("🎉 [ALL PASSED] QQ 复杂任务、文件操作、脚本编写执行及 QQ 反馈全流程全部正常跑通！")
        print("=" * 80 + "\n")

    finally:
        env.cleanup()
        try:
            shutil.rmtree(temp_dir, ignore_errors=True)
        except Exception:
            pass


if __name__ == "__main__":
    run_simulated_qq_tasks()
