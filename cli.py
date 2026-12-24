#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
cli.py - 精神分析动力学智能体 (Psyche Agent) 统一全功能命令行交互终端

具备与 Web UI (psyche_console.html / server.py) 100% 对齐的功能矩阵:
1. 💬 直接对话交互 (Chat): 意识流闪念(monologue)、言语输出(speech)、思考链路(thinking)、
                         动作/工具调用与回显、尾部脉冲标签(pulse)、实时驱力张力仪表盘、发言人身份切换
2. 📜 认知日志透视 (Logs): 9大分类过滤 (Thought, Action, Drive, Superego, Speech, Task, Rest, System),
                         全文关键词检索、日志清空、日志导出
3. 📇 人格卡工坊 (Personality): 活跃人格查看、存档列表检索、快照保存、存档热重载恢复、JSON卡应用
4. ⚙️ 内核动力学调控 (Dynamics): 五维驱力实时观测与即时覆写、自适应超参动态调整 (lambda/eta/gamma/alpha/theta)
5. ⚖️ 大他者律令库 (Laws): 超我道德律令列表展示、新律令权威度注入、律令废止/删除
6. 🔬 精神调试与破窗 (Debug): 潜意识创伤注入(trauma)、认知熔断器触发(breaker)、时间流逝衰减模拟(sleep)、一键核归零重置(reset)
7. 🧠 模型与 API 配置 (LLM): 运行模式切换 (mock/openai/gemini)、OpenAI/Gemini端点与秘钥管理、模型连通性实测
8. 🎙️ 语音模态配置 (Voice): STT/TTS 接口端点、模型音色、语速语调调谐
9. 💻 系统终端与工具链 (Terminal & Tools): 系统 Shell 命令执行(cmd)、工具链状态自检、工具配置与直接调度(exec)
10. 🏛️ 海马体记忆库 (Memory): 显性/压抑记忆与总电荷统计、多类型记忆追溯(list)、记忆增删查、概念空间与画像
11. 💭 连续沉思工作器 (Deliberation): 沉思状态、轮次统计、待办任务观测、单步沉思Tick推进、工作器开关
12. ⚡ 持续运行内核 (Runtime): 持续执行线程状态(runtime_alive)、活跃休息期检测、心跳单步推进
13. 🌐 主动行动与游荡 (Proactive): 主动任务队列、主动出站消息、主动巡检推进、定时提醒/回访登记
14. 👥 社交关系与多身份 (Contacts): 联系人管理、关系亲和度、社交反馈注入、出站意愿评估
15. 🤝 AGY 人机协同工单 (AGY Hub): 协同任务清单、工单提交与派发、解决方案反哺闭环
16. 🖥️ 具身执行与网络游荡 (Embodied): 具身状态、自主冲浪意愿(I_surf)、网页探索执行

