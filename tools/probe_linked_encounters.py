"""Compare actual private mailbox choices across explicit account links and homonyms."""
import argparse
import json
from pathlib import Path
from unittest.mock import patch

from psyche.contact_policy import get_contact_policy
from tools.probe_kernel_complex import Trial
from tools.probe_implicit_concerns import adopt_claims
from tools.probe_perspective_delivery import monitor


def run(out, condition):
    t = Trial(out)
    try:
        t.bootstrap()
        s = t.s
        web = s.session
        db = s.k.db
        qq = db.get_or_create_session_binding('qq', 'trial', '11801')
        stranger = db.get_or_create_session_binding('qq', 'trial', '11802')
        local = db.get_or_create_session_binding('web', 'local_bot', 'local_user')
        policy = get_contact_policy(db).store
        for contact in (qq, stranger):
            s.k.bind_interlocutor(contact.internal_session_id, 'Lu', 'session_binding:'+contact.binding_key)
        old = '把展签翻到背面，又让它沿着折痕立起来。'
        cue = '指尖压着折痕，把展签翻到背面。'
        def observe(session, source, predicate, value, *, context='旧展'):
            s.session = session
            text = old if predicate == 'situated_observation' else '那回我在意的是'+value+'。'
            adopt_claims(t, source, context, text, [('Lu',predicate,value,predicate=='preferred_outcome')])
        observe(qq.internal_session_id, 'old-qq', 'situated_observation', old)
        observe(qq.internal_session_id, 'first-qq', 'preferred_outcome', '保留署名')
        observe(stranger.internal_session_id, 'other-qq', 'situated_observation', old)
        observe(stranger.internal_session_id, 'other-aim', 'preferred_outcome', '预约参观')
        s.session = web
        # A reader reports what a same-named character did and wanted.
        character={'id':'role','kind':'person','name':'Lu','new_instance':True,
                   'context':{'condition':'小说里的旧展'}}
        text='小说写道：“'+old+'我想卖掉画册。”'
        s.k.adopt(web,'book',text,{'entities':[character,{'id':'aim','kind':'concept','name':'卖掉画册'}],
            'assertions':[{'subject':'role','predicate':p,'value':v,'object_refs':refs,'quote':q,
                           'mode':'reported','context':{'condition':'小说里的旧展'}}
                          for p,v,refs,q in [('situated_observation',old,[],old),
                                              ('preferred_outcome','卖掉画册',['aim'],'我想卖掉画册')]]},'quoted-book')
        if condition != 'unlinked':
            policy.link_identities(local.binding_key, qq.binding_key, 'verified_account_pair_trial')
        if condition == 'corrected':
            observe(web,'correction-web','preferred_outcome','辨认修订日期')
        adopt_claims(t,'present','新展',cue,[('Lu','situated_observation',cue,False)])
        episode=next(e for e in s.k.state(web)['perspective_encounters'].values() if e['cue']=='present')
        if condition == 'withdrawn':
            with db._get_connection() as conn:
                conn.execute('UPDATE session_bindings SET enabled=0 WHERE binding_key=?',(qq.binding_key,))
        monitor(s,lambda:bool(s.messages()) if condition in ('linked','corrected') else False,3)
        messages=s.messages()
        checks={'right_recipient_and_content':len(messages)==int(condition in ('linked','corrected')),
                'book_and_homonym_excluded':all(x not in m['content'] for m in messages for x in ('卖掉画册','预约参观'))}
        if condition in ('linked','corrected'):
            goal='辨认修订日期' if condition=='corrected' else '保留署名'
            origin='correction-web' if condition=='corrected' else 'first-qq'
            checks.update(current_meaning_only=bool(messages) and goal in messages[0]['content']
                          and (condition!='corrected' or '保留署名' not in messages[0]['content']),
                          reference_to_owner=any(l['cue']=='old-qq' and l['disclosure']==origin
                            and l.get('identity_link') for l in episode['appraisal']['evidence']))
        if condition=='withdrawn':
            with db._get_connection() as conn:
                conn.execute('UPDATE session_bindings SET enabled=1 WHERE binding_key=?',(qq.binding_key,))
            monitor(s,lambda:bool(s.messages()),3)
            checks['dispatch_after_explicit_rebinding']=len(s.messages())==1
        old_claims=s.k.state(qq.internal_session_id)['assertions']
        checks['original_trace_preserved']=any(a['source_id']=='first-qq' and a['value']=='保留署名' for a in old_claims)
        result={'condition':condition,'appraisal':episode,'before_rebinding':messages,
                'actual_private_mailbox':s.messages(),'checks':checks}
        (out/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
        return checks
    finally:
        t.s.close()


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--out',type=Path,required=True)
    out=parser.parse_args().out
    out.mkdir(parents=True,exist_ok=False)
    with patch('socket.socket.connect',side_effect=AssertionError('offline')) as net, \
         patch('psyche.ego_agent.EgoAgent._try_model',side_effect=AssertionError('offline')) as model:
        results={name:run(out/name,name) for name in ('linked','unlinked','corrected','withdrawn')}
    summary={'results':results,'network_attempts':net.call_count,'model_attempts':model.call_count}
    (out/'summary.json').write_text(json.dumps(summary,indent=2),encoding='utf8')
    print(summary)
    return int(bool(net.call_count or model.call_count or any(not all(v.values()) for v in results.values())))


if __name__=='__main__':raise SystemExit(main())
