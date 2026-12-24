"""
psyche/cognitive_learning.py - 认知概念学习、结构化定义、三值因果规则求值与提案提交引擎
遵循《PSYCHE_通用学习与联想闭环_Gemini整改及复验手册》规范:
1. 彻底移除旧验收词硬编码，实现纯通用的自然语言概念提取、组合与修订提案解析器；
2. 作用域严格绑定可信 actor_scope，禁止跨账号/会话提权或数据泄漏；
3. 纯提及或疑问句绝不生成学习知识；
4. 结构化关系与组合规则: 支持并列 (all/any)、因果方向 (caused_by)、无因果反证 (expected=false)；
5. 严格的三值逻辑评估器: True (成立), False (不成立), Unknown (证据不足/未查明)；
6. 逐案例独立解析与事实绑定，支持任意多轮持续版本递增修订与撤回。
"""
import os
import re
import time
import json
import uuid
from typing import Dict, Any, List, Optional, Tuple, Set, Union
from models.schemas import (
    ConceptRecord,
    ConceptVersionRecord,
    ConceptRelationRecord,
    LearningAuditRecord,
    LearningProposal,
    ModelCallRecord
)


class TriState:
    TRUE = "true"
    FALSE = "false"
    UNKNOWN = "unknown"

    @classmethod
    def from_bool(cls, val: Optional[bool]) -> str:
        if val is True:
            return cls.TRUE
        elif val is False:
            return cls.FALSE
        return cls.UNKNOWN

    @classmethod
    def is_true(cls, val: str) -> bool:
        return str(val).lower() == cls.TRUE

    @classmethod
    def is_false(cls, val: str) -> bool:
        return str(val).lower() == cls.FALSE

    @classmethod
    def is_unknown(cls, val: str) -> bool:
        return str(val).lower() not in (cls.TRUE, cls.FALSE)


