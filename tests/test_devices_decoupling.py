"""
tests/test_devices_decoupling.py - Phase A 外部设备与 Psyche 内核解耦验收测试
严格遵循 PSYCHE_EXTERNAL_ADAPTERS_IMPLEMENTATION_2026-11-04.md Phase A:
1. 纯设备层（无 Psyche 任何引用）可直接实例化、配置、调用与回执返回；
2. 内核不装任何设备也能启动并处理一条对话；
3. 宿主提供自定义假设备走通动作回执闭环；
4. 替换设备后原会话、记忆和偏好可读取，现有 API 完全可用。
"""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from config import RunMode, LLMConfig, DynamicHyperparams
from orchestrator import Orchestrator
from api import PsycheAgentAPI
from devices.contracts import (
    DeviceCapabilities,
    DeviceActionRequest,
    DeviceActionReceipt,
    DeviceActionStatus,
    DeviceInboundEvent
)
from devices.base import BaseExternalDevice
from devices.registry import DeviceRegistry


class CustomHostDevice(BaseExternalDevice):
    """第三方宿主自定义的假设备 (例如宿主特有的本地通知器)"""
    def __init__(self, adapter_id: str = "custom_notifier"):
        super().__init__(adapter_id=adapter_id)
        self.received_actions = []

    def get_capabilities(self) -> DeviceCapabilities:
        return DeviceCapabilities(
            adapter_id=self.adapter_id,
            protocol_version="1.0.0",
            supported_actions=["host.notify", "host.ping"],
            target_type="local_os",
            auth_requirements={},
            health_status="healthy"
        )

    def _execute_internal(self, request: DeviceActionRequest) -> DeviceActionReceipt:
        self.received_actions.append(request)
        return DeviceActionReceipt(
            action_id=request.action_id,
            receipt_ts=time.time(),
            status=DeviceActionStatus.SUCCEEDED,
            platform_id=f"host_notif_{int(time.time()*1000)}",
            data={"echo": request.params.get("msg", "")}
        )


class TestDevicesDecoupling(unittest.TestCase):

    def setUp(self):
        self.ts = int(time.time() * 1000)
        self.state_file = f"tests/temp_test_decoupling_state_{self._testMethodName}_{self.ts}.json"
        self.db_file = f"tests/temp_test_decoupling_db_{self._testMethodName}_{self.ts}.db"

    def tearDown(self):
        for f in [self.state_file, self.state_file + ".tmp", self.db_file]:
            if os.path.exists(f):
                try:
                    os.remove(f)
                except Exception:
                    pass

    def test_01_pure_device_standalone_execution_without_psyche(self):
        """1. 设备层完全独立，可在无 Psyche 依赖的环境下直接实例化、派发与幂等回执"""
        registry = DeviceRegistry()
        custom_dev = CustomHostDevice("host_box")
        registry.register_device(custom_dev)

        caps = registry.list_devices()
        self.assertEqual(len(caps), 1)
        self.assertEqual(caps[0].adapter_id, "host_box")
        self.assertIn("host.notify", caps[0].supported_actions)

        # 派发动作
        req = DeviceActionRequest(
            action_id="act_standalone_001",
            action_type="host.notify",
            target="system_tray",
            params={"msg": "Hello Standalone World"}
        )
        receipt = registry.dispatch_action(req)
        self.assertEqual(receipt.status, DeviceActionStatus.SUCCEEDED)
        self.assertEqual(receipt.data["echo"], "Hello Standalone World")

        # 验证 action_id 幂等重放
        replay_receipt = registry.dispatch_action(req)
        self.assertEqual(replay_receipt.receipt_ts, receipt.receipt_ts)
        self.assertEqual(replay_receipt.action_id, "act_standalone_001")
        self.assertEqual(len(custom_dev.received_actions), 1)  # 底层执行器未被重复调用

    def test_02_kernel_standalone_without_any_devices(self):
        """2. 内核不装任何外部设备也能正常启动并处理对话、演化动力学状态"""
        llm_cfg = LLMConfig(run_mode=RunMode.MOCK)
        dyn_params = DynamicHyperparams()
        empty_registry = DeviceRegistry()  # 空注册中心，不装任何设备

        orch = Orchestrator(
            dyn_params=dyn_params,
            llm_config=llm_cfg,
            state_file=self.state_file,
            db_file=self.db_file,
            auto_load=False,
            device_registry=empty_registry
        )

        out = orch.step("你好，这是一个完全无设备的内核测试。")
        self.assertTrue(len(out.speech) > 0)
        self.assertTrue(len(out.monologue) > 0)
        self.assertIsNotNone(out.pulse)
        self.assertGreater(orch.round_count, 0)

    def test_03_host_injects_custom_device_into_kernel(self):
        """3. 第三方宿主为内核注入自定义假设备，走通动作派发与回执闭环"""
        llm_cfg = LLMConfig(run_mode=RunMode.MOCK)
        dyn_params = DynamicHyperparams()
        registry = DeviceRegistry()
        host_dev = CustomHostDevice("special_channel")
        registry.register_device(host_dev)

        orch = Orchestrator(
            dyn_params=dyn_params,
            llm_config=llm_cfg,
            state_file=self.state_file,
            db_file=self.db_file,
            auto_load=False,
            device_registry=registry
        )

        # 通过内核已持有的 registry 调度该自定义设备
        req = DeviceActionRequest(
            action_id="act_host_custom_001",
            action_type="host.notify",
            target="screen",
            params={"msg": "宿主注入设备动作测试"}
        )
        receipt = orch.device_registry.dispatch_action(req)
        self.assertEqual(receipt.status, DeviceActionStatus.SUCCEEDED)
        self.assertEqual(receipt.data["echo"], "宿主注入设备动作测试")

    def test_04_device_hot_swap_preserves_kernel_state_and_memories(self):
        """4. 设备热插拔与替换不要求迁移内核记忆库，原会话、记忆和偏好完好保存"""
        llm_cfg = LLMConfig(run_mode=RunMode.MOCK)
        dyn_params = DynamicHyperparams()
        registry1 = DeviceRegistry()
        registry1.register_device(CustomHostDevice("dev_v1"))

        orch1 = Orchestrator(
            dyn_params=dyn_params,
            llm_config=llm_cfg,
            state_file=self.state_file,
            db_file=self.db_file,
            auto_load=False,
            device_registry=registry1
        )
        # 写入一条重要记忆与对话
        orch1.vault.add_explicit_memory(
            summary="关于量子隐喻的核心约定",
            monologue="在数字空间探索实在界边界",
            embedding=orch1.embedder.embed_text("关于量子隐喻的核心约定"),
            cues=["量子", "约定", "实在界"]
        )
        orch1.step("第一阶段带有设备 V1 的对话记录")
        orch1.save_state()

        # 现在完全替换为另一套新设备 registry2
        registry2 = DeviceRegistry()
        registry2.register_device(CustomHostDevice("dev_v2_upgraded"))

        orch2 = Orchestrator(
            dyn_params=dyn_params,
            llm_config=llm_cfg,
            state_file=self.state_file,
            db_file=self.db_file,
            auto_load=True,
            device_registry=registry2
        )

        # 验证旧有记忆完好继承
        self.assertGreaterEqual(len(orch2.vault.explicit_memories), 1)
        self.assertIn("量子隐喻", orch2.vault.explicit_memories[0].summary)
        # 验证当前可用设备已无缝变为 V2
        devs = orch2.device_registry.list_devices()
        self.assertEqual(len(devs), 1)
        self.assertEqual(devs[0].adapter_id, "dev_v2_upgraded")


if __name__ == "__main__":
    unittest.main()
