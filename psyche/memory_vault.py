"""
psyche/memory_vault.py - v2.0 海马体分层记忆与动态再巩固系统
严格遵守:
1. 三层记忆拓扑:
   - self.profile: AutobiographicalProfile (常驻工作意识, <=80 Tokens)
   - self.dormant_traces: Dict[str, MemoryTrace] (无限容量情节休眠池, 0 Token 待机)
   - self._cue_index: Dict[str, Set[str]] (毫秒级倒排线索索引)
   - self.repressed_memories: List[MemoryTrace] (潜意识创伤库, 带有张力电荷 Q)
2. 零 Token 确定性线索自动提取 (extract_cues)
3. 双轨联想激活算子 (retrieve_dual_track_memories): 外部线索轨 + 内部独白自由联想轨
4. 动态记忆再巩固机制 (reconsolidate_active_traces): 效价迁移、创伤消解、摘要重构与常青扩充
5. 完整向下兼容: 保留 explicit_memories 属性与全部 v1.0 接口
"""
import re
import math
import time
import numpy as np
from typing import List, Dict, Set, Tuple, Optional, Any
from models.schemas import MemoryTrace, AutobiographicalProfile, RecallRecord
from models.embeddings import SEMANTIC_ANCHOR_CLUSTERS
from config import DynamicHyperparams, DEFAULT_DYNAMICS

CHINESE_STOPWORDS = {
    "的", "了", "在", "是", "我", "你", "他", "她", "它", "们", "这", "那", "个",
    "就", "都", "要", "会", "能", "也", "和", "与", "对", "吧", "呢", "吗", "啊",
    "哦", "呀", "着", "且", "但", "而", "并", "甚至", "因为", "所以", "如果", "虽然",
    "关于", "对于", "我们", "你们", "他们", "自己", "一个", "没有", "不是", "还是"
}

def _calc_cosine(v1: np.ndarray, v2: np.ndarray) -> float:
    """容错余弦相似度计算"""
    if len(v1) == 0 or len(v2) == 0:
        return 0.0
    arr1 = np.array(v1, dtype=np.float64)
    arr2 = np.array(v2, dtype=np.float64)
    if len(arr1) != len(arr2):
        if len(arr1) < len(arr2):
            arr1 = np.pad(arr1, (0, len(arr2) - len(arr1)))
        else:
            arr1 = arr1[:len(arr2)]
    n1 = np.linalg.norm(arr1)
    n2 = np.linalg.norm(arr2)
    if n1 < 1e-9 or n2 < 1e-9:
        return 0.0
    return float(np.dot(arr1, arr2) / (n1 * n2))