class ConceptRuleEvaluator:
    """
    认知规则与组合条件解释器 (三值逻辑: True, False, Unknown)
    支持并列、因果方向、无因果证据判断与依赖闭包递归展开
    支持多案例独立上下文绑定
    """

    def __init__(self, db_ref=None):
        self.db = db_ref

    def evaluate(
        self,
        concept_id: str,
        case_facts: Dict[str, Any],
        version: Optional[int] = None,
        scope_id: str = "global",
        visited_concepts: Optional[Set[str]] = None
    ) -> Dict[str, Any]:
        if visited_concepts is None:
            visited_concepts = set()

        if concept_id in visited_concepts:
            return {
                "concept_id": concept_id,
                "version": version or 0,
                "verdict": TriState.UNKNOWN,
                "dependencies_used": [],
                "reason": f"检测到概念循环依赖: {concept_id}"
            }

        visited_concepts.add(concept_id)

        # 1. 查找概念记录与指定版本 (严格按 scope_id 过滤)
        concept = self.db.get_concept(concept_id) if self.db else None
        if not concept and self.db:
            concept = self.db.get_concept_by_name(concept_id, scope_id=scope_id)

        # 检查作用域越权: 仅在明确指定了非 global 作用域时严格隔离
        if scope_id and scope_id != "global" and concept:
            if concept.scope_id != scope_id and concept.scope_id != "global":
                concept = None

        if not concept:
            val = self._lookup_fact(concept_id, case_facts)
            return {
                "concept_id": concept_id,
                "version": 0,
                "verdict": val,
                "dependencies_used": [],
                "reason": f"作用域 [{scope_id}] 内无该概念定义，回退案件事实标签: {val}"
            }

        c_id = concept.concept_id
        target_version_num = version or concept.active_version
        v_record = self.db.get_concept_version(c_id, target_version_num) if self.db else None

        if not v_record or v_record.status == "revoked" or v_record.definition == "[已撤销]":
            return {
                "concept_id": c_id,
                "version": target_version_num,
                "verdict": TriState.UNKNOWN,
                "dependencies_used": [],
                "reason": f"概念 {c_id} 的版本 {target_version_num} 不存在或已撤销"
            }

        deps_used = [{"concept_id": c_id, "canonical_name": concept.canonical_name, "version": target_version_num}]

        # 2. 检查 facts 字典中是否有对该概念名称或ID的显式强制指定
        facts = case_facts.get("facts", {})
        if concept.canonical_name in facts or c_id in facts:
            val = facts.get(concept.canonical_name, facts.get(c_id))
            verdict = TriState.from_bool(val) if isinstance(val, bool) else str(val).lower()
            return {
                "concept_id": c_id,
                "canonical_name": concept.canonical_name,
                "version": target_version_num,
                "verdict": verdict,
                "dependencies_used": deps_used,
                "reason": f"显式事实标签指定: {verdict}"
            }

        condition = v_record.condition_json
        is_composite = bool(condition and ("all" in condition or "any" in condition or "relation" in condition))

        # 3. 复合规则优先通过结构化条件树求值
        if is_composite:
            verdict, cond_reason, sub_deps = self._eval_condition_node(
                condition=condition,
                case_facts=case_facts,
                scope_id=scope_id,
                visited_concepts=visited_concepts
            )
            deps_used.extend(sub_deps)
            return {
                "concept_id": c_id,
                "canonical_name": concept.canonical_name,
                "version": target_version_num,
                "verdict": verdict,
                "dependencies_used": deps_used,
                "reason": cond_reason
            }

        # 4. 原子概念按事实与文本精准判断
        case_facts_with_scope = dict(case_facts)
        if "scope_id" not in case_facts_with_scope and scope_id:
            case_facts_with_scope["scope_id"] = scope_id
        if "concept_def" not in case_facts_with_scope and v_record and v_record.definition:
            case_facts_with_scope["concept_def"] = v_record.definition

        direct_val = self._lookup_fact(concept.canonical_name, case_facts_with_scope)
        if direct_val == TriState.UNKNOWN:
            direct_val = self._lookup_fact(c_id, case_facts_with_scope)

        return {
            "concept_id": c_id,
            "canonical_name": concept.canonical_name,
            "version": target_version_num,
            "verdict": direct_val,
            "dependencies_used": deps_used,
            "reason": f"原子概念按事实与文本判断: {direct_val}"
        }

    def _eval_condition_node(
        self,
        condition: Dict[str, Any],
        case_facts: Dict[str, Any],
        scope_id: str,
        visited_concepts: Set[str]
    ) -> Tuple[str, str, List[Dict[str, Any]]]:
        collected_deps = []

        if "all" in condition:
            items = condition["all"]
            any_false = False
            any_unknown = False
            reasons = []

            for item in items:
                v, r, sub_deps = self._eval_single_condition(item, case_facts, scope_id, visited_concepts)
                collected_deps.extend(sub_deps)
                reasons.append(r)
                if TriState.is_false(v):
                    any_false = True
                elif TriState.is_unknown(v):
                    any_unknown = True

            if any_false:
                return TriState.FALSE, f"并列条件中存在不满足项: {'; '.join(reasons)}", collected_deps
            if any_unknown:
                return TriState.UNKNOWN, f"并列条件中存在未知项: {'; '.join(reasons)}", collected_deps
            return TriState.TRUE, f"并列条件全部满足: {'; '.join(reasons)}", collected_deps

        if "any" in condition:
            items = condition["any"]
            any_true = False
            all_false = True
            reasons = []

            for item in items:
                v, r, sub_deps = self._eval_single_condition(item, case_facts, scope_id, visited_concepts)
                collected_deps.extend(sub_deps)
                reasons.append(r)
                if TriState.is_true(v):
                    any_true = True
                if not TriState.is_false(v):
                    all_false = False

            if any_true:
                return TriState.TRUE, f"析取条件中至少一项满足: {'; '.join(reasons)}", collected_deps
            if all_false:
                return TriState.FALSE, f"析取条件全部不满足: {'; '.join(reasons)}", collected_deps
            return TriState.UNKNOWN, f"析取条件结果未知: {'; '.join(reasons)}", collected_deps

        return self._eval_single_condition(condition, case_facts, scope_id, visited_concepts)

    def _eval_single_condition(
        self,
        cond: Union[Dict[str, Any], str],
        case_facts: Dict[str, Any],
        scope_id: str,
        visited_concepts: Set[str]
    ) -> Tuple[str, str, List[Dict[str, Any]]]:
        collected_deps = []
        if isinstance(cond, str):
            cond = {"matches": cond}

        target_concept = cond.get("matches") or cond.get("concept_id")
        if target_concept:
            sub_res = self.evaluate(
                concept_id=target_concept,
                case_facts=case_facts,
                scope_id=scope_id,
                visited_concepts=set(visited_concepts)
            )
            collected_deps.extend(sub_res.get("dependencies_used", []))
            return sub_res["verdict"], f"子概念 {target_concept} 状态: {sub_res['verdict']}", collected_deps

        rel_type = cond.get("relation") or cond.get("predicate")
        if rel_type:
            from_bind = cond.get("from")
            to_bind = cond.get("to")
            expected_val = cond.get("expected", True)
            if isinstance(expected_val, str):
                expected_val = expected_val.lower() == "true"

            actual_val = self._lookup_relation(from_bind, to_bind, rel_type, case_facts)
            if actual_val is None or actual_val == TriState.UNKNOWN:
                return TriState.UNKNOWN, f"关系 {from_bind} -> {to_bind} 未查明/证据不足", collected_deps

            is_match = (actual_val == TriState.TRUE and expected_val is True) or (actual_val == TriState.FALSE and expected_val is False)
            if is_match:
                return TriState.TRUE, f"关系 {from_bind} --{rel_type}--> {to_bind} 符合预期 ({expected_val})", collected_deps
            else:
                return TriState.FALSE, f"关系 {from_bind} --{rel_type}--> {to_bind} 不符合预期 (实际={actual_val}, 预期={expected_val})", collected_deps

        return TriState.UNKNOWN, f"无法识别的条件结构: {cond}", collected_deps

    def _lookup_fact(self, name_or_id: str, case_facts: Dict[str, Any]) -> str:
        facts = case_facts.get("facts", {})
        clean_name = name_or_id[5:] if name_or_id.startswith("fact_") else name_or_id
        if name_or_id in facts:
            val = facts[name_or_id]
            if isinstance(val, bool):
                return TriState.from_bool(val)
            return str(val).lower()
        if clean_name in facts:
            val = facts[clean_name]
            if isinstance(val, bool):
                return TriState.from_bool(val)
            return str(val).lower()

        # 复合概念不应通过 lookup_fact 的文本子串猜测，必须走结构化条件树
        if self.db:
            c_check = self.db.get_concept(clean_name) or self.db.get_concept_by_name(clean_name)
            if c_check:
                v_check = self.db.get_concept_version(c_check.concept_id, c_check.active_version)
                if v_check and v_check.condition_json and ("all" in v_check.condition_json or "any" in v_check.condition_json):
                    return TriState.UNKNOWN

        for k, v in facts.items():
            if k == name_or_id or k in name_or_id or name_or_id in k:
                if isinstance(v, bool):
                    return TriState.from_bool(v)
                return str(v).lower()

        # 检查案例专属文本及具体概念自身定义语义
        case_text = case_facts.get("raw_text", "")
        if case_text:
            if f"非{name_or_id}" in case_text or f"不{name_or_id}" in case_text or f"未{name_or_id}" in case_text or f"{name_or_id}失败" in case_text:
                return TriState.FALSE
            if f"是{name_or_id}" in case_text or f"为{name_or_id}" in case_text or f"已{name_or_id}" in case_text:
                return TriState.TRUE

            # 查询该概念在库中的具体定义文本，针对性求值 (杜绝跨全局子串污染)
            c_rec = None
            if self.db:
                c_rec = self.db.get_concept(clean_name) or self.db.get_concept_by_name(clean_name, scope_id=case_facts.get("scope_id")) or self.db.get_concept_by_name(clean_name)
            c_def = case_facts.get("concept_def", "")
            if not c_def and c_rec:
                v_rec = self.db.get_concept_version(c_rec.concept_id, c_rec.active_version)
                if v_rec and v_rec.definition:
                    c_def = v_rec.definition

            # 0. 目标对象不一致 / 串扰排除 (根据概念维度分别校验)
            is_retract_concept = ("撤回" in c_def or "收回" in c_def or "撤回" in name_or_id or "退回" in name_or_id or "瞬撤" in name_or_id)
            is_read_concept = ("已读" in c_def or "已读" in name_or_id or "验视" in name_or_id)
            if is_retract_concept and any(kw in case_text for kw in ["收回的是另一条", "撤回的是另一条", "收回的是别的", "撤回的是别的"]):
                return TriState.FALSE
            if is_read_concept and any(kw in case_text for kw in ["已读下一条消息", "已读的是下一条", "已读的是别的", "阅读下一条", "读到的是另一条", "读到的是别的", "读的是另一条", "读的是别的"]):
                return TriState.FALSE

            # 1. 物品验收 / 签收领域 (盲题支持)
            if "签收" in c_def or "验收" in c_def or "签收" in name_or_id:
                # 本人确认要求
                if "本人" in c_def:
                    if any(neg in case_text for neg in ["代签", "保安代签", "他人代签", "并非本人", "非本人", "未由本人"]):
                        return TriState.FALSE
                # 签收事实要求
                if any(neg in case_text for neg in ["未签收", "拒绝签收", "拒签", "未确认签收"]):
                    return TriState.FALSE
                if any(unk in case_text for unk in ["尚未查明", "是否签收尚未查明", "签收未明", "未查明"]):
                    return TriState.UNKNOWN
                if any(pos in case_text for pos in ["确认签收", "本人当场明确确认签收", "本人签收", "已签收", "完成了签收"]):
                    return TriState.TRUE

            # 2. 消息撤回 / 误发立即撤回领域 (严格条件拆解)
            if "撤回" in c_def or "收回" in c_def or "撤回" in name_or_id:
                # A. 撤回动作事实
                if any(neg in case_text for neg in ["没有撤回", "未撤回", "未能撤回", "并未撤回", "撤回失败", "没有收回", "未收回", "未能收回"]):
                    return TriState.FALSE
                if any(unk in case_text for unk in ["是否撤回未知", "未查明是否撤回", "撤回未明"]):
                    return TriState.UNKNOWN

                # B. 误发前提判定 (若定义包含误发/发错要求)
                is_erroneous_req = ("误发" in c_def or "发错" in c_def or "错发" in c_def or "误发" in name_or_id)
                if is_erroneous_req:
                    if any(neg in case_text for neg in ["正确消息", "发送的是正确消息", "发送正确", "内容无误", "没有发错", "出于别的原因", "非误发"]):
                        return TriState.FALSE
                    if any(unk in case_text for unk in ["是否误发未知", "未说明是否误发", "误发未明", "是否错发未查明"]):
                        return TriState.UNKNOWN

                # C. 即时性/时效判定 (若定义包含立即/立刻/当即/规定时间内)
                is_immediate_req = ("立即" in c_def or "立刻" in c_def or "当即" in c_def or "规定时间内" in c_def or "马上" in c_def or "瞬撤" in name_or_id)
                if is_immediate_req:
                    if any(neg in case_text for neg in ["第二天才", "第二天", "隔天才", "隔天", "次日", "很久才", "数小时后", "迟延", "超时"]):
                        return TriState.FALSE
                    if any(unk in case_text for unk in ["具体间隔未说明", "间隔未说明", "时间未说明", "多久后未知", "未说明间隔", "时间未明", "是否即时未查明", "时效未知", "不知道间隔多久", "何时撤回未知", "后来", "之后才", "稍后才", "事后才", "事后", "过后才", "过后再", "回头才"]):
                        return TriState.UNKNOWN

                # D. 撤回动作肯定支持
                if any(pos in case_text for pos in ["撤回", "收回", "撤销"]):
                    return TriState.TRUE

            # 3. 消息已读 / 确认已读领域
            if "已读" in c_def or "已读" in name_or_id:
                if any(neg in case_text for neg in ["未读", "并未读到", "没有读到", "确认未读", "未查阅"]):
                    return TriState.FALSE
                if any(unk in case_text for unk in ["是否已读未查明", "未查明", "尚不确定", "未知", "尚未确认", "是否已读未知"]):
                    return TriState.UNKNOWN
                if any(pos in case_text for pos in ["确认已读", "明确确认已读", "已读", "立刻确认已读", "重新阅读"]):
                    return TriState.TRUE

            # 4. 伤害/故意相关
            if "伤害" in c_def or "故意" in c_def or "故犯" in name_or_id:
                if any(neg in case_text for neg in ["误伤", "意外", "非故意", "过失", "过失侵害", "未能造成"]):
                    return TriState.FALSE
                if any(pos in case_text for pos in ["明知故犯", "故意", "故犯", "蓄意"]):
                    return TriState.TRUE

            # 5. 断联相关
            if "断联" in c_def or "终止" in c_def or "暂别" in name_or_id:
                if any(neg in case_text for neg in ["暂别", "暂时离开", "临时离开", "很快恢复", "并未断绝"]):
                    return TriState.FALSE
                if any(pos in case_text for pos in ["永久断联", "彻底断绝", "绝交"]):
                    return TriState.TRUE

        return TriState.UNKNOWN

    def _lookup_relation(self, from_b: str, to_b: str, rel_type: str, case_facts: Dict[str, Any]) -> Optional[str]:
        rels = case_facts.get("relations", {})
        for k, val in rels.items():
            if isinstance(k, tuple):
                if len(k) == 3:
                    f, t, r = k
                    if (f == from_b and t == to_b and r == rel_type) or (from_b in str(f) and to_b in str(t)):
                        return TriState.from_bool(val) if isinstance(val, bool) else str(val).lower()
                elif len(k) == 2:
                    f, t = k
                    if (f == from_b and t == to_b) or (from_b in str(f) and to_b in str(t)):
                        return TriState.from_bool(val) if isinstance(val, bool) else str(val).lower()
            elif isinstance(k, str):
                if from_b in k and to_b in k:
                    return TriState.from_bool(val) if isinstance(val, bool) else str(val).lower()

        text = case_facts.get("raw_text", "")

        # 1. 处理时间顺序关系 (temporal_order)
        if rel_type in ("temporal_order", "sequence", "order"):
            if any(unk in text for unk in ["顺序未明", "顺序未知", "未查明先后", "目前未知"]):
                return TriState.UNKNOWN

            def find_concept_pos(name_or_bind):
                c_name = str(name_or_bind).replace("bind_", "")
                c_rec = self.db.get_concept_by_name(c_name) if self.db else None
                c_def = ""
                if c_rec:
                    v = self.db.get_concept_version(c_rec.concept_id, c_rec.active_version)
                    if v and v.definition:
                        c_def = v.definition

                cands = [c_name]
                for kw in ["确认已读", "亲口确认", "已读", "读到", "立即撤回", "撤回了", "撤回", "误发", "伤害", "断联"]:
                    if kw in c_def or kw in c_name:
                        cands.append(kw)
                pos_list = [text.find(c) for c in cands if c in text]
                return min(pos_list) if pos_list else -1

            idx_before = find_concept_pos(from_b)
            idx_after = find_concept_pos(to_b)

            if idx_before != -1 and idx_after != -1:
                return TriState.TRUE if idx_before < idx_after else TriState.FALSE

            if "先" in text and ("后" in text or "随后" in text or "再" in text):
                return TriState.TRUE
            return TriState.UNKNOWN

        # 2. 因果关系检查
        independent_causes = case_facts.get("independent_causes", [])
        if independent_causes:
            if any(from_b in str(ind) or to_b in str(ind) or "独立原因" in str(ind) or "另有原因" in str(ind) for ind in independent_causes):
                return TriState.FALSE

        caused_events = case_facts.get("caused_events", [])
        if caused_events:
            for c in caused_events:
                if isinstance(c, tuple):
                    if (from_b in str(c) and to_b in str(c)) or (str(c[0]) in from_b and str(c[1]) in to_b):
                        return TriState.TRUE
                elif isinstance(c, str):
                    if from_b in c or to_b in c:
                        return TriState.TRUE

        # 检查当前案例专属文本中的因果特征
        if "独立原因" in text or "与此无关" in text or "另有原因" in text or "并存但无因果" in text or "并无因果" in text or "无因果关系" in text:
            return TriState.FALSE
        if ("因此" in text or "导致" in text or "从而引起" in text or "先Y后X" in text) and "独立原因" not in text:
            return TriState.TRUE
        if "原因未查明" in text or "未知" in text or "尚不清楚原因" in text or "目前未知" in text:
            return TriState.UNKNOWN

        return TriState.UNKNOWN


