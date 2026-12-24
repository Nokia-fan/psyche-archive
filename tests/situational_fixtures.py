"""
tests/situational_fixtures.py - 情境行动与工具学习阶段 (A0-B3) 共用测试夹具

约束 (见 PSYCHE_下一阶段实施交接_情境行动与工具学习.md §3):
- 临时 SQLite / 状态文件 / 矩阵文件，测试结束删除；
- 不使用真实设备：QQ 设备为仿真模式，所有出站调用记录在 outbox 中，用“设备实际收到的调用次数”验收；
- 可控时钟：所有时间戳由测试显式注入 (OneBot payload.time / now_ts / custom_ts)；
- 后台心跳线程在构造后立即停止，避免真实时钟巡检干扰。
"""
import os
import sys
import time
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from config import RunMode, LLMConfig, DynamicHyperparams
from orchestrator import Orchestrator
from devices.registry import DeviceRegistry
from devices.qq.device import QQDevice, QQDeviceConfig

TEST_TZ = "Asia/Ulaanbaatar"   # 与 session_bindings 默认时区一致 (UTC+8)
BOT = "10001"
USER_A = "20001"
USER_B = "20002"


def local_ts(year: int, month: int, day: int, hour: int, minute: int = 0, tz: str = TEST_TZ) -> float:
    """按配置时区的本地钟生成 UTC 时间戳 (测试用可控时钟)"""
    return datetime(year, month, day, hour, minute, tzinfo=ZoneInfo(tz)).timestamp()


def day_ts(hour: int, minute: int = 0, day: int = 15) -> float:
    """固定测试日 2030-01-<day> 的本地时刻 (远离真实时钟，避免后台巡检误触)"""
    return local_ts(2030, 1, day, hour, minute)


class TempPsyche:
    """一次性 Psyche 测试环境：临时文件 + 仿真 QQ 设备 + 停止后台心跳"""

    def __init__(self, tag: str, allowed_users=None, db_file: str = None, state_file: str = None, matrix_file: str = None):
        uid = f"{tag}_{int(time.time()*1000)}_{uuid.uuid4().hex[:4]}"
        self.state_file = state_file or f"tests/temp_sit_state_{uid}.json"
        self.db_file = db_file or f"tests/temp_sit_db_{uid}.db"
        self.matrix_file = matrix_file or f"tests/temp_sit_matrix_{uid}.npy"
        self.allowed_users = allowed_users or [USER_A, USER_B]
        self.orch = None
        self.qq = None
        self.boot()

    def boot(self):
        """(重新) 构造内核；复用同一组临时文件即可模拟进程重启"""
        reg = DeviceRegistry()
        self.qq = QQDevice(QQDeviceConfig(bot_qq=BOT, allowed_users=list(self.allowed_users), enable_human_bubbles=False))
        reg.register(self.qq)
        self.orch = Orchestrator(
            dyn_params=DynamicHyperparams(embedding_dim=64),
            llm_config=LLMConfig(run_mode=RunMode.MOCK),
            state_file=self.state_file,
            db_file=self.db_file,
            matrix_file=self.matrix_file,
            auto_load=False,
            device_registry=reg,
        )
        self.orch.heartbeat.stop()
        return self.orch

    def restart(self):
        self.shutdown()
        return self.boot()

    @property
    def gw(self):
        return self.orch.external_gateway

    def shutdown(self):
        if self.orch is not None:
            try:
                self.orch.heartbeat.stop()
            except Exception:
                pass
            try:
                if getattr(self.orch, "deliberation_worker", None):
                    self.orch.deliberation_worker.stop()
            except Exception:
                pass

    def cleanup(self):
        self.shutdown()
        for f in [self.state_file, self.state_file + ".tmp", self.db_file, self.db_file + "-wal",
                  self.db_file + "-shm", self.matrix_file]:
            if os.path.exists(f):
                try:
                    os.remove(f)
                except Exception:
                    pass

    # ---- 设备实际收件记录 ----
    def device_sends(self, action_type: str = None, target: str = None):
        out = self.qq.get_outbox_history()
        if action_type:
            out = [c for c in out if c["action_type"] == action_type]
        if target:
            out = [c for c in out if c["target"] == target]
        return out

    # ---- 普通入站 (OneBot 私聊) ----
    def inbound(self, sender: str, text: str, ts: float, message_id=None):
        payload = {
            "post_type": "message",
            "message_type": "private",
            "sub_type": "friend",
            "message_id": message_id if message_id is not None else int(ts) % 10_000_000 + int(sender) % 997,
            "user_id": sender,
            "raw_message": text,
            "self_id": BOT,
            "time": ts,
            "sender": {"user_id": sender, "nickname": f"tester_{sender}"},
        }
        return self.gw.handle_inbound_message(payload)

    def session_of(self, sender: str) -> str:
        return f"sess_qq_{BOT}_{sender}"
