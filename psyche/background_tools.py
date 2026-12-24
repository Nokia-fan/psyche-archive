"""Use existing tools from real deliberation with durable receipts and scopes."""
import hashlib
import json
from pathlib import Path
import time
from types import SimpleNamespace

from models.schemas import ToolRequest, ExpressionIntent

ALLOWED = {'read_file', 'write_file', 'execute_command', 'python.run', 'experiment.propose', 'experiment.verify', 'web_fetch', 'http.fetch', 'qq.send_message'}


def parse_tool_request(proposal):
    """Accept unambiguous JSON envelopes without inventing a tool or arguments."""
    raw = proposal.get('tool_request')
    if raw is None and any(key in proposal for key in ('tool_name','tool','name')):
        raw = {k:v for k,v in proposal.items() if k in ('tool_name','tool','name','params','parameters','args','arguments')}
    if isinstance(raw, str):
        raw = json.loads(raw)
    if isinstance(raw, dict):
        raw = dict(raw)
        for key in ('params','parameters','args','arguments'):
            if isinstance(raw.get(key), str):
                raw[key] = json.loads(raw[key])
    return ToolRequest.model_validate(raw)


def run_background_tool(orch, task, proposal, snapshot_version, get_session_version):
    try:
        request = parse_tool_request(proposal)
    except Exception as exc:
        details = [{'field':'.'.join(str(x) for x in e['loc']), 'type':e['type']}
                   for e in exc.errors(include_input=False, include_context=False)] if hasattr(exc,'errors') else [{'type':type(exc).__name__}]
        return {'status': 'failed', 'success': False, 'result': {
            'error': 'invalid_tool_request', 'classification':'request_format_error_not_permission_denied',
            'validation_errors':details,
            'expected':{'action':'request_tool','tool_request':{'tool_name':'available_tools中的实际名称','params':{}}},
            'hint':'params必须为JSON对象；修正请求结构后重试，工具尚未执行，不能据此判断接口损坏或权限不足'}}
    name, params = request.tool_name, dict(request.params)
    continuous = (task.dedup_key or '').startswith('continuity:')
    if not continuous and name not in ALLOWED:
        return {'status': 'blocked', 'success': False, 'result': {'error': 'background_tool_not_authorized'}}
    if name in ('read_file', 'write_file', 'python.run'):
        if not isinstance(params.get('path'), str) or not params['path']:
            return {'status': 'failed', 'success': False, 'result': {'error': 'invalid_path'}}
        workspace = Path(orch.tools.workspace_root).resolve()
        path = Path(params['path'])
        path = (path if path.is_absolute() else workspace / path).resolve()
        if not continuous and not path.is_relative_to(workspace):
            return {'status': 'blocked', 'success': False, 'result': {'error': 'background_path_outside_workspace'}}
        params['path'] = str(path)
        if name == 'python.run':
            if not path.is_file():
                return {'status': 'failed', 'success': False, 'result': {'error': 'script_not_found'}}
            params['_script_sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
    if not continuous and name == 'execute_command' and not getattr(getattr(orch.tools, 'execution_policy', None), 'allow_shell', False):
        return {'status': 'blocked', 'success': False, 'result': {'error': 'background_shell_not_authorized'}}
    with orch._lock:
        if get_session_version(task.session_id) != snapshot_version:
            return {'status': 'blocked', 'success': False, 'result': {'error': 'stale_session_before_effect'}}
        encoded = json.dumps([name, params], sort_keys=True, ensure_ascii=False)
        # Side-effect IDs do not change merely because the model repeats a plan.
        salt = '' if name in ('write_file', 'execute_command', 'python.run', 'experiment.propose', 'qq.send_message') else str(task.version)
        if continuous and name == 'qq.send_message':
            salt = str(task.version)
        action_id = 'delib_tool_' + hashlib.sha256((task.task_id + salt + encoded).encode()).hexdigest()
        with orch.db._get_connection() as conn:
            saved = conn.execute('SELECT status,result_json FROM actions WHERE action_id=?', (action_id,)).fetchone()
            if saved and continuous and saved['status'] in ('failed','blocked','timeout','timed_out'):
                # An explicit new model decision may retry a failed operation.
                action_id += '_retry_' + str(task.version)
                saved = conn.execute('SELECT status,result_json FROM actions WHERE action_id=?', (action_id,)).fetchone()
            if saved:
                return {'action_id': action_id, 'status': saved['status'],
                        'success': saved['status'] == 'success', 'reused': True,
                        'result': json.loads(saved['result_json'] or '{"error":"previous_effect_unknown"}')}
            budget = orch.budget_ledger.reserve(SimpleNamespace(task_id=task.task_id,
                actor_scope={'work_kind': 'background', 'phase': 'tool_execution',
                             'task_tool_limit': task.budget.max_tool_calls}),
                {'tool_calls': 1}, idempotency_key=action_id)
            if not budget.success:
                return {'status': 'blocked', 'success': False, 'result': {'error': 'budget_denied', 'reason': budget.reason}}
            conn.execute('''INSERT INTO actions (action_id,session_id,round_number,tool_name,params_json,status,timestamp)
                VALUES (?,?,?,?,?,'running',?)''', (action_id, task.session_id, task.version, name, json.dumps(params, ensure_ascii=False), time.time()))
    if continuous and name == 'web_chat.send_message':
        content=params.get('content')
        with orch.db._get_connection() as conn:
            binding=conn.execute('SELECT channel FROM session_bindings WHERE internal_session_id=?',(task.session_id,)).fetchone()
        if not binding or binding['channel']!='web' or not isinstance(content,str) or not content.strip():
            receipt={'status':'failed','success':False,'result':{'error':'web_expression_requires_web_session_and_content'}}
        else:
            message_id='expression_'+action_id
            orch.db.add_message(task.session_id,'assistant',content,message_id=message_id,
                                metadata={'expression_origin':'model_autonomous_tool','task_id':task.task_id})
            receipt={'status':'success','success':True,'result':{'message_id':message_id,'state':'stored'}}
    elif name == 'qq.send_message':
        target, content = params.get('target'), params.get('content')
        with orch.db._get_connection() as conn:
            binding = conn.execute('SELECT bot_account,sender_id FROM session_bindings WHERE internal_session_id=?', (task.session_id,)).fetchone()
        device = orch.device_registry.get_device('qq')
        if (not binding or not device or str(target) != binding['sender_id']
                or binding['bot_account'] != str(device.config.bot_qq)
                or not device.is_user_allowed(str(target)) or not isinstance(content, str) or not content.strip()):
            receipt = {'status': 'blocked', 'success': False, 'result': {'error': 'expression_audience_not_authorized'}}
        else:
            intent = ExpressionIntent(intent_id='intent_' + action_id, cycle_id=task.task_id,
                task_id=task.task_id, source_event_id=task.trigger_event_id,
                tool_id='qq.send_message', target=str(target), content=content,
                metadata={'expression_origin': 'model_autonomous_tool', 'source_session': task.session_id})
            orch.db.save_expression_intent(intent)
            receipt = {'status': 'success', 'success': True,
                       'result': {'intent_id': intent.intent_id, 'sent': False, 'state': 'queued'}}
    else:
        receipt = orch.tools.execute(name, params, agy_hub=orch.agy_hub, action_id=action_id,
            execution_context={'session_id': task.session_id, 'task_id': task.task_id})
    with orch.db._get_connection() as conn:
        conn.execute('UPDATE actions SET status=?,result_json=? WHERE action_id=?',
                     (receipt.get('status', 'unknown'), json.dumps(receipt.get('result', {}), ensure_ascii=False), action_id))
    for item in budget.reservations:
        orch.budget_ledger.settle(item.reservation_id, actual_units=1)
    return {**receipt, 'action_id': action_id}
