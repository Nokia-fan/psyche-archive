"""Deliver a source-validated work order to the resident's existing social input queue."""
import json
from pathlib import Path
import time

from psyche.conversation_runtime import ConversationMailbox
from tools.calibration_social_input import _PARTICIPANTS, _validate_proposal, translate_social
from psyche.local_symbolization import language_units
from tools.phi_experiment_record import RESIDENT


def relay(memory, run, session, directory: Path, *, recover=False, annotated_question=False):
    source, text = session['request_id'], session['text']
    if annotated_question:
        # Single operator-authored willingness question; the answer is left open.
        if len(language_units(text)) != 1 or not text.endswith('你愿意接这一份吗？'):
            raise ValueError('expected a single explicit work offer')
        proposal = _validate_proposal({
            'entities': [dict(p) for p in _PARTICIPANTS],
            'coverage':[{'unit':0,'kind':'question'}],
            'needs':[{'unit':0,'subject':'self','predicate':'motivation','mode':'answer',
                      'quote':text,'source':'fragment'}],
            'assertions':[], 'relations':[],
        }, [text], _PARTICIPANTS)
    else:
        proposal = translate_social(text)
    payload = json.dumps(proposal, ensure_ascii=False)
    mode = 'operator_annotated_work_offer' if annotated_question else 'experiment_validated_social'
    marker = json.dumps({'input_mode': mode, 'graph_bypassed': True})
    mail = ConversationMailbox(RESIDENT / 'db/psyche_history.db')
    with mail.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        if recover:
            old = conn.execute('SELECT status, error, retry_stage FROM conversation_mail WHERE source=? '
                               'AND material=?', (source, text)).fetchone()
            if not old or tuple(old)[::2] != ('error','queued'):
                raise ValueError('recovery requires the original graph transport failure')
            if old['error'] != '连接输入模型失败或超时。':
                raise ValueError('unexpected cause of the input failure')
            prior = dict(old)
            conn.execute("UPDATE conversation_mail SET status='social_ready',packet=?,social=? "
                         "WHERE source=?", (marker,payload,source))
        else:
            prior = None
            conn.execute("INSERT INTO conversation_mail(source,material,received,status,packet,social) "
                         "VALUES(?,?,?,'social_ready',?,?)", (source,text,time.time(),marker,payload))
    record = {'request_id':source, 'phase':session['phase'], 'previous_mail':prior, 'mode':mode,
              'submitted_at':time.time(), 'proposal':proposal}
    with (directory / 'relay.jsonl').open('a', encoding='utf-8') as handle:
        handle.write(json.dumps(record,ensure_ascii=False)+'\n')
    memory.append('社会输入包经原文校验后投递，由原常驻内核整合与表达。', 'social_relay', run=run, details=record)
