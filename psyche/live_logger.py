"""
psyche/live_logger.py - 精神动力学心智透明实时认知日志缓冲中心
实时记录与全景追溯：
- 感知与刺激摄入 (perception)
- 潜意识张力与驱力激荡 (drive)
- 超我审判与大他者律令审查 (superego)
- 自我内心独白与深层思考 (thought)
- 具身动作与外部工具调用 (action)
- 对外真实言语投递 (speech)
- 持续运行切片推进与发呆休息 (task / rest)
"""
import time
import threading
from collections import deque
from typing import Dict, Any, List, Optional

class LiveCognitiveLogHub:
    def __init__(self, max_entries: int = 1000):
        self._entries = deque(maxlen=max_entries)
        self._counter = 0
        self._lock = threading.Lock()

    def record(
        self,
        category: str,
        title: str,
        summary: str,
        details: Optional[Dict[str, Any]] = None,
        level: str = "info",
        event_id: Optional[str] = None
    ) -> Dict[str, Any]:
        with self._lock:
            self._counter += 1
            now = time.time()
            entry = {
                "id": f"log_{int(now*1000)}_{self._counter}",
                "timestamp": now,
                "time_str": time.strftime("%H:%M:%S", time.localtime(now)),
                "category": category,  # thought, action, drive, superego, speech, task, rest, system
                "level": level,        # info, warn, error, success
                "title": title,
                "summary": summary,
                "event_id": event_id,
                "details": details or {}
            }
            self._entries.append(entry)
            return entry

    def query(
        self,
        since_ts: float = 0.0,
        limit: int = 150,
        category: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        with self._lock:
            results = []
            for item in reversed(self._entries):
                if item["timestamp"] <= since_ts:
                    break
                if category and category != "all" and item["category"] != category:
                    continue
                results.append(item)
                if len(results) >= limit:
                    break
            return list(reversed(results))

    def clear(self):
        with self._lock:
            self._entries.clear()

GLOBAL_LIVE_LOGS = LiveCognitiveLogHub()
