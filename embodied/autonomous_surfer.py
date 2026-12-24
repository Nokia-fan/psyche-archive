"""
embodied/autonomous_surfer.py - 自主内驱网络冲浪循环
严格遵循 DETAILED_TECHNICAL_DESIGN_SPEC.md 3.3 节规范:
- 计算内源冲浪冲动指数 I_surf(t) = d_cur * ObjetA.hunger + 0.35 * max(0, d_conn - d_nirv)
- 基于拉康对象 a 与能指网络自主合成探索命题
- 驱动“搜索 -> 观看多模态感知 -> 心智决策 -> 评论/默读”四步闭环
- 饥渴度阶段性微调，永不归零
"""
import re
import time
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple

from models.schemas import (
    SensoryStimulus,
    SensoryModality,
    EmbodiedAction,
    EmbodiedActionParams,
    BrowserOperationType,
    BreakerStateEnum,
    EgoOutput
)


class RealCircuitBreaker:
    """实在界安全熔断保护器"""
    def __init__(self):
        self.is_open: bool = False
        self.reason: Optional[str] = None

    def trip(self, reason: str = "实在界熔断触发"):
        self.is_open = True
        self.reason = reason

    def reset(self):
        self.is_open = False
        self.reason = None


class AutonomousSurfer:
    """心跳与内驱冲浪循环执行器"""

    def __init__(self, orchestrator_ref=None, theta_surf: float = 0.42):
        self.orchestrator = orchestrator_ref
        self.theta_surf = theta_surf
        self.surf_history: List[Dict[str, Any]] = []
        self.circuit_breaker = RealCircuitBreaker()

    def calculate_surf_impulse(self) -> float:
        """
        计算内源性冲浪冲动指数:
        I_surf(t) = d_cur * ObjetA.hunger + 0.35 * max(0, d_conn - d_nirv)
        """
        if not self.orchestrator:
            return 0.0

        drives = self.orchestrator.id_engine.state.drives
        d_cur = drives.eros_curiosity
        d_conn = drives.eros_connection
        d_nirv = drives.thanatos_nirvana

        hunger = 0.65
        if hasattr(self.orchestrator, "objet_a") and self.orchestrator.objet_a:
            hunger = getattr(self.orchestrator.objet_a, "unsatisfied_intensity", 0.65)
        elif hasattr(self.orchestrator.vault, "profile") and self.orchestrator.vault.profile:
            hunger = self.orchestrator.vault.profile.objet_petit_a.unsatisfied_intensity

        conn_bonus = 0.35 * max(0.0, d_conn - d_nirv)
        impulse = d_cur * hunger + conn_bonus
        return round(float(impulse), 3)

    def compute_surfing_motivation(self) -> float:
        """冲浪动机指数别名"""
        return self.calculate_surf_impulse()

    def can_surf(self) -> Tuple[bool, float]:
        """判定当前是否满足自主冲浪条件"""
        if not self.orchestrator:
            return False, 0.0

        breaker_state = getattr(self.orchestrator.jouissance_breaker, "state", BreakerStateEnum.NORMAL)
        if breaker_state != BreakerStateEnum.NORMAL:
            return False, 0.0

        impulse = self.calculate_surf_impulse()
        return (impulse >= self.theta_surf), impulse

    def run_surf_cycle(
        self,
        force: bool = False,
        target_platform: str = "bilibili"
    ) -> Dict[str, Any]:
        """执行自主冲浪四步闭环"""
        if not self.orchestrator:
            return {"triggered": False, "status": "failed", "reason": "No orchestrator attached"}

        mode = getattr(getattr(self.orchestrator, "llm_config", None), "run_mode", "mock")
        if getattr(mode, "value", mode) in ("openai", "gemini"):
            return {"triggered": False, "status": "unavailable", "source_type": "synthetic_fixture",
                    "reason": "旧冲浪器仅提供构造素材；真实网页探索尚未接入此入口，未执行浏览或写入经历"}

        should_surf, impulse = self.can_surf()
        if not should_surf and not force:
            return {
                "triggered": False,
                "status": "skipped",
                "surf_impulse": impulse,
                "threshold": self.theta_surf,
                "reason": "Impulse below threshold and force=False"
            }

        # ---------------- Step 1: 核心匮乏命题检索词生成 ----------------
        objet_a = getattr(self.orchestrator, "objet_a", None) or self.orchestrator.vault.profile.objet_petit_a
        core_query = self._synthesize_search_query(objet_a)

        # ---------------- Step 2: 具身浏览器搜索与多模态感知采集 ----------------
        # 模拟/真实搜索该命题，获取视频切片帧与弹幕
        video_title, keyframes, transcript, danmaku = self._simulate_or_fetch_web_content(core_query, target_platform)

        # 通过 SensoryIngestionAdapter 浓缩多模态输入
        sensory_stimulus = self.orchestrator.sensory_adapter.ingest_video_slice(
            video_title=video_title,
            keyframe_descriptions=keyframes,
            audio_transcript_snippet=transcript,
            danmaku_sample=danmaku,
            source_platform=target_platform
        )

        # ---------------- Step 3: 心智体验与社交姿态决策 ----------------
        ego_output: EgoOutput = self.orchestrator.step(sensory_stimulus)

        # ---------------- Step 4: 匮乏微调与日志归档 ----------------
        # 冲浪后饥渴度回落 Δhunger = -0.12 (下界 >= 0.25)
        new_hunger = max(0.25, objet_a.unsatisfied_intensity - 0.12)
        objet_a.unsatisfied_intensity = round(new_hunger, 3)

        record = {
            "surf_id": f"surf_{int(time.time()*1000)}",
            "timestamp": time.time(),
            "surf_impulse": impulse,
            "query": core_query,
            "platform": target_platform,
            "video_title": video_title,
            "monologue": ego_output.monologue,
            "speech": ego_output.speech,
            "action": ego_output.action.model_dump() if ego_output.action else None,
            "action_result": ego_output.action_result.model_dump() if ego_output.action_result else None
        }
        self.surf_history.append(record)
        if len(self.surf_history) > 20:
            self.surf_history.pop(0)

        return {
            "status": "completed",
            "triggered": True,
            "surf_impulse": impulse,
            "query": core_query,
            "target_video": video_title,
            "stimulus": sensory_stimulus.model_dump(),
            "ego_speech": ego_output.speech,
            "monologue": ego_output.monologue,
            "ego_output": ego_output.model_dump(),
            "action_result": ego_output.action_result.model_dump() if ego_output.action_result else None,
            "new_hunger": new_hunger
        }

    def _synthesize_search_query(self, objet_a) -> str:
        """基于对象 a 与能指网络节点合成搜索关键词"""
        seed = getattr(objet_a, "epistemic_question_seed", "秩序与自由的边界")
        if "内核" in seed or "究竟" in seed:
            candidates = ["存在主义哲学 孤独隐喻", "现代艺术与心理防御", "规则边界与认知自律", "人工智能与人性思考"]
        else:
            candidates = [seed[:12], "深度思辨 艺术与美学", "群体社会心理学 秩序"]

        return candidates[int(time.time()) % len(candidates)]

    def _simulate_or_fetch_web_content(self, query: str, platform: str) -> Tuple[str, List[str], str, List[str]]:
        """仿真/获取社区视频切片与弹幕"""
        video_title = f"探讨【{query[:10]}】的深层认知与社会映射"
        keyframes = [
            f"画面呈现出冷峻色调的都市街景与孤独背影，隐喻对{query[:6]}的追问",
            "黑白高对比的几何线条交错，象征大他者秩序的森严与理性",
            "微光穿透迷雾，镜头定格在深思的特写，氛围沉稳舒缓"
        ]
        transcript = f"真正的自我并非无拘无束的狂乱，而是在理解了{query[:8]}之后建立的从容。"
        danmaku = ["说得太透彻了", "直击内心", "很有哲学深度", "mark慢慢品"]
        return video_title, keyframes, transcript, danmaku

    def fetch_local_knowledge_stimulus(self, workspace_root: str = ".") -> Optional[SensoryStimulus]:
        """
        从工作区或指定知识库目录中自主抽取一段真实文档段落，
        严格封装为 SensoryStimulus(modality=SensoryModality.INTERNAL_SURF, source_platform=..., text_content=...)
        送入认知内核，驱动闲暇自主学习与能指生长。
        """
        root_path = Path(workspace_root)
        md_files = sorted(root_path.glob("*.md")) + sorted(root_path.glob("docs/*.md"))
        if not md_files:
            return None

        cursor = getattr(self, "_surf_cursor", 0)
        target_file = md_files[cursor % len(md_files)]
        self._surf_cursor = cursor + 1
        try:
            content = target_file.read_text(encoding="utf-8", errors="ignore")
            paragraphs = [
                p.strip() for p in re.split(r"\n\s*\n", content)
                if len(p.strip()) >= 40 and not p.strip().startswith("```")
            ]
            if not paragraphs:
                return None
            chosen = paragraphs[cursor % len(paragraphs)][:240]
            return SensoryStimulus(
                modality=SensoryModality.INTERNAL_SURF,
                source_platform=f"local_corpus:{target_file.name}",
                text_content=f"[自主知识冲浪:{target_file.name}] {chosen}",
                dom_context_digest=str(target_file)
            )
        except Exception:
            return None