支持双工作模式:
- 远程/联机模式: 通过 HTTP REST API 连接运行中的 server.py (默认检测 http://127.0.0.1:8000)
- 本地/直连模式: 直接在进程内加载 PsycheAgentAPI (本地单机运行与快速排障)
"""

import sys
import os
import io
import time
import json
import argparse
import urllib.request
import urllib.parse
import urllib.error
from typing import Dict, Any, List, Optional, Union

# UTF-8 控制台编码兼容
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
        sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

# ANSI 终端色彩
C_RESET = "\033[0m"
C_BOLD = "\033[1m"
C_DIM = "\033[2m"
C_RED = "\033[91m"
C_GREEN = "\033[92m"
C_YELLOW = "\033[93m"
C_BLUE = "\033[94m"
C_MAGENTA = "\033[95m"
C_CYAN = "\033[96m"
C_WHITE = "\033[97m"

def render_bar(val: float, length: int = 12, color: str = C_CYAN) -> str:
    """渲染带颜色的数值能量条 [■■■■········] 0.35"""
    clamped = max(0.0, min(1.0, float(val)))
    filled = int(round(clamped * length))
    empty = length - filled
    bar_str = "■" * filled + "·" * empty
    return f"{color}[{bar_str}]{C_RESET} {val:.3f}"


class PsycheClientBase:
    """客户端抽象接口基类"""
    def is_connected(self) -> bool: raise NotImplementedError
    def get_state(self) -> Dict[str, Any]: raise NotImplementedError
    def chat(self, text: str, speaker: Optional[str] = None) -> Dict[str, Any]: raise NotImplementedError
    def get_runtime_status(self) -> Dict[str, Any]: raise NotImplementedError
    def get_prompts(self) -> Dict[str, Any]: raise NotImplementedError
    def update_prompts(self, prompt_data: Dict[str, Any]) -> Dict[str, Any]: raise NotImplementedError
    def get_identity(self) -> Dict[str, Any]: raise NotImplementedError
    def list_personality_archives(self) -> List[Dict[str, Any]]: raise NotImplementedError
    def get_personality_archive(self, archive_id: str) -> Dict[str, Any]: raise NotImplementedError
    def save_personality_archive(self, archive_id: str, name: str, description: str = "") -> Dict[str, Any]: raise NotImplementedError
    def restore_personality_archive(self, archive_id: str) -> Dict[str, Any]: raise NotImplementedError
    def update_personality_card(self, card_data: Dict[str, Any]) -> Dict[str, Any]: raise NotImplementedError
    def get_logs(self, since: float = 0.0, limit: int = 50, category: Optional[str] = None) -> List[Dict[str, Any]]: raise NotImplementedError
    def clear_logs(self) -> Dict[str, Any]: raise NotImplementedError
    def get_tools(self) -> Dict[str, Any]: raise NotImplementedError
    def execute_tool(self, tool_name: str, params: Dict[str, Any]) -> Dict[str, Any]: raise NotImplementedError
    def update_tool_config(self, tool_name: str, enabled: bool) -> Dict[str, Any]: raise NotImplementedError
    def execute_cmd(self, cmd: str) -> Dict[str, Any]: raise NotImplementedError
    def update_config(self, cfg_data: Dict[str, Any]) -> Dict[str, Any]: raise NotImplementedError
    def test_llm_connection(self, cfg_data: Dict[str, Any]) -> Dict[str, Any]: raise NotImplementedError
    def override_dynamics(self, overrides: Dict[str, Any]) -> Dict[str, Any]: raise NotImplementedError
    def inject_trauma(self, content: str, charge: float = 0.8) -> Dict[str, Any]: raise NotImplementedError
    def inject_law(self, content: str, weight: float = 1.0, source: str = "CLI") -> Dict[str, Any]: raise NotImplementedError
    def delete_law(self, index: int) -> Dict[str, Any]: raise NotImplementedError
    def trigger_sleep(self, seconds: float = 600.0) -> Dict[str, Any]: raise NotImplementedError
    def trigger_breaker(self) -> Dict[str, Any]: raise NotImplementedError
    def reset_system(self) -> Dict[str, Any]: raise NotImplementedError
    def get_memory_traces(self, limit: int = 50, trace_type: Optional[str] = None) -> List[Dict[str, Any]]: raise NotImplementedError
    def add_memory_trace(self, content: str, trace_type: str = "explicit", emotional_valence: float = 0.0, tags: Optional[List[str]] = None) -> Dict[str, Any]: raise NotImplementedError
    def update_memory_trace(self, trace_id: str, content: str, emotional_valence: Optional[float] = None) -> Dict[str, Any]: raise NotImplementedError
    def delete_memory_trace(self, trace_id: str) -> Dict[str, Any]: raise NotImplementedError
    def get_memory_profile(self) -> Dict[str, Any]: raise NotImplementedError
    def get_deliberation_status(self) -> Dict[str, Any]: raise NotImplementedError
    def get_deliberation_observability(self) -> Dict[str, Any]: raise NotImplementedError
    def tick_deliberation(self) -> Dict[str, Any]: raise NotImplementedError
    def set_deliberation_worker_enabled(self, enabled: bool) -> Dict[str, Any]: raise NotImplementedError
    def poll_heartbeat(self) -> Dict[str, Any]: raise NotImplementedError
    def list_proactive_tasks(self) -> Dict[str, Any]: raise NotImplementedError
    def tick_proactive_tasks(self) -> Dict[str, Any]: raise NotImplementedError
    def schedule_reminder(self, content: str, delay_sec: float) -> Dict[str, Any]: raise NotImplementedError
    def schedule_follow_up(self, target_user: str, topic: str, delay_sec: float) -> Dict[str, Any]: raise NotImplementedError
    def list_contacts(self) -> List[Dict[str, Any]]: raise NotImplementedError
    def get_contact(self, contact_id: str) -> Dict[str, Any]: raise NotImplementedError
    def add_or_update_contact(self, contact_data: Dict[str, Any]) -> Dict[str, Any]: raise NotImplementedError
    def apply_relation_feedback(self, feedback_data: Dict[str, Any]) -> Dict[str, Any]: raise NotImplementedError
    def list_agy_tasks(self) -> List[Dict[str, Any]]: raise NotImplementedError
    def create_agy_task(self, intent: str, description: str, priority: str = "high") -> Dict[str, Any]: raise NotImplementedError
    def resolve_agy_task(self, task_id: str, resolution: str) -> Dict[str, Any]: raise NotImplementedError
    def get_embodied_status(self) -> Dict[str, Any]: raise NotImplementedError
    def run_autonomous_surf(self, url: str) -> Dict[str, Any]: raise NotImplementedError


class HttpPsycheClient(PsycheClientBase):
    """通过 HTTP REST API 适配运行中的 Web UI 服务器 (server.py)"""
    def __init__(self, base_url: str = "http://127.0.0.1:8000"):
        self.base_url = base_url.rstrip("/")

    def _get(self, path: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        url = self.base_url + path
        if params:
            qs = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
            if qs:
                url += "?" + qs
        req = urllib.request.Request(url, headers={"User-Agent": "Psyche-CLI/1.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _post(self, path: str, data: Dict[str, Any]) -> Dict[str, Any]:
        url = self.base_url + path
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=body,
            headers={
                "Content-Type": "application/json; charset=utf-8",
                "User-Agent": "Psyche-CLI/1.0",
                "Origin": self.base_url
            }
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def is_connected(self) -> bool:
        try:
            self._get("/api/state")
            return True
        except Exception:
            return False

    def get_state(self) -> Dict[str, Any]:
        return self._get("/api/state")

    def chat(self, text: str, speaker: Optional[str] = None) -> Dict[str, Any]:
        payload = {"message": text}
        if speaker:
            payload["speaker"] = speaker
        return self._post("/api/chat", payload)

    def get_runtime_status(self) -> Dict[str, Any]:
        return self._get("/api/runtime/status")

    def get_prompts(self) -> Dict[str, Any]:
        return self._get("/api/prompts")

    def update_prompts(self, prompt_data: Dict[str, Any]) -> Dict[str, Any]:
        return self._post("/api/prompts", prompt_data)

    def get_identity(self) -> Dict[str, Any]:
        return self._get("/api/identity")

    def list_personality_archives(self) -> List[Dict[str, Any]]:
        return self._get("/api/personality/archives").get("archives", [])

    def get_personality_archive(self, archive_id: str) -> Dict[str, Any]:
        return self._get("/api/personality/archive", {"id": archive_id})

    def save_personality_archive(self, archive_id: str, name: str, description: str = "") -> Dict[str, Any]:
        return self._post("/api/personality/archives/save", {
            "id": archive_id,
            "name": name,
            "description": description
        })

    def restore_personality_archive(self, archive_id: str) -> Dict[str, Any]:
        return self._post("/api/personality/archives/restore", {"id": archive_id})

    def update_personality_card(self, card_data: Dict[str, Any]) -> Dict[str, Any]:
        return self._post("/api/personality/card", card_data)

    def get_logs(self, since: float = 0.0, limit: int = 50, category: Optional[str] = None) -> List[Dict[str, Any]]:
        res = self._get("/api/logs", {"since": since, "limit": limit, "category": category})
        return res.get("logs", [])

    def clear_logs(self) -> Dict[str, Any]:
        return self._post("/api/logs/clear", {})

    def get_tools(self) -> Dict[str, Any]:
        return self._get("/api/tools")

    def execute_tool(self, tool_name: str, params: Dict[str, Any]) -> Dict[str, Any]:
        return self._post("/api/tools/execute", {"name": tool_name, "tool_name": tool_name, "params": params})

    def update_tool_config(self, tool_name: str, enabled: bool) -> Dict[str, Any]:
        return self._post("/api/tools/config", {"name": tool_name, "enabled": enabled})

    def execute_cmd(self, cmd: str) -> Dict[str, Any]:
        return self._post("/api/cmd", {"cmd": cmd})

    def update_config(self, cfg_data: Dict[str, Any]) -> Dict[str, Any]:
        return self._post("/api/config", cfg_data)

    def test_llm_connection(self, cfg_data: Dict[str, Any]) -> Dict[str, Any]:
        return self._post("/api/config/test_llm", cfg_data)

    def override_dynamics(self, overrides: Dict[str, Any]) -> Dict[str, Any]:
        return self._post("/api/dynamics/override", overrides)

    def inject_trauma(self, content: str, charge: float = 0.8) -> Dict[str, Any]:
        return self._post("/api/debug/inject_trauma", {"trauma_text": content, "charge": charge})

    def inject_law(self, content: str, weight: float = 1.0, source: str = "CLI") -> Dict[str, Any]:
        return self._post("/api/debug/inject_law", {"content": content, "weight": weight, "source": source})

    def delete_law(self, identifier: Union[int, str]) -> Dict[str, Any]:
        target_id = str(identifier)
        if str(identifier).isdigit():
            st = self.get_state()
            laws = st.get("state", {}).get("superego_state", {}).get("laws", [])
            idx = int(identifier) - 1
            if 0 <= idx < len(laws):
                target_id = laws[idx].get("law_id", "")
        return self._post("/api/debug/delete_law", {"law_id": target_id})

    def trigger_sleep(self, seconds: float = 600.0) -> Dict[str, Any]:
        return self._post("/api/debug/sleep", {"seconds": seconds})

    def trigger_breaker(self) -> Dict[str, Any]:
        return self._post("/api/debug/trigger_breaker", {})

    def reset_system(self) -> Dict[str, Any]:
        return self._post("/api/debug/reset", {})

    def get_memory_traces(self, limit: int = 50, trace_type: Optional[str] = None) -> List[Dict[str, Any]]:
        res = self._get("/api/memory/traces", {"limit": limit, "type": trace_type})
        return res.get("traces", [])

    def add_memory_trace(self, content: str, trace_type: str = "explicit", emotional_valence: float = 0.0, tags: Optional[List[str]] = None) -> Dict[str, Any]:
        return self._post("/api/memory/traces", {
            "content": content,
            "type": trace_type,
            "emotional_valence": emotional_valence,
            "tags": tags or []
        })

    def update_memory_trace(self, trace_id: str, content: str, emotional_valence: Optional[float] = None) -> Dict[str, Any]:
        return self._post("/api/memory/traces/update", {
            "trace_id": trace_id,
            "content": content,
            "emotional_valence": emotional_valence
        })

    def delete_memory_trace(self, trace_id: str) -> Dict[str, Any]:
        return self._post("/api/memory/traces/delete", {"trace_id": trace_id})

    def get_memory_profile(self) -> Dict[str, Any]:
        return self._get("/api/memory/profile")

    def get_deliberation_status(self) -> Dict[str, Any]:
        return self._get("/api/deliberation/status")

    def get_deliberation_observability(self) -> Dict[str, Any]:
        return self._get("/api/deliberation/observability")

    def tick_deliberation(self) -> Dict[str, Any]:
        return self._post("/api/deliberation/tick", {})

    def set_deliberation_worker_enabled(self, enabled: bool) -> Dict[str, Any]:
        return self._post("/api/deliberation/worker/enable", {"enabled": enabled})

    def poll_heartbeat(self) -> Dict[str, Any]:
        return self._get("/api/heartbeat/poll")

    def list_proactive_tasks(self) -> Dict[str, Any]:
        return self._get("/api/proactive/tasks")

    def tick_proactive_tasks(self) -> Dict[str, Any]:
        return self._post("/api/proactive/tick", {})

    def schedule_reminder(self, content: str, delay_sec: float) -> Dict[str, Any]:
        return self._post("/api/proactive/reminder", {"content": content, "delay_sec": delay_sec})

    def schedule_follow_up(self, target_user: str, topic: str, delay_sec: float) -> Dict[str, Any]:
        return self._post("/api/proactive/follow_up", {"target_user": target_user, "topic": topic, "delay_sec": delay_sec})

    def list_contacts(self) -> List[Dict[str, Any]]:
        return self._get("/api/relation/contacts").get("contacts", [])

    def get_contact(self, contact_id: str) -> Dict[str, Any]:
        return self._get("/api/relation/contact", {"id": contact_id})

    def add_or_update_contact(self, contact_data: Dict[str, Any]) -> Dict[str, Any]:
        return self._post("/api/relation/contact", contact_data)

    def apply_relation_feedback(self, feedback_data: Dict[str, Any]) -> Dict[str, Any]:
        return self._post("/api/relation/feedback", feedback_data)

    def list_agy_tasks(self) -> List[Dict[str, Any]]:
        return self._get("/api/agy/tasks").get("tasks", [])

    def create_agy_task(self, intent: str, description: str, priority: str = "high") -> Dict[str, Any]:
        return self._post("/api/agy/request", {
            "intent": intent,
            "task_description": description,
            "priority": priority
        })

    def resolve_agy_task(self, task_id: str, resolution: str) -> Dict[str, Any]:
        return self._post("/api/agy/resolve", {"task_id": task_id, "resolution": resolution})

    def get_embodied_status(self) -> Dict[str, Any]:
        return self._get("/api/embodied/status")

    def run_autonomous_surf(self, url: str) -> Dict[str, Any]:
        return self._post("/api/embodied/surf", {"url": url})


class LocalPsycheClient(PsycheClientBase):
    """直接在当前进程调用 PsycheAgentAPI (本地单机免网离线)"""
    def __init__(self, agent_api: Any = None, run_mode: str = "mock"):
        if agent_api is not None:
            self.api = agent_api
        else:
            from config import RunMode, LLMConfig, DynamicHyperparams
            from orchestrator import Orchestrator
            from api import PsycheAgentAPI
            llm_cfg = LLMConfig(run_mode=RunMode(run_mode))
            orch = Orchestrator(dyn_params=DynamicHyperparams(), llm_config=llm_cfg)
            self.api = PsycheAgentAPI(orchestrator=orch)

    def is_connected(self) -> bool:
        return self.api is not None

    def get_state(self) -> Dict[str, Any]:
        return {
            "state": self.api.get_state(),
            "config": self.api.get_config_view()
        }

    def chat(self, text: str, speaker: Optional[str] = None) -> Dict[str, Any]:
        return self.api.chat(text)

    def get_runtime_status(self) -> Dict[str, Any]:
        return self.api.get_runtime_status()

    def get_prompts(self) -> Dict[str, Any]:
        return self.api.get_prompts()

    def update_prompts(self, prompt_data: Dict[str, Any]) -> Dict[str, Any]:
        return self.api.update_prompts(prompt_data)

    def get_identity(self) -> Dict[str, Any]:
        return self.api.orchestrator.inspect_identity(local_paths=True)

    def list_personality_archives(self) -> List[Dict[str, Any]]:
        return self.api.list_personality_archives()

    def get_personality_archive(self, archive_id: str) -> Dict[str, Any]:
        return self.api.get_personality_archive(archive_id)

    def save_personality_archive(self, archive_id: str, name: str, description: str = "") -> Dict[str, Any]:
        return self.api.archive_personality(name)

    def restore_personality_archive(self, archive_id: str) -> Dict[str, Any]:
        return self.api.restore_personality(archive_id)

    def update_personality_card(self, card_data: Dict[str, Any]) -> Dict[str, Any]:
        return self.api.update_personality_card(card_data)

    def get_logs(self, since: float = 0.0, limit: int = 50, category: Optional[str] = None) -> List[Dict[str, Any]]:
        return self.api.get_live_logs(since_ts=since, limit=limit, category=category)

    def clear_logs(self) -> Dict[str, Any]:
        return self.api.clear_live_logs()

    def get_tools(self) -> Dict[str, Any]:
        return self.api.get_tool_status()

    def execute_tool(self, tool_name: str, params: Dict[str, Any]) -> Dict[str, Any]:
        return self.api.execute_tool(tool_name, params)

    def update_tool_config(self, tool_name: str, enabled: bool) -> Dict[str, Any]:
        return self.api.update_tool_config({tool_name: {"enabled": enabled}})

    def execute_cmd(self, cmd: str) -> Dict[str, Any]:
        t0 = time.time()
        res = self.api.execute_tool("execute_command", {"cmd": cmd})
        res_body = res.get("result", {})
        stdout = res_body.get("stdout") or ""
        stderr = res_body.get("stderr") or ""
        out_summary = (stdout or stderr or res_body.get("error", ""))[:300]
        self.api.register_evidence(content=f"终端命令 `{cmd}` 输出: {out_summary}", source="cli_manual_cmd")
        return {
            "result": res_body,
            "cost_time": round(time.time() - t0, 3)
        }

    def update_config(self, cfg_data: Dict[str, Any]) -> Dict[str, Any]:
        return self.api.update_config(cfg_data)

    def test_llm_connection(self, cfg_data: Dict[str, Any]) -> Dict[str, Any]:
        return self.api.test_llm_connection(cfg_data)

    def override_dynamics(self, overrides: Dict[str, Any]) -> Dict[str, Any]:
        payload = {}
        drives = {}
        for k, v in overrides.items():
            if k in ("eros_connection", "eros_curiosity", "aggression", "thanatos_compulsion", "thanatos_nirvana"):
                drives[k] = v
            elif k in ("tension", "total_tension"):
                payload["total_tension"] = v
            elif k in ("severity", "superego_severity"):
                payload["severity"] = v
            elif k == "drives" and isinstance(v, dict):
                drives.update(v)
        if drives:
            payload["drives"] = drives
        return self.api.override_dynamics(payload)

    def inject_trauma(self, content: str, charge: float = 0.8) -> Dict[str, Any]:
        return self.api.inject_trauma(content, charge)

    def inject_law(self, content: str, weight: float = 1.0, source: str = "CLI") -> Dict[str, Any]:
        return self.api.inject_law(content, weight)

    def delete_law(self, identifier: Union[int, str]) -> Dict[str, Any]:
        target_id = str(identifier)
        if str(identifier).isdigit():
            laws = self.api.orchestrator.superego.state.laws
            idx = int(identifier) - 1
            if 0 <= idx < len(laws):
                target_id = laws[idx].law_id
        return self.api.delete_law(target_id)

    def trigger_sleep(self, seconds: float = 600.0) -> Dict[str, Any]:
        return self.api.trigger_sleep(seconds)

    def trigger_breaker(self) -> Dict[str, Any]:
        return self.api.trigger_breaker()

    def reset_system(self) -> Dict[str, Any]:
        return self.api.reset()

    def get_memory_traces(self, limit: int = 50, trace_type: Optional[str] = None) -> List[Dict[str, Any]]:
        raw = self.api.get_memory_traces()
        traces = raw.get("dormant_traces", [])
        if trace_type:
            if trace_type == "repressed":
                traces = [t for t in traces if t.get("is_repressed")]
            elif trace_type == "explicit":
                traces = [t for t in traces if not t.get("is_repressed")]
        res = []
        for t in traces[:limit]:
            res.append({
                "trace_id": t.get("mem_id"),
                "mem_id": t.get("mem_id"),
                "trace_type": "repressed" if t.get("is_repressed") else "explicit",
                "content": t.get("summary", ""),
                "summary": t.get("summary", ""),
                "emotional_valence": t.get("affect_valence", 0.0),
                "tags": t.get("cues", [])
            })
        return res

    def add_memory_trace(self, content: str, trace_type: str = "explicit", emotional_valence: float = 0.0, tags: Optional[List[str]] = None) -> Dict[str, Any]:
        data = {
            "summary": content,
            "content": content,
            "is_repressed": (trace_type == "repressed"),
            "repressed_charge": 0.8 if trace_type == "repressed" else 0.0,
            "cues": tags or []
        }
        res = self.api.add_memory_trace(data)
        if isinstance(res, dict) and "trace" in res:
            t = res["trace"]
            res["trace_id"] = t.get("trace_id") or t.get("mem_id")
        return res

    def update_memory_trace(self, trace_id: str, content: str, emotional_valence: Optional[float] = None) -> Dict[str, Any]:
        return self.api.update_memory_trace(trace_id, content, emotional_valence=emotional_valence)

    def delete_memory_trace(self, trace_id: str) -> Dict[str, Any]:
        return self.api.delete_memory_trace(trace_id)

    def get_memory_profile(self) -> Dict[str, Any]:
        return self.api.update_memory_profile()

    def get_deliberation_status(self) -> Dict[str, Any]:
        return self.api.get_deliberation_worker_status()

    def get_deliberation_observability(self) -> Dict[str, Any]:
        return self.api.get_deliberation_observability()

    def tick_deliberation(self) -> Dict[str, Any]:
        return self.api.tick_deliberation_worker()

    def set_deliberation_worker_enabled(self, enabled: bool) -> Dict[str, Any]:
        return self.api.set_deliberation_worker_enabled(enabled)

    def poll_heartbeat(self) -> Dict[str, Any]:
        return self.api.poll_heartbeat()

    def list_proactive_tasks(self) -> Dict[str, Any]:
        return {
            "tasks": self.api.list_proactive_tasks(),
            "outbound": self.api.list_outbound_messages()
        }

    def tick_proactive_tasks(self) -> List[Dict[str, Any]]:
        return self.api.tick_proactive_tasks()

    def schedule_reminder(self, content: str, delay_sec: float) -> Dict[str, Any]:
        return self.api.schedule_reminder(content, delay_sec)

    def schedule_follow_up(self, target_user: str, topic: str, delay_sec: float) -> Dict[str, Any]:
        return self.api.schedule_follow_up(target_user, topic, delay_sec)

    def list_contacts(self) -> List[Dict[str, Any]]:
        return self.api.list_contacts()

    def get_contact(self, contact_id: str) -> Dict[str, Any]:
        return self.api.get_contact(contact_id)

    def add_or_update_contact(self, contact_data: Dict[str, Any]) -> Dict[str, Any]:
        return self.api.add_or_update_contact(contact_data)

    def apply_relation_feedback(self, feedback_data: Dict[str, Any]) -> Dict[str, Any]:
        return self.api.apply_relation_feedback(feedback_data)

    def list_agy_tasks(self) -> List[Dict[str, Any]]:
        return self.api.get_agy_tasks()

    def create_agy_task(self, intent: str, description: str, priority: str = "high") -> Dict[str, Any]:
        res = self.api.create_agy_task(intent, description, priority)
        if isinstance(res, dict) and "task" in res and "task_id" not in res:
            res["task_id"] = res["task"].get("task_id")
        return res

    def resolve_agy_task(self, task_id: str, resolution: str) -> Dict[str, Any]:
        return self.api.resolve_agy_task(task_id, resolution)

    def get_embodied_status(self) -> Dict[str, Any]:
        return self.api.get_embodied_status()

    def run_autonomous_surf(self, url: str) -> Dict[str, Any]:
        return self.api.run_autonomous_surf(url)


# =====================================================================
# CLI 渲染器与交互控制器
# =====================================================================

class PsycheCLI:
    def __init__(self, client: PsycheClientBase, is_remote: bool = False, server_url: str = ""):
        self.client = client
        self.is_remote = is_remote
        self.server_url = server_url
        self.current_speaker = "Lu"
        self.last_speech = ""

    def render_header(self):
        mode_str = f"{C_CYAN}远程 HTTP 模式 ({self.server_url}){C_RESET}" if self.is_remote else f"{C_GREEN}本地内核免网模式{C_RESET}"
        print(f"\n{C_BOLD}{C_BLUE}{'=' * 72}{C_RESET}")
        print(f"{C_BOLD}{C_WHITE}   精神分析心智控制台 · Psyche Mission Control CLI (v3.2){C_RESET}")
        print(f"   运行连接: {mode_str} | 发言人: {C_YELLOW}{self.current_speaker}{C_RESET}")
        print(f"   输入自然语言直接对话，输入 {C_YELLOW}/help{C_RESET} 或 {C_YELLOW}/?{C_RESET} 查看16大系统指令")
        print(f"{C_BLUE}{'=' * 72}{C_RESET}\n")

    def render_dashboard(self):
        """展示与 Web UI 对齐的全景动力学仪表盘"""
        try:
            st_data = self.client.get_state()
            state = st_data.get("state", {})
            cfg = st_data.get("config", {})
            id_st = state.get("id_state", {})
            drives = id_st.get("drives", {})
            sup = state.get("superego_state", {})
            mem_counts = state.get("memory_counts", {})
            delib = self.client.get_deliberation_status()
            rt = self.client.get_runtime_status()

            print(f"\n{C_BOLD}{C_CYAN}┌──────────────── 动力学心智全景状态看板 ────────────────┐{C_RESET}")
            print(f"│ 交互轮次: {C_BOLD}{state.get('round_count', 0)}{C_RESET} | 运行模式: {C_YELLOW}{cfg.get('run_mode', 'unknown').upper()}{C_RESET} | 持续线程: {'🟢 活跃' if rt.get('runtime_alive') else '🔴 停止'}")
            print(f"├──────────────── 本我驱力矩阵 (Id & Thanatos) ──────────────┤")
            print(f"│ 联结渴望 (Eros Connection): {render_bar(drives.get('eros_connection', 0.5), color=C_GREEN)}")
            print(f"│ 探索好奇 (Eros Curiosity) : {render_bar(drives.get('eros_curiosity', 0.5), color=C_CYAN)}")
            print(f"│ 攻击释放 (Aggression)     : {render_bar(drives.get('aggression', 0.1), color=C_RED)}")
            print(f"│ 强迫重复 (Compulsion)     : {render_bar(drives.get('thanatos_compulsion', 0.1), color=C_MAGENTA)}")
            print(f"│ 涅槃解离 (Nirvana)        : {render_bar(drives.get('thanatos_nirvana', 0.05), color=C_YELLOW)}")
            print(f"├──────────────── 精神能量与道德律令 ────────────────────────┤")
            print(f"│ 全局精神张力 U(t)         : {render_bar(id_st.get('total_tension', 0.2), color=C_RED)}")
            print(f"│ 超我严苛度   S(t)         : {render_bar(sup.get('severity', 0.8), color=C_YELLOW)} 负罪感: {sup.get('guilt_tension', 0.0):.2f}")
            print(f"│ 道德律令数量              : {len(sup.get('laws', []))} 条律令")
            print(f"├──────────────── 海马体拓扑存储池 ──────────────────────────┤")
            print(f"│ 前意识显性: {mem_counts.get('explicit', 0)} 条 | 潜意识压抑: {mem_counts.get('repressed', 0)} 条 (总电荷 Q={mem_counts.get('repressed_charge', 0.0):.2f})")
            print(f"├──────────────── 后台连续沉思引擎 (Deliberation) ───────────┤")
            print(f"│ 工作器状态: {'🟢 运行中' if delib.get('running') else '🔴 停止'} (开关: {delib.get('enabled')}) | 执行轮数: {C_BOLD}{delib.get('turns_executed', 0)}{C_RESET}")
            print(f"│ 任务完成数: {delib.get('tasks_completed', 0)} | 任务终止数: {delib.get('tasks_aborted', 0)} | 待办就绪任务: {rt.get('pending_ready_tasks_count', 0)}")
            print(f"{C_CYAN}└────────────────────────────────────────────────────────────┘{C_RESET}\n")
        except Exception as e:
            print(f"{C_RED}[看板刷新异常]: {e}{C_RESET}")

    def render_chat_response(self, res: Dict[str, Any]):
        """渲染单轮对话结构化回复"""
        speech = res.get("speech", "")
        monologue = res.get("monologue", "")
        thinking = res.get("thinking", "")
        pulse = res.get("pulse", {})
        drives = res.get("drives", {})
        tension = res.get("tension", 0.0)
        superego = res.get("superego", {})
        is_mock = res.get("is_mock", False)
        tool_call = res.get("tool_call")
        tool_result = res.get("tool_result")
        remote_error = res.get("remote_error")

        self.last_speech = speech

        # 1. 自我意识流闪念
        if monologue:
            print(f"\n{C_MAGENTA}💭 【自我 (Ego) 意识流闪念 (40~70字)】{C_RESET}")
            print(f"{C_MAGENTA}   \"{monologue}\"{C_RESET}")

        # 2. 深度思考链路
        if thinking:
            print(f"\n{C_DIM}🧠 【深度思考过程】{C_RESET}")
            for line in thinking.strip().splitlines()[:15]:
                print(f"   {C_DIM}{line}{C_RESET}")
            if len(thinking.strip().splitlines()) > 15:
                print(f"   {C_DIM}... (余下 {len(thinking.strip().splitlines())-15} 行已折叠){C_RESET}")

        # 3. 工具执行与回显
        if tool_call or tool_result:
            t_call = tool_call or {}
            t_res = tool_result or {}
            t_name = t_call.get("name", t_res.get("tool", "tool"))
            status = t_res.get("status", "unknown")
            is_ok = t_res.get("success", False)
            color = C_GREEN if is_ok else C_RED
            print(f"\n{C_CYAN}⚡ 【系统工具调用: {t_name}】 状态: {color}{status.upper()}{C_RESET}")
            if t_call.get("params"):
                print(f"   参数: {json.dumps(t_call.get('params'), ensure_ascii=False)}")
            out_res = t_res.get("result", {})
            if isinstance(out_res, dict) and (out_res.get("stdout") or out_res.get("stderr")):
                if out_res.get("stdout"):
                    print(f"   {C_DIM}--- STDOUT ---{C_RESET}")
                    for line in out_res["stdout"].splitlines()[:10]:
                        print(f"   {line}")
                if out_res.get("stderr"):
                    print(f"   {C_RED}--- STDERR ---{C_RESET}\n   {out_res['stderr']}")

        # 4. 对外言说 (Speech)
        print(f"\n{C_GREEN}{C_BOLD}💬 【对外言语输出 (Speech)】{C_RESET}")
        print(f"{C_GREEN}   {speech}{C_RESET}")

        # 5. 错误提示
        if remote_error:
            print(f"\n{C_RED}⚠️ [模型警报]: {remote_error}{C_RESET}")

        # 6. 尾部脉冲标签
        delta = pulse.get("delta", 0.0)
        catharsis = pulse.get("catharsis", 0.0)
        repress = pulse.get("repress", False)
        law_hint = pulse.get("law_hint")
        d_color = C_GREEN if delta >= 0 else C_RED
        delta_str = f"{d_color}{'+' if delta >= 0 else ''}{delta:.3f}{C_RESET}"
        print(f"\n{C_DIM}📊 [结算脉冲] 奖惩 Delta: {delta_str} | 宣泄率: {catharsis:.3f} | 压抑: {repress} | 律令: {law_hint or '无'}{C_RESET}")

        # 7. 动力学微条
        d_conn = drives.get("eros_connection", 0.5)
        d_agg = drives.get("aggression", 0.1)
        d_curi = drives.get("eros_curiosity", 0.5)
        s_sev = superego.get("severity", 0.8)
        print(f"{C_DIM}🔋 [实时内稳] 联结: {d_conn:.2f} | 好奇: {d_curi:.2f} | 攻击: {d_agg:.2f} | 张力 U(t): {tension:.2f} | 严苛 S(t): {s_sev:.2f}{C_RESET}")

    def execute_command(self, raw_input: str) -> bool:
        """
        分发执行 CLI 指令。返回 True 表示继续交互，返回 False 表示退出。
        """
        line = raw_input.strip()
        if not line:
            return True

        if line.lower() in ("exit", "quit", "/exit", "/quit"):
            print(f"{C_YELLOW}退出心智终端。动力学状态已持久化落盘。{C_RESET}")
            return False

        # 提取命令头
        parts = line.split(maxsplit=1)
        cmd_head = parts[0].lower()
        args = parts[1].strip() if len(parts) > 1 else ""

        # 去除前导斜杠
        if cmd_head.startswith("/"):
            cmd_head = cmd_head[1:]

        # =================================================================
        # 1. 帮助与全景状态
        # =================================================================
        if cmd_head in ("help", "?"):
            self.print_help()
            return True

        if cmd_head == "clear":
            os.system("cls" if sys.platform == "win32" else "clear")
            return True

        if cmd_head in ("status", "dash", "dashboard"):
            self.render_dashboard()
            return True

        # =================================================================
        # 2. 对话与发言人
        # =================================================================
        if cmd_head == "speaker":
            if args:
                self.current_speaker = args
                print(f"{C_GREEN}[发言人切换] 当前交谈者身份已设为: {C_BOLD}{self.current_speaker}{C_RESET}")
            else:
                print(f"当前交谈者身份: {C_BOLD}{self.current_speaker}{C_RESET} (使用 /speaker <姓名> 切换)")
            return True

        if cmd_head == "chat":
            if not args:
                print("用法: /chat <对话内容>")
                return True
            res = self.client.chat(args, speaker=self.current_speaker)
            self.render_chat_response(res)
            return True

        # =================================================================
        # 3. 认知日志 (Logs)
        # =================================================================
        if cmd_head == "logs":
            sub_parts = args.split()
            sub_cmd = sub_parts[0].lower() if sub_parts else "list"
            if sub_cmd == "clear":
                r = self.client.clear_logs()
                print(f"{C_YELLOW}[日志] 认知日志已清空。{C_RESET}")
                return True
            if sub_cmd == "export":
                export_path = sub_parts[1] if len(sub_parts) > 1 else "cognitive_logs_export.json"
                logs = self.client.get_logs(limit=500)
                with open(export_path, "w", encoding="utf-8") as f:
                    json.dump(logs, f, ensure_ascii=False, indent=2)
                print(f"{C_GREEN}[日志导出] 已导出 {len(logs)} 条日志至 {export_path}{C_RESET}")
                return True

            cat = None
            limit = 20
            search = None
            idx = 0
            while idx < len(sub_parts):
                item = sub_parts[idx].lower()
                if item in ("--limit", "-n") and idx + 1 < len(sub_parts):
                    limit = int(sub_parts[idx+1])
                    idx += 2
                    continue
                if item in ("--cat", "--category", "-c") and idx + 1 < len(sub_parts):
                    cat = sub_parts[idx+1]
                    idx += 2
                    continue
                if item in ("--search", "-s") and idx + 1 < len(sub_parts):
                    search = sub_parts[idx+1]
                    idx += 2
                    continue
                if item in ("thought", "action", "drive", "superego", "speech", "task", "rest", "system"):
                    cat = item
                idx += 1

            logs = self.client.get_logs(limit=limit, category=cat)
            if search:
                logs = [l for l in logs if search.lower() in str(l).lower()]

            print(f"\n{C_BOLD}【实时认知日志 (显示最近 {len(logs)} 条 | 分类: {cat or '全部'})】{C_RESET}")
            for l in logs:
                ts = time.strftime("%H:%M:%S", time.localtime(l.get("timestamp", time.time())))
                c = l.get("category", "system")
                title = l.get("title", "")
                summary = l.get("summary", "")
                msg = f"{title}: {summary}" if title and summary else (title or summary or l.get("message", ""))
                cat_color = {
                    "thought": C_MAGENTA,
                    "action": C_CYAN,
                    "drive": C_RED,
                    "superego": C_YELLOW,
                    "speech": C_GREEN,
                    "task": C_BLUE,
                    "rest": C_DIM,
                    "system": C_WHITE
                }.get(c, C_WHITE)
                print(f"  {C_DIM}[{ts}]{C_RESET} {cat_color}[{c.upper():8s}]{C_RESET} {msg}")
            print()
            return True

        # =================================================================
        # 4. 人格卡工坊 (Personality)
        # =================================================================
        if cmd_head in ("personality", "persona"):
            sub_parts = args.split(maxsplit=2)
            sub_cmd = sub_parts[0].lower() if sub_parts else "show"
            if sub_cmd == "show":
                prompts = self.client.get_prompts()
                ident = self.client.get_identity()
                print(f"\n{C_BOLD}【活跃人格卡与身份自知】{C_RESET}")
                print(f"  内核程序  : {ident.get('program', 'Psyche')} (PID: {ident.get('pid', 'N/A')})")
                print(f"  身份代称  : {prompts.get('identity_definition', '')[:80]}...")
                print(f"  核心性格  : {prompts.get('personality', '')}")
                print(f"  情感风格  : {prompts.get('emotional_style', '')}")
                print(f"  自知概念  : {prompts.get('self_concept', '')[:80]}...")
                print(f"  对象 a 渴求: {prompts.get('objet_a', '')}\n")
                return True
            if sub_cmd == "list":
                arcs = self.client.list_personality_archives()
                print(f"\n{C_BOLD}【人格卡存档列表 (共 {len(arcs)} 个)】{C_RESET}")
                for idx, a in enumerate(arcs):
                    saved_str = time.strftime("%Y-%m-%d %H:%M", time.localtime(a.get("saved_at", 0)))
                    print(f"  {idx+1}. [{a.get('id')}] {C_CYAN}{a.get('name')}{C_RESET} (保存于 {saved_str})")
                print()
                return True
            if sub_cmd == "save":
                if len(sub_parts) < 3:
                    print("用法: /personality save <存档ID> <存档名称> [描述]")
                    return True
                arc_id = sub_parts[1]
                name = sub_parts[2]
                res = self.client.save_personality_archive(arc_id, name)
                print(f"{C_GREEN}[人格保存] 人格卡已成功归档: [{arc_id}] {name}{C_RESET}")
                return True
            if sub_cmd == "restore":
                if len(sub_parts) < 2:
                    print("用法: /personality restore <存档ID>")
                    return True
                arc_id = sub_parts[1]
                res = self.client.restore_personality_archive(arc_id)
                print(f"{C_GREEN}[人格恢复] 成功恢复人格存档 [{arc_id}]{C_RESET}")
                return True
            if sub_cmd == "set":
                raw_json = sub_parts[1] if len(sub_parts) > 1 else ""
                if os.path.exists(raw_json):
                    with open(raw_json, "r", encoding="utf-8") as f:
                        card_data = json.load(f)
                else:
                    card_data = json.loads(raw_json)
                self.client.update_personality_card(card_data)
                print(f"{C_GREEN}[人格更新] 人格卡 JSON 已热重载应用至心智内核。{C_RESET}")
                return True
            print("可用子命令: /personality [show | list | save <id> <name> | restore <id> | set <json/file>]")
            return True

        # =================================================================
        # 5. 内核动力学参数 (Dynamics)
        # =================================================================
        if cmd_head == "dynamics":
            sub_parts = args.split()
            sub_cmd = sub_parts[0].lower() if sub_parts else "show"
            if sub_cmd == "show":
                st_data = self.client.get_state()
                dyn = st_data.get("config", {}).get("dynamic_hyperparams", {})
                drives = st_data.get("state", {}).get("id_state", {}).get("drives", {})
                print(f"\n{C_BOLD}【精神动力学自适应超参矩阵】{C_RESET}")
                print(f"  λ (时间衰减率)       : {dyn.get('drive_decay_rate', 0.05)}")
                print(f"  η (极性赫布学习率)   : {dyn.get('hebbian_learning_rate', 0.02)}")
                print(f"  γ (突触权重衰减)     : {dyn.get('weight_decay', 0.001)}")
                print(f"  α (超我寄生增长系数) : {dyn.get('superego_growth_rate', 0.01)}")
                print(f"  θ (创伤压抑阈值)     : {dyn.get('repress_threshold', 0.6)}")
                print(f"  休眠期沉思阈值 (秒)  : {dyn.get('sleep_threshold_sec', 600)}")
                print()
                return True
            if sub_cmd == "override":
                # 支持 --libido 0.8 --aggression 0.5 --tension 0.6 等
                overrides = {}
                drives = {}
                idx = 1
                while idx < len(sub_parts):
                    k = sub_parts[idx].lower().lstrip("-")
                    if idx + 1 < len(sub_parts):
                        v = float(sub_parts[idx+1])
                        if k in ("libido", "eros_connection"): drives["eros_connection"] = v
                        elif k in ("curiosity", "eros_curiosity"): drives["eros_curiosity"] = v
                        elif k in ("aggression", "agg"): drives["aggression"] = v
                        elif k in ("thanatos", "thanatos_compulsion"): drives["thanatos_compulsion"] = v
                        elif k in ("nirvana", "thanatos_nirvana"): drives["thanatos_nirvana"] = v
                        elif k in ("tension", "u", "total_tension"): overrides["total_tension"] = v
                        idx += 2
                    else:
                        break
                if drives:
                    overrides["drives"] = drives
                if overrides:
                    self.client.override_dynamics(overrides)
                    print(f"{C_GREEN}[动力学覆写] 状态已即时生效: {overrides}{C_RESET}")
                else:
                    print("用法: /dynamics override --libido 0.8 --aggression 0.3 --tension 0.5")
                return True
            if sub_cmd == "config":
                cfg_dict = {}
                idx = 1
                while idx < len(sub_parts):
                    k = sub_parts[idx].lower().lstrip("-")
                    if idx + 1 < len(sub_parts):
                        v = float(sub_parts[idx+1])
                        if k in ("lambda", "decay", "lambda_decay", "drive_decay_rate"): cfg_dict["lambda_decay"] = v
                        elif k in ("eta", "learning_rate", "eta_hebb", "hebbian_learning_rate"): cfg_dict["eta_hebb"] = v
                        elif k in ("gamma", "weight_decay", "gamma_hebb"): cfg_dict["gamma_hebb"] = v
                        elif k in ("alpha", "superego_growth", "alpha_superego", "superego_growth_rate"): cfg_dict["alpha_superego"] = v
                        elif k in ("theta", "repress", "theta_unconscious", "repress_threshold"): cfg_dict["theta_unconscious"] = v
                        idx += 2
                    else:
                        break
                if cfg_dict:
                    self.client.update_config({"dynamics": cfg_dict})
                    print(f"{C_GREEN}[超参更新] 超参已热重载保存: {cfg_dict}{C_RESET}")
                else:
                    print("用法: /dynamics config --eta 0.05 --lambda 0.03")
                return True
            print("用法: /dynamics [show | override <参数> | config <参数>]")
            return True

        # =================================================================
        # 6. 大他者道德律令 (Laws)
        # =================================================================
        if cmd_head == "laws":
            sub_parts = args.split(maxsplit=2)
            sub_cmd = sub_parts[0].lower() if sub_parts else "list"
            if sub_cmd == "list":
                state = self.client.get_state().get("state", {})
                laws = state.get("superego_state", {}).get("laws", [])
                print(f"\n{C_BOLD}【大他者道德律令库 (共 {len(laws)} 条)】{C_RESET}")
                for idx, law in enumerate(laws):
                    w = law.get("weight", 1.0)
                    src = law.get("source", "unknown")
                    c = law.get("content", "")
                    print(f"  {idx+1}. {C_YELLOW}[{src}|权重:{w:.2f}]{C_RESET} {c}")
                print()
                return True
            if sub_cmd == "add":
                if len(sub_parts) < 2:
                    print("用法: /laws add <律令内容> [权重] [来源]")
                    return True
                content = sub_parts[1]
                weight = float(sub_parts[2]) if len(sub_parts) > 2 and sub_parts[2].replace(".", "", 1).isdigit() else 1.0
                src = sub_parts[3] if len(sub_parts) > 3 else "CLI"
                self.client.inject_law(content=content, weight=weight, source=src)
                print(f"{C_GREEN}[律令注入] 已成功向超我注入新律令: \"{content}\" (权重 {weight}){C_RESET}")
                return True
            if sub_cmd == "del":
                if len(sub_parts) < 2:
                    print("用法: /laws del <序号 (1起)>")
                    return True
                idx_to_del = int(sub_parts[1]) - 1
                self.client.delete_law(idx_to_del)
                print(f"{C_YELLOW}[律令废除] 已移除第 {idx_to_del+1} 条道德律令。{C_RESET}")
                return True
            print("用法: /laws [list | add <内容> [权重] | del <序号>]")
            return True

        # =================================================================
        # 7. 精神调试与破窗机制 (Debug)
        # =================================================================
        if cmd_head == "debug":
            sub_parts = args.split(maxsplit=1)
            sub_cmd = sub_parts[0].lower() if sub_parts else "help"
            if sub_cmd == "trauma":
                content = sub_parts[1] if len(sub_parts) > 1 else "未明创伤体验"
                self.client.inject_trauma(content)
                print(f"{C_RED}[创伤注入] 潜意识创伤已写入压抑库: \"{content}\"{C_RESET}")
                return True
            if sub_cmd == "breaker":
                self.client.trigger_breaker()
                print(f"{C_RED}⚡ [认知熔断] 安全认知熔断器已触发，自我防御已被强制拉起。{C_RESET}")
                return True
            if sub_cmd == "sleep":
                sec = float(sub_parts[1]) if len(sub_parts) > 1 else 600.0
                print(f"{C_CYAN}[时钟快进] 正在模拟 {sec} 秒休眠衰减与静默...{C_RESET}")
                self.client.trigger_sleep(sec)
                self.render_dashboard()
                return True
            if sub_cmd == "reset":
                confirm = input(f"{C_RED}确定要将智能体完全核归零重置吗？(输入 yes 确认): {C_RESET}")
                if confirm.strip().lower() == "yes":
                    self.client.reset_system()
                    print(f"{C_YELLOW}[重置] 认知内核与记忆拓扑池已全部核归零。{C_RESET}")
                return True
            print("用法: /debug [trauma <文本> | breaker | sleep <秒数> | reset]")
            return True

        # =================================================================
        # 8. 模型与 API 设置 (LLM)
        # =================================================================
        if cmd_head in ("llm", "mode"):
            if cmd_head == "mode":
                # 直接切换模式
                target = args.strip().lower()
                if target in ("mock", "openai", "gemini"):
                    self.client.update_config({"run_mode": target})
                    print(f"{C_GREEN}[模式切换] 运行模式已切换为: {target.upper()}{C_RESET}")
                else:
                    print("用法: /mode mock | openai | gemini")
                return True

            sub_parts = args.split(maxsplit=1)
            sub_cmd = sub_parts[0].lower() if sub_parts else "show"
            if sub_cmd == "show":
                cfg = self.client.get_state().get("config", {}).get("llm_config", {})
                print(f"\n{C_BOLD}【大语言模型 (LLM) 当前配置】{C_RESET}")
                print(f"  运行模式 (run_mode)  : {C_BOLD}{C_YELLOW}{cfg.get('run_mode', 'mock').upper()}{C_RESET}")
                print(f"  OpenAI Base URL     : {cfg.get('openai_base_url', '默认')}")
                print(f"  自我主表达模型 (Ego) : {cfg.get('ego_model', '默认')}")
                print(f"  元认知沉思模型 (Meta): {cfg.get('meta_model', '默认')}")
                print(f"  温度 (Temperature)  : {cfg.get('temperature', 0.7)}")
                print(f"  Top P               : {cfg.get('top_p', 0.95)}")
                print(f"  Max Tokens          : {cfg.get('max_tokens', 250)}")
                print(f"  Thinking 预算       : {cfg.get('thinking_budget', 0)}")
                print()
                return True
            if sub_cmd == "test":
                print(f"{C_CYAN}[API 实测] 正在测试当前大模型端点连通性...{C_RESET}")
                res = self.client.test_llm_connection({})
                if res.get("status") == "success" or res.get("success"):
                    print(f"{C_GREEN}🎉 [连通成功] 耗时: {res.get('latency_ms', 0)}ms | 响应样例: \"{res.get('sample_reply', res.get('message', 'OK'))}\"{C_RESET}")
                else:
                    print(f"{C_RED}❌ [连通失败] 错误: {res.get('error', '未知错误')}{C_RESET}")
                return True
            if sub_cmd == "mode":
                target = sub_parts[1].strip().lower() if len(sub_parts) > 1 else ""
                if target in ("mock", "openai", "gemini"):
                    self.client.update_config({"run_mode": target})
                    print(f"{C_GREEN}[模式切换] 当前已切换至: {target.upper()}{C_RESET}")
                else:
                    print("用法: /llm mode mock | openai | gemini")
                return True
            print("用法: /llm [show | test | mode <mock|openai|gemini>]")
            return True

        # =================================================================
        # 9. 系统终端与工具 (Cmd & Tools)
        # =================================================================
        if cmd_head in ("cmd", "!", "sh"):
            cmd_str = args
            if not cmd_str:
                print("用法: /cmd <系统命令>")
                return True
            print(f"{C_CYAN}[终端调度] 正在执行系统命令: {cmd_str}...{C_RESET}")
            res = self.client.execute_cmd(cmd_str)
            body = res.get("result", {})
            code = body.get("exit_code", 0)
            stdout = body.get("stdout")
            stderr = body.get("stderr")
            err = body.get("error")
            color = C_GREEN if code == 0 else C_RED
            print(f"{color}[CMD 退出码: {code}] (耗时: {res.get('cost_time', 0)}s){C_RESET}")
            if stdout:
                print(f"{C_DIM}--- STDOUT ---{C_RESET}\n{stdout.rstrip()}")
            if stderr:
                print(f"{C_RED}--- STDERR ---{C_RESET}\n{stderr.rstrip()}")
            if err:
                print(f"{C_RED}错误: {err}{C_RESET}")
            return True

        if cmd_head == "tools":
            sub_parts = args.split(maxsplit=2)
            sub_cmd = sub_parts[0].lower() if sub_parts else "list"
            if sub_cmd == "list":
                t_data = self.client.get_tools()
                print(f"\n{C_BOLD}【注册实用工具链清单】{C_RESET}")
                for t in t_data.get("available_tools", []):
                    name = t.get("name")
                    desc = t.get("description", "")
                    en = t_data.get("config", {}).get(name, {}).get("enabled", True)
                    st_str = f"{C_GREEN}启用{C_RESET}" if en else f"{C_RED}禁用{C_RESET}"
                    print(f"  * {C_BOLD}{name:20s}{C_RESET} [{st_str}] {C_DIM}{desc}{C_RESET}")
                print()
                return True
            if sub_cmd == "exec":
                if len(sub_parts) < 2:
                    print("用法: /tools exec <工具名> [JSON参数]")
                    return True
                t_name = sub_parts[1]
                t_params = json.loads(sub_parts[2]) if len(sub_parts) > 2 else {}
                res = self.client.execute_tool(t_name, t_params)
                print(f"\n{C_BOLD}【工具调用返回】{C_RESET}")
                print(json.dumps(res, ensure_ascii=False, indent=2))
                return True
            if sub_cmd == "config":
                if len(sub_parts) < 3:
                    print("用法: /tools config <工具名> <true|false>")
                    return True
                t_name = sub_parts[1]
                en = sub_parts[2].lower() in ("true", "1", "yes")
                self.client.update_tool_config(t_name, en)
                print(f"{C_GREEN}[工具配置] {t_name} 已设置为 {'启用' if en else '禁用'}{C_RESET}")
                return True
            print("用法: /tools [list | exec <工具名> [参数] | config <工具名> <true|false>]")
            return True

        # =================================================================
        # 10. 海马体记忆库 (Memory)
        # =================================================================
        if cmd_head in ("memory", "vault"):
            sub_parts = args.split(maxsplit=2)
            sub_cmd = sub_parts[0].lower() if sub_parts else "stats"
            if sub_cmd in ("stats", "show"):
                state = self.client.get_state().get("state", {})
                mc = state.get("memory_counts", {})
                print(f"\n{C_BOLD}【海马体双层记忆池概览】{C_RESET}")
                print(f"  显性前意识记忆: {mc.get('explicit', 0)} 条")
                print(f"  潜意识压抑记忆: {mc.get('repressed', 0)} 条 (总电荷 Q={mc.get('repressed_charge', 0.0):.2f})")
                print(f"  大他者律令    : {mc.get('laws', 0)} 条")
                print(f"  使用 /memory list 浏览记忆条目，使用 /memory profile 观测认知概念空间\n")
                return True
            if sub_cmd == "list":
                t_type = sub_parts[1] if len(sub_parts) > 1 else None
                traces = self.client.get_memory_traces(limit=25, trace_type=t_type)
                print(f"\n{C_BOLD}【记忆条目检索 (共 {len(traces)} 条)】{C_RESET}")
                for idx, t in enumerate(traces):
                    tid = t.get("trace_id", "id")
                    kind = t.get("trace_type", "exp")
                    val = t.get("emotional_valence", 0.0)
                    content = t.get("content", "")
                    print(f"  {idx+1}. [{tid}] {C_CYAN}[{kind}|效价:{val:+.2f}]{C_RESET} {content}")
                print()
                return True
            if sub_cmd == "add":
                if len(sub_parts) < 2:
                    print("用法: /memory add <记忆内容>")
                    return True
                content = sub_parts[1]
                res = self.client.add_memory_trace(content=content)
                print(f"{C_GREEN}[记忆新增] 记忆已写入海马体池: [{res.get('trace_id')}]{C_RESET}")
                return True
            if sub_cmd == "del":
                if len(sub_parts) < 2:
                    print("用法: /memory del <trace_id>")
                    return True
                tid = sub_parts[1]
                self.client.delete_memory_trace(tid)
                print(f"{C_YELLOW}[记忆删除] 记忆条目 [{tid}] 已废止移除。{C_RESET}")
                return True
            if sub_cmd == "profile":
                prof = self.client.get_memory_profile()
                print(f"\n{C_BOLD}【认知记忆拓扑与概念画像】{C_RESET}")
                print(json.dumps(prof, ensure_ascii=False, indent=2))
                return True
            print("用法: /memory [stats | list [类型] | add <内容> | del <trace_id> | profile]")
            return True

        # =================================================================
        # 11. 连续沉思工作器 (Deliberation)
        # =================================================================
        if cmd_head in ("delib", "deliberation"):
            sub_parts = args.split()
            sub_cmd = sub_parts[0].lower() if sub_parts else "status"
            if sub_cmd == "status":
                delib = self.client.get_deliberation_status()
                obs = self.client.get_deliberation_observability()
                print(f"\n{C_BOLD}【后台连续沉思工作器 (Deliberation Worker) 状态】{C_RESET}")
                print(f"  Worker ID   : {delib.get('worker_id')}")
                print(f"  运行中状态  : {'🟢 RUNNING' if delib.get('running') else '🔴 STOPPED'}")
                print(f"  全局开关    : {'🟢 ENABLED' if delib.get('enabled') else '🔴 DISABLED'}")
                print(f"  累计执行轮数: {C_BOLD}{delib.get('turns_executed', 0)}{C_RESET}")
                print(f"  累计完成任务: {delib.get('tasks_completed', 0)}")
                print(f"  累计异常/中止: {delib.get('tasks_aborted', 0)}")
                print(f"  队列当前深度: {obs.get('queue_depth', 0)}")
                print()
                return True
            if sub_cmd == "tick":
                print(f"{C_CYAN}[沉思推进] 正在触发单步原子沉思轮次 (Tick)...{C_RESET}")
                res = self.client.tick_deliberation()
                print(f"{C_GREEN}[Tick 结果] {json.dumps(res, ensure_ascii=False)}{C_RESET}")
                return True
            if sub_cmd == "enable":
                self.client.set_deliberation_worker_enabled(True)
                print(f"{C_GREEN}[沉思开关] 后台沉思工作器已开启。{C_RESET}")
                return True
            if sub_cmd == "disable":
                self.client.set_deliberation_worker_enabled(False)
                print(f"{C_YELLOW}[沉思开关] 后台沉思工作器已停用。{C_RESET}")
                return True
            if sub_cmd == "tasks":
                obs = self.client.get_deliberation_observability()
                print(f"\n{C_BOLD}【沉思任务队列与可观测性】{C_RESET}")
                print(json.dumps(obs, ensure_ascii=False, indent=2))
                return True
            print("用法: /delib [status | tasks | tick | enable | disable]")
            return True

        # =================================================================
        # 12. 持续运行内核 (Runtime)
        # =================================================================
        if cmd_head in ("runtime", "rt"):
            sub_parts = args.split()
            sub_cmd = sub_parts[0].lower() if sub_parts else "status"
            if sub_cmd == "status":
                rt = self.client.get_runtime_status()
                print(f"\n{C_BOLD}【持续运行线程 (Continuous Runtime) 诊断】{C_RESET}")
                print(f"  内核构建版本: {rt.get('build_id')}")
                print(f"  状态机模式  : {rt.get('run_mode')}")
                print(f"  后台线程活跃: {'🟢 正在持续运行 (runtime_alive=True)' if rt.get('runtime_alive') else '🔴 停止 (runtime_alive=False)'}")
                print(f"  活跃休息状态: {rt.get('active_rest') or '无'}")
                print(f"  待就绪任务数: {rt.get('pending_ready_tasks_count', 0)}")
                print(f"  待发送意图数: {rt.get('pending_expression_intents_count', 0)}\n")
                return True
            if sub_cmd == "tick":
                print(f"{C_CYAN}[心跳推进] 正在触发内核一次全局心跳巡检...{C_RESET}")
                res = self.client.poll_heartbeat()
                print(f"{C_GREEN}[心跳结果] {res}{C_RESET}")
                return True
            print("用法: /runtime [status | tick]")
            return True

        # =================================================================
        # 13. 主动行动与游荡 (Proactive)
        # =================================================================
        if cmd_head == "proactive":
            sub_parts = args.split(maxsplit=2)
            sub_cmd = sub_parts[0].lower() if sub_parts else "list"
            if sub_cmd == "list":
                p_data = self.client.list_proactive_tasks()
                tasks = p_data.get("tasks", [])
                print(f"\n{C_BOLD}【主动任务队列 (共 {len(tasks)} 条)】{C_RESET}")
                for idx, t in enumerate(tasks):
                    due_str = time.strftime("%H:%M:%S", time.localtime(t.get("due_time", 0)))
                    print(f"  {idx+1}. [{t.get('task_id')}] {C_YELLOW}[{t.get('task_type')}|到期:{due_str}|状态:{t.get('status')}]{C_RESET} {t.get('content')}")
                print()
                return True
            if sub_cmd == "tick":
                res = self.client.tick_proactive_tasks()
                print(f"{C_GREEN}[主动巡检] 巡检完成: {res}{C_RESET}")
                return True
            if sub_cmd == "reminder":
                if len(sub_parts) < 3:
                    print("用法: /proactive reminder <提醒内容> <延迟秒数>")
                    return True
                content = sub_parts[1]
                sec = float(sub_parts[2])
                self.client.schedule_reminder(content, sec)
                print(f"{C_GREEN}[定时提醒] 已登记于 {sec} 秒后主动提醒: \"{content}\"{C_RESET}")
                return True
            if sub_cmd == "followup":
                if len(sub_parts) < 3:
                    print("用法: /proactive followup <目标用户> <回访话题> [延迟秒数]")
                    return True
                u = sub_parts[1]
                top = sub_parts[2]
                sec = 30.0
                self.client.schedule_follow_up(u, top, sec)
                print(f"{C_GREEN}[主动回访] 已登记对 {u} 的话题回访: \"{top}\"{C_RESET}")
                return True
            print("用法: /proactive [list | tick | reminder <内容> <秒数> | followup <用户> <话题> [秒数]]")
            return True

        # =================================================================
        # 14. 社交关系与多身份 (Contacts)
        # =================================================================
        if cmd_head in ("contacts", "contact"):
            sub_parts = args.split(maxsplit=2)
            sub_cmd = sub_parts[0].lower() if sub_parts else "list"
            if sub_cmd == "list":
                contacts = self.client.list_contacts()
                print(f"\n{C_BOLD}【社交关系网络联系人 (共 {len(contacts)} 人)】{C_RESET}")
                for idx, c in enumerate(contacts):
                    cid = c.get("contact_id")
                    name = c.get("name")
                    chans = ",".join(c.get("allowed_channels", []))
                    print(f"  {idx+1}. [{cid}] {C_CYAN}{name}{C_RESET} (可用渠道: {chans})")
                print()
                return True
            if sub_cmd == "get":
                if len(sub_parts) < 2:
                    print("用法: /contacts get <contact_id>")
                    return True
                c = self.client.get_contact(sub_parts[1])
                print(json.dumps(c, ensure_ascii=False, indent=2))
                return True
            print("用法: /contacts [list | get <id>]")
            return True

        # =================================================================
        # 15. AGY 人机协同工单 (AGY Hub)
        # =================================================================
        if cmd_head == "agy":
            sub_parts = args.split(maxsplit=2)
            sub_cmd = sub_parts[0].lower() if sub_parts else "list"
            if sub_cmd == "list":
                tasks = self.client.list_agy_tasks()
                print(f"\n{C_BOLD}【AGY 人机协同工单中枢 (共 {len(tasks)} 单)】{C_RESET}")
                for idx, t in enumerate(tasks):
                    st = t.get("status")
                    st_color = C_YELLOW if st == "PENDING" else C_GREEN
                    print(f"  {idx+1}. [{t.get('task_id')}] {st_color}[{st}]{C_RESET} 意图: {C_BOLD}{t.get('intent')}{C_RESET}")
                    print(f"     描述: {t.get('task_description')[:80]}...")
                    if t.get("resolution"):
                        print(f"     {C_GREEN}闭环解法: {t.get('resolution')[:80]}...{C_RESET}")
                print()
                return True
            if sub_cmd == "create":
                if len(sub_parts) < 3:
                    print("用法: /agy create <工单意图> <详细描述>")
                    return True
                intent = sub_parts[1]
                desc = sub_parts[2]
                res = self.client.create_agy_task(intent, desc)
                print(f"{C_GREEN}[AGY 工单] 工单已创建并派发: {res.get('task_id')}{C_RESET}")
                return True
            if sub_cmd == "resolve":
                if len(sub_parts) < 3:
                    print("用法: /agy resolve <工单ID> <解决方案>")
                    return True
                tid = sub_parts[1]
                sol = sub_parts[2]
                res = self.client.resolve_agy_task(tid, sol)
                print(f"{C_GREEN}[AGY 闭环] 工单 [{tid}] 已解决，反哺海马体！{C_RESET}")
                return True
            print("用法: /agy [list | create <意图> <描述> | resolve <工单ID> <解决方案>]")
            return True

        # =================================================================
        # 16. 具身执行与网络游荡 (Embodied)
        # =================================================================
        if cmd_head == "embodied":
            sub_parts = args.split(maxsplit=1)
            sub_cmd = sub_parts[0].lower() if sub_parts else "status"
            if sub_cmd == "status":
                emb = self.client.get_embodied_status()
                surf = emb.get("autonomous_surf", {})
                print(f"\n{C_BOLD}【具身探索与网络自主游荡状态】{C_RESET}")
                print(f"  游荡冲动 I_surf: {surf.get('i_surf', 0.0):.3f} (阈值: {surf.get('theta_surf', 0.42):.3f})")
                print(f"  就绪冲浪状态   : {'🟢 冲动就绪，可自主游荡' if surf.get('is_ready_to_surf') else '⚪ 蓄积中'}")
                print(f"  对象 a 饥渴度  : {surf.get('objet_a_hunger', 0.0):.3f}")
                print(f"  好奇心驱力     : {surf.get('curiosity_drive', 0.0):.3f}\n")
                return True
            if sub_cmd == "surf":
                url = sub_parts[1] if len(sub_parts) > 1 else "https://www.bilibili.com"
                print(f"{C_CYAN}[具身冲浪] 正在启动自主网络游荡: {url}...{C_RESET}")
                res = self.client.run_autonomous_surf(url)
                print(f"{C_GREEN}[游荡完成] {res}{C_RESET}")
                return True
            print("用法: /embodied [status | surf [url]]")
            return True

        # =================================================================
        # 默认回退: 视为直接与智能体进行自然语言对话
        # =================================================================
        res = self.client.chat(raw_input, speaker=self.current_speaker)
        self.render_chat_response(res)
        return True

    def print_help(self):
        print(f"\n{C_BOLD}{C_CYAN}══════════════════ Psyche 命令行全功能指令手册 ══════════════════{C_RESET}")
        print(f"直接输入任何文本 -> 与精神动力学智能体对话 (支持意识流、思考、躯体标记与脉冲标签)")
        print(f"  {C_YELLOW}/status{C_RESET}                   刷新全景动力学仪表盘 (五维驱力、张力、记忆、沉思状态)")
        print(f"  {C_YELLOW}/speaker <姓名>{C_RESET}           切换交谈者身份 (如 /speaker Lu, /speaker 助手)")
        print(f"  {C_YELLOW}/logs [cat] [-n N] [-s 词]{C_RESET}  查看实时认知日志 (分类: thought,action,drive,superego...)")
        print(f"  {C_YELLOW}/logs clear | export{C_RESET}      清空认知日志或导出到文件")
        print(f"  {C_YELLOW}/personality show | list{C_RESET}  查看活跃人格自知与存档清单")
        print(f"  {C_YELLOW}/personality save | restore{C_RESET} 保存当前人格快照或恢复历史人格存档")
        print(f"  {C_YELLOW}/dynamics show | override{C_RESET} 观测或覆写驱力状态 (--libido 0.8 --tension 0.4)")
        print(f"  {C_YELLOW}/dynamics config <参数>{C_RESET}   调控赫布率 η、衰减率 λ、超我增长 α 等超参")
        print(f"  {C_YELLOW}/laws list | add | del{C_RESET}    大他者道德律令管理 (列出、注入新律令、废止)")
        print(f"  {C_YELLOW}/debug trauma | breaker{C_RESET}   精神调试 (潜意识创伤注入、认知熔断测试)")
        print(f"  {C_YELLOW}/debug sleep <秒> | reset{C_RESET}  模拟静默时间推移与能量衰减，或系统完全核重置")
        print(f"  {C_YELLOW}/llm show | test | mode{C_RESET}   大模型端点配置、连通性实测与模式切换 (mock/openai/gemini)")
        print(f"  {C_YELLOW}/cmd <系统命令>{C_RESET}           在系统终端执行 Shell 命令并自动沉淀客观证据")
        print(f"  {C_YELLOW}/tools list | exec | config{C_RESET} 实用工具链状态查询、直接调度与权限开关")
        print(f"  {C_YELLOW}/memory stats | list | add{C_RESET} 海马体双层记忆库浏览、增删与概念空间画像")
        print(f"  {C_YELLOW}/delib status | tick | on{C_RESET}  后台沉思工作器状态、单步思考 Tick 推进与启停开关")
        print(f"  {C_YELLOW}/runtime status | tick{C_RESET}    持续运行线程 (Continuous Runtime) 诊断与心跳推进")
        print(f"  {C_YELLOW}/proactive list | tick{C_RESET}    主动任务队列观测、巡检推进与提醒/回访登记")
        print(f"  {C_YELLOW}/contacts list | get{C_RESET}      社交多身份与联系人网络管理")
        print(f"  {C_YELLOW}/agy list | create | resolve{C_RESET} AGY 人机协同工单管理与解决方案反哺闭环")
        print(f"  {C_YELLOW}/embodied status | surf{C_RESET}   具身网络游荡冲动 (I_surf) 与网页探索执行")
        print(f"  {C_YELLOW}/clear{C_RESET}                    清空控制台屏幕")
        print(f"  {C_YELLOW}/exit{C_RESET}                     安全退出终端")
        print(f"{C_CYAN}═════════════════════════════════════════════════════════════════{C_RESET}\n")

    def run_interactive(self):
        """进入 REPL 交互式循环"""
        self.render_header()
        self.render_dashboard()

        while True:
            try:
                prompt_str = f"{C_BOLD}{C_BLUE}Psyche [{self.current_speaker}] > {C_RESET}"
                user_line = input(prompt_str)
                should_continue = self.execute_command(user_line)
                if not should_continue:
                    break
            except (KeyboardInterrupt, EOFError):
                print(f"\n{C_YELLOW}收到中断信号，退出心智终端。{C_RESET}")
                break
            except Exception as e:
                print(f"{C_RED}[执行异常]: {e}{C_RESET}")


def create_client(server_url: str = "http://127.0.0.1:8000", force_local: bool = False, run_mode: str = "mock") -> tuple[PsycheClientBase, bool, str]:
    """根据网络与参数自适应创建客户端"""
    if not force_local:
        http_client = HttpPsycheClient(base_url=server_url)
        if http_client.is_connected():
            return http_client, True, server_url

    # 若无法连接远程或显式指定本地，则进入进程内直连
    local_client = LocalPsycheClient(run_mode=run_mode)
    return local_client, False, ""


def main():
    parser = argparse.ArgumentParser(description="Psyche Psychoanalytic Agent CLI")
    parser.add_argument("command", nargs="*", help="一键单次执行子命令 (若为空则进入交互式控制台)")
    parser.add_argument("--server", "-s", type=str, default="http://127.0.0.1:8000", help="Web UI 服务端地址 (默认 http://127.0.0.1:8000)")
    parser.add_argument("--local", "-l", action="store_true", help="强制使用本地免网进程内引擎 (不连接 HTTP 端口)")
    parser.add_argument("--mode", "-m", type=str, default="mock", choices=["mock", "openai", "gemini"], help="本地模式下的大模型模式")
    parser.add_argument("--speaker", type=str, default="Lu", help="交互发言人身份")

    args, rest_args = parser.parse_known_args()

    client, is_remote, s_url = create_client(server_url=args.server, force_local=args.local, run_mode=args.mode)
    cli = PsycheCLI(client=client, is_remote=is_remote, server_url=s_url)
    cli.current_speaker = args.speaker

    all_cmd = list(args.command) + list(rest_args)
    if all_cmd:
        # 单次命令执行模式，例如: python cli.py status
        raw_cmd = " ".join(all_cmd)
        cli.execute_command(raw_cmd)
    else:
        # 交互模式
        cli.run_interactive()


if __name__ == "__main__":
    main()
