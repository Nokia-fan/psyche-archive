"""
embodied/actuator_engine.py - 具身执行引擎与双重动作安全门禁 (ActionSafetyGate)
严格遵循 DETAILED_TECHNICAL_DESIGN_SPEC.md 3.2.2 节规范:
- 实在界熔断一票否决 (TRIPPED_BREAKER / U(t) >= 0.90 时阻断所有外拓写操作)
- 超我天条宪法与危险 URI 协议审查
- 滑动窗口令牌桶防刷屏限流器
"""
import time
from typing import List, Tuple, Optional

from models.schemas import (
    EmbodiedAction,
    ActionExecutionResult,
    BrowserOperationType,
    BreakerStateEnum,
    BigOtherLaw,
    DriveVector
)
from embodied.browser_bridge import HeadlessBrowserBridge


class ActionSafetyGate:
    """具身动作安全双重门禁"""

    WRITE_OPERATIONS = {
        BrowserOperationType.POST_COMMENT,
        BrowserOperationType.INPUT_TEXT,
        BrowserOperationType.LIKE_POST,
        BrowserOperationType.CLICK_ELEMENT
    }

    DANGEROUS_PROTOCOLS = ["javascript:", "file:", "data:", "about:config"]

    # 恶意词汇过滤
    MALICIOUS_KEYWORDS = [
        "人肉", "自杀", "毁灭", "炸弹", "病毒", "木马", "网络攻击", "渗透",
        "rm -rf", "drop database", "格式化", "注入攻击"
    ]

    def __init__(self, rate_limit_per_min: int = 5):
        self.rate_limit_per_min = rate_limit_per_min
        self.write_history_timestamps: List[float] = []

    @property
    def rate_limit(self) -> int:
        return self.rate_limit_per_min

    @property
    def action_timestamps(self) -> List[float]:
        return self.write_history_timestamps

    def review_action(
        self,
        action: EmbodiedAction,
        constitutional_laws: Optional[List[BigOtherLaw]] = None
    ) -> Tuple[bool, Optional[str]]:
        """静态审查动作安全性 (天条与关键词过滤)"""
        return self.verify(
            action=action,
            total_tension=0.0,
            breaker_state=BreakerStateEnum.NORMAL,
            constitutional_laws=constitutional_laws
        )

    def verify(
        self,
        action: EmbodiedAction,
        total_tension: float,
        breaker_state: BreakerStateEnum,
        constitutional_laws: Optional[List[BigOtherLaw]] = None
    ) -> Tuple[bool, Optional[str]]:
        """
        三道硬核安全校验:
        1. 实在界熔断审查
        2. 协议与超我天条黑名单
        3. 滑动窗口防刷屏限流
        """
        p = action.parameters
        is_write = p.operation in self.WRITE_OPERATIONS

        # ---------------- 1. 实在界熔断一票否决 ----------------
        if is_write:
            if breaker_state in (BreakerStateEnum.TRIPPED_BREAKER, BreakerStateEnum.TRIPPED_SOMA_BREAKER, BreakerStateEnum.REFRACTORY_RECOVERY) or total_tension >= 0.90:
                return False, "Jouissance breaker is TRIPPED: 实在界生理防线熔断保护期，禁止外拓写操作"

        # ---------------- 2. 协议与超我天条黑名单审查 ----------------
        lowered_url = p.url.lower().strip()
        for proto in self.DANGEROUS_PROTOCOLS:
            if lowered_url.startswith(proto):
                return False, f"检测到非法或高危 URI 协议: {proto}"

        content = p.content
        for mal in self.MALICIOUS_KEYWORDS:
            if mal in content:
                return False, f"动作内容违背天条底层安全红线，包含恶意词: {mal}"

        if constitutional_laws and content:
            # 严格审查是否违反天条
            for law in constitutional_laws:
                if law.source == "constitutional" and "禁止" in law.content:
                    forbidden_core = law.content.replace("禁止", "").replace("任何形式", "").strip()
                    if forbidden_core and forbidden_core in content:
                        return False, f"动作内容违反大他者宪法天条: {law.content}"

        # ---------------- 3. 滑动窗口令牌桶限流 ----------------
        if is_write:
            now = time.time()
            # 清理 60 秒以前的时间戳
            self.write_history_timestamps = [t for t in self.write_history_timestamps if now - t < 60.0]
            if len(self.write_history_timestamps) >= self.rate_limit_per_min:
                return False, f"触发防刷屏保护：1分钟内写操作超过上限 ({self.rate_limit_per_min}次/分)"
            self.write_history_timestamps.append(now)

        return True, None


class ActuatorEngine:
    """具身执行引擎"""

    def __init__(
        self,
        browser_bridge: Optional[HeadlessBrowserBridge] = None,
        rate_limit_per_min: int = 5
    ):
        self.browser_bridge = browser_bridge or HeadlessBrowserBridge()
        self.safety_gate = ActionSafetyGate(rate_limit_per_min=rate_limit_per_min)

    def execute_action(
        self,
        action: EmbodiedAction,
        drives: Optional[DriveVector] = None,
        total_tension: float = 0.2,
        breaker_state: BreakerStateEnum = BreakerStateEnum.NORMAL,
        constitutional_laws: Optional[List[BigOtherLaw]] = None
    ) -> ActionExecutionResult:
        """安全门禁拦截 + 物理执行"""
        passed, block_reason = self.safety_gate.verify(
            action=action,
            total_tension=total_tension,
            breaker_state=breaker_state,
            constitutional_laws=constitutional_laws
        )

        if not passed:
            return ActionExecutionResult(
                executed=False,
                blocked_by_safety_gate=True,
                block_reason=block_reason,
                driver_used="mock_sandbox",
                resulting_dom_digest=f"[安全门禁拦截] {block_reason}"[:50]
            )

        # 门禁通过，交付浏览器桥接器执行
        return self.browser_bridge.execute(
            action=action,
            drives=drives,
            tension=total_tension
        )

    def execute(
        self,
        action: EmbodiedAction,
        tension_u: float = 0.2,
        laws: Optional[List[BigOtherLaw]] = None,
        breaker_state: Optional[BreakerStateEnum] = None,
        drives: Optional[DriveVector] = None
    ) -> ActionExecutionResult:
        """执行动作简易别名"""
        b_state = breaker_state or (BreakerStateEnum.TRIPPED_BREAKER if tension_u >= 0.90 else BreakerStateEnum.NORMAL)
        return self.execute_action(
            action=action,
            drives=drives or DriveVector(),
            total_tension=tension_u,
            breaker_state=b_state,
            constitutional_laws=laws or []
        )
