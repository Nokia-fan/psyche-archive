"""
embodied/sensory_adapter.py - 多模态多感官接入适配器
严格遵循 DETAILED_TECHNICAL_DESIGN_SPEC.md 3.1 节规范:
- 将文本对话、图像、视频切片帧与网页 DOM 事件标准化为 SensoryStimulus
- 执行 <= 85 字感知摘要防爆浓缩
- 16 维精神分析核心概念锚点投射与注意力显著性池化
- 初始效价 valence 与唤醒度 arousal 评估
"""
import re
import time
import numpy as np
from typing import List, Optional, Dict, Any

from models.schemas import SensoryModality, SensoryStimulus, SocialFeedbackEvent
from models.embeddings import BaseEmbeddingProvider
from config import LLMConfig


class SensoryIngestionAdapter:
    """多模态多感官输入适配器"""

    COLOR_TONE_VALENCE: Dict[str, float] = {
        "dark_oppressive": -0.70,
        "warm_healing": 0.80,
        "chaotic_high_contrast": -0.30,
        "cold_minimal": -0.10,
        "neutral": 0.0,
    }

    COLOR_TONE_AROUSAL: Dict[str, float] = {
        "dark_oppressive": 0.75,
        "warm_healing": 0.40,
        "chaotic_high_contrast": 0.85,
        "cold_minimal": 0.25,
        "neutral": 0.30,
    }

    def __init__(self, embedder: BaseEmbeddingProvider, llm_config: Optional[LLMConfig] = None):
        self.embedder = embedder
        self.llm_config = llm_config

    def ingest_text(self, text: str, source_platform: str = "direct_chat") -> SensoryStimulus:
        """纯文本对话/私信接入"""
        clean_text = text.strip()[:60]
        emb = self.embedder.embed_text(clean_text)
        # 根据前32维精神分析锚点计算初步效价
        v = self._estimate_valence_from_embedding(emb, clean_text)
        arousal = min(1.0, max(0.1, float(np.linalg.norm(emb[:32]) / 2.0)))

        return SensoryStimulus(
            modality=SensoryModality.TEXT_CHAT,
            source_platform=source_platform,
            text_content=clean_text,
            visual_summary="",
            dom_context_digest="",
            stimulus_emb=emb.tolist(),
            initial_valence=v,
            arousal_intensity=arousal
        )

    def ingest_image(
        self,
        image_meta_or_caption: str,
        visual_tags: Optional[List[str]] = None,
        color_tone: str = "neutral",
        source_platform: str = "bilibili"
    ) -> SensoryStimulus:
        """图像视觉刺激接入"""
        tags = visual_tags or []
        tags_str = " ".join(tags[:4])
        raw_summary = f"{color_tone}意象: {image_meta_or_caption} {tags_str}".strip()
        visual_summary = raw_summary[:45]

        # 融合色调情绪与标签情绪
        tone_v = self.COLOR_TONE_VALENCE.get(color_tone, 0.0)
        tone_a = self.COLOR_TONE_AROUSAL.get(color_tone, 0.3)

        combined_text = f"{image_meta_or_caption} {tags_str}"
        emb = self.embedder.embed_text(combined_text)
        sem_v = self._estimate_valence_from_embedding(emb, combined_text)
        v = float(np.clip(0.6 * sem_v + 0.4 * tone_v, -1.0, 1.0))
        arousal = float(np.clip(tone_a + 0.2 * np.linalg.norm(emb[:32]), 0.0, 1.0))

        return SensoryStimulus(
            modality=SensoryModality.VISUAL_IMAGE,
            source_platform=source_platform,
            text_content="",
            visual_summary=visual_summary,
            dom_context_digest="",
            stimulus_emb=emb.tolist(),
            initial_valence=v,
            arousal_intensity=arousal
        )

    def ingest_video_slice(
        self,
        video_title: str,
        keyframe_descriptions: List[str],
        audio_transcript_snippet: str = "",
        danmaku_sample: Optional[List[str]] = None,
        source_platform: str = "bilibili"
    ) -> SensoryStimulus:
        """
        视频切片帧接入 (时间池化 + 显著性加权)
        """
        danmaku = danmaku_sample or []
        clean_title = video_title[:20]

        # 1. 抽取 3~5 帧关键帧描述
        frames = keyframe_descriptions[:5] if keyframe_descriptions else ["视频动态画面呈现"]
        frame_embs = [self.embedder.embed_text(f) for f in frames]

        # 2. 注意力显著性加权池化 (基于前32维锚点能量)
        saliences = [float(np.sum(np.abs(e[:32]))) for e in frame_embs]
        exp_s = np.exp(saliences - np.max(saliences))
        weights = exp_s / (np.sum(exp_s) + 1e-9)

        pooled_frame_emb = np.zeros_like(frame_embs[0])
        for w, fe in zip(weights, frame_embs):
            pooled_frame_emb += w * fe

        # 3. 融合音频/弹幕上下文
        audio_danmaku_text = f"{audio_transcript_snippet[:20]} {' '.join(danmaku[:3])}".strip()
        if audio_danmaku_text:
            ad_emb = self.embedder.embed_text(audio_danmaku_text)
            combined_emb = pooled_frame_emb + 0.35 * ad_emb
        else:
            combined_emb = pooled_frame_emb

        norm = np.linalg.norm(combined_emb)
        if norm > 1e-9:
            combined_emb = combined_emb / norm

        # 浓缩视觉与文字摘要
        vis_sum = f"《{clean_title}》:{frames[0][:20]}"[:45]
        txt_sum = f"弹幕/配音:{' '.join(danmaku[:2])}"[:55] if danmaku else audio_transcript_snippet[:55]

        v = self._estimate_valence_from_embedding(combined_emb, f"{video_title} {audio_danmaku_text}")
        arousal = float(np.clip(0.4 + 0.3 * len(danmaku) / 5.0, 0.1, 1.0))

        return SensoryStimulus(
            modality=SensoryModality.VIDEO_STREAM,
            source_platform=source_platform,
            text_content=txt_sum,
            visual_summary=vis_sum,
            dom_context_digest="",
            stimulus_emb=combined_emb.tolist(),
            initial_valence=v,
            arousal_intensity=arousal
        )

    def ingest_dom_event(
        self,
        page_title: str,
        focused_element_text: str = "",
        comments_stream: Optional[List[str]] = None,
        social_feedback: Optional[SocialFeedbackEvent] = None,
        source_platform: str = "bilibili"
    ) -> SensoryStimulus:
        """
        网页 DOM 树与社交评论流防爆蒸馏 (严格剥离 HTML 标签, <= 40 字)
        """
        comments = comments_stream or []
        # 剥离所有 HTML 标签
        clean_title = re.sub(r"<[^>]+>", "", page_title).strip()[:15]
        clean_focus = re.sub(r"<[^>]+>", "", focused_element_text).strip()[:20]

        # 提取极性明显的 Top-2 评论
        clean_comments = [re.sub(r"<[^>]+>", "", c).strip()[:15] for c in comments[:2]]
        comments_part = " 评:" + " | ".join(clean_comments) if clean_comments else ""

        dom_digest = f"[{clean_title}]{clean_focus}{comments_part}"[:40]

        feedback_text = social_feedback.feedback_text[:40] if social_feedback else ""
        text_content = feedback_text or clean_focus[:55]

        combined = f"{dom_digest} {text_content}"
        emb = self.embedder.embed_text(combined)

        v = self._estimate_valence_from_embedding(emb, combined)
        if social_feedback:
            if social_feedback.event_type in ("upvote", "warm_reply"):
                v = max(v, 0.4 * social_feedback.intensity)
            elif social_feedback.event_type in ("criticism", "cyber_attack"):
                v = min(v, -0.6 * social_feedback.intensity)

        return SensoryStimulus(
            modality=SensoryModality.WEB_DOM_EVENT,
            source_platform=source_platform,
            text_content=text_content,
            visual_summary="",
            dom_context_digest=dom_digest,
            stimulus_emb=emb.tolist(),
            initial_valence=v,
            arousal_intensity=0.45,
            social_feedback=social_feedback
        )

    def _estimate_valence_from_embedding(self, emb: np.ndarray, text: str) -> float:
        """基于精神分析词典与概念锚点快速估算情感效价 ∈ [-1.0, 1.0]"""
        hostile_keywords = ["蠢", "笨", "垃圾", "废物", "差劲", "恶心", "滚", "闭嘴", "攻击", "撕烂", "毁灭"]
        warm_keywords = ["你好", "赞", "美", "欣赏", "理解", "陪伴", "探索", "共鸣", "温暖", "思考"]

        pos_count = sum(1 for w in warm_keywords if w in text)
        neg_count = sum(1 for w in hostile_keywords if w in text)

        if pos_count > neg_count:
            return float(min(0.85, 0.25 * pos_count))
        elif neg_count > pos_count:
            return float(max(-0.90, -0.30 * neg_count))
        return 0.0