class MemoryVault:
    def __init__(
        self,
        params: DynamicHyperparams = DEFAULT_DYNAMICS,
        max_explicit: int = 50,
        max_repressed: int = 30
    ):
        self.params = params
        self.max_repressed = max_repressed

        # 常驻自传核心档案 (<= 80 Tokens)
        self.profile: AutobiographicalProfile = AutobiographicalProfile()

        # 情节线索休眠池 (无限容量, 0 Token 待机)
        self.dormant_traces: Dict[str, MemoryTrace] = {}

        # 毫秒级倒排线索索引: cue.lower() -> Set[mem_id]
        self._cue_index: Dict[str, Set[str]] = {}

        # 潜意识压抑创伤库 (带有张力电荷 Q)
        self.repressed_memories: List[MemoryTrace] = []

        # 当前轮次工作记忆激活集 (Top-2)
        self.active_working_traces: List[MemoryTrace] = []

        # 经历追溯记录: 分开追溯进入提示词的经历与仅改变驱力的经历
        self.last_retrieval_provenance: Dict[str, Any] = {
            "in_prompt_ids": [],
            "drive_only_ids": [],
            "mode": "dual_track",
            "hit_reasons": {},
            "candidate_ids": []
        }
        self.last_repressed_resonances: List[Dict[str, Any]] = []
        self.last_recall_record: Optional[RecallRecord] = None

    # -------------------------------------------------------------------------
    # 向下兼容 explicit_memories 属性 (保证旧代码/测试直接读写不报错)
    # -------------------------------------------------------------------------
    @property
    def explicit_memories(self) -> List[MemoryTrace]:
        return list(self.dormant_traces.values())

    @explicit_memories.setter
    def explicit_memories(self, traces: List[MemoryTrace]):
        self.dormant_traces = {m.mem_id: m for m in traces}
        self.refresh_cue_index()

    # -------------------------------------------------------------------------
    # 线索索引维护
    # -------------------------------------------------------------------------
    def _add_to_cue_index(self, mem_id: str, cues: List[str]):
        for cue in cues:
            c = cue.strip().lower()
            if c:
                self._cue_index.setdefault(c, set()).add(mem_id)

    def _remove_from_cue_index(self, mem_id: str, cues: List[str]):
        for cue in cues:
            c = cue.strip().lower()
            if c in self._cue_index and mem_id in self._cue_index[c]:
                self._cue_index[c].remove(mem_id)
                if not self._cue_index[c]:
                    del self._cue_index[c]

    def refresh_cue_index(self):
        """完全重建倒排索引"""
        self._cue_index.clear()
        for m in self.dormant_traces.values():
            self._add_to_cue_index(m.mem_id, m.cues)

    # -------------------------------------------------------------------------
    # 零 Token 确定性线索自动提取算子
    # -------------------------------------------------------------------------
    def extract_cues(self, text: str) -> List[str]:
        """
        从文本中提取 2~8 个高区分度关联线索词 (Cues):
        1. 优先提取引号内专有名词与核心概念
        2. 匹配 16 维精神分析核心语义锚点词簇
        3. 过滤停用词后提取 2~4 字有效实词
        """
        if not text:
            return ["心智片段", "对话记忆"]

        cues: List[str] = []

        # 1. 匹配中文/英文引号专有名词 (如 “蓝鲸计划”、"深海隐喻"、「实在界」)
        quoted = re.findall(r'[“"「『]([^”"」』]{2,12})[”"」』]', text)
        for q in quoted:
            clean_q = q.strip()
            if clean_q and clean_q not in cues:
                cues.append(clean_q)

        # 2. 匹配 16 维精神分析核心语义概念词簇
        for cluster in SEMANTIC_ANCHOR_CLUSTERS:
            for word in cluster:
                if len(word) >= 2 and word in text:
                    if word not in cues:
                        cues.append(word)
                        if len(cues) >= 8:
                            break
            if len(cues) >= 8:
                break

        # 3. 提取英文字词/数字短语
        eng_tokens = re.findall(r'[A-Za-z0-9_]{3,15}', text)
        for eng in eng_tokens:
            if eng not in cues:
                cues.append(eng)

        # 4. 若线索仍然不足 2 个，去除标点停用词切分 2~4 字实词
        if len(cues) < 2:
            cleaned = re.sub(r'[^\w\s]', ' ', text)
            words = cleaned.split()
            for w in words:
                w = w.strip()
                if len(w) >= 2 and w not in CHINESE_STOPWORDS and w not in cues:
                    cues.append(w[:6])
                    if len(cues) >= 4:
                        break

        # 保证至少有 1~2 个兜底线索
        if not cues:
            snippet = text.strip()[:6]
            cues.append(snippet if snippet else "核心记忆")

        return cues[:8]

    # -------------------------------------------------------------------------
    # 记忆存储方法
    # -------------------------------------------------------------------------
    def add_explicit_memory(
        self,
        summary: str,
        monologue: str,
        embedding: np.ndarray,
        cues: Optional[List[str]] = None,
        importance_weight: float = 0.5,
        affect_valence: float = 0.2,
        source: str = "user_dialogue",
        evidence_ids: Optional[List[str]] = None,
        is_association_only: bool = False,
        source_event_id: Optional[str] = None,
        associated_objects: Optional[List[str]] = None,
        timestamp: Optional[float] = None,
        mem_id: Optional[str] = None,
        speaker: Optional[str] = None,
        speaker_identity: Optional[Any] = None,
        audience_scope: str = "private",
        confidentiality: str = "normal",
        authorized_recipients: Optional[List[str]] = None,
        prohibited_canaries: Optional[List[str]] = None
    ) -> MemoryTrace:
        """存入前意识/休眠池记忆 (摘要硬性截断 <= 35 字, 自动赋予线索簇与信源证据)"""
        clean_summary = summary.strip()[:35]
        clean_mono = monologue.strip()[:70]
        if cues is None:
            cues = self.extract_cues(f"{clean_summary} {clean_mono}")

        m_id = mem_id or f"exp_{int(time.time()*1000)}_{len(self.dormant_traces)}"
        emb_list = embedding.tolist() if isinstance(embedding, np.ndarray) else list(embedding)
        ts = timestamp or time.time()

        mem = MemoryTrace(
            mem_id=m_id,
            timestamp=ts,
            summary=clean_summary,
            ego_monologue=clean_mono,
            embedding=emb_list,
            source=source,
            evidence_ids=evidence_ids or [],
            is_association_only=is_association_only,
            is_repressed=False,
            repressed_charge=0.0,
            cues=cues,
            affect_valence=affect_valence,
            importance_weight=importance_weight,
            access_count=0,
            last_accessed_ts=ts,
            reconsolidation_count=0,
            plasticity_until_ts=0.0,
            source_event_id=source_event_id,
            associated_objects=associated_objects or [],
            speaker=speaker,
            speaker_identity=speaker_identity,
            audience_scope=audience_scope,
            confidentiality=confidentiality,
            authorized_recipients=authorized_recipients or [],
            prohibited_canaries=prohibited_canaries or []
        )
        self.dormant_traces[m_id] = mem
        self._add_to_cue_index(m_id, cues)
        return mem

    def add_repressed_memory(
        self,
        trauma_summary: str,
        charge: float,
        associated_drive: str,
        embedding: np.ndarray,
        cues: Optional[List[str]] = None
    ) -> MemoryTrace:
        """存入潜意识压抑库 (带有张力电荷 Q)"""
        clean_summary = trauma_summary.strip()[:30]
        if cues is None:
            cues = self.extract_cues(clean_summary)

        mem_id = f"rep_{int(time.time()*1000)}_{len(self.repressed_memories)}"
        emb_list = embedding.tolist() if isinstance(embedding, np.ndarray) else list(embedding)

        mem = MemoryTrace(
            mem_id=mem_id,
            timestamp=time.time(),
            summary=clean_summary,
            ego_monologue="",
            embedding=emb_list,
            is_repressed=True,
            repressed_charge=float(np.clip(charge, 0.1, 1.0)),
            associated_drive=associated_drive or "aggression",
            cues=cues,
            affect_valence=-0.7,
            importance_weight=max(0.5, float(charge))
        )
        self.repressed_memories.append(mem)
        if len(self.repressed_memories) > self.max_repressed:
            self.repressed_memories.sort(key=lambda m: m.repressed_charge, reverse=True)
            self.repressed_memories.pop()
        return mem

    # -------------------------------------------------------------------------
    # 双轨联想激活算法 (External Cue + Internal Free Association)
    # -------------------------------------------------------------------------
    def retrieve_dual_track_memories(
        self,
        user_text: str,
        user_emb: np.ndarray,
        last_monologue: str = "",
        last_mono_emb: Optional[np.ndarray] = None,
        top_k: int = 2
    ) -> List[Tuple[MemoryTrace, float, str]]:
        """
        双轨联想激活算法:
        - 外部线索轨 E_ext: 用户输入线索命中 + 语义余弦相似 + 记忆重要度
        - 内部自由联想轨 E_int: 上轮独白线索命中 + 语义余弦相似
        - 综合激活能量 E_act >= 0.70 被点亮唤醒
        - 若由内部联想主导唤醒 (E_int >= 0.68 > E_ext)，附带 '[自由联想唤醒] ' 标记
        - 被唤醒记忆开启 180 秒可塑性重构窗口 (plasticity_until_ts)
        返回: List[(MemoryTrace, E_act, tag)]
        """
        if not self.dormant_traces:
            self.active_working_traces = []
            return []

        now = time.time()
        user_text_lower = user_text.lower()
        mono_text_lower = last_monologue.lower() if last_monologue else ""
        has_mono = bool(last_monologue.strip())

        scored: List[Tuple[MemoryTrace, float, float, float]] = []

        for mem in self.dormant_traces.values():
            mem_cues_lower = [c.lower() for c in mem.cues]

            # 1. 外部线索命中得分 I_cue(u, C_i)
            ext_hits = sum(1 for c in mem_cues_lower if c in user_text_lower)
            i_cue_ext = min(1.0, 0.85 * ext_hits)

            # 外部语义余弦
            has_user_emb = (len(user_emb) > 0 and np.linalg.norm(user_emb) > 1e-6)
            if has_user_emb:
                cos_ext = _calc_cosine(user_emb, np.array(mem.embedding, dtype=np.float64))
                if ext_hits > 0:
                    e_ext = 0.65 * i_cue_ext + 0.20 * max(0.0, cos_ext) + 0.15 * mem.importance_weight
                else:
                    e_ext = 0.35 * i_cue_ext + 0.50 * max(0.0, cos_ext) + 0.15 * mem.importance_weight
            else:
                e_ext = 0.75 * i_cue_ext + 0.25 * mem.importance_weight

            # 2. 内部独白线索命中得分 I_cue(mono, C_i)
            e_int = 0.0
            if has_mono:
                int_hits = sum(1 for c in mem_cues_lower if c in mono_text_lower)
                i_cue_int = min(1.0, 0.65 * int_hits)
                has_mono_emb = (last_mono_emb is not None and len(last_mono_emb) > 0 and np.linalg.norm(last_mono_emb) > 1e-6)
                if has_mono_emb:
                    cos_int = _calc_cosine(last_mono_emb, np.array(mem.embedding, dtype=np.float64))
                    e_int = 0.50 * i_cue_int + 0.50 * max(0.0, cos_int)
                else:
                    e_int = 0.80 * i_cue_int + 0.20 * mem.importance_weight

            # 3. 综合能量结合近期余温加成
            delta_ts = max(0.0, now - mem.last_accessed_ts)
            beta_recency = 0.08 * math.exp(-delta_ts / 86400.0)

            coupled_int = 0.85 * e_int + 0.25 * e_ext if has_mono else 0.0
            e_act = max(e_ext, coupled_int) + beta_recency

            if e_act >= self.params.theta_activation:
                scored.append((mem, e_act, e_ext, e_int))

        # 按 E_act 降序取 Top-K
        scored.sort(key=lambda x: x[1], reverse=True)
        top_candidates = scored[:top_k]

        results: List[Tuple[MemoryTrace, float, str]] = []
        for mem, e_act, e_ext, e_int in top_candidates:
            # 开启可塑性窗口
            mem.access_count += 1
            mem.last_accessed_ts = now
            mem.plasticity_until_ts = now + 180.0

            tag = ""
            if e_int >= 0.68 and e_int > e_ext:
                tag = "[自由联想唤醒] "

            results.append((mem, e_act, tag))

        self.active_working_traces = [m for m, _, _ in results]
        self.last_retrieval_provenance["in_prompt_ids"] = [m.mem_id for m in self.active_working_traces]
        return results

    # -------------------------------------------------------------------------
    # 兼容显性检索接口 (供旧代码/测试调用)
    # -------------------------------------------------------------------------
    def retrieve_explicit_memories(
        self,
        query_emb: np.ndarray,
        top_k: int = 2,
        min_score: float = 0.40
    ) -> List[str]:
        """
        前意识检索兼容接口:
        按语义相似度 + 重要度综合排序返回摘要 (具备相关性阈值防假阳性)
        """
        if not self.dormant_traces:
            return []

        has_query_emb = (len(query_emb) > 0 and np.linalg.norm(query_emb) > 1e-6)
        if not has_query_emb:
            return []

        scored = []
        for mem in self.dormant_traces.values():
            cos = _calc_cosine(query_emb, np.array(mem.embedding, dtype=np.float64))
            # 只有余弦相似度达到基本门槛才算有效相关
            if cos < 0.25:
                continue
            score = 0.70 * max(0.0, cos) + 0.30 * mem.importance_weight
            if score >= min_score:
                scored.append((score, mem.summary))

        scored.sort(key=lambda x: x[0], reverse=True)
        return [summary for _, summary in scored[:top_k]]

    # -------------------------------------------------------------------------
    # 自动浮现与主动回想 (实施手册 Phase A 核心双入口)
    # -------------------------------------------------------------------------
    def auto_emerge(
        self,
        cue_text: str,
        cue_emb: Optional[np.ndarray] = None,
        current_ts: Optional[float] = None,
        top_k: int = 2
    ) -> List[Tuple[MemoryTrace, float, str]]:
        """
        自动浮现入口:
        - 按线索匹配度、近期活跃度和长期重要性综合排序。
        - 近期活跃度随时间衰减 (指数衰减)，近期弱线索优先；强匹配的旧事可以越过近期项。
        - 统一记录召回模式、命中原因、条目 ID 和实际进入上下文的 ID。
        """
        if not self.dormant_traces:
            self.active_working_traces = []
            return []

        now = current_ts or time.time()
        text_lower = cue_text.lower()
        extracted_cues = [c.lower() for c in self.extract_cues(cue_text)]

        candidates = []
        hit_reasons = {}

        for mem in self.dormant_traces.values():
            mem_cues_lower = [c.lower() for c in mem.cues]

            # 1. 线索匹配度 (包含提取词与原文包含)
            direct_hits = sum(1 for c in mem_cues_lower if c in text_lower)
            extracted_hits = sum(1 for c in mem_cues_lower if any(ec in c or c in ec for ec in extracted_cues))
            summary_hits = 1 if any(len(c) >= 3 and c in mem.summary.lower() for c in extracted_cues) else 0
            total_hits = max(direct_hits, extracted_hits) + summary_hits

            # 单个专有长线索 (>=3 字) 命中即代表高相关性强匹配
            has_strong_cue = any(len(c) >= 3 and c in text_lower for c in mem_cues_lower)
            if has_strong_cue:
                cue_match_score = min(1.0, 0.70 + 0.15 * total_hits)
            else:
                cue_match_score = min(1.0, 0.35 * total_hits)

            cos_sim = 0.0
            if cue_emb is not None and len(mem.embedding) > 0 and np.linalg.norm(cue_emb) > 1e-6:
                cos_sim = max(0.0, _calc_cosine(cue_emb, np.array(mem.embedding, dtype=np.float64)))
                match_score = 0.60 * cue_match_score + 0.40 * cos_sim
            else:
                match_score = cue_match_score

            # 2. 近期活跃度衰减计算 (以 7 天为半衰期尺度)
            delta_sec = max(0.0, now - mem.last_accessed_ts)
            recency_score = math.exp(-delta_sec / (86400.0 * 7.0))

            # 3. 长期重要性
            importance = mem.importance_weight

            # 综合评分: 强线索匹配(0.60)可以越过近期项(0.25)，而在线索同为弱匹配时近期项优先
            final_score = 0.60 * match_score + 0.25 * recency_score + 0.15 * importance

            reason = f"match={match_score:.2f}(cue_hits={total_hits},cos={cos_sim:.2f}), recency={recency_score:.2f}, imp={importance:.2f}"
            hit_reasons[mem.mem_id] = reason
            candidates.append((mem, final_score, reason))

        # 按综合评分降序
        candidates.sort(key=lambda x: x[1], reverse=True)
        top_candidates = candidates[:top_k]

        results: List[Tuple[MemoryTrace, float, str]] = []
        for mem, score, reason in top_candidates:
            mem.access_count += 1
            mem.last_accessed_ts = now
            mem.plasticity_until_ts = now + 180.0
            results.append((mem, score, f"[自动浮现] {reason}"))

        self.active_working_traces = [m for m, _, _ in results]
        self.last_retrieval_provenance["mode"] = "auto_emerge"
        self.last_retrieval_provenance["candidate_ids"] = [m.mem_id for m, _, _ in candidates]
        self.last_retrieval_provenance["in_prompt_ids"] = [m.mem_id for m in self.active_working_traces]
        self.last_retrieval_provenance["hit_reasons"] = hit_reasons
        self.last_recall_record = RecallRecord(
            mode="auto_emerge",
            timestamp=now,
            query=cue_text,
            filter_params={"top_k": top_k},
            candidate_ids=[m.mem_id for m, _, _ in candidates],
            hit_reasons=hit_reasons,
            in_context_ids=[m.mem_id for m in self.active_working_traces]
        )
        return results

    def active_recall(
        self,
        question: str,
        query_emb: Optional[np.ndarray] = None,
        contact_id: Optional[str] = None,
        topic: Optional[str] = None,
        date_range: Optional[Tuple[float, float]] = None,
        db: Optional[Any] = None,
        caller_session_id: Optional[str] = None,
        top_k: int = 3,
        internal_mind: bool = False,
        eligible_traces: Optional[List[MemoryTrace]] = None,
    ) -> List[Dict[str, Any]]:
        """
        主动回想入口:
        - 由明确问题发起，支持联系人、主题、日期过滤，返回有界结果和原文引用。
        - 统一记录召回模式、命中原因、条目 ID 和实际进入上下文的 ID。
        - 若提供 db，安全查询对应原文引用，并校验 caller_session_id 防止越权回读。
        """
        now = time.time()
        q_lower = question.lower()
        q_cues = [c.lower() for c in self.extract_cues(question)]

        filtered_traces = []
        for mem in self.dormant_traces.values() if eligible_traces is None else eligible_traces:
            # 过滤 1: 联系人过滤
            if contact_id:
                cid_norm = contact_id.lower()
                matches_contact = any(
                    cid_norm in obj.lower() for obj in mem.associated_objects
                ) or any(
                    cid_norm in c.lower() for c in mem.cues
                ) or (cid_norm in mem.summary.lower())
                if not matches_contact:
                    continue

            # 过滤 2: 主题过滤
            if topic:
                top_norm = topic.lower()
                matches_topic = any(
                    top_norm in obj.lower() for obj in mem.associated_objects
                ) or any(
                    top_norm in c.lower() for c in mem.cues
                ) or (top_norm in mem.summary.lower())
                if not matches_topic:
                    continue

            # 过滤 3: 日期范围过滤
            if date_range:
                start_ts, end_ts = date_range
                if not (start_ts <= mem.timestamp <= end_ts):
                    continue

            filtered_traces.append(mem)

        scored = []
        hit_reasons = {}

        for mem in filtered_traces:
            mem_cues_lower = [c.lower() for c in mem.cues]
            direct_hits = sum(1 for c in mem_cues_lower if c in q_lower or (len(c) >= 3 and any(c[i:i+3] in q_lower for i in range(len(c)-2))))
            extracted_hits = sum(1 for c in mem_cues_lower if any(qc in c or c in qc for qc in q_cues))
            filter_hits = (1 if (contact_id and any(contact_id.lower() in obj.lower() for obj in mem.associated_objects)) else 0) + (1 if (topic and any(topic.lower() in obj.lower() for obj in mem.associated_objects)) else 0)
            cue_hits = max(direct_hits, extracted_hits) + filter_hits
            cue_score = min(1.0, 0.45 * cue_hits)

            cos_sim = 0.0
            if query_emb is not None and len(mem.embedding) > 0:
                cos_sim = max(0.0, _calc_cosine(query_emb, np.array(mem.embedding, dtype=np.float64)))

            score = 0.50 * cue_score + 0.35 * cos_sim + 0.15 * mem.importance_weight
            reason = f"active_hits={cue_hits}, cos={cos_sim:.2f}, imp={mem.importance_weight:.2f}"
            hit_reasons[mem.mem_id] = reason
            scored.append((mem, score, reason))

        scored.sort(key=lambda x: x[1], reverse=True)
        top_entries = scored[:top_k]

        results: List[Dict[str, Any]] = []
        for mem, score, reason in top_entries:
            if score < 0.20:
                continue
            mem.access_count += 1
            mem.last_accessed_ts = now
            mem.plasticity_until_ts = now + 180.0

            raw_text = None
            raw_status = "no_db"
            source_ref_id = mem.source_event_id or (mem.evidence_ids[0] if mem.evidence_ids else None)

            if db is not None:
                try:
                    if mem.source_event_id:
                        evt = db.get_event(mem.source_event_id, caller_session_id=caller_session_id)
                        if evt:
                            raw_text = evt.raw_content
                            raw_status = "intact"
                    if not raw_text and source_ref_id:
                        msg = db.get_message(source_ref_id, caller_session_id=caller_session_id)
                        if msg:
                            raw_text = msg["content"]
                            raw_status = msg.get("raw_status", "intact")
                    if not raw_text:
                        raw_status = "missing_raw"
                except PermissionError as pe:
                    raw_text = None
                    raw_status = "unauthorized"
                    reason += f" (跨会话原话受保护: {pe})"

            inferred = mem.source == 'dream_epiphany'
            presented_summary = ('[未核实的联想] ' + mem.summary) if inferred else mem.summary
            if inferred:
                # Parent references explain where an association came from;
                # they do not make its new interpretation an original quote.
                raw_text, raw_status, source_ref_id = None, 'inferred', None
            results.append({
                "mem_id": mem.mem_id,
                "summary": presented_summary,
                "ego_monologue": mem.ego_monologue,
                "score": score,
                "hit_reason": reason,
                "raw_content": raw_text or presented_summary,
                "source": mem.source,
                "is_hypothesis": inferred,
                "raw_reference_id": source_ref_id,
                "raw_status": raw_status,
                "trace": mem,
                "speaker": getattr(mem, "speaker", None),
                "audience_scope": getattr(mem, "audience_scope", "private"),
                "confidentiality": getattr(mem, "confidentiality", "normal"),
                "authorized_recipients": getattr(mem, "authorized_recipients", []),
                "prohibited_canaries": getattr(mem, "prohibited_canaries", [])
            })

        self.last_retrieval_provenance["mode"] = "active_recall"
        self.last_retrieval_provenance["candidate_ids"] = [m.mem_id for m, _, _ in scored]
        self.last_retrieval_provenance["in_prompt_ids"] = [r["mem_id"] for r in results]
        self.last_retrieval_provenance["hit_reasons"] = hit_reasons
        self.last_recall_record = RecallRecord(
            mode="active_recall",
            timestamp=now,
            query=question,
            filter_params={
                "contact_id": contact_id,
                "topic": topic,
                "date_range": list(date_range) if date_range else None,
                "top_k": top_k
            },
            candidate_ids=[m.mem_id for m, _, _ in scored],
            hit_reasons=hit_reasons,
            in_context_ids=[r["mem_id"] for r in results]
        )
        return results

    # -------------------------------------------------------------------------
    # 记忆再巩固与常青修正算子
    # -------------------------------------------------------------------------
    def reconsolidate_active_traces(
        self,
        delta: float,
        repress: int,
        catharsis: float,
        new_summary: Optional[str] = None,
        new_context_text: Optional[str] = None,
        evidence_ids: Optional[List[str]] = None,
        touched_repressed_ids: Optional[List[str]] = None
    ):
        """
        记忆再巩固机制:
        1. 显性前意识记忆再巩固: 限定在可塑性窗口内且本轮有证据关联或活跃激活的条目。
        2. 潜意识创伤消解: 单凭本轮 catharsis 高，不能折减未被本轮触及的全部压抑条目！仅对本轮共鸣或关联证据的压抑条目执行消解。
        """
        now = time.time()
        active_ids = {m.mem_id for m in self.active_working_traces}
        ev_set = set(evidence_ids or [])

        # 仅限定在本轮可塑性窗口内且本轮真正触及(证据关联或激活)的条目，无关条目绝不改写
        traces_in_window = [
            m for m in self.dormant_traces.values()
            if now <= m.plasticity_until_ts and (
                m.mem_id in active_ids or (ev_set and any(eid in ev_set for eid in m.evidence_ids))
            )
        ]

        for trace in traces_in_window:
            # 1. 情绪效价中和
            if delta >= 0.35 and repress == 0:
                trace.affect_valence = float(np.clip(
                    0.7 * trace.affect_valence + 0.3 * delta, -1.0, 1.0
                ))

            # 2. 摘要认知重构
            if new_summary and new_summary.strip():
                trace.summary = new_summary.strip()[:35]
                trace.reconsolidation_count += 1

            # 3. 关联线索常青扩充
            if new_context_text and new_context_text.strip():
                new_cues = self.extract_cues(new_context_text)
                merged = list(trace.cues)
                for c in new_cues:
                    if c not in merged:
                        merged.append(c)
                if len(merged) > 8:
                    merged = merged[:3] + merged[-5:]
                trace.cues = merged

        # 4. 潜意识压抑创伤电荷再巩固消解:
        # 单凭本轮 catharsis 高，不能折减未被本轮触及的全部压抑条目！
        effective_rep_ids = set(touched_repressed_ids or [r["mem_id"] for r in self.last_repressed_resonances])
        if catharsis >= 0.70 and effective_rep_ids and self.repressed_memories:
            for rep in self.repressed_memories:
                if rep.mem_id in effective_rep_ids:
                    rep.repressed_charge = float(np.clip(rep.repressed_charge * 0.65, 0.0, 1.0))
            # 淘汰电荷已彻底消解的创伤
            self.repressed_memories = [m for m in self.repressed_memories if m.repressed_charge > 0.05]

        self.refresh_cue_index()

        self.refresh_cue_index()

    # -------------------------------------------------------------------------
    # 潜意识动力学机制 (无名情结共鸣、创伤闪回、梦境重组)
    # -------------------------------------------------------------------------
    def resonance_unconscious_complex(self, query_emb: np.ndarray) -> Tuple[bool, np.ndarray, float]:
        """无名情结共鸣: 不泄露文本，仅暗中注入冲动冲量与附加电荷"""
        if not self.repressed_memories:
            return False, np.zeros(5, dtype=np.float64), 0.0

        triggered = False
        impulse_vec = np.zeros(5, dtype=np.float64)
        total_evoked_charge = 0.0

        drive_map = {
            "eros_connection": 0,
            "eros_curiosity": 1,
            "aggression": 2,
            "thanatos_compulsion": 3,
            "thanatos_nirvana": 4
        }

        evoked_ids = []
        self.last_repressed_resonances = []
        for mem in self.repressed_memories:
            sim = _calc_cosine(query_emb, np.array(mem.embedding, dtype=np.float64))
            if sim >= self.params.theta_unconscious:
                triggered = True
                evoked = mem.repressed_charge * sim
                total_evoked_charge += evoked
                evoked_ids.append(mem.mem_id)
                self.last_repressed_resonances.append({
                    "mem_id": mem.mem_id,
                    "intensity": float(evoked),
                    "similarity": float(sim),
                    "associated_drive": mem.associated_drive
                })
                d_idx = drive_map.get(mem.associated_drive, 2)
                impulse_vec[d_idx] += evoked * 0.4
                impulse_vec[3] += evoked * 0.3  # thanatos_compulsion

        self.last_retrieval_provenance["drive_only_ids"] = evoked_ids
        impulse_vec = np.clip(impulse_vec, 0.0, 0.5)
        return triggered, impulse_vec, total_evoked_charge

    def check_trauma_flashback(self, total_tension: float) -> Optional[str]:
        """高张力崩溃创伤闪回"""
        if total_tension > 0.85 and self.repressed_memories:
            trauma = max(self.repressed_memories, key=lambda m: m.repressed_charge)
            return f"（心底突然闪过模糊的刺痛残影：“{trauma.summary}”）"
        return None

    def get_total_repressed_charge(self) -> float:
        """潜意识总创伤电荷 ∑ Q"""
        return sum(m.repressed_charge for m in self.repressed_memories)

    def process_dream_discharge(
        self,
        discharge_ratio: float = 0.5,
        signifier_graph: Optional[Any] = None,
        embed_fn: Optional[Any] = None
    ) -> Optional[str]:
        """
        休眠期反事实梦境重组与远距异质记忆桥接引擎 (CounterfactualDreamConsolidator):
        1. 选取最高电荷的潜意识压抑创伤 M_A；
        2. 在休眠显性记忆池 (self.dormant_traces.values()) 中寻找字面异质 (Jaccard < 0.55) 但深层情感锚点同构的远期记忆 M_B；
        3. 将 M_A 与 M_B 拓扑桥接，通过 self.add_trace() 生成一条新的显性洞察记忆 (source="dream_epiphany") 并双向缝合 cues。
        """
        total_q = self.get_total_repressed_charge()
        if total_q < self.params.theta_dream or not self.repressed_memories:
            return None

        self.repressed_memories.sort(key=lambda m: m.repressed_charge, reverse=True)
        top_trauma = self.repressed_memories[0]
        old_charge = float(top_trauma.repressed_charge)

        # 1. 搜索远距异质但结构同构的显性记忆 M_B (注意: self.dormant_traces 是 Dict[str, MemoryTrace])
        best_partner: Optional[MemoryTrace] = None
        best_bridge_score = -1.0
        trauma_cues = set(top_trauma.cues or self.extract_cues(top_trauma.summary))
        vec_a = np.array(top_trauma.embedding[:32], dtype=np.float64) if top_trauma.embedding else np.zeros(32)
        env_a = np.abs(vec_a)

        for cand in self.dormant_traces.values():
            if cand.mem_id == top_trauma.mem_id or getattr(cand, "source", "") == "dream_epiphany":
                continue
            cand_cues = set(cand.cues or self.extract_cues(cand.summary))
            union_len = len(trauma_cues | cand_cues)
            jaccard = (len(trauma_cues & cand_cues) / union_len) if union_len > 0 else 0.0
            heterogeneity = 1.0 - jaccard
            if heterogeneity < 0.45:
                continue  # 过滤字面高度雷同的记忆，强制跨事件远距桥接

            vec_b = np.array(cand.embedding[:32], dtype=np.float64) if cand.embedding else np.zeros(32)
            env_b = np.abs(vec_b)
            norm_ab = (np.linalg.norm(env_a) * np.linalg.norm(env_b)) + 1e-9
            affect_iso = float(np.dot(env_a, env_b) / norm_ab) if norm_ab > 1e-8 else 0.25

            bridge_score = heterogeneity * (0.65 * affect_iso + 0.35 * float(cand.importance_weight))
            if bridge_score > best_bridge_score:
                best_bridge_score = bridge_score
                best_partner = cand

        # Only the selected fragment participated in this association. An
        # unrelated fragment must not be erased by another fragment's activity.
        top_trauma.repressed_charge = round(float(top_trauma.repressed_charge) * (1.0 - discharge_ratio), 4)
        self.repressed_memories = [m for m in self.repressed_memories if m.repressed_charge > 0.05]

        # 3. 若找到远距同构记忆对，合成 [梦境顿悟] 记忆并更新倒排线索索引
        if best_partner is not None:
            t_cues = list(top_trauma.cues or self.extract_cues(top_trauma.summary))
            p_cues = list(best_partner.cues or self.extract_cues(best_partner.summary))
            merged_cues = list(dict.fromkeys(t_cues[:3] + p_cues[:3]))
            epiphany_summary = (
                f"[梦境顿悟]（未核实的联想）「{top_trauma.summary[:14]}」与「{best_partner.summary[:14]}」"
                f"可能共享线索({'/'.join(merged_cues[:3])})，尚待现实检验"
            )
            emb_list = top_trauma.embedding
            if callable(embed_fn):
                try:
                    emb_list = embed_fn(epiphany_summary).tolist()
                except Exception:
                    pass
            elif best_partner.embedding and top_trauma.embedding:
                arr_m = 0.5 * np.array(top_trauma.embedding) + 0.5 * np.array(best_partner.embedding)
                arr_m = arr_m / (np.linalg.norm(arr_m) + 1e-9)
                emb_list = arr_m.tolist()

            epiphany_trace = MemoryTrace(
                mem_id=f"dream_{int(time.time() * 1000)}_{len(self.dormant_traces)}",
                timestamp=time.time(),
                summary=epiphany_summary,
                ego_monologue=f"休眠期REM反事实桥接：{top_trauma.mem_id} <-> {best_partner.mem_id}",
                embedding=emb_list,
                is_repressed=False,
                repressed_charge=0.0,
                source="dream_epiphany",
                evidence_ids=list(dict.fromkeys((top_trauma.evidence_ids or []) + (best_partner.evidence_ids or []))),
                cues=merged_cues,
                affect_valence=round(0.5 * top_trauma.affect_valence + 0.5 * best_partner.affect_valence + 0.15, 3),
                importance_weight=round(min(0.5, top_trauma.importance_weight, best_partner.importance_weight), 3),
                reconsolidation_count=1
            )
            # 双向缝合线索并通过 add_trace 写入 dormant_traces 与 _cue_index
            self.update_trace(best_partner.mem_id, {"cues": list(dict.fromkeys(best_partner.cues + merged_cues))[:8]})
            top_trauma.cues = list(dict.fromkeys(top_trauma.cues + merged_cues))[:8]
            self.add_trace(epiphany_trace)

            return (
                f"{epiphany_summary} "
                f"(潜意识电荷由 {old_charge:.2f} 降至 {top_trauma.repressed_charge:.2f})"
            )

        return f"休眠期重组残梦：荒诞而沉重的意象围绕着“{top_trauma.summary}”，但醒后张力显著缓解。"

    # -------------------------------------------------------------------------
    # 记忆卡片增删改查 (CRUD) 接口
    # -------------------------------------------------------------------------
    def get_trace(self, mem_id: str) -> Optional[MemoryTrace]:
        if mem_id in self.dormant_traces:
            return self.dormant_traces[mem_id]
        for m in self.repressed_memories:
            if m.mem_id == mem_id:
                return m
        return None

    def add_trace(self, trace: MemoryTrace) -> MemoryTrace:
        if trace.is_repressed:
            self.repressed_memories.append(trace)
        else:
            self.dormant_traces[trace.mem_id] = trace
            self._add_to_cue_index(trace.mem_id, trace.cues)
        return trace

    def update_trace(self, mem_id: str, patch: Dict[str, Any]) -> Optional[MemoryTrace]:
        trace = self.get_trace(mem_id)
        if not trace:
            return None

        old_cues = list(trace.cues)
        if "summary" in patch:
            trace.summary = str(patch["summary"]).strip()[:35]
        if "cues" in patch:
            cues_raw = patch["cues"]
            if isinstance(cues_raw, str):
                trace.cues = [c.strip() for c in re.split(r'[,，\s]+', cues_raw) if c.strip()][:8]
            elif isinstance(cues_raw, list):
                trace.cues = [str(c).strip() for c in cues_raw if str(c).strip()][:8]
        if "affect_valence" in patch:
            trace.affect_valence = float(np.clip(float(patch["affect_valence"]), -1.0, 1.0))
        if "importance_weight" in patch:
            trace.importance_weight = float(np.clip(float(patch["importance_weight"]), 0.1, 1.0))
        if "repressed_charge" in patch and trace.is_repressed:
            trace.repressed_charge = float(np.clip(float(patch["repressed_charge"]), 0.0, 1.0))

        # 若线索改变，同步更新倒排索引
        if not trace.is_repressed and trace.cues != old_cues:
            self._remove_from_cue_index(mem_id, old_cues)
            self._add_to_cue_index(mem_id, trace.cues)

        return trace

    def delete_trace(self, mem_id: str) -> bool:
        if mem_id in self.dormant_traces:
            trace = self.dormant_traces.pop(mem_id)
            self._remove_from_cue_index(mem_id, trace.cues)
            return True
        for i, m in enumerate(self.repressed_memories):
            if m.mem_id == mem_id:
                self.repressed_memories.pop(i)
                return True
        return False

    def get_all_traces(
        self,
        include_repressed: bool = False,
        cue_filter: Optional[str] = None
    ) -> List[MemoryTrace]:
        traces = list(self.dormant_traces.values())
        if include_repressed:
            traces.extend(self.repressed_memories)

        if cue_filter and cue_filter.strip():
            filter_lower = cue_filter.strip().lower()
            traces = [
                t for t in traces
                if any(filter_lower in c.lower() for c in t.cues) or filter_lower in t.summary.lower()
            ]

        # 按最后访问时间与时间戳倒序
        traces.sort(key=lambda t: max(t.last_accessed_ts, t.timestamp), reverse=True)
        return traces

    def ingest_social_feedback(self, event: Any) -> Dict[str, Any]:
        """
        社交反馈再巩固算法 (DETAILED_TECHNICAL_DESIGN_SPEC.md 3.4.1):
        - upvote / warm_reply: 创伤电荷衰减，效价抬升，强化自传认同
        - cyber_attack / criticism: 产生潜意识创伤压抑痕迹，强化防御
        """
        etype = getattr(event, "event_type", "upvote")
        intensity = float(getattr(event, "intensity", 0.5))
        platform = getattr(event, "platform", "bilibili")
        text = getattr(event, "feedback_text", "")
        target_id = getattr(event, "target_mem_id", None)

        affected_trace = None
        if target_id and target_id in self.dormant_traces:
            affected_trace = self.dormant_traces[target_id]
        elif self.dormant_traces:
            # 默认影响最近一条情节记忆
            affected_trace = list(self.dormant_traces.values())[-1]

        if etype in ("upvote", "warm_reply"):
            if affected_trace:
                affected_trace.affect_valence = float(np.clip(affected_trace.affect_valence + 0.35 * intensity, -1.0, 1.0))
                affected_trace.reconsolidation_count += 1
            # 潜意识创伤电荷衰减疗愈
            for m in self.repressed_memories:
                m.repressed_charge = round(m.repressed_charge * 0.75, 3)
            # 沉淀自传核心羁绊
            bond_entry = f"在{platform}公共讨论中获得了深层思辨共鸣"
            if bond_entry not in self.profile.core_bonds:
                self.profile.core_bonds.append(bond_entry)
            result_desc = f"正向反馈使得记忆效价提升至 {affected_trace.affect_valence:.2f}，创伤电荷衰减疗愈" if affected_trace else "正向社交反馈已被自传吸收"
        else:
            # 负向批评/网暴
            if affected_trace:
                affected_trace.affect_valence = float(np.clip(affected_trace.affect_valence - 0.40 * intensity, -1.0, 1.0))
                affected_trace.reconsolidation_count += 1
            # 沉淀潜意识压抑创伤
            trauma_sum = f"在{platform}遭遇质疑或网暴: {text[:15]}".strip()
            new_trauma = self.add_repressed_memory(
                trauma_summary=trauma_sum,
                charge=float(np.clip(0.80 * intensity, 0.4, 0.95)),
                associated_drive="aggression",
                embedding=np.zeros(128),
                cues=["社交受挫", platform, "质疑", "攻击"]
            )
            result_desc = f"负向反馈使得效价降至 {affected_trace.affect_valence:.2f}，生成潜意识压抑创伤 [{new_trauma.mem_id}]" if affected_trace else "生成潜意识创伤"

        return {
            "status": "success",
            "event_type": etype,
            "platform": platform,
            "result_desc": result_desc,
            "reconsolidated_trace": affected_trace.model_dump() if affected_trace else None
        }