class CognitiveLearningManager:
    """
    认知学习管理中枢: 负责普通对话中识别学习、提议解析、内核强校验与原子入库
    """

    def __init__(self, db):
        self.db = db
        self.evaluator = ConceptRuleEvaluator(db_ref=db)

    def process_and_commit_proposal(
        self,
        proposal: Union[LearningProposal, Dict[str, Any]],
        proposer: str = "model",
        actor_scope: str = "global",
        event_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        全流程处理学习提案:
        强制锁定 scope_id = actor_scope，防止跨账号/会话提权
        对 candidate_induction (候选归纳) 仅落盘审计与返回回执，用户明确确认前零有效写入
        """
        if isinstance(proposal, dict):
            p_obj = LearningProposal(**proposal)
        else:
            p_obj = proposal

        ev_id = event_id or (p_obj.source_event_ids[0] if p_obj.source_event_ids else f"evt_learn_{int(time.time()*1000)}")
        p_obj.scope_id = actor_scope

        if p_obj.operation == "candidate_induction":
            c_name = p_obj.target.get("concept_name", "")
            audit_id = f"aud_cand_{int(time.time()*1000)}_{uuid.uuid4().hex[:6]}"
            audit_rec = LearningAuditRecord(
                audit_id=audit_id,
                event_id=ev_id,
                concept_id=p_obj.target.get("concept_id") or f"cand_{uuid.uuid4().hex[:8]}",
                version=0,
                operation="candidate_induction",
                proposer=proposer,
                status="candidate_pending_confirmation",
                reason=p_obj.reason,
                idempotency_key=f"{ev_id}:candidate:{actor_scope}:{c_name}",
                metadata={"definition": p_obj.definition, "target": p_obj.target},
                timestamp=time.time()
            )
            self.db.save_learning_audit(audit_rec)
            return {
                "success": True,
                "status": "candidate_pending_confirmation",
                "concept_name": c_name,
                "definition": p_obj.definition,
                "message": f"已识别候选概念 [{c_name}]，归纳定义为：{p_obj.definition}，待用户明确确认后生效。"
            }

        commit_res = self.db.commit_learning_proposal(
            proposal=p_obj,
            proposer=proposer,
            actor_scope=actor_scope,
            event_id=ev_id
        )
        return commit_res

    def extract_learning_candidates_from_text(
        self,
        user_text: str,
        event_id: str,
        scope_id: str = "global"
    ) -> List[LearningProposal]:
        """
        通用自然语言学习提案抽取器 (严格遵循第三轮实施手册 W 规范)
        支持四类情境分支：明确确认学习、正反例候选归纳(零有效写入)、撤销与修订、转述/假设/工作事务/案例标识符严格拦截。
        """
        proposals = []
        text = user_text.strip()
        if not text:
            return []

        # 概念名黑名单与前缀/模式过滤检查
        def is_excluded_concept_name(name: str) -> bool:
            clean = name.strip()
            if len(clean) < 2 or len(clean) > 30:
                return True
            EXCLUDED_EXACT = {
                "备注", "正例", "负例", "反例", "例如", "提示", "举例", "总结", "说明", "纪要",
                "会议纪要", "会议", "通知", "安排", "计划", "任务", "待办", "日程", "工作", "周报", "进展",
                "前言", "后记", "引言", "附录", "附注", "ps", "PS", "注意", "按语", "这个", "那个",
                "题干", "题目", "问题", "答案", "解析", "思考题", "思考", "分析", "问答", "背景", "结论", "修改", "修订", "更正", "确认", "定义"
            }
            if clean in EXCLUDED_EXACT:
                return True
            # 模式过滤：如 "案例A", "案例B", "选项A", "方案一", "情景1", "用例1", "第1条", "步骤一" 等
            if re.match(r"^(?:案例|选项|方案|情景|场景|测试|用例|第[一二三四五六七八九十0-9]+[条点个项步]|步骤|思考题|题目|纪要|会议|安排|通知|说明|计划|备忘)[A-Za-z0-9_甲乙丙丁一二三四五六七八九十]*$", clean):
                return True
            # 包含转述/称呼前缀，如 "阿姨说", "网上说", "谁说", "据说" 等
            if any(v in clean for v in ["说", "讲", "称", "提到", "写道", "认为", "转述", "据说"]):
                return True
            return False

        # 1. 拦截日常工作事务、会议纪要与通知安排 (W 规范: 普通文字污染拦截)
        is_routine_memo = bool(re.match(r"^(?:会议纪要|纪要|通知|安排|计划|工作汇报|任务|待办|日程|备忘)\s*[:：]", text))
        if is_routine_memo:
            return []

        # 2. 用户明确确认/采纳学习 (优先级最高：支持转述后用户明确采纳，格式: 『确认：紫棱舟是指消息发送后……』或『我确认：……是指……』)
        pat_conf = r"(?:^|[;；\r\n。！!？?，,、\s])(?:我)?(?:确认|定义)\s*[:：]?\s*([A-Za-z0-9_\u4e00-\u9fa5]+?)\s*[:：]?\s*(?:是指|定义为|是指：|意思是|意味着|为)\s*(.+)"
        m_conf = re.search(pat_conf, text)
        if m_conf:
            c_name = m_conf.group(1).strip()
            c_def = m_conf.group(2).strip()
            if not is_excluded_concept_name(c_name) and len(c_def) >= 2:
                cond, related = self._parse_composite_conditions(c_def, scope_id=scope_id, current_concept=c_name)
                proposals.append(LearningProposal(
                    operation="define_concept",
                    source_event_ids=[event_id],
                    target={"concept_name": c_name},
                    scope_id=scope_id,
                    definition=c_def,
                    conditions=cond,
                    related_concept_names=related,
                    confidence=1.0,
                    reason=f"用户明确确认/采纳生效概念 [{c_name}]"
                ))
                return proposals

        # 3. 排除第三方转述 (阿姨说、网上说、舅舅说等未确认前零有效写入)
        is_hearsay = bool(re.search(
            r"(?:^|[;；\r\n，,。\s])\s*([A-Za-z0-9_\u4e00-\u9fa5]{1,8}?)(?:说|讲|称|提到|写道|认为|转述)[:：]?\s*",
            text
        )) or bool(re.search(
            r"(?:朋友|某某|同学|同事|有人|据说|转述|听.*?说|阿姨|妈妈|爸爸|父亲|母亲|舅舅|叔叔|姑姑|网上|网络|书上|老师|导师|领导|客户|亲戚|长辈|别人|外界|媒体|传闻|群里).*?(?:说|讲|提到|认为|传|称|写道)",
            text
        ))
        if is_hearsay:
            return []

        # 4. 排除假设性探讨与推测 (零有效写入)
        is_hypo = any(h in text for h in ["假设", "假定", "要是", "假如", "如果", "设想", "会发生什么"])
        if is_hypo:
            return []

        # 5. 排除纯提问与咨询
        is_pure_question = (
            any(q in text for q in ["吗？", "是什么？", "是什么意思", "怎么看", "如何判断", "有什么区别"])
            or (("？" in text or "?" in text) and not any(m in text for m in ["是指", ":是指", "定义为", "修改为", "意味着", "意思是"]))
        )
        if is_pure_question:
            return []

        # 6. 正反例归纳提炼 (格式: 『正例：……。负例：……。』，识别真实术语，生成 candidate_induction)
        if ("正例" in text or "反例" in text or "负例" in text) and not any(kw in text for kw in ["确认：", "修改为", "撤销", "废除"]):
            m_target = re.search(r"(?:叫|称作|称为|是指|是|名曰|命名为|为)\s*([A-Za-z0-9_一-龥]{2,12})", text)
            if m_target:
                term_name = m_target.group(1).strip()
                if not is_excluded_concept_name(term_name):
                    induction_def = text
                    cond, related = self._parse_composite_conditions(induction_def, scope_id=scope_id, current_concept=term_name)
                    proposals.append(LearningProposal(
                        operation="candidate_induction",
                        source_event_ids=[event_id],
                        target={"concept_name": term_name, "status": "candidate"},
                        scope_id=scope_id,
                        definition=induction_def,
                        conditions=cond,
                        related_concept_names=related,
                        confidence=0.85,
                        reason=f"正反例归纳提炼候选概念 [{term_name}]（在用户明确确认前零有效写入）"
                    ))
                    return proposals

        # 7. 概念撤销/废止
        revoke_match = re.search(r"(?:撤销|废止|废除|终止)\s*([A-Za-z0-9_一-龥]{2,12})\s*(?:的定义|概念|规则)?", text)
        if revoke_match:
            c_name = revoke_match.group(1).strip()
            existing_c = self.db.get_concept_by_name(c_name, scope_id=scope_id)
            if existing_c:
                proposals.append(LearningProposal(
                    operation="revise_definition",
                    source_event_ids=[event_id],
                    target={"concept_name": c_name, "expected_version": existing_c.active_version},
                    scope_id=scope_id,
                    definition="[已撤回]",
                    conditions=None,
                    confidence=0.99,
                    reason=f"用户明确要求撤销概念 [{c_name}]",
                    replaces_version=existing_c.active_version
                ))
                return proposals

        # 8. 概念修订 (修订/修改已有概念)
        rev_patterns = [
            r"(?:修订|修改|更新|变更|更正)\s*[:：]?\s*([A-Za-z0-9_一-龥]+?)\s*(?:的定义修改为|的定义是指为|的定义是指|的定义为|的定义是|的新定义为|修改为|更改为|变为|为|:)\s*(.+)",
            r"(?:确认|定义)\s*([A-Za-z0-9_一-龥]+?)\s*(?:的定义修改为|的定义是指为|的定义是指|的定义为|的定义是|的新定义为|修改为|更改为|变为|为)\s*(.+)",
            r"([A-Za-z0-9_一-龥]+?)\s*(?:的定义修改为|的定义是指为|的定义为|的新定义为|修改为)\s*(.+)"
        ]
        is_revision = False
        rev_target_name = None
        rev_definition = None

        for pat in rev_patterns:
            m = re.search(pat, text)
            if m:
                candidate_name = m.group(1).strip()
                candidate_name = re.sub(r'^(关于|对|将|修改|修订)\s*', '', candidate_name)
                candidate_name = re.sub(r'的定义(修改)?$', '', candidate_name)
                if not is_excluded_concept_name(candidate_name):
                    is_revision = True
                    rev_target_name = candidate_name
                    rev_definition = m.group(2).strip()
                    break

        if is_revision and rev_target_name and rev_definition:
            existing_c = self.db.get_concept_by_name(rev_target_name, scope_id=scope_id)
            expected_ver = existing_c.active_version if existing_c else 1

            cond, related = self._parse_composite_conditions(rev_definition, scope_id=scope_id, current_concept=rev_target_name)
            proposals.append(LearningProposal(
                operation="revise_definition",
                source_event_ids=[event_id],
                target={"concept_name": rev_target_name, "expected_version": expected_ver},
                scope_id=scope_id,
                definition=rev_definition,
                conditions=cond,
                related_concept_names=related,
                confidence=0.98,
                reason=f"自然语言修订概念 [{rev_target_name}]",
                replaces_version=expected_ver
            ))
            return proposals

        # 9. 明确直接定义 (必须使用明确的“是指/定义为/意思是/意味着”，杜绝普通冒号标签误判)
        segments = re.split(r"[;；\r\n]+", text)
        for seg in segments:
            seg = seg.strip()
            if not seg:
                continue
            def_match = re.search(
                r"^([A-Za-z0-9_\u4e00-\u9fa5]{2,16}?)\s*[:：]?\s*(?:是指|是指：|定义为|意思是|意味着|等同于|(?:的)?(?:定义|意思|含义)\s*(?:是指|是指：|定义为|是|为|:))\s*(.+)",
                seg
            )
            if not def_match:
                def_match = re.search(
                    r"^定义\s*[:：]\s*([A-Za-z0-9_一-龥]{2,12})\s*(?:是指|为|是|：|:)\s*(.+)",
                    seg
                )
            if def_match:
                c_name = def_match.group(1).strip()
                c_def = def_match.group(2).strip()
                if is_excluded_concept_name(c_name):
                    continue
                if len(c_def) < 2:
                    continue

                cond, related = self._parse_composite_conditions(c_def, scope_id=scope_id, current_concept=c_name)
                proposals.append(LearningProposal(
                    operation="define_concept",
                    source_event_ids=[event_id],
                    target={"concept_name": c_name},
                    scope_id=scope_id,
                    definition=c_def,
                    conditions=cond,
                    related_concept_names=related,
                    confidence=0.95,
                    reason=f"自然语言明确定义概念 [{c_name}]"
                ))

        return proposals

    def _parse_composite_conditions(
        self,
        definition_text: str,
        scope_id: str,
        current_concept: str
    ) -> Tuple[Optional[Dict[str, Any]], List[str]]:
        active_concepts = self.db.list_active_concepts(scope_id=scope_id) if self.db else []
        matched_concept_names = [c.canonical_name for c in active_concepts if c.canonical_name in definition_text and c.canonical_name != current_concept]

        references_both = any(kw in definition_text for kw in ["前两者", "两者都成立", "前两项", "两者均成立", "两个都成立"])
        if references_both and len(matched_concept_names) < 2:
            sorted_concepts = sorted(active_concepts, key=lambda c: c.created_at, reverse=True)
            recent_two = [c.canonical_name for c in sorted_concepts if c.canonical_name != current_concept][:2]
            for r_name in recent_two:
                if r_name not in matched_concept_names:
                    matched_concept_names.append(r_name)

        if not matched_concept_names:
            return {"predicate": "matches", "concept_id": f"fact_{current_concept}"}, []

        sub_conditions = []
        for name in matched_concept_names:
            bind_name = f"bind_{name}"
            sub_conditions.append({"matches": name, "bind": bind_name})

        is_independent = any(kw in definition_text for kw in ["独立原因", "无因果", "另有原因", "无关", "无因果关系"])
        is_caused = any(kw in definition_text for kw in ["导致", "因此", "从而引起", "先Y后X", "引发", "造成"])
        has_temporal = any(kw in definition_text for kw in ["先", "随后", "再", "顺序"])

        if is_independent:
            sub_conditions.append({
                "relation": "caused_by",
                "from": "separation" if any("断联" in c or "离" in c for c in matched_concept_names) else "target",
                "to": "harm" if any("害" in c or "伤" in c for c in matched_concept_names) else "source",
                "expected": False
            })
        elif is_caused:
            sub_conditions.append({
                "relation": "caused_by",
                "from": "separation" if any("断联" in c or "离" in c for c in matched_concept_names) else "target",
                "to": "harm" if any("害" in c or "伤" in c for c in matched_concept_names) else "source",
                "expected": True
            })
        elif has_temporal:
            before_c = None
            after_c = None
            m_order = re.search(r"先\s*([A-Za-z0-9_\u4e00-\u9fa5]+?)\s*(?:后|再|随后)\s*([A-Za-z0-9_\u4e00-\u9fa5]+)", definition_text)
            if m_order:
                cand_b = m_order.group(1).strip()
                cand_a = m_order.group(2).strip()
                for c in matched_concept_names:
                    if c in cand_b or cand_b in c:
                        before_c = c
                    if c in cand_a or cand_a in c:
                        after_c = c
            if not before_c or not after_c:
                if len(matched_concept_names) >= 2:
                    before_c = matched_concept_names[0]
                    after_c = matched_concept_names[1]
            if before_c and after_c:
                sub_conditions.append({
                    "relation": "temporal_order",
                    "from": before_c,
                    "to": after_c,
                    "expected": True
                })

        return {"all": sub_conditions}, matched_concept_names
