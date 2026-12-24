"""
psyche/agy_bridge.py - Antigravity (AGY) 智能体人机协同中枢桥接器
实现当心智智能体遇到复杂外部任务、环境障碍或需要代码工程协助时：
1. 提交结构化 AGY 协同工单 (AGY Collaboration Ticket)
2. 维护工单队列 (Pending / In Progress / Resolved / Rejected)
3. 协同闭环反哺：当 AGY 或人工专家解决工单后，将解决方案作为高重要性、正效价的记忆痕迹
   沉淀进海马体休眠池与自传档案中，实现终身长效学习。
"""

import os
import json
import time
from typing import Dict, Any, List, Optional
from pydantic import BaseModel, Field

AGY_TASKS_FILE = "psyche/agy_tasks.json"

class AGYTask(BaseModel):
    task_id: str = Field(default_factory=lambda: f"agy_task_{int(time.time() * 1000)}")
    created_at: float = Field(default_factory=time.time)
    source: str = Field(default="agent", description="来源: agent 或 user")
    intent: str = Field(description="任务意图/摘要 (<= 30 字)")
    task_description: str = Field(description="详细任务要求、报错日志或上下文 (<= 500 字)")
    priority: str = Field(default="normal", description="优先级: low, normal, high, urgent")
    status: str = Field(default="PENDING", description="状态: PENDING, IN_PROGRESS, RESOLVED, REJECTED")
    assigned_to: str = Field(default="Antigravity", description="处理方")
    resolution: Optional[str] = Field(default=None, description="AGY 最终解决方案或反馈")
    resolved_at: Optional[float] = None

class AGYCollaborationHub:
    def __init__(self, tasks_file: str = AGY_TASKS_FILE):
        self.tasks_file = tasks_file
        self.tasks: List[AGYTask] = []
        self._load_tasks()

    def _load_tasks(self):
        if os.path.exists(self.tasks_file):
            try:
                with open(self.tasks_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    self.tasks = [AGYTask(**item) for item in data]
            except Exception:
                self.tasks = []
        else:
            self.tasks = []

    def _save_tasks(self):
        tmp_path = self.tasks_file + ".tmp"
        try:
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump([t.model_dump() for t in self.tasks], f, ensure_ascii=False, indent=2)
            if os.path.exists(self.tasks_file):
                os.replace(tmp_path, self.tasks_file)
            else:
                os.rename(tmp_path, self.tasks_file)
        except Exception:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except Exception:
                    pass

    def create_task(self, intent: str, task_description: str, priority: str = "normal", source: str = "agent") -> AGYTask:
        """创建一条新的 AGY 协同请求"""
        task = AGYTask(
            intent=intent[:35],
            task_description=task_description[:600],
            priority=priority,
            source=source
        )
        self.tasks.insert(0, task)
        self._save_tasks()
        return task

    def list_tasks(self, status: Optional[str] = None) -> List[Dict[str, Any]]:
        """列出工单列表"""
        filtered = self.tasks
        if status:
            filtered = [t for t in filtered if t.status == status]
        return [t.model_dump() for t in filtered]

    def resolve_task(self, task_id: str, resolution: str, orchestrator: Any = None) -> Optional[Dict[str, Any]]:
        """
        解决指定的 AGY 工单，并将经验沉淀反哺回海马体
        """
        target: Optional[AGYTask] = None
        for t in self.tasks:
            if t.task_id == task_id:
                target = t
                break
        
        if not target:
            return None

        target.status = "RESOLVED"
        target.resolution = resolution
        target.resolved_at = time.time()
        self._save_tasks()

        # 闭环反哺：沉淀为海马体高权重记忆痕迹
        if orchestrator and hasattr(orchestrator, "vault"):
            try:
                summary = f"AGY协同经验: 针对'{target.intent}'，已通过方案有效解决"
                cues = ["AGY协同", "经验总结", target.intent[:6]]
                orchestrator.vault.add_explicit_memory(
                    summary=summary,
                    cues=cues,
                    monologue=f"在 AGY 协作指导下攻克了'{target.intent}'，内在掌控感得到提升。",
                    affect_valence=0.75,
                    importance_weight=0.88
                )
                orchestrator.save_state()
            except Exception:
                pass

        return target.model_dump()

    def update_task_status(self, task_id: str, status: str) -> Optional[Dict[str, Any]]:
        for t in self.tasks:
            if t.task_id == task_id:
                t.status = status
                self._save_tasks()
                return t.model_dump()
        return None
