"""
api.py - 精神分析认知智能体统一封装接口 (Python SDK / Debugging Interface)
提供面向开发者与调试工具的高级 API:
- 对话交互 (包含完整精神动力学诊断数据)
- 配置热重载与持久化 (psyche_config.json)
- 状态快照导出
- 调试注入 (创伤注入、律令注入、休眠模拟、一键重置)
"""
import os
import json
import time
import uuid
from dataclasses import asdict
from pathlib import Path
from typing import Dict, Any, Optional, List, Union
from config import RunMode, LLMConfig, DynamicHyperparams, DEFAULT_DYNAMICS, DEFAULT_LLM
from orchestrator import Orchestrator
from models.schemas import (
    DriveVector, PulseTag, SensoryStimulus, SensoryModality, SocialFeedbackEvent, EmbodiedAction,
    ContactRecord, RelationFeedbackEvent, RelationOutreachAttempt
)

CONFIG_FILE_PATH = "psyche_config.json"

class PsycheAgentAPI:
    def __init__(
        self,
        config_path: Union[str, Any] = CONFIG_FILE_PATH,
        state_path: str = "psyche/psyche_state.json",
        auto_load: bool = True,
        orchestrator: Optional[Any] = None,
        device_registry: Optional[Any] = None,
        run_root: Optional[str] = None,
        instance_id: Optional[str] = None,
        resource_paths: Optional[Dict[str, str]] = None,
        allow_shell: bool = False
    ):
        if run_root is not None:
            if orchestrator is not None:
                raise ValueError('Specify run_root or an existing orchestrator, not both')
            from psyche.runtime_assembly import assemble_isolated_api
            assembled = assemble_isolated_api(run_root, instance_id=instance_id,
                resource_paths=resource_paths, allow_shell=allow_shell,
                auto_load=auto_load, device_registry=device_registry)
            self.__dict__.update(assembled.__dict__)
            return
        if isinstance(config_path, Orchestrator):
            self.orchestrator = config_path
            self.llm_config = self.orchestrator.llm_config
            self.dyn_params = self.orchestrator.dyn_params
            self.config_path = CONFIG_FILE_PATH
            self.state_path = getattr(self.orchestrator, "state_file", state_path)
            return

        if orchestrator is not None:
            self.orchestrator = orchestrator
            self.llm_config = self.orchestrator.llm_config
            self.dyn_params = self.orchestrator.dyn_params
            self.config_path = str(config_path)
            self.state_path = state_path
            self.orchestrator.config_file = str(config_path)
            return

        self.config_path = str(config_path)
        self.state_path = state_path
        self.llm_config, self.dyn_params = self._load_persisted_config()
        self.orchestrator = Orchestrator(
            dyn_params=self.dyn_params,
            llm_config=self.llm_config,
            state_file=self.state_path,
            auto_load=auto_load,
            device_registry=device_registry
        )
        self.orchestrator.config_file = self.config_path

    def _load_persisted_config(self) -> tuple[LLMConfig, DynamicHyperparams]:
        """加载已持久化的配置，若无则使用默认值并根据环境变量补充"""
        llm_cfg = LLMConfig()
        dyn_cfg = DynamicHyperparams()

        if os.path.exists(self.config_path):
            try:
                with open(self.config_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                
                # 读取 LLM 配置
                llm_data = data.get("llm", {})
                if "run_mode" in llm_data:
                    llm_cfg.run_mode = RunMode(llm_data["run_mode"])
                if 'remote_calls_enabled' in llm_data:
                    if type(llm_data['remote_calls_enabled']) is not bool:
                        raise ValueError('remote_calls_enabled must be boolean')
                    llm_cfg.remote_calls_enabled = llm_data['remote_calls_enabled']
                if "openai_api_key" in llm_data:
                    llm_cfg.openai_api_key = llm_data["openai_api_key"]
                if "openai_base_url" in llm_data:
                    llm_cfg.openai_base_url = llm_data["openai_base_url"]
                if "ego_model" in llm_data:
                    llm_cfg.ego_model = llm_data["ego_model"]
                if "meta_model" in llm_data:
                    llm_cfg.meta_model = llm_data["meta_model"]
                if "request_timeout_sec" in llm_data:
                    llm_cfg.request_timeout_sec = max(1.0, min(120.0, float(llm_data["request_timeout_sec"])))
                if "gemini_api_key" in llm_data:
                    llm_cfg.gemini_api_key = llm_data["gemini_api_key"]
                if "gemini_model" in llm_data:
                    llm_cfg.gemini_model = llm_data["gemini_model"]

                # 读取动力学参数
                dyn_data = data.get("dynamics", {})
                for k, v in dyn_data.items():
                    if hasattr(dyn_cfg, k):
                        if k in ("embedding_dim", "batch_settle_rounds"):
                            setattr(dyn_cfg, k, int(v))
                        else:
                            setattr(dyn_cfg, k, float(v) if isinstance(v, (int, float)) else v)
            except Exception:
                pass
        return llm_cfg, dyn_cfg

    def save_config(self) -> Dict[str, Any]:
        """将当前配置保存持久化到 JSON 文件"""
        resources = getattr(self.orchestrator, 'runtime_resources', None)
        if resources:
            resources.validate()
        data = {
            "llm": {
                "run_mode": self.llm_config.run_mode.value,
                "remote_calls_enabled": self.llm_config.remote_calls_enabled,
                "openai_api_key": self.llm_config.openai_api_key,
                "openai_base_url": self.llm_config.openai_base_url,
                "ego_model": self.llm_config.ego_model,
                "meta_model": self.llm_config.meta_model,
                "request_timeout_sec": self.llm_config.request_timeout_sec,
                "gemini_api_key": self.llm_config.gemini_api_key,
                "gemini_model": self.llm_config.gemini_model,
            },
            "dynamics": {
                "lambda_decay": self.dyn_params.lambda_decay,
                "eta_hebb": self.dyn_params.eta_hebb,
                "gamma_hebb": self.dyn_params.gamma_hebb,
                "alpha_superego": self.dyn_params.alpha_superego,
                "beta_superego_decay": self.dyn_params.beta_superego_decay,
                "theta_unconscious": self.dyn_params.theta_unconscious,
                "theta_dream": self.dyn_params.theta_dream,
                "sleep_threshold_sec": self.dyn_params.sleep_threshold_sec,
                "batch_settle_rounds": self.dyn_params.batch_settle_rounds
            }
        }
        data['dynamics'] = asdict(self.dyn_params)
        # Environment-provided credentials remain environment-provided. Only
        # persist a credential explicitly configured in this file or update.
        persisted_keys=set(getattr(self,'_explicit_config_keys',set()))
        if Path(self.config_path).is_file():
            previous=json.loads(Path(self.config_path).read_text(encoding='utf-8-sig'))
            persisted_keys.update(k for k in ('openai_api_key','gemini_api_key') if k in previous.get('llm',{}))
        for key in ('openai_api_key','gemini_api_key'):
            if key not in persisted_keys:data['llm'].pop(key,None)
        if resources:
            data['llm'] = {key: value for key, value in asdict(self.llm_config).items()
                           if key not in ('openai_api_key', 'gemini_api_key')}
            data['runtime'] = {name: str(resources.paths[key]) for name, key in (
                ('db_path', 'db'), ('state_path', 'state'), ('matrix_path', 'matrix'),
                ('config_path', 'config'), ('workspace_root', 'workspace'),
                ('skills_dir', 'skills'), ('logs_dir', 'logs'), ('outbound_path', 'outbound'))}
        with open(self.config_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        return data

    def update_config(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        """热更新配置并同步到底层各引擎"""
        llm_patch = patch.get("llm", {})
        dyn_patch = patch.get("dynamics", {})
        if ('enable_python_sandbox' in dyn_patch and
                dyn_patch['enable_python_sandbox'] != self.dyn_params.enable_python_sandbox):
            raise ValueError('Changing the execution boundary requires a new isolated instance')

        # 更新 LLM 配置
        if "run_mode" in llm_patch:
            self.llm_config.run_mode = RunMode(llm_patch["run_mode"])
        if 'remote_calls_enabled' in llm_patch:
            if type(llm_patch['remote_calls_enabled']) is not bool:
                raise ValueError('remote_calls_enabled must be boolean')
            self.llm_config.remote_calls_enabled = llm_patch['remote_calls_enabled']
            if self.llm_config.remote_calls_enabled:
                self.orchestrator.budget_ledger.model_call_control.resume()
        if "openai_api_key" in llm_patch:
            self._explicit_config_keys=getattr(self,'_explicit_config_keys',set())|{'openai_api_key'}
            self.llm_config.openai_api_key = llm_patch["openai_api_key"]
        if "openai_base_url" in llm_patch:
            self.llm_config.openai_base_url = llm_patch["openai_base_url"]
        if "ego_model" in llm_patch:
            self.llm_config.ego_model = llm_patch["ego_model"]
        if "meta_model" in llm_patch:
            self.llm_config.meta_model = llm_patch["meta_model"]
        if "gemini_api_key" in llm_patch:
            self._explicit_config_keys=getattr(self,'_explicit_config_keys',set())|{'gemini_api_key'}
            self.llm_config.gemini_api_key = llm_patch["gemini_api_key"]
        if "gemini_model" in llm_patch:
            self.llm_config.gemini_model = llm_patch["gemini_model"]

        # 更新动力学参数
        for k, v in dyn_patch.items():
            if hasattr(self.dyn_params, k):
                if k in ("embedding_dim", "batch_settle_rounds"):
                    val = int(v) if str(v).isdigit() else v
                else:
                    val = float(v) if isinstance(v, (int, float, str)) and str(v).replace('.', '', 1).isdigit() else v
                setattr(self.dyn_params, k, val)

        # 重新同步给内部各组件
        from models.embeddings import get_embedding_provider
        self.orchestrator.llm_config = self.llm_config
        self.orchestrator.dyn_params = self.dyn_params
        if getattr(self.orchestrator, 'budget_ledger', None):
            self.orchestrator.budget_ledger.daily_token_limit = self.dyn_params.background_daily_token_limit
            self.orchestrator.budget_ledger.hourly_call_limit = self.dyn_params.background_hourly_call_limit
        self.orchestrator.ego.config = self.llm_config
        self.orchestrator.meta_judge.config = self.llm_config
        new_embedder = get_embedding_provider(self.llm_config, dim=self.dyn_params.embedding_dim)
        self.orchestrator.embedder = new_embedder
        if hasattr(self.orchestrator, "sensory_adapter") and self.orchestrator.sensory_adapter:
            self.orchestrator.sensory_adapter.embedder = new_embedder
        if hasattr(self.orchestrator, "superego") and self.orchestrator.superego:
            self.orchestrator.superego.embedding_provider = new_embedder
        if hasattr(self.orchestrator, "superego_synth") and self.orchestrator.superego_synth:
            self.orchestrator.superego_synth.embedder = new_embedder
        if hasattr(self.orchestrator, "adaptive_engine") and self.orchestrator.adaptive_engine:
            self.orchestrator.adaptive_engine.embedder = new_embedder

        self.save_config()
        return self.get_config_view()

    def get_config_view(self) -> Dict[str, Any]:
        """获取当前配置快照 (对敏感 Key 进行脱敏)"""
        raw_key = self.llm_config.openai_api_key
        masked_openai_key = f"{raw_key[:4]}...{raw_key[-4:]}" if len(raw_key) > 8 else ("***" if raw_key else "")
        raw_gemini = self.llm_config.gemini_api_key
        masked_gemini_key = f"{raw_gemini[:4]}...{raw_gemini[-4:]}" if len(raw_gemini) > 8 else ("***" if raw_gemini else "")

        return {
            "llm": {
                "run_mode": self.llm_config.run_mode.value,
                "remote_calls_enabled": self.llm_config.remote_calls_enabled,
                "openai_api_key": self.llm_config.openai_api_key,
                "openai_api_key_masked": masked_openai_key,
                "openai_base_url": self.llm_config.openai_base_url,
                "ego_model": self.llm_config.ego_model,
                "meta_model": self.llm_config.meta_model,
                "gemini_api_key": self.llm_config.gemini_api_key,
                "gemini_api_key_masked": masked_gemini_key,
                "gemini_model": self.llm_config.gemini_model
            },
            "dynamics": {
                "lambda_decay": self.dyn_params.lambda_decay,
                "eta_hebb": self.dyn_params.eta_hebb,
                "gamma_hebb": self.dyn_params.gamma_hebb,
                "alpha_superego": self.dyn_params.alpha_superego,
                "beta_superego_decay": self.dyn_params.beta_superego_decay,
                "theta_unconscious": self.dyn_params.theta_unconscious,
                "theta_dream": self.dyn_params.theta_dream,
                "sleep_threshold_sec": self.dyn_params.sleep_threshold_sec,
                "batch_settle_rounds": self.dyn_params.batch_settle_rounds
            }
        }

    def chat(self, message: str, custom_ts: Optional[float] = None) -> Dict[str, Any]:
        """
        主对话 API 接口:
        返回对外回复、内部闪念、脉冲标签、动力学诊断与 Token 统计全景对象
        """
        cognition = getattr(self.orchestrator, 'cognition', None)
        if cognition and cognition.enabled:
            admitted=cognition.accept_web(message)
            return {**admitted,'accepted':True,'speech':'','response':'','round':self.orchestrator.round_count}
        output = self.orchestrator.step(message, custom_ts=custom_ts)
        info = self.orchestrator.last_round_info

        state = self.get_state()

        meta_res = info.get("meta_output")
        meta_dict = None
        if meta_res:
            if isinstance(meta_res, dict):
                meta_dict = {
                    "episode_summary": meta_res.get("episode_summary"),
                    "repressed_trauma": meta_res.get("repressed_trauma"),
                    "new_big_other_law": meta_res.get("new_big_other_law"),
                    "tokens_used": meta_res.get("tokens_used", 0)
                }
            else:
                meta_dict = {
                    "episode_summary": getattr(meta_res, "episode_summary", None),
                    "repressed_trauma": getattr(meta_res, "repressed_trauma", None),
                    "new_big_other_law": getattr(meta_res, "new_big_other_law", None),
                    "tokens_used": getattr(meta_res, "tokens_used", 0)
                }

        return {
            "round": self.orchestrator.round_count,
            "session_id": self.orchestrator.session_id,
            "user_message_id": info.get("user_message_id"),
            "assistant_message_id": info.get("assistant_message_id"),
            "is_mock": info.get("is_mock", False),
            "remote_error": info.get("remote_error"),
            "speech": output.speech,
            "response": output.speech,
            "monologue": output.monologue,
            "decision": output.decision.model_dump() if output.decision else None,
            "decision_trace": output.decision_trace.model_dump() if output.decision_trace else None,
            "pending_verification": self.orchestrator.pending_verification,
            "evidences": [e.model_dump() for e in self.orchestrator.session_evidences],
            "tool_call": output.tool_call,
            "tool_result": output.tool_result,
            "action": output.action.model_dump() if output.action else None,
            "action_result": output.action_result.model_dump() if output.action_result else None,
            "defense_mechanism": output.defense_mechanism or info.get("defense_mechanism", "现实调停"),
            "pulse": {
                "catharsis": output.pulse.catharsis,
                "delta": output.pulse.delta,
                "repress": output.pulse.repress,
                "law_hint": output.pulse.law_hint
            },
            "snapshots": {
                "state_before": info.get("state_before", {}),
                "state_fast_pass": info.get("state_fast_pass", {}),
                "state_after": info.get("state_after", {})
            },
            "budget_info": info.get("budget_info", {}),
            "task": output.task_record.model_dump() if output.task_record else info.get("task_record"),
            "psyche_state": state["id_state"],
            "superego_state": state["superego_state"],
            "diagnostics": {
                "hijacked_params": info.get("hijacked_params", {}),
                "somatic_marker": info.get("somatic_marker", ""),
                "gaze_level": info.get("gaze_level", "温和审视"),
                "gaze_directive": info.get("gaze_directive", ""),
                "unconscious_triggered": info.get("unconscious_triggered", False),
                "trauma_flash": info.get("trauma_flash"),
                "dream_event": info.get("dream_event"),
                "repetition_compulsion_fired": info.get("repetition_compulsion_fired", False),
                "compulsion_monologue": info.get("compulsion_monologue"),
                "subtext": info.get("subtext", ""),
                "is_tripped": info.get("is_tripped", False),
                "breaker_snapshot": info.get("breaker_snapshot", {}),
                "objet_a": info.get("objet_a", {}),
                "active_memory_traces": info.get("active_memory_traces", []),
                "meta_triggered": info.get("meta_triggered", False),
                "meta_output": meta_dict
            },
            "tokens": {
                "round_tokens": info.get("round_tokens", 0),
                "total_tokens": self.orchestrator.total_tokens_used
            }
        }

    def get_state(self) -> Dict[str, Any]:
        """获取当前系统全景状态快照 (适合前端可视化与状态监控)"""
        id_st = self.orchestrator.id_engine.state
        d = id_st.drives
        sup_st = self.orchestrator.superego.state
        vault = self.orchestrator.vault
        topic_snapshot = self.orchestrator.adaptive_engine.get_topic_model_snapshot()

        cue_counts = {c: len(ids) for c, ids in vault._cue_index.items()}

        return {
            "round_count": self.orchestrator.round_count,
            "id_state": {
                "drives": {
                    "eros_connection": round(d.eros_connection, 3),
                    "eros_curiosity": round(d.eros_curiosity, 3),
                    "aggression": round(d.aggression, 3),
                    "thanatos_compulsion": round(d.thanatos_compulsion, 3),
                    "thanatos_nirvana": round(d.thanatos_nirvana, 3)
                },
                "base_drives": {
                    "eros_connection": round(id_st.base_drives.eros_connection, 3),
                    "eros_curiosity": round(id_st.base_drives.eros_curiosity, 3),
                    "aggression": round(id_st.base_drives.aggression, 3),
                    "thanatos_compulsion": round(id_st.base_drives.thanatos_compulsion, 3),
                    "thanatos_nirvana": round(id_st.base_drives.thanatos_nirvana, 3)
                },
                "total_tension": round(id_st.total_tension, 3),
                "last_update_ts": id_st.last_update_ts
            },
            "superego_state": {
                "severity": round(sup_st.severity, 3),
                "guilt_tension": round(sup_st.guilt_tension, 3),
                "laws": [
                    {
                        "law_id": l.law_id,
                        "content": l.content,
                        "source": l.source,
                        "weight": round(l.weight, 2)
                    }
                    for l in sup_st.laws
                ]
            },
            "memory_vault": {
                "dormant_count": len(vault.dormant_traces),
                "explicit_count": len(vault.dormant_traces),
                "explicit_samples": [m.summary for m in list(vault.dormant_traces.values())[-5:]],
                "repressed_count": len(vault.repressed_memories),
                "total_repressed_charge": round(vault.get_total_repressed_charge(), 3),
                "repressed_items": [
                    {
                        "mem_id": m.mem_id,
                        "summary": m.summary,
                        "charge": round(m.repressed_charge, 2),
                        "associated_drive": m.associated_drive
                    }
                    for m in vault.repressed_memories
                ],
                "cue_index_stats": {
                    "total_cues": len(vault._cue_index),
                    "cue_counts": cue_counts
                }
            },
            "autobiographical_profile": vault.profile.model_dump(),
            "objet_petit_a": self.orchestrator.objet_a.model_dump(),
            "jouissance_breaker": self.orchestrator.breaker.get_snapshot(d_comp=d.thanatos_compulsion).model_dump(),
            "adaptive_topics": topic_snapshot,
            "tokens_total": self.orchestrator.total_tokens_used,
            "billing_stats": {
                "tokens_total": self.orchestrator.total_tokens_used,
                "multiplier": 0.35,
                "estimated_cost_cny": round(self.orchestrator.total_tokens_used * 0.000000525, 4),
                "model": self.llm_config.ego_model,
                "pricing_desc": "0.35倍率原厂通道 (约 ¥0.525 / 百万Tokens)"
            },
            "ongoing_cognition": bool(getattr(getattr(self.orchestrator,'cognition',None),'enabled',False)),
            "chat_history": list(reversed(self.orchestrator.db.get_messages_paged(
                self.orchestrator.cognition.web_session(),page_size=100,order='DESC')['messages']))
                if getattr(getattr(self.orchestrator,'cognition',None),'enabled',False) else self.orchestrator.chat_history[-6:]
        }

    # -------------------------------------------------------------
    # v2.0 海马体记忆卡片 CRUD 接口
    # -------------------------------------------------------------
    def get_memory_traces(self, cue: Optional[str] = None, include_repressed: bool = True) -> Dict[str, Any]:
        """获取海马体休眠池、压抑池与自传档案全量列表"""
        with self.orchestrator._lock:
            vault = self.orchestrator.vault
            dormant_traces = vault.get_all_traces(include_repressed=False, cue_filter=cue)
            rep_traces = vault.repressed_memories if include_repressed else []
            cue_counts = {c: len(ids) for c, ids in vault._cue_index.items()}
            return {
                "profile": vault.profile.model_dump(),
                "dormant_traces": [t.model_dump() for t in dormant_traces],
                "repressed_traces": [t.model_dump() for t in rep_traces],
                "durable_cognition": self.orchestrator.cognition.memory_inventory(cue)
                    if getattr(self.orchestrator,'cognition',None) else {},
                "cue_index_stats": {
                    "total_cues": len(vault._cue_index),
                    "cue_counts": cue_counts
                }
            }

    def add_memory_trace(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """手动新增一条记忆卡片"""
        with self.orchestrator._lock:
            summary = data.get("summary", "").strip()[:35]
            cues = data.get("cues")
            is_rep = bool(data.get("is_repressed", False))
            charge = float(data.get("repressed_charge", 0.0))
            emb = self.orchestrator.embedder.embed_text(summary)
            if is_rep:
                trace = self.orchestrator.vault.add_repressed_memory(
                    trauma_summary=summary,
                    charge=charge or 0.8,
                    associated_drive=data.get("associated_drive", "aggression"),
                    embedding=emb,
                    cues=cues
                )
            else:
                trace = self.orchestrator.vault.add_explicit_memory(
                    summary=summary,
                    monologue=data.get("ego_monologue", ""),
                    embedding=emb,
                    cues=cues,
                    importance_weight=float(data.get("importance_weight", 0.5)),
                    affect_valence=float(data.get("affect_valence", 0.2))
                )
            self.orchestrator.save_state()
            return {"status": "success", "trace": trace.model_dump()}

    def update_memory_trace(self, mem_id: str, patch: Dict[str, Any]) -> Dict[str, Any]:
        """手动编辑记忆卡片 (修改摘要、增删 cues 标签、调整效价与重要度权重)"""
        with self.orchestrator._lock:
            updated = self.orchestrator.vault.update_trace(mem_id, patch)
            if not updated:
                return {"status": "error", "message": f"未找到记忆条目 {mem_id}"}
            self.orchestrator.save_state()
            return {"status": "success", "trace": updated.model_dump()}

    def delete_memory_trace(self, mem_id: str) -> Dict[str, Any]:
        """删除指定记忆痕迹并同步清理倒排索引"""
        with self.orchestrator._lock:
            success = self.orchestrator.vault.delete_trace(mem_id)
            if success:
                self.orchestrator.save_state()
                return {"status": "success", "deleted_id": mem_id}
            return {"status": "error", "message": f"未找到记忆条目 {mem_id}"}

    def update_memory_profile(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """编辑人生自传核心档案或欲望对象 a 配置"""
        with self.orchestrator._lock:
            prof = self.orchestrator.vault.profile
            if "self_identity" in data:
                prof.self_identity = str(data["self_identity"]).strip()[:40]
            if "user_relationship" in data:
                prof.user_relationship = str(data["user_relationship"]).strip()[:40]
            if "core_bonds" in data and isinstance(data["core_bonds"], list):
                prof.core_bonds = [str(b).strip()[:18] for b in data["core_bonds"]][:2]

            if "objet_a" in data and isinstance(data["objet_a"], dict):
                oa = data["objet_a"]
                if "deficit_core_name" in oa:
                    self.orchestrator.objet_a.deficit_core_name = str(oa["deficit_core_name"])[:15]
                if "longing_description" in oa:
                    self.orchestrator.objet_a.longing_description = str(oa["longing_description"])[:35]
                if "unsatisfied_intensity" in oa:
                    self.orchestrator.objet_a.unsatisfied_intensity = float(oa["unsatisfied_intensity"])
                if "epistemic_question_seed" in oa:
                    self.orchestrator.objet_a.epistemic_question_seed = str(oa["epistemic_question_seed"])[:28]

            self.orchestrator.save_state()
            return {
                "status": "success",
                "profile": prof.model_dump(),
                "objet_a": self.orchestrator.objet_a.model_dump()
            }

    def poll_heartbeat(self) -> Dict[str, Any]:
        """轮询后台自主心跳状态、静息反刍独白与主动发信队列"""
        with self.orchestrator._lock:
            hb = self.orchestrator.heartbeat
            proactive_msgs = hb.consume_proactive_messages()
            idle_sec = max(0.0, time.time() - self.orchestrator.id_engine.state.last_update_ts)
            return {
                "idle_sec": round(idle_sec, 2),
                "daemon_alive": hb.is_alive() if hb else False,
                "last_tick_ts": hb.last_tick_ts if hb else 0.0,
                "last_resting_monologue": self.orchestrator.vault.profile.last_resting_monologue,
                "proactive_messages": proactive_msgs,
                "breaker": self.orchestrator.breaker.get_snapshot(d_comp=self.orchestrator.id_engine.state.drives.thanatos_compulsion).model_dump()
            }

    def trigger_breaker(self, mode: str = "tension_overload") -> Dict[str, Any]:
        """【调试接口】一键模拟注入极端享乐过载，测试实在界熔断器 1 轮切断"""
        with self.orchestrator._lock:
            if mode == "masochistic_loop":
                for _ in range(3):
                    self.orchestrator.breaker.record_step(
                        PulseTag(catharsis=0.1, delta=-0.6, repress=1, law_hint=0),
                        "反复反刍的未消化冲突与狡辩，心绪剧烈翻腾",
                        300
                    )
                self.orchestrator.id_engine.state.drives.thanatos_compulsion = 0.85
            else:
                self.orchestrator.id_engine.state.total_tension = 0.95

            res = self.chat("【测试注入极端过载】")
            return {
                "status": "tripped",
                "breaker_snapshot": self.orchestrator.breaker.get_snapshot().model_dump(),
                "ego_output": res
            }

    def set_predictive_priors(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        """【算法接口】配置/调整几款先验预测参数"""
        updated = self.orchestrator.adaptive_engine.set_predictive_parameters(patch)
        return {"status": "success", "priors": updated.model_dump()}

    def get_topic_model(self) -> Dict[str, Any]:
        """【算法接口】获取当前主题认知模型分布与轨迹状态"""
        return self.orchestrator.adaptive_engine.get_topic_model_snapshot()

    def run_retrospective_meeting(self) -> Dict[str, Any]:
        """【算法接口】召开'后会议'对主题模型实施自适应重塑并漂移基线"""
        result = self.orchestrator.run_retrospective_meeting()
        return {
            "status": "success",
            "result": result.model_dump()
        }

    def inject_trauma(self, summary: str, charge: float = 0.8, drive: str = "aggression") -> Dict[str, Any]:
        """【调试接口】向潜意识库手动注入创伤碎片"""
        emb = self.orchestrator.embedder.embed_text(summary)
        self.orchestrator.vault.add_repressed_memory(
            trauma_summary=summary,
            charge=charge,
            associated_drive=drive,
            embedding=emb
        )
        self.orchestrator.save_state()
        return {
            "status": "success",
            "message": f"成功注入潜意识创伤: \"{summary}\" (电荷 Q={charge}, 驱动={drive})",
            "total_charge": round(self.orchestrator.vault.get_total_repressed_charge(), 3)
        }

    def inject_law(self, content: str, weight: float = 0.6) -> Dict[str, Any]:
        """【调试接口】向大他者律令账本手动注入新契约"""
        self.orchestrator.superego.add_law(content=content, source="internalized", weight=weight)
        self.orchestrator.save_state()
        return {
            "status": "success",
            "message": f"成功内化大他者新律令: \"{content}\" (权威度={weight})"
        }

    def delete_law(self, law_id: str) -> Dict[str, Any]:
        """【调试接口】删除指定大他者律令"""
        laws = self.orchestrator.superego.state.laws
        self.orchestrator.superego.state.laws = [l for l in laws if l.law_id != law_id]
        self.orchestrator.save_state()
        return {"status": "success", "message": f"已移除律令: {law_id}"}

    def trigger_sleep(self, seconds: float = 600.0) -> Dict[str, Any]:
        """【调试接口】模拟时光飞逝，测试冷落效应与休眠期梦境重组"""
        future_ts = time.time() + seconds
        res = self.chat("……（经过了长时间的沉默与静止）", custom_ts=future_ts)
        self.orchestrator.save_state()
        return {
            "status": "success",
            "elapsed_seconds": seconds,
            "dream_event": res["diagnostics"]["dream_event"],
            "current_drives": res["psyche_state"]["drives"]
        }

    # -------------------------------------------------------------
    # P1 任务循环查询与管理接口
    # -------------------------------------------------------------
    def get_active_task(self, session_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """获取当前会话正在运行或暂停的任务"""
        cognition=getattr(self.orchestrator,'cognition',None)
        s_id = session_id or (cognition.web_session() if cognition and cognition.enabled else self.orchestrator.session_id)
        with self.orchestrator._lock:
            task = self.orchestrator.db.get_active_task(s_id)
            return task.model_dump() if task else None

    def get_task(self, task_id: str) -> Optional[Dict[str, Any]]:
        """按 ID 查询任务详情"""
        with self.orchestrator._lock:
            task = self.orchestrator.db.get_task(task_id)
            return task.model_dump() if task else None

    def list_tasks(self, session_id: Optional[str] = None, status: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
        """列出会话任务列表"""
        with self.orchestrator._lock:
            tasks = self.orchestrator.db.list_tasks(session_id=session_id, status=status, limit=limit)
            return [t.model_dump() for t in tasks]

    # -------------------------------------------------------------
    # P2 关系记忆与联系人偏好接口
    # -------------------------------------------------------------
    def add_or_update_contact(self, contact_data: Dict[str, Any]) -> Dict[str, Any]:
        """添加或更新联系人偏好契约"""
        with self.orchestrator._lock:
            c = ContactRecord(**contact_data)
            self.orchestrator.relation_engine.add_or_update_contact(c)
            return {"status": "success", "contact": c.model_dump()}

    def get_contact(self, contact_id: str) -> Optional[Dict[str, Any]]:
        """按 ID 获取联系人偏好详情"""
        with self.orchestrator._lock:
            c = self.orchestrator.relation_engine.get_contact(contact_id)
            return c.model_dump() if c else None

    def list_contacts(self) -> List[Dict[str, Any]]:
        """获取所有联系人配置"""
        with self.orchestrator._lock:
            contacts = self.orchestrator.relation_engine.list_contacts()
            return [c.model_dump() for c in contacts]

    def add_shared_event(self, contact_id: str, event_desc: str) -> Dict[str, Any]:
        """向联系人添加共同经历记录"""
        with self.orchestrator._lock:
            self.orchestrator.relation_engine.add_shared_event(contact_id, event_desc)
            return {"status": "success", "contact_id": contact_id, "event": event_desc}

    def evaluate_outreach(
        self,
        context_tag: str = "idle_longing",
        current_time_str: Optional[str] = None,
        current_ts: Optional[float] = None
    ) -> Dict[str, Any]:
        """手动评估/触发一轮主动联系"""
        with self.orchestrator._lock:
            conn_drive = self.orchestrator.id_engine.state.drives.eros_connection
            return self.orchestrator.relation_engine.evaluate_outreach(
                connection_drive=conn_drive,
                context_tag=context_tag,
                current_time_str=current_time_str,
                current_ts=current_ts
            )

    def apply_relation_feedback(self, feedback_data: Dict[str, Any]) -> Dict[str, Any]:
        """输入一条关系反馈并更新偏好"""
        with self.orchestrator._lock:
            fb = RelationFeedbackEvent(**feedback_data)
            return self.orchestrator.relation_engine.apply_feedback(fb)

    def list_outreach_attempts(self, contact_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """查询主动联系尝试记录"""
        with self.orchestrator._lock:
            attempts = self.orchestrator.db.list_outreach_attempts(contact_id=contact_id)
            return [a.model_dump() for a in attempts]

    def list_relation_feedbacks(self, contact_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """查询关系反馈记录"""
        with self.orchestrator._lock:
            feedbacks = self.orchestrator.db.list_relation_feedbacks(contact_id=contact_id)
            return [f.model_dump() for f in feedbacks]

    # -------------------------------------------------------------
    # v3.0 具身冲浪与多模态感知 API 接口
    # -------------------------------------------------------------
    def embodied_step(
        self,
        modality: str = "text_chat",
        source_platform: str = "user_chat",
        text_content: Optional[str] = None,
        visual_summary: Optional[str] = None,
        dom_context_digest: Optional[str] = None,
        image_bytes: Optional[bytes] = None,
        video_frames: Optional[List[bytes]] = None,
        custom_ts: Optional[float] = None
    ) -> Dict[str, Any]:
        """具身多模态刺激摄入并触发一轮心智与外周执行步进"""
        modality_map = {
            "text": SensoryModality.TEXT_CHAT,
            "text_chat": SensoryModality.TEXT_CHAT,
            "image": SensoryModality.VISUAL_IMAGE,
            "visual_image": SensoryModality.VISUAL_IMAGE,
            "video": SensoryModality.VIDEO_STREAM,
            "video_slice": SensoryModality.VIDEO_STREAM,
            "video_stream": SensoryModality.VIDEO_STREAM,
            "dom": SensoryModality.WEB_DOM_EVENT,
            "dom_event": SensoryModality.WEB_DOM_EVENT,
            "web_dom_event": SensoryModality.WEB_DOM_EVENT,
            "internal_surf": SensoryModality.INTERNAL_SURF,
        }
        with self.orchestrator._lock:
            # 统一经由 SensoryIngestionAdapter 蒸馏并计算特征嵌入
            mod_enum = modality_map.get(modality.lower().strip(), SensoryModality.TEXT_CHAT)
            if mod_enum == SensoryModality.VISUAL_IMAGE:
                stimulus = self.orchestrator.sensory_adapter.ingest_image(
                    image_meta_or_caption=visual_summary or text_content or "静态视觉画面",
                    source_platform=source_platform
                )
            elif mod_enum == SensoryModality.VIDEO_STREAM:
                keyframes = [visual_summary] if visual_summary else ["视频动态画面呈现"]
                stimulus = self.orchestrator.sensory_adapter.ingest_video_slice(
                    video_title=text_content or "视频流切片",
                    keyframe_descriptions=keyframes,
                    audio_transcript_snippet=text_content or "",
                    source_platform=source_platform
                )
            elif mod_enum == SensoryModality.WEB_DOM_EVENT:
                stimulus = self.orchestrator.sensory_adapter.ingest_dom_event(
                    page_title=dom_context_digest or text_content or "网页焦点",
                    focused_element_text=text_content or "",
                    source_platform=source_platform
                )
            else:
                stimulus = self.orchestrator.sensory_adapter.ingest_text(
                    text=text_content or visual_summary or "",
                    source_platform=source_platform
                )

        output = self.orchestrator.step(stimulus, custom_ts=custom_ts)
        info = self.orchestrator.last_round_info
        state = self.get_state()

        action_dict = output.action.model_dump() if output.action else None
        action_res_dict = output.action_result.model_dump() if output.action_result else None

        return {
            "round": self.orchestrator.round_count,
            "modality": stimulus.modality.value,
            "stimulus_distilled": stimulus.distilled_text,
            "speech": output.speech,
            "monologue": output.monologue,
            "action": action_dict,
            "action_result": action_res_dict,
            "defense_mechanism": output.defense_mechanism or info.get("defense_mechanism", "现实调停"),
            "pulse": {
                "catharsis": output.pulse.catharsis,
                "delta": output.pulse.delta,
                "repress": output.pulse.repress,
                "law_hint": output.pulse.law_hint
            },
            "psyche_state": state["id_state"],
            "superego_state": state["superego_state"],
            "diagnostics": {
                "somatic_marker": info.get("somatic_marker", ""),
                "gaze_level": info.get("gaze_level", "温和审视"),
                "breaker_snapshot": info.get("breaker_snapshot", {}),
                "objet_a": info.get("objet_a", {}),
                "is_tripped": info.get("breaker_snapshot", {}).get("is_tripped", False)
            },
            "tokens": {
                "round_tokens": info.get("round_tokens", 0),
                "total_tokens": self.orchestrator.total_tokens_used
            }
        }

    def run_autonomous_surf(self, force: bool = True, target_platform: str = "bilibili") -> Dict[str, Any]:
        """触发具身自主冲浪循环"""
        res = self.orchestrator.run_autonomous_surf(force=force, target_platform=target_platform)
        return {
            "status": "success",
            "surf_result": res,
            "current_objet_a": self.orchestrator.objet_a.model_dump(),
            "drives": self.orchestrator.id_engine.state.drives.model_dump()
        }

    def ingest_social_feedback(self, event_data: Dict[str, Any]) -> Dict[str, Any]:
        """摄入外部社交平台点赞/批判反馈，触发记忆重塑与超我律令合成"""
        event = SocialFeedbackEvent(**event_data)
        res = self.orchestrator.ingest_social_feedback(event)
        return {
            "status": "success",
            "feedback_result": res,
            "superego_laws_count": len(self.orchestrator.superego.state.laws),
            "repressed_count": len(self.orchestrator.vault.repressed_memories)
        }

    def get_embodied_status(self) -> Dict[str, Any]:
        """获取具身执行器、冲浪动机、浏览器桥接与安全网关全景状态"""
        with self.orchestrator._lock:
            cur_i_surf = self.orchestrator.autonomous_surfer.compute_surfing_motivation()
            theta_surf = getattr(self.orchestrator.dyn_params, "theta_surf", 0.42)
            return {
                "autonomous_surf": {
                    "i_surf": round(cur_i_surf, 3),
                    "theta_surf": theta_surf,
                    "is_ready_to_surf": cur_i_surf >= theta_surf,
                    "objet_a_hunger": round(self.orchestrator.objet_a.hunger, 3),
                    "curiosity_drive": round(self.orchestrator.id_engine.state.drives.eros_curiosity, 3)
                },
                "browser_bridge": {
                    "mode": self.orchestrator.browser_bridge.driver_mode,
                    "sessions": self.orchestrator.browser_bridge.session_vault.list_platforms(),
                    "recent_actions_count": len(self.orchestrator.browser_bridge.recent_actions),
                    "recent_actions": self.orchestrator.browser_bridge.recent_actions[-5:]
                },
                "action_safety": {
                    "is_breaker_tripped": self.orchestrator.jouissance_breaker.is_tripped(),
                    "rate_limit_per_min": self.orchestrator.actuator.safety_gate.rate_limit,
                    "recent_actions_window_count": len(self.orchestrator.actuator.safety_gate.action_timestamps)
                }
            }

    def set_browser_session(self, platform: str, session_data: Dict[str, Any]) -> Dict[str, Any]:
        """配置并保存指定平台的登录会话 (Cookie/Token)"""
        with self.orchestrator._lock:
            self.orchestrator.browser_bridge.set_session(platform, session_data)
            return {
                "status": "success",
                "platform": platform,
                "saved_keys": list(session_data.keys())
            }

    # =========================================================================
    # 生产控制台实用接口 (Mission Control Studio APIs)
    # =========================================================================
    def get_prompts(self) -> Dict[str, Any]:
        """获取当前自我纯人格卡文本(两栏: 自我认知与情绪风格)、自传档案、对象 a 与动力学超参（不含内部协议）"""
        with self.orchestrator._lock:
            card = self.orchestrator.ego.personality
            return {
                "personality": card.model_dump(),
                "self_concept": card.self_concept,
                "identity_definition": card.self_concept,
                "emotional_style": card.emotional_style,
                "needs_review": card.needs_review,
                "personality_text": card.self_concept,  # 兼容单字段调用方
                "system_prompt": card.self_concept,     # 兼容旧调用方
                "profile": self.orchestrator.vault.profile.model_dump(),
                "objet_a": self.orchestrator.objet_a.model_dump(),
                "dynamics": {
                    "lambda_decay": self.dyn_params.lambda_decay,
                    "eta_hebb": self.dyn_params.eta_hebb,
                    "gamma_hebb": self.dyn_params.gamma_hebb,
                    "alpha_superego": self.dyn_params.alpha_superego,
                    "beta_superego_decay": self.dyn_params.beta_superego_decay,
                    "theta_unconscious": self.dyn_params.theta_unconscious,
                    "theta_dream": self.dyn_params.theta_dream,
                    "theta_activation": getattr(self.dyn_params, "theta_activation", 0.70),
                    "theta_jouissance": getattr(self.dyn_params, "theta_jouissance", 0.92),
                    "theta_loop_index": getattr(self.dyn_params, "theta_loop_index", 0.82),
                    "heartbeat_interval_sec": self.dyn_params.heartbeat_interval_sec
                }
            }

    def update_prompts(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """在线热修改纯两栏人格卡、自传档案与超参，并持久化保存。保存失败恢复原生效值并报错"""
        with self.orchestrator._lock:
            # 协议防篡改护栏：内部协议不暴露写接口，忽略任何试图修改协议的伪造字段
            # 1. 保存前备份当前生效人格，以便落盘失败时安全回滚
            old_personality = self.orchestrator.ego.personality.model_copy(deep=True)

            try:
                # 2. 提取并更新两栏人格卡 (优先读取 self_concept / emotional_style，兼容 personality 字典或单字段)
                pers_dict = data.get("personality", {}) if isinstance(data.get("personality"), dict) else {}
                
                # 自我认知
                concept_in = None
                if "self_concept" in data and isinstance(data["self_concept"], str):
                    concept_in = data["self_concept"]
                elif "identity_definition" in data and isinstance(data["identity_definition"], str):
                    concept_in = data["identity_definition"]
                elif "self_concept" in pers_dict and isinstance(pers_dict["self_concept"], str):
                    concept_in = pers_dict["self_concept"]
                elif "identity_definition" in pers_dict and isinstance(pers_dict["identity_definition"], str):
                    concept_in = pers_dict["identity_definition"]
                elif "personality_text" in data and isinstance(data["personality_text"], str):
                    concept_in = data["personality_text"]
                elif "system_prompt" in data and isinstance(data["system_prompt"], str):
                    concept_in = data["system_prompt"]

                if concept_in is not None:
                    self.orchestrator.ego.self_concept = concept_in

                # 情绪风格
                style_in = None
                if "emotional_style" in data and isinstance(data["emotional_style"], str):
                    style_in = data["emotional_style"]
                elif "emotional_style" in pers_dict and isinstance(pers_dict["emotional_style"], str):
                    style_in = pers_dict["emotional_style"]

                if style_in is not None:
                    self.orchestrator.ego.emotional_style = style_in

                # 3. 其它非人格卡字段按需更新（工作台保存人格卡时仅传人格字段，绝不连带改写驱力、规则与记忆）
                if "profile" in data and isinstance(data["profile"], dict):
                    prof = self.orchestrator.vault.profile
                    p_in = data["profile"]
                    if "self_identity" in p_in:
                        prof.self_identity = str(p_in["self_identity"]).strip()[:40]
                    if "user_relationship" in p_in:
                        prof.user_relationship = str(p_in["user_relationship"]).strip()[:40]
                    if "core_bonds" in p_in and isinstance(p_in["core_bonds"], list):
                        prof.core_bonds = [str(b).strip()[:18] for b in p_in["core_bonds"]][:2]

                if "objet_a" in data and isinstance(data["objet_a"], dict):
                    oa = self.orchestrator.objet_a
                    oa_in = data["objet_a"]
                    if "deficit_core_name" in oa_in:
                        oa.deficit_core_name = str(oa_in["deficit_core_name"]).strip()[:15]
                    if "longing_description" in oa_in:
                        oa.longing_description = str(oa_in["longing_description"]).strip()[:35]
                    if "epistemic_question_seed" in oa_in:
                        oa.epistemic_question_seed = str(oa_in["epistemic_question_seed"]).strip()[:28]
                    if "unsatisfied_intensity" in oa_in:
                        oa.unsatisfied_intensity = max(0.20, min(0.98, float(oa_in["unsatisfied_intensity"])))

                if "dynamics" in data and isinstance(data["dynamics"], dict):
                    d_in = data["dynamics"]
                    for k, v in d_in.items():
                        if hasattr(self.dyn_params, k):
                            val = float(v) if str(v).replace('.', '', 1).isdigit() else v
                            setattr(self.dyn_params, k, val)

                # 4. 执行持久化原子落盘
                self.orchestrator.save_state()
                self.save_config()

                return {
                    "status": "success",
                    "message": "两栏人格卡与心智参数已更新并持久化",
                    "personality": self.orchestrator.ego.personality.model_dump(),
                    "self_concept": self.orchestrator.ego.self_concept,
                    "identity_definition": self.orchestrator.ego.self_concept,
                    "emotional_style": self.orchestrator.ego.emotional_style,
                    "needs_review": self.orchestrator.ego.personality.needs_review,
                    "personality_text": self.orchestrator.ego.self_concept,
                    "system_prompt": self.orchestrator.ego.self_concept
                }
            except Exception as e:
                # 状态落盘失败，必须严格回滚内存已生效人格，并传导错误
                self.orchestrator.ego.personality = old_personality
                return {
                    "status": "error",
                    "message": f"持久化保存失败: {str(e)}",
                    "error": str(e)
                }

    def override_dynamics(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        """实时覆写五维驱力、张力或超我严苛度 (方便调试与实操干预)"""
        with self.orchestrator._lock:
            # 1. 驱力覆写
            drives_in = patch.get("drives", {})
            d = self.orchestrator.id_engine.state.drives
            for key in ["eros_connection", "eros_curiosity", "aggression", "thanatos_compulsion", "thanatos_nirvana"]:
                if key in drives_in:
                    setattr(d, key, max(0.0, min(1.0, float(drives_in[key]))))

            # 2. 总张力覆写
            if "total_tension" in patch:
                self.orchestrator.id_engine.state.total_tension = max(0.0, min(1.0, float(patch["total_tension"])))

            # 3. 超我严苛度与罪恶感覆写
            if "severity" in patch:
                self.orchestrator.superego.state.severity = max(0.0, min(1.0, float(patch["severity"])))
            if "guilt_tension" in patch:
                self.orchestrator.superego.state.guilt_tension = max(0.0, min(1.0, float(patch["guilt_tension"])))

            # 4. 对象 a 匮乏度
            if "objet_a_hunger" in patch:
                self.orchestrator.objet_a.unsatisfied_intensity = max(0.20, min(0.98, float(patch["objet_a_hunger"])))

            # 5. 熔断器状态重置/干预
            if "breaker_state" in patch:
                b_st = patch["breaker_state"]
                if b_st in ("NORMAL", "WARNING", "TRIPPED_BREAKER", "REFRACTORY_RECOVERY"):
                    self.orchestrator.breaker.state = b_st
                    if b_st == "NORMAL":
                        self.orchestrator.breaker.cooldown_rounds_remaining = 0

            self.orchestrator.save_state()
            return {"status": "success", "state": self.get_state()}

    # --- Computer Use 与实用工具链接口 ---
    def execute_tool(self, tool_name: str, params: Dict[str, Any]) -> Dict[str, Any]:
        """手动或由智能体调度执行 Computer Use / 系统工具"""
        with self.orchestrator._lock:
            return self.orchestrator.tools.execute(tool_name, params, agy_hub=self.orchestrator.agy_hub)

    def get_tool_status(self) -> Dict[str, Any]:
        """获取工具清单、安全权限与执行审计日志"""
        with self.orchestrator._lock:
            return {
                "available_tools": self.orchestrator.tools.get_available_tools(),
                "config": self.orchestrator.tools.config.model_dump(),
                "recent_logs": [l.model_dump() for l in self.orchestrator.tools.audit_logs[:20]]
            }

    def update_tool_config(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        """配置工具执行安全策略"""
        with self.orchestrator._lock:
            cfg = self.orchestrator.tools.config
            if "allow_command" in patch:
                cfg.allow_command = bool(patch["allow_command"])
            if "allow_filesystem" in patch:
                cfg.allow_filesystem = bool(patch["allow_filesystem"])
            if "allow_web" in patch:
                cfg.allow_web = bool(patch["allow_web"])
            if "command_timeout_sec" in patch:
                cfg.command_timeout_sec = max(1.0, float(patch["command_timeout_sec"]))
            return {"status": "success", "config": cfg.model_dump()}

    # --- Antigravity (AGY) 协同工单中枢接口 ---
    def get_agy_tasks(self, status: Optional[str] = None) -> List[Dict[str, Any]]:
        """获取 AGY 协同工单列表"""
        with self.orchestrator._lock:
            return self.orchestrator.agy_hub.list_tasks(status=status)

    def create_agy_task(self, intent: str, task_description: str, priority: str = "normal", source: str = "user") -> Dict[str, Any]:
        """发起 AGY 协助请求"""
        with self.orchestrator._lock:
            task = self.orchestrator.agy_hub.create_task(
                intent=intent,
                task_description=task_description,
                priority=priority,
                source=source
            )
            return {"status": "success", "task": task.model_dump()}

    def resolve_agy_task(self, task_id: str, resolution: str) -> Dict[str, Any]:
        """标记 AGY 工单已解决，并闭环反哺进智能体海马体记忆库"""
        with self.orchestrator._lock:
            res = self.orchestrator.agy_hub.resolve_task(task_id, resolution, orchestrator=self.orchestrator)
            if not res:
                return {"error": "工单不存在或已处理"}
            return {"status": "success", "task": res}

    # --- P0 现实核查与结构化决策 API 接口 ---
    def register_evidence(
        self,
        content: str,
        source: str = "local_file",
        verified: bool = True,
        metadata: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """登记一条现实核验证据"""
        ev = self.orchestrator.register_evidence(content=content, source=source, verified=verified, metadata=metadata)
        return {"status": "success", "evidence": ev.model_dump()}

    def list_evidences(self) -> List[Dict[str, Any]]:
        """获取当前会话所有可用证据条目"""
        with self.orchestrator._lock:
            return [e.model_dump() for e in self.orchestrator.session_evidences]

    def get_pending_verification(self) -> Optional[str]:
        """获取当前会话待接续核验的问题/待办"""
        return self.orchestrator.get_pending_verification()

    def get_decision_history(self, limit: int = 30) -> List[Dict[str, Any]]:
        """从 SQLite 数据库获取决策轨迹全景"""
        return self.orchestrator.db.list_traces(self.orchestrator.session_id, limit=limit)

    def replay_round(self, round_number: int) -> Optional[Dict[str, Any]]:
        """从 SQLite 数据库回放指定轮次的输入、状态演化与结果"""
        return self.orchestrator.db.get_round_replay(self.orchestrator.session_id, round_number)

    # --- P0 原始消息回读与三份快照透视接口 ---
    def get_messages_paged(self, session_id: Optional[str] = None, page: int = 1, page_size: int = 20) -> Dict[str, Any]:
        """分页获取原始对话记录与全量消息回读"""
        cognition=getattr(self.orchestrator,'cognition',None)
        s_id = session_id or (cognition.web_session() if cognition and cognition.enabled else self.orchestrator.session_id)
        with self.orchestrator._lock:
            return self.orchestrator.db.get_messages_paged(s_id, page=page, page_size=page_size)

    def get_message(self, message_id: str) -> Optional[Dict[str, Any]]:
        """按 ID 获取单条原始消息完整原文"""
        with self.orchestrator._lock:
            return self.orchestrator.db.get_message(message_id)

    def get_round_details(self, round_number: Optional[int] = None) -> Optional[Dict[str, Any]]:
        """获取指定轮次或最新轮次的全量三份快照、消息 ID 对齐、预算透视与决策依据"""
        with self.orchestrator._lock:
            if round_number is None or round_number == self.orchestrator.round_count:
                info = self.orchestrator.last_round_info.copy()
                info["current_budget_config"] = {
                    "model_context_window": getattr(self.llm_config, "model_context_window", 8192),
                    "max_input_budget_chars": getattr(self.llm_config, "max_input_budget_chars", 3500),
                    "max_history_budget_chars": getattr(self.llm_config, "max_history_budget_chars", 1200),
                    "max_current_task_chars": getattr(self.llm_config, "max_current_task_chars", 1800)
                }
                return info
            return self.orchestrator.db.get_round_replay(self.orchestrator.session_id, round_number)

    def get_event_trace_view(self, event_id: str, caller_session_id: Optional[str] = None) -> Dict[str, Any]:
        """
        实施手册第 5 节最小只读视图:
        按事件 ID 串起原始事件、召回信息、思考轮、事项修订、外部动作及回执。
        展示终止原因和预算、联系与发帖的规则判定。每条轨迹标明模拟或真实模式。
        """
        with self.orchestrator._lock:
            evt = self.orchestrator.db.get_event(event_id, caller_session_id=caller_session_id)
            if not evt:
                return {"error": f"事件不存在: {event_id}"}

            # 1. 串起关联记忆痕迹
            traces = [
                t.model_dump() for t in self.orchestrator.vault.dormant_traces.values()
                if t.source_event_id == event_id or event_id in t.evidence_ids
            ]

            # 2. 串起相关的后台连续思考任务
            all_delib_tasks = self.orchestrator.db.list_deliberation_tasks(limit=100)
            related_tasks = [
                task.model_dump() for task in all_delib_tasks
                if task.trigger_event_id == event_id or any(event_id in json.dumps(a) for a in task.audit_reasons)
            ]

            # 3. 串起可修订事项与变更历史
            intents = self.orchestrator.db.list_pending_intents(limit=100)
            related_intents = []
            for it in intents:
                revisions = self.orchestrator.db.list_intent_revisions(it.intent_id)
                has_rev = any(r.event_id == event_id for r in revisions)
                if has_rev or event_id in it.evidence_ids or it.origin_motivation == evt.raw_content:
                    it_dict = it.model_dump()
                    it_dict["revisions"] = [r.model_dump() for r in revisions]
                    related_intents.append(it_dict)

            # 4. 串起外部行动记录与回执
            all_actions = self.orchestrator.db.list_action_audits(limit=100)
            related_actions = [
                act.model_dump() for act in all_actions
                if (act.intent_id and any(act.intent_id == ri["intent_id"] for ri in related_intents))
                or event_id in act.content
            ]

            is_mock_mode = (self.orchestrator.ego.config.run_mode.value == "mock")
            qq_dev = self.orchestrator.device_registry.get_device("qq")
            forum_dev = self.orchestrator.device_registry.get_device("forum")

            return {
                "event_id": event_id,
                "event": evt.model_dump(),
                "mode": "mock_sandbox" if is_mock_mode else "live_production",
                "associated_traces": traces,
                "deliberation_tasks": related_tasks,
                "pending_intents": related_intents,
                "action_audits": related_actions,
                "devices_status": {
                    "qq": {"is_mock": getattr(getattr(qq_dev, "config", None), "is_mock", True)},
                    "forum": {
                        "is_mock": getattr(getattr(forum_dev, "config", None), "is_mock", True),
                        "allow_write": getattr(getattr(forum_dev, "config", None), "allow_write", False)
                    }
                }
            }

    # --- 包 A · QQ 外部网关与主动任务接口 ---
    def initialize_qq_inbox(self, start=False):
        if not hasattr(self, '_qq_inbox'):
            from psyche.durable_inbox import DurableQQInbox
            self._qq_inbox = DurableQQInbox(self.orchestrator.external_gateway)
        if start:
            self._qq_inbox.start()
        return self._qq_inbox

    def close(self):
        self._closing = True
        inbox = getattr(self, '_qq_inbox', None)
        if inbox:
            inbox.stop()
            if inbox.thread and inbox.thread.is_alive():
                raise RuntimeError('Inbox work is still stopping; kernel ownership retained')
            if inbox.history.thread and inbox.history.thread.is_alive():
                raise RuntimeError('History reconciliation is still stopping; kernel ownership retained')
        self.orchestrator.close()

    def accept_qq_inbound(self, payload):
        # No orchestrator lock: admission cannot wait for a long model request.
        if getattr(self, '_closing', False):
            return {'status': 'rejected', 'reason': 'kernel_stopping'}
        return self.initialize_qq_inbox().accept(payload)

    def handle_qq_inbound(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """接收 OneBot v11 HTTP 事件或统一入站并派发心智内核"""
        with self.orchestrator._lock:
            gw = getattr(self.orchestrator, "external_gateway", None)
            if not gw:
                return {"status": "error", "message": "external_gateway 未就绪"}
            return gw.handle_inbound_message(payload, channel="qq")

    def schedule_reminder(
        self,
        sender_id: str,
        minutes_from_now: float,
        content: str,
        bot_account: str = "default",
        channel: str = "qq",
        **kwargs
    ) -> Dict[str, Any]:
        """创建约定提醒任务 (默认两分钟或自定义)"""
        with self.orchestrator._lock:
            gw = getattr(self.orchestrator, "external_gateway", None)
            if not gw:
                return {"status": "error", "message": "external_gateway 未就绪"}
            task = gw.schedule_reminder(
                channel=channel,
                bot_account=bot_account,
                sender_id=sender_id,
                minutes_from_now=minutes_from_now,
                content=content,
                **kwargs
            )
            return {"status": "success", "task": task.model_dump()}

    def schedule_follow_up(
        self,
        sender_id: str,
        minutes_from_now: float,
        topic: str,
        prompt_hint: str = "",
        bot_account: str = "default",
        channel: str = "qq",
        **kwargs
    ) -> Dict[str, Any]:
        """创建未完话题主动回访任务"""
        with self.orchestrator._lock:
            gw = getattr(self.orchestrator, "external_gateway", None)
            if not gw:
                return {"status": "error", "message": "external_gateway 未就绪"}
            task = gw.schedule_follow_up(
                channel=channel,
                bot_account=bot_account,
                sender_id=sender_id,
                minutes_from_now=minutes_from_now,
                topic=topic,
                prompt_hint=prompt_hint,
                **kwargs
            )
            return {"status": "success", "task": task.model_dump()}

    def list_proactive_tasks(self, status: Optional[str] = None, task_type: Optional[str] = None) -> List[Dict[str, Any]]:
        """获取所有主动任务 (可按状态、类型筛选)"""
        with self.orchestrator._lock:
            return self.orchestrator.db.list_proactive_tasks(status=status, task_type=task_type)

    def tick_proactive_tasks(self, now_ts: Optional[float] = None) -> List[Dict[str, Any]]:
        """执行主动任务轮巡派发 (自我唤醒与心跳主动派发)"""
        with self.orchestrator._lock:
            gw = getattr(self.orchestrator, "external_gateway", None)
            if not gw:
                return []
            reports = gw.tick_proactive_tasks(now_ts=now_ts)
            return [r.model_dump() for r in reports]

    def list_outbound_messages(self, channel: Optional[str] = None, recipient_id: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
        """获取出站审计账本记录"""
        with self.orchestrator._lock:
            records = self.orchestrator.db.list_outbound_messages(channel=channel, recipient_id=recipient_id, limit=limit)
            return [r.model_dump() for r in records]

    def get_qq_status(self) -> Dict[str, Any]:
        """获取 QQ 设备连通性、配置与运行快照"""
        with self.orchestrator._lock:
            qq_dev = self.orchestrator.device_registry.get_device("qq")
            dev_status = qq_dev.get_status() if qq_dev else {"status": "not_mounted"}
            return {
                "device_status": dev_status,
                "recent_outbound": [r.model_dump() for r in self.orchestrator.db.list_outbound_messages(channel="qq", limit=5)],
                "pending_tasks": self.orchestrator.db.list_proactive_tasks(status="pending")
            }

    # =========================================================================
    # 工单 1: 后台沉思工作器生命周期与调试控制
    # =========================================================================
    def get_deliberation_worker_status(self) -> Dict[str, Any]:
        """获取后台沉思工作器状态快照"""
        worker = getattr(self.orchestrator, "deliberation_worker", None)
        if not worker:
            return {"enabled": False, "running": False, "status": "no_worker"}
        return worker.get_status()

    def set_deliberation_worker_enabled(self, enabled: bool) -> Dict[str, Any]:
        """开关后台沉思工作器"""
        worker = getattr(self.orchestrator, "deliberation_worker", None)
        if not worker:
            return {"success": False, "error": "no_worker"}
        worker.enabled = enabled
        return {"success": True, "enabled": worker.enabled}

    def tick_deliberation_worker(self) -> Dict[str, Any]:
        """手动单步触发一次后台沉思工作器调度"""
        worker = getattr(self.orchestrator, "deliberation_worker", None)
        if not worker:
            return {"success": False, "error": "no_worker"}
        return worker.run_single_turn()

    def get_deliberation_observability(self) -> Dict[str, Any]:
        """获取综合可观测性大屏数据"""
        return self.orchestrator.get_deliberation_observability()

    def get_event_trace(self, event_id: str) -> Dict[str, Any]:
        """获取指定事件的端到端可追溯链条"""
        return self.orchestrator.get_event_observability_trace(event_id)

    def reset(self) -> Dict[str, Any]:
        """【调试接口】重置整个精神装置到出厂稳态"""
        self.orchestrator.reset_all_state()
        return {"status": "success", "message": "精神装置已重置为初始平衡态"}

    # =========================================================================
    # 人格卡存档与工坊 (Personality Archive Workshop)
    # =========================================================================
    def _get_personality_archive_path(self) -> Path:
        state_f = getattr(self.orchestrator, "state_file", "psyche/psyche_state.json")
        return Path(state_f).resolve().with_suffix(".personality.json")

    def list_personality_archives(self) -> List[Dict[str, Any]]:
        path = self._get_personality_archive_path()
        if not path.exists():
            return []
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                return []
            res = []
            for aid, item in data.items():
                res.append({
                    "id": aid,
                    "name": item.get("name", aid),
                    "saved_at": item.get("saved_at", 0.0),
                    "card": item.get("card", {})
                })
            return sorted(res, key=lambda x: x["saved_at"], reverse=True)
        except Exception:
            return []

    def get_personality_archive(self, archive_id: str) -> Dict[str, Any]:
        if ".." in archive_id or "/" in archive_id or "\\" in archive_id:
            raise KeyError("找不到该人格卡存档")
        path = self._get_personality_archive_path()
        if not path.exists():
            raise KeyError("找不到该人格卡存档")
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if archive_id not in data:
            raise KeyError("找不到该人格卡存档")
        item = data[archive_id]
        return {
            "id": archive_id,
            "name": item.get("name", archive_id),
            "saved_at": item.get("saved_at", 0.0),
            "card": item.get("card", {})
        }

    def archive_personality(self, name: str, card: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        path = self._get_personality_archive_path()
        archives = {}
        if path.exists():
            try:
                with open(path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    archives = loaded
            except Exception:
                archives = {}

        archive_id = uuid.uuid4().hex
        now = time.time()
        
        if card:
            concept = card.get("identity_definition") or card.get("self_concept") or ""
            style = card.get("emotional_style") or ""
        else:
            concept = self.orchestrator.ego.self_concept
            style = self.orchestrator.ego.emotional_style

        entry = {
            "name": name,
            "saved_at": now,
            "card": {
                "self_concept": concept,
                "emotional_style": style,
                "needs_review": False,
                "raw_legacy_backup": None
            }
        }
        archives[archive_id] = entry
        
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = str(path) + f".tmp_{archive_id}"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(archives, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, str(path))
        
        return {
            "id": archive_id,
            "name": name,
            "saved_at": now,
            "card": entry["card"]
        }

    def restore_personality(self, archive_id: str, draft: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        if ".." in archive_id or "/" in archive_id or "\\" in archive_id:
            raise KeyError("找不到该人格卡存档")
        path = self._get_personality_archive_path()
        if not path.exists():
            raise KeyError("找不到该人格卡存档")
        with open(path, "r", encoding="utf-8") as f:
            archives = json.load(f)
        if archive_id not in archives:
            raise KeyError("找不到该人格卡存档")
            
        target = archives[archive_id]
        
        # 1. 如果有编辑草稿，先归档当前编辑草稿
        if draft and isinstance(draft, dict):
            self.archive_personality("读取前的编辑草稿", draft)
            
        # 2. 归档读取前生效卡作为备份
        self.archive_personality("读取前备份")
        
        # 3. 应用目标人格卡
        target_card = target.get("card", {})
        old_card = self.orchestrator.ego.personality.model_copy(deep=True)
        
        self.orchestrator.ego.self_concept = target_card.get("self_concept", "")
        self.orchestrator.ego.emotional_style = target_card.get("emotional_style", "")
        self.orchestrator.ego.personality.needs_review = bool(target_card.get("needs_review", False))
        
        try:
            self.orchestrator.save_state()
        except Exception:
            self.orchestrator.ego.personality = old_card
            raise
            
        return {
            "status": "success",
            "id": archive_id,
            "name": target.get("name", archive_id),
            "identity_definition": self.orchestrator.ego.self_concept,
            "self_concept": self.orchestrator.ego.self_concept,
            "emotional_style": self.orchestrator.ego.emotional_style,
            "needs_review": self.orchestrator.ego.personality.needs_review
        }

    def delete_personality_archive(self, archive_id: str) -> Dict[str, Any]:
        if ".." in archive_id or "/" in archive_id or "\\" in archive_id:
            raise KeyError("找不到该人格卡存档")
        path = self._get_personality_archive_path()
        if not path.exists():
            raise KeyError("找不到该人格卡存档")
        with open(path, "r", encoding="utf-8") as f:
            archives = json.load(f)
        if archive_id not in archives:
            raise KeyError("找不到该人格卡存档")
        del archives[archive_id]
        tmp_path = str(path) + f".tmp_del_{archive_id}"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(archives, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, str(path))
        return {"status": "success", "id": archive_id}

    def update_personality_card(self, card_data: Dict[str, Any]) -> Dict[str, Any]:
        concept = card_data.get("identity_definition") or card_data.get("self_concept")
        style = card_data.get("emotional_style")
        if concept is not None:
            self.orchestrator.ego.self_concept = concept
        if style is not None:
            self.orchestrator.ego.emotional_style = style
        self.orchestrator.save_state()
        return {
            "self_concept": self.orchestrator.ego.self_concept,
            "emotional_style": self.orchestrator.ego.emotional_style,
            "identity_definition": self.orchestrator.ego.self_concept,
            "needs_review": self.orchestrator.ego.personality.needs_review
        }

    # =========================================================================
    # 持续内核、实时日志与连通性测试
    # =========================================================================
    def get_runtime_status(self) -> Dict[str, Any]:
        """获取持续运行内核状态"""
        db = getattr(self.orchestrator, "db", None)
        heartbeat = getattr(self.orchestrator, "heartbeat", None)
        rt = getattr(heartbeat, "runtime", None) if heartbeat else None
        
        mode = db.get_system_run_mode() if (db and hasattr(db, "get_system_run_mode")) else "calling"
        active_rest = db.get_active_system_rest() if (db and hasattr(db, "get_active_system_rest")) else None
        ledger = getattr(self.orchestrator, 'budget_ledger', None)
        native_kernel = getattr(self.orchestrator, 'local_kernel', None)
        token_idle = dict(ledger.token_idle_status()) if ledger else {'enabled': False, 'active': False}
        token_idle.update(idle_scope='background_model_calls' if native_kernel is not None else 'internal_only',
                          accepts_external_stimuli=True)
        if db:
            with db._get_connection() as conn:
                token_idle['pending_external_stimuli'] = conn.execute(
                    "SELECT COUNT(*) FROM cognitive_stimuli WHERE status='pending'").fetchone()[0]
        if native_kernel is not None and mode == 'resting':
            mode, active_rest = 'calling', None
        elif native_kernel is None and token_idle.get('active'):
            mode = 'resting'
        
        pending_tasks = 0
        pending_intents = 0
        activity = {}
        sample_errors = []
        budget_usage = []
        if db:
            try:
                with db._get_connection() as conn:
                    cursor = conn.cursor()
                    cursor.execute("SELECT COUNT(*) AS c FROM tasks WHERE status IN ('ready', 'running')")
                    r = cursor.fetchone()
                    if r: pending_tasks = r["c"]
                    cursor.execute("SELECT COUNT(*) AS c FROM expression_intents WHERE status = 'pending'")
                    r = cursor.fetchone()
                    if r: pending_intents = r["c"]
                    activity = dict(cursor.execute("""SELECT
                        (SELECT COUNT(*) FROM deliberation_tasks WHERE status IN ('ready','running')) AS deliberation_ready_count,
                        (SELECT COUNT(*) FROM deliberation_tasks WHERE status IN ('paused_error','aborted')) AS deliberation_stopped_count,
                        (SELECT MAX(timestamp) FROM model_calls) AS last_model_call_at,
                        (SELECT COUNT(*) FROM model_calls) AS recorded_model_calls,
                        (SELECT MAX(timestamp) FROM actions) AS last_tool_action_at,
                        (SELECT COUNT(*) FROM actions) AS recorded_tool_actions
                    """).fetchone())
                    budget_usage = [dict(row) for row in cursor.execute('''SELECT category,
                        json_extract(actor_scope_json,'$.phase') AS phase,
                        SUM(COALESCE(actual_units,reserved_units)) AS accounted_units,
                        SUM(CASE WHEN usage_known=0 THEN 1 ELSE 0 END) AS unknown_usage_rows
                        FROM budget_reservations GROUP BY category,phase''')]
            except Exception as exc:
                sample_errors.append(type(exc).__name__)

        build_id = getattr(self.orchestrator.dyn_params, "build_id", "psyche-2026.11.09-continuous-r1")
        runtime_alive = rt.is_alive() if (rt and hasattr(rt, "is_alive")) else False

        return {
            "build_id": build_id,
            'loaded_source_fingerprint': getattr(self.orchestrator, 'loaded_source_fingerprint', None),
            'pid': os.getpid(),
            'instance_id': getattr(self.orchestrator, 'instance_id', 'inst_' + str(os.getpid())),
            'budget_usage': budget_usage, 'cost_known': False,
            'sample_errors': sample_errors,
            "run_mode": mode,
            "token_idle": token_idle,
            'model_calls': ledger.model_call_status() if ledger else {'enabled': False, 'reason': 'no_ledger'},
            "runtime_alive": runtime_alive,
            'ongoing_cognition': {
                'enabled':bool(getattr(getattr(self.orchestrator,'cognition',None),'enabled',False)),
                'worker_alive':bool(self.orchestrator.deliberation_worker.is_alive()) if getattr(self.orchestrator,'deliberation_worker',None) else False,
                'last_error':getattr(getattr(self.orchestrator,'deliberation_worker',None),'last_error',None)},
            "local_kernel": native_kernel.status() if native_kernel is not None else {'enabled':False},
            "qq_history": self._qq_inbox.history.status() if getattr(self, '_qq_inbox', None) else {'worker_alive': False},
            "active_rest": active_rest.model_dump() if active_rest and hasattr(active_rest, "model_dump") else active_rest,
            "pending_ready_tasks_count": pending_tasks,
            "pending_expression_intents_count": pending_intents,
            "sample_preference": None,
            "activity": activity,
            "autonomous_session_id": getattr(getattr(self.orchestrator, "deliberation_engine", None), "host_session_id", None)
        }

    def get_live_logs(self, since_ts: float = 0.0, limit: int = 150, category: Optional[str] = None) -> List[Dict[str, Any]]:
        """获取实时认知日志流"""
        from psyche.live_logger import GLOBAL_LIVE_LOGS
        return GLOBAL_LIVE_LOGS.query(since_ts=since_ts, limit=limit, category=category)

    def clear_live_logs(self) -> Dict[str, Any]:
        """清空实时认知日志流"""
        from psyche.live_logger import GLOBAL_LIVE_LOGS
        GLOBAL_LIVE_LOGS.clear()
        return {"status": "success", "message": "已清空实时认知日志"}

    def test_llm_connection(self, config_patch: Dict[str, Any]) -> Dict[str, Any]:
        """测试 LLM 连通性"""
        run_mode_val = config_patch.get("run_mode", self.orchestrator.llm_config.run_mode.value if hasattr(self.orchestrator.llm_config.run_mode, "value") else str(self.orchestrator.llm_config.run_mode))
        if run_mode_val == "mock":
            return {"status": "success", "message": "Mock 模式本地自测通过 (零延迟)", "model": "mock-procedural"}
        elif run_mode_val == "disabled":
            return {"status": "success", "message": "Disabled 离线内核就绪", "model": "none"}
        
        api_key = config_patch.get("openai_api_key", self.orchestrator.llm_config.openai_api_key)
        base_url = config_patch.get("openai_base_url", self.orchestrator.llm_config.openai_base_url)
        model = config_patch.get("openai_model", config_patch.get("ego_model", self.orchestrator.llm_config.ego_model))
        
        try:
            import urllib.request
            req = urllib.request.Request(
                f"{base_url.rstrip('/')}/models",
                headers={"Authorization": f"Bearer {api_key}", "User-Agent": "Psyche/1.0"}
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                return {"status": "success", "message": f"连接成功 (HTTP {resp.status})", "model": model}
        except Exception as e:
            return {"status": "error", "message": f"连接失败: {str(e)}", "model": model}

    def get_acceptance_snapshot(self) -> Dict[str, Any]:
        """为 /api/autonomy/acceptance/snapshot 提供符合 AV2 规范的快照信息"""
        db = getattr(self.orchestrator, "db", None)
        instance_id = getattr(self.orchestrator, "instance_id", "psyche_instance_main")
        build_id = getattr(self.orchestrator.dyn_params, "build_id", "psyche-2026.11.12-closure-v2")
        mode = self.orchestrator.llm_config.run_mode.value if hasattr(self.orchestrator.llm_config.run_mode, "value") else str(self.orchestrator.llm_config.run_mode)
        
        active_task = db.get_active_task(self.orchestrator.session_id) if db and hasattr(db, "get_active_task") else None
        active_rest = db.get_active_system_rest() if db and hasattr(db, "get_active_system_rest") else None
        
        tools = self.orchestrator.tools
        advertised = {item['name']: item.get('enabled', False) for item in tools.get_available_tools()}
        capabilities = {
            "filesystem": advertised.get('read_file', False) and advertised.get('write_file', False),
            "terminal": advertised.get('execute_command', False) and (not tools.execution_policy or tools.execution_policy.allow_shell),
            'python_sandbox': advertised.get('python.run', False),
            "http_fetch": advertised.get('web_fetch', False),
            "cross_channel_send": bool(self.orchestrator.device_registry.get_device('secondary_app')),
            "computer_use": advertised.get('computer_use', False),
            "model_mode": mode
        }
        
        summary = {
            "mode": mode,
            "has_active_task": active_task is not None,
            "active_task_id": getattr(active_task, "task_id", None) if active_task else None,
            "in_rest": active_rest is not None,
            "rest_reason": getattr(active_rest, "reason", None) if active_rest else None
        }

        return {
            "schema_version": 1,
            'resources': __import__('psyche.process_metrics', fromlist=['sample_process_metrics']).sample_process_metrics(),
            'business': __import__('psyche.runtime_evidence', fromlist=['business_snapshot']).business_snapshot(self.orchestrator),
            "pid": os.getpid(),
            "runtime_status": self.get_runtime_status(),
            "capability_scope": 'configured availability; not behavioral certification',
            "build_id": build_id,
            "instance_id": instance_id,
            "mode": mode,
            "capabilities": capabilities,
            "summary": summary,
            "active_task": active_task.model_dump() if active_task and hasattr(active_task, "model_dump") else None,
            "active_rest": active_rest.model_dump() if active_rest and hasattr(active_rest, "model_dump") else None,
            "timestamp": time.time()
        }

