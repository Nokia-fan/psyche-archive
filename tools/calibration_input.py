"""Use the configured DeepSeek route solely for source-local input translation."""

import argparse
from http.client import HTTPException
import json
import os
from pathlib import Path
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from psyche.information_intake import (
    ACTS, CONTENTS, CONVERSATION_REFERENCE_PROMPT, KINDS, MODES, PROMPT, QUOTE_RETRY_GUIDANCE, ROLES, SCOPES,
    compile_graph,
)
from psyche.reference_comparison import COMPARISON_PROMPT
from psyche.conversation_reference import may_need_contextual_anchor

_ROOT = Path(__file__).resolve().parents[1]
_CONFIG = _ROOT / "psyche_live_config.json"
_ROUTE = "api.huanling.icu"
_ENV = ("CALIBRATION_LLM_BASE_URL", "CALIBRATION_LLM_MODEL", "CALIBRATION_LLM_API_KEY")
_MAX_RETRY_TOKENS = 16384
_MAX_PACKET_BYTES = 131072
_TRANSIENT_HTTP = {408, 429, 500, 502, 503, 504}
_GRAPH_OUTPUT_PROMPT = (
    "\n输出一个紧凑的 JSON 对象，写完立即结束。只输出当前原文所需的 nodes、units 和必要的引用字段。"
    "同一节点复用 ID，每处语义只编码一次。不要回显目录、候选、说明、推理过程或 Markdown。"
    "只有明确使用某个既有引用并且校验需要时才附该项 antecedent。"
    "命题引文尽量使用完整且唯一的分句。重复引文才用从零起算的 occurrence，并以全文为准。"
    "先查 ID：同图的角色、谓词、same_as 和链接只引用已声明的本地 ID，目录 ID 只放 ref。"
    "condition_op 仅在带 condition 的 regularity 上填写 all、any 或 unknown；两项都满足用 all。"
)
_GRAPH_LENGTH_RETRY = (
    "\n上一次输出因长度中止。请从当前原文重新生成一个完整图，不续写前一次。"
    "保留全部实际分句、角色和范围，只省去重复节点、解释及不适用的可选字段。"
)
_COMPACT_GRAPH_PROMPT = (
    '把 fragment 译成一个 JSON 对象，只含 nodes、units 和必要的引用字段。'
    f'节点字段 id、kind（{KINDS}）、quote（原文连续短语）。'
    f'命题字段 id、act（{ACTS}）、form（{CONTENTS}）、mode（{MODES}）、polarity（positive/negative/open）、'
    f'quote（原句片段）、predicate（概念节点 ID）、roles（键从 {ROLES}，值为节点 ID 或 @speaker/@addressee/@unknown）、'
    f'links（键从 {SCOPES + ["before","corrects"]}，值为命题 ID 列表）。'
    '每个命题都必须有 roles 和 links，二者是 JSON 对象，没有对应关系时写 {}，不能省略或写数组、字符串、null。'
    '外层根命题覆盖全文；名词和谓词均建节点。同一人或物复用节点。当前你和我分别用 @addressee 和 @speaker。'
    '引文重复时附 occurrence（从0计）。问理由用 ask_for=reason。'
    '命题中嵌套的说、想、因果条件等按语义角色链接，content/condition/consequence/step 的目标用 embedded。'
    '假设、否定、引述及时间条件的作用域照原文保留，勿把嵌套命题独立断言。'
    '需要规则明确区分全部条件或任一条件时用 condition_op；通类量词用 variables。'
    '已有角色提示能核对同一语义时用 node.ref；遇同形新义用 identity=new，无法区分用 unresolved。'
    '结束时立即输出一张完整图。'
)
_CATALOG_PROMPT = (
    "\nnode.ref 指向 catalog 中确为同一对象或同一谓词的编号。先绑定论元，再用 roles_seen 的论元编号辨别同形谓词。"
    "当谓词先前出现过同形词，明确同义时必须填 ref；是新义用 identity=new，仍不确定用 identity=unresolved。"
    "当 catalog 缺少辨别所需的信息时，保留歧义。"
)
_ASSOCIATION_PROMPT = (
    "\nassociation_candidates 是按原来源召回的弱联想提示，不是当前指称、事实或身份绑定。"
    "只能把它们用于考虑当前原文可能相关的候选；不得复制候选里的内容到当前图，不得据此填 node.ref。"
    "若当前原文没有明确说出关系或指称，保留原文语义，必要时用 identity=unresolved。"
)
_NAMING_PROMPT = (
    "\n实际约定‘把某个动作或概念称作某词’用独立的 definition，动作/概念用 patient，新用词用 concept 节点填 value，"
    "称作/称为用作 predicate。施事省略时不要补人，定义只需 patient 和 value。"
    "patient.quote 和 value.quote 都锚定名称本身的逐字片段，省去外部引号和‘这个动作/这个概念’等说明。"
    "引用 catalog 中的既有用词时，逐字相同可直接给 ref；若发来的条目未提供 antecedent，不要自造引文。"
    "第一人称明确撤回自己的用词约定（如‘我不再把甲称作乙’）用 tell 和 negative；请另一方改称才是 request。"
    "明确说‘本次谈话中’这一类文字约定时，保留整段限定原文在 quote，勿当物理 location 或日历 time。"
    "只有‘这里’且不清楚是谈话还是地点时，保留 location 的未定指示，勿默认为会话约定。"
    "明确实际地点或时间时保留 location/time。转述用外层报告和嵌套 content，假设保留相应 mode 或条件，"
    "不要把它们转译成当前的无条件命名约定。"
)
_CONTRACT_GUIDANCE = {
    **QUOTE_RETRY_GUIDANCE,
    'cross-source reference needs its supplied antecedent': '重查 failed_quote 对应的节点。若候选提供 antecedent，只有原意确指它时才逐项复制那份依据。若未提供，省略 antecedent。没有跨来源依据时保留本句原词或未决指代。',
    'unbound intake role': '逐项检查 roles 的值。每个值必须是本轮 nodes 中存在的 id，或 @speaker、@addressee、@unknown。省略的对象填 @unknown。catalog 的编号只能写在 node.ref。',
    'invalid intake arguments': '每个命题都必须有 roles 和 links 字段，未使用写 {}，二者都不能写成数组、字符串或 null。',
    'invalid intake scope': '逐项核对 links：作为 content、condition、consequence 或 step 的目标时，其 act 必须是 embedded；不要将作为时间或条件背景的旧话同时设为独立 tell。仅真正独立的问句、报告或请求才用根命题。',
    'invalid intake reference disposition': 'identity 只接受 new 或 unresolved。绑定已知对象时填 ref 并省略 identity。',
    'invalid intake condition operator': '只使用全小写的 all、any 或 unknown。共同条件用 all，任一条件足够用 any。',
    'condition operator without rule conditions': '只在带 condition 链接的 regularity 上使用 condition_op。其他命题省略。',
    'invalid explicit universal rule variables': 'variables 引用当前分句中明确出现的任何物体、每个人等通类节点的本地 ID。没有这样的原文量词则省略，不能把具体物件或代词自行变成变量。',
    'invalid local identity reference': 'same_as 仅指向此前已出现、同类且已声明的本地节点。不得指向自己、另一转指节点或目录 ID。有歧义用 unresolved，不要猜。',
    'uncovered intake material': '确保每个有语义的字符出现在真实根命题的逐字引文内。并列和转折分句都要覆盖，保留各自命题，不能只输出最后的问题。嵌套命题由完整的外层命题覆盖。',
}
_FEEDBACK = {
    *_CONTRACT_GUIDANCE, "missing intake quote",
    "uncovered intake material", "unbound intake predicate", "unbound intake role",
    "invalid intake scope", "unknown or incompatible cross-source reference",
    "conflicting known identifier and reference",
    "cross-source reference needs its supplied antecedent", "invalid local identity reference",
    "intake reference is outside its using clause",
    "ambiguous bare intake reference",
    "known predicate surface: bind ref using roles_seen or state identity=new/unresolved",
}


