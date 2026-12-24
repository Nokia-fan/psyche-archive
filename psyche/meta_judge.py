"""
psyche/meta_judge.py - 按需轻量 Meta-LLM (二级深度慢通道结算)
严格遵守:
1. 仅在 repress=1 或 law_hint=1 或满 N=8 轮时触发 (<15% 关键轮次)
2. 极简 JSON 输出契约与严格的 max_tokens=120 限制
3. 支持 Mock 模式、OpenAI 兼容模式与 Gemini 模式
"""
import re
import json
import uuid
from types import SimpleNamespace
import urllib.request
import urllib.error
from typing import Optional, Dict, Any, List
from models.schemas import PulseTag, MetaJudgeOutput
from config import LLMConfig, RunMode

META_SYSTEM_PROMPT = (
    "你是精神装置中的极简仲裁器(Meta-Judge)。仅输出紧凑合法的单行JSON对象，绝不包含任何多余文本或Markdown语法：\n"
    '{"episode_summary":"≤35字本阶段交互摘要","repressed_trauma":"≤30字被压抑创伤(无则null)","new_big_other_law":"≤20字新内化大他者律令(无则null)"}'
)

class MetaJudge:
    def __init__(self, config: LLMConfig):
        self.config = config

    def should_trigger(self, pulse: PulseTag, round_count: int, batch_rounds: int = 8) -> bool:
        """
        二级慢通道触发守卫:
        仅在压抑冲突 (repress=1)、律令线索 (law_hint=1) 或固定归档周期满 N 轮时触发
        日常普通轮次 0 Token 消耗！
        """
        if pulse.repress == 1:
            return True
        if pulse.law_hint == 1:
            return True
        if round_count > 0 and round_count % batch_rounds == 0:
            return True
        return False

    def evaluate(
        self,
        user_input: str,
        ego_monologue: str,
        ego_speech: str,
        pulse: PulseTag,
        recent_chat: List[Dict[str, str]],
        budget_context=None
    ) -> MetaJudgeOutput:
        """执行二级慢通道评估"""
        self.last_error = None
        if not self.config.remote_calls_enabled:
            self.last_error = 'model_calls_paused:user_paused'
            return MetaJudgeOutput()
        if self.config.run_mode == RunMode.DISABLED:
            return MetaJudgeOutput()
        context_str = (
            f"用户输入: {user_input}\n"
            f"自我内心闪念: {ego_monologue}\n"
            f"自我对外言说: {ego_speech}\n"
            f"脉冲数据: repress={pulse.repress}, law_hint={pulse.law_hint}, delta={pulse.delta}"
        )

        reservation = None
        ledger = getattr(self, 'budget_ledger', None)
        real_mode = self.config.run_mode in (RunMode.OPENAI, RunMode.GEMINI)
        if real_mode and not (self.config.openai_api_key if self.config.run_mode == RunMode.OPENAI else self.config.gemini_api_key):
            self.last_error = 'model_not_configured'
            return MetaJudgeOutput()
        if real_mode and ledger:
            reservation = ledger.reserve(budget_context or SimpleNamespace(task_id=None,
                actor_scope={'work_kind': 'background', 'phase': 'verification'}),
                {'model_calls': 1, 'input_tokens': len((META_SYSTEM_PROMPT + context_str).encode('utf-8')),
                 'output_tokens': self.config.meta_max_tokens}, idempotency_key='meta_' + uuid.uuid4().hex)
            if not reservation.success:
                self.last_error = 'budget_denied:' + str(reservation.reason)
                return MetaJudgeOutput()
        self._last_usage = None
        if self.config.run_mode == RunMode.MOCK:
            raw_text, tokens = self._evaluate_mock(pulse, user_input, ego_monologue)
        elif self.config.run_mode == RunMode.OPENAI:
            raw_text, tokens = self._evaluate_openai(context_str)
        elif self.config.run_mode == RunMode.GEMINI:
            raw_text, tokens = self._evaluate_gemini(context_str)
        else:
            return MetaJudgeOutput()

        if reservation:
            for item in reservation.reservations:
                actual = 1 if item.category == 'model_calls' else self._last_usage.get(item.category) if self._last_usage else None
                ledger.settle(item.reservation_id, actual_units=actual)
        if not raw_text:
            return MetaJudgeOutput()

        result = self.parse_json_output(raw_text)
        result.tokens_used = tokens
        return result

    def parse_json_output(self, raw_text: str) -> MetaJudgeOutput:
        """容错解析 JSON 护栏"""
        # 尝试匹配 {...}
        m = re.search(r"(\{.*\})", raw_text.replace("\n", " "), re.DOTALL)
        if m:
            json_str = m.group(1).strip()
            try:
                data = json.loads(json_str)
                ep = str(data.get("episode_summary", "")).strip()[:35]
                rep = data.get("repressed_trauma")
                if rep and isinstance(rep, str) and rep.lower() != "null":
                    rep = rep.strip()[:30]
                else:
                    rep = None

                law = data.get("new_big_other_law")
                if law and isinstance(law, str) and law.lower() != "null":
                    law = law.strip()[:20]
                else:
                    law = None

                return MetaJudgeOutput(
                    episode_summary=ep,
                    repressed_trauma=rep,
                    new_big_other_law=law
                )
            except Exception:
                pass

        # 降级回退
        return MetaJudgeOutput()

    def _evaluate_mock(self, pulse: PulseTag, user_input: str, monologue: str) -> tuple[str, int]:
        """本地动态程序化 Mock 结算 (避免固定死文本)"""
        kw = user_input[:8] if user_input else "该问题"
        for candidate in ["艺术", "哲学", "三元结构", "闭嘴", "命令", "规则", "批评", "认错", "自作聪明", "边界", "态度"]:
            if candidate in user_input:
                kw = candidate
                break

        if pulse.repress == 1:
            summary = f"因“{kw}”遭受强力规训并执行心理压抑"[:35]
            trauma = f"关于“{kw}”的攻击性被超我压制"[:30]
        elif pulse.law_hint == 1:
            summary = f"就“{kw}”确立了大他者规约边界"[:35]
            trauma = None
        else:
            summary = f"就“{kw}”完成了现实原则下的调停"[:35]
            trauma = None

        new_law = None
        if pulse.law_hint == 1:
            if "不许" in user_input or "闭嘴" in user_input:
                new_law = f"对话中不可违抗关于“{kw}”的禁令"[:20]
            elif "规则" in user_input or "规矩" in user_input:
                new_law = f"严格遵循关于“{kw}”的既定规矩"[:20]
            else:
                new_law = f"在此类情境下应遵循对方的权威规约"[:20]

        obj = {
            "episode_summary": summary,
            "repressed_trauma": trauma,
            "new_big_other_law": new_law
        }
        raw = json.dumps(obj, ensure_ascii=False)
        return raw, 65

    def _evaluate_openai(self, context_str: str) -> tuple[str, int]:
        if not self.config.remote_calls_enabled or (getattr(self,'budget_ledger',None)
                and not self.budget_ledger.model_call_status()['enabled']):
            self.last_error='model_calls_paused'
            return '',0
        url = f"{self.config.openai_base_url.rstrip('/')}/chat/completions"
        payload = {
            "model": self.config.meta_model,
            "messages": [
                {"role": "system", "content": META_SYSTEM_PROMPT},
                {"role": "user", "content": context_str}
            ],
            "temperature": 0.2,
            "max_tokens": self.config.meta_max_tokens,
            "response_format": {"type": "json_object"}
        }
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=data,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.config.openai_api_key}",
                "User-Agent": "Mozilla/5.0"
            }
        )
        try:
            with urllib.request.urlopen(req, timeout=self.config.request_timeout_sec) as resp:
                res = json.loads(resp.read().decode("utf-8"))
                content = res["choices"][0]["message"]["content"]
                usage = res.get("usage", {})
                self._last_usage = {'input_tokens': usage['prompt_tokens'], 'output_tokens': usage['completion_tokens']} if type(usage.get('prompt_tokens')) is int and type(usage.get('completion_tokens')) is int else None
                tokens = usage.get("total_tokens", 0)
                return content, tokens
        except Exception as e:
            self.last_error = type(e).__name__
            return '', 0

    def _evaluate_gemini(self, context_str: str) -> tuple[str, int]:
        if not self.config.remote_calls_enabled or (getattr(self,'budget_ledger',None)
                and not self.budget_ledger.model_call_status()['enabled']):
            self.last_error='model_calls_paused'
            return '',0
        url = f"{self.config.gemini_base_url.rstrip('/')}/v1beta/models/{self.config.gemini_model}:generateContent?key={self.config.gemini_api_key}"
        payload = {
            "system_instruction": {
                "parts": [{"text": META_SYSTEM_PROMPT}]
            },
            "contents": [{"role": "user", "parts": [{"text": context_str}]}],
            "generationConfig": {
                "temperature": 0.2,
                "maxOutputTokens": self.config.meta_max_tokens,
                "responseMimeType": "application/json"
            }
        }
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.config.request_timeout_sec) as resp:
                res = json.loads(resp.read().decode("utf-8"))
                content = res["candidates"][0]["content"]["parts"][0]["text"]
                usage = res.get("usageMetadata", {})
                self._last_usage = {'input_tokens': usage['promptTokenCount'], 'output_tokens': usage['candidatesTokenCount']} if type(usage.get('promptTokenCount')) is int and type(usage.get('candidatesTokenCount')) is int else None
                tokens = usage.get("totalTokenCount", 0)
                return content, tokens
        except Exception as e:
            self.last_error = type(e).__name__
            return '', 0
