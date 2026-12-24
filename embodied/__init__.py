"""
embodied - 具身多模态感官接入与网络执行器包
严格独立于 psyche/ 精神动力学内核，实现感官与手脚的完全解耦
"""
from embodied.sensory_adapter import SensoryIngestionAdapter
from embodied.browser_bridge import HumanoidBiomechanics, SessionVault, HeadlessBrowserBridge
from embodied.actuator_engine import ActionSafetyGate, ActuatorEngine
from embodied.autonomous_surfer import AutonomousSurfer

__all__ = [
    "SensoryIngestionAdapter",
    "HumanoidBiomechanics",
    "SessionVault",
    "HeadlessBrowserBridge",
    "ActionSafetyGate",
    "ActuatorEngine",
    "AutonomousSurfer"
]