class InputTranslationError(RuntimeError):
    """An input-side provider or configuration failure without source excerpts."""


class _InputOutputTruncated(InputTranslationError):
    """The provider explicitly stopped at a length limit."""


class _TransientInputError(InputTranslationError):
    """A transport failure or a temporary upstream status."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _configuration():
    if any(name in os.environ for name in _ENV):
        route, model, key = (os.environ.get(name, "").strip() for name in _ENV)
        if not all((route, model, key)):
            raise InputTranslationError("自定义输入模型必须同时配置地址、模型名和专用密钥。")
        try:
            address = urlsplit(route)
            local_http = address.scheme == "http" and address.hostname in ("127.0.0.1", "::1", "localhost")
        except ValueError:
            raise InputTranslationError("自定义输入模型地址无效。") from None
        if ((address.scheme != "https" and not local_http) or not address.hostname or address.username is not None
                or address.password is not None or address.query or address.fragment
                or any(char.isspace() for char in route) or "\r" in key or "\n" in key):
            raise InputTranslationError("自定义输入模型地址必须使用 HTTPS，本机地址可以使用 HTTP。")
        return route.rstrip("/") + "/chat/completions", model, key
    try:
        settings = json.loads(_CONFIG.read_text(encoding="utf-8-sig"))["llm"]
        route, model, key = (settings[name] for name in ("openai_base_url", "ego_model", "openai_api_key"))
        address = urlsplit(route)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise InputTranslationError("无法读取项目已有的 DeepSeek 输入模型配置。") from None
    if (address.scheme, address.netloc.lower(), address.path.rstrip("/"), address.query, address.fragment) != (
        "https", _ROUTE, "/v1", "", ""
    ):
        raise InputTranslationError("默认输入模型地址与项目的 DeepSeek 路由不一致。")
    if not isinstance(model, str) or not model.startswith("deepseek-"):
        raise InputTranslationError("项目默认输入模型不是 DeepSeek。")
    if not isinstance(key, str) or not key.strip() or "\r" in key or "\n" in key:
        raise InputTranslationError("项目输入模型缺少可用密钥。")
    return route.rstrip("/") + "/chat/completions", model, key.strip()


def _current_terms(text, catalog):
    """Keep literal matches and provenance-checked candidates from nearby dialogue."""
    terms = {}
    for term_id, term in (catalog or {}).items():
        if not isinstance(term_id, str) or not term_id or not isinstance(term, dict):
            continue
        label, kind = term.get("label"), term.get("kind")
        contextual = "antecedent" in term and "context" in term
        if isinstance(label, str) and label.strip() and kind in KINDS and (label in text or contextual):
            terms[term_id] = {"label": label, "kind": kind}
            if isinstance(term.get("declared_predicate"),str):
                terms[term_id]["declared_predicate"] = term["declared_predicate"]
            if term.get("rule_shapes"):
                terms[term_id]["rule_shapes"] = term["rule_shapes"]
            if contextual:
                terms[term_id].update(antecedent=term["antecedent"], context=term["context"])
    for term_id, current in terms.items():
        original = catalog[term_id]
        if "roles_seen" not in original:
            continue
        samples = original["roles_seen"]
        clean = []
        if isinstance(samples, list):
            for roles in samples:
                if not isinstance(roles, dict):
                    continue
                relevant = {role: ref for role, ref in roles.items()
                            if role in ROLES and isinstance(ref, str) and ref in terms}
                if relevant and relevant not in clean:
                    clean.append(relevant)
        current["roles_seen"] = clean[-4:]
    return terms


def _stream_choice(response):
    chunks, content_size, total, finish = [], 0, 0, None
    end = time.monotonic() + 100
    while raw := response.readline(_MAX_PACKET_BYTES + 1):
        total += len(raw)
        if len(raw) > _MAX_PACKET_BYTES or total > 8 * 1024 * 1024:
            raise InputTranslationError("输入模型返回的数据过大。")
        if time.monotonic() >= end:
            raise _TransientInputError("连接输入模型失败或超时。")
        if not raw.startswith(b'data:'):
            continue
        field = raw[5:].strip()
        if field == b'[DONE]':
            break
        picks = json.loads(field).get('choices', ())
        if not picks:
            continue
        choice = picks[0]
        delta = choice.get('delta', {}).get('content')
        if delta:
            content_size += len(delta.encode('utf-8'))
            if content_size > _MAX_PACKET_BYTES:
                raise InputTranslationError("输入模型返回的数据过大。")
            chunks.append(delta)
        finish = choice.get('finish_reason') or finish
    if finish is None:
        raise _TransientInputError("输入模型的流式结果未收完整。")
    return {'finish_reason': finish, 'message': {'content': ''.join(chunks)}}


def _post(endpoint, key, payload):
    request = Request(endpoint, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                      headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}",
                               "User-Agent": "Mozilla/5.0"},
                      method="POST")
    try:
        with build_opener(_NoRedirect()).open(request, timeout=45) as response:
            if payload['stream'] and response.headers.get_content_type() == 'text/event-stream':
                choice = _stream_choice(response)
            else:
                raw = response.read(_MAX_PACKET_BYTES + 1)
                if len(raw) > _MAX_PACKET_BYTES:
                    raise InputTranslationError("输入模型返回的数据过大。")
                choice = json.loads(raw)["choices"][0]
    except HTTPError as error:
        status = error.code
        error.close()
        failure = _TransientInputError if status in _TRANSIENT_HTTP else InputTranslationError
        raise failure(f"输入模型请求失败（HTTP {status}）。") from None
    except (URLError, OSError):
        raise _TransientInputError("连接输入模型失败或超时。") from None
    except HTTPException:
        raise InputTranslationError("连接输入模型失败或超时。") from None
    except (ValueError, KeyError, TypeError, IndexError, AttributeError):
        raise InputTranslationError("输入模型未返回可读取的 JSON。") from None
    try:
        finish_reason = choice.get("finish_reason")
        if finish_reason == "length":
            raise _InputOutputTruncated("输入模型达到长度限制，结果被截断。")
        if finish_reason == "content_filter":
            raise InputTranslationError("输入模型的内容过滤中止了结果。")
        if finish_reason == "insufficient_system_resource":
            raise InputTranslationError("输入模型因资源不足中止了结果。")
        if finish_reason in ("tool_calls", "function_call"):
            raise InputTranslationError("输入模型返回了意外的工具调用。")
        if finish_reason != "stop":
            raise InputTranslationError("输入模型以未知状态结束，未返回完整结果。")
        packet = json.loads(choice["message"]["content"])
    except (ValueError, KeyError, TypeError, IndexError, AttributeError):
        raise InputTranslationError("输入模型未返回可读取的 JSON。") from None
    if not isinstance(packet, dict):
        raise InputTranslationError("输入模型未返回语义图对象。")
    return packet


def request_input_packet(prompt, material, *, max_tokens=4096, length_retry=None):
    """Request a source-local packet, retrying one explicit length stop."""
    endpoint, model, key = _configuration()
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": prompt},
            {"role": "user", "content": json.dumps(material, ensure_ascii=False)},
        ],
        "temperature": 0, "max_tokens": max_tokens,
        "response_format": {"type": "json_object"},
        "stream": urlsplit(endpoint).hostname == _ROUTE and model == 'deepseek-flash',
    }
    if "deepseek" in model.lower():
        payload.update(thinking={"type": "disabled"}, reasoning_effort="none")
        if length_retry and urlsplit(endpoint).hostname == _ROUTE and model == 'deepseek-flash':
            # This route reports hidden reasoning even with thinking disabled.
            # A low effort bounds generation without changing the graph contract.
            payload['reasoning_effort'] = 'low'
    try:
        return _post(endpoint, key, payload)
    except _TransientInputError:
        time.sleep(.5)
    except _InputOutputTruncated:
        retry_tokens = min(max_tokens * 2, _MAX_RETRY_TOKENS)
        if retry_tokens <= max_tokens:
            raise
        payload = {**payload, "max_tokens": retry_tokens}
        if length_retry:
            retry_prompt, retry_material = length_retry
            payload["messages"] = [
                {"role": "system", "content": retry_prompt},
                {"role": "user", "content": json.dumps(retry_material, ensure_ascii=False)},
            ]
    return _post(endpoint, key, payload)


def _graph_prompt(material):
    prompt = PROMPT + CONVERSATION_REFERENCE_PROMPT + _NAMING_PROMPT
    terms = material.get('catalog', {})
    if any(term.get('antecedent') for term in terms.values()):
        prompt += COMPARISON_PROMPT
    return (prompt + (_CATALOG_PROMPT if terms else "")
            + (_ASSOCIATION_PROMPT if material.get('association_candidates') else "") + _GRAPH_OUTPUT_PROMPT)


def _graph_retry(text, terms, material):
    # Associative reminders have no role in binding. Exact lexical variants
    # keep the same IDs and the same antecedents if validating them needs one.
    retry = {key: value for key, value in material.items() if key not in ('catalog','association_candidates')}
    contextual = may_need_contextual_anchor(text)
    anchors = terms if contextual else {
        ref: term for ref, term in terms.items() if term['label'] in text
    }
    if anchors:
        retry['catalog'] = {}
        for ref, term in anchors.items():
            retained = dict(term)
            if not contextual and 'roles_seen' in term:
                retained['roles_seen'] = [roles for roles in term['roles_seen']
                                          if all(value in anchors for value in roles.values())]
            retry['catalog'][ref] = retained
    prompt = _graph_prompt(retry) if contextual else _COMPACT_GRAPH_PROMPT
    if not contextual and any(term.get('antecedent') for term in anchors.values()):
        prompt += CONVERSATION_REFERENCE_PROMPT
    return prompt + _GRAPH_LENGTH_RETRY, retry


def translate(text, catalog, *, feedback=None):
    """Read one supplied fragment into a proposed packet, with an independent caller validation."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("请输入需要转译的内容。")
    scoped_terms = _current_terms(text, catalog)
    material = {"fragment": text}
    if scoped_terms:
        material["catalog"] = scoped_terms
    association_candidates = getattr(catalog, "association_candidates", ())
    safe_candidates = [
        {key: row.get(key) for key in ("source_id", "quote", "score", "path", "matched_cues", "epistemic_status")}
        for row in association_candidates
        if isinstance(row, dict) and isinstance(row.get("source_id"), str)
        and isinstance(row.get("quote"), str) and row.get("epistemic_status") == "source_grounded_association_not_verified_fact"
    ][:8]
    if safe_candidates:
        material["association_candidates"] = safe_candidates
    if feedback is not None:
        reason = feedback.get("error") if isinstance(feedback, dict) else feedback
        error = reason if isinstance(reason, str) and reason in _FEEDBACK else "invalid intake packet"
        material["contract_error"] = error
        quote = feedback.get('failed_quote') if isinstance(feedback, dict) else None
        if error in _CONTRACT_GUIDANCE and isinstance(quote, str) and 0 < len(quote) <= 100 and quote in text:
            material['failed_quote'] = quote
        if error in _CONTRACT_GUIDANCE:
            material["contract_guidance"] = _CONTRACT_GUIDANCE[error]
    return request_input_packet(_graph_prompt(material), material, length_retry=_graph_retry(text, scoped_terms, material))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--smoke-report", required=True, type=Path)
    args = parser.parse_args()
    text = "蓝色木盒落在地毯上。"
    try:
        packet = translate(text, {})
        graph = compile_graph(text, packet, origin="external", catalog={})
        result = {
            "status": "validated", "configured_provider": "project DeepSeek input route",
            "synthetic_input": text, "catalog_entries_sent": 0,
            "compiled_nodes": len(graph["nodes"]), "compiled_units": len(graph["units"]),
            "acts": sorted(set(unit["act"] for unit in graph["units"].values())),
        }
    except (InputTranslationError, ValueError) as error:
        result = {"status": "failed", "error": str(error), "synthetic_input": text}
    args.smoke_report.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["status"] == "validated" else 1


if __name__ == "__main__":
    raise SystemExit(main())
