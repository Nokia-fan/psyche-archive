"""Controlled native Web turns from one post-reading snapshot, with no model calls."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import uuid
from unittest.mock import patch

from psyche.conversation_runtime import ConversationRuntime
from psyche.local_symbolization import language_units
from tools.blackbox_cognition import Subject
from tools.calibration_social_input import _PARTICIPANTS, _validate_proposal


PAUSE='我希望先保持安静。'
WELCOME='我现在愿意继续聊。'
ACCOUNT='我刚才在整理地图。'
WAIT='我过一分钟回来。'
SCENES={'quiet':{},'pause':{0:PAUSE},'reopen':{0:PAUSE,620:WELCOME},
        'return':{450:ACCOUNT,550:WAIT},'unrelated':{0:PAUSE,620:ACCOUNT},
        'decline_after':{450:PAUSE}}


def graph(text,catalog,**kwargs):
    verb={PAUSE:'希望',WELCOME:'愿意',ACCOUNT:'整理',WAIT:'回来'}[text]
    predicate=dict(id='v',kind='concept',quote=verb)
    matches=[ref for ref,term in catalog.items() if term['label']==verb and term['kind']=='concept' and 'roles_seen' in term]
    if len(matches)==1:
        predicate['ref']=matches[0]
    elif matches:
        predicate['identity']='unresolved'
    nodes=[predicate]
    roles={'agent':'@speaker'}
    if text==ACCOUNT:
        nodes.append(dict(id='m',kind='concept',quote='地图'))
        roles['patient']='m'
    return dict(nodes=nodes,units=[
        dict(id='u',act='tell',form='preference' if text in (PAUSE,WELCOME) else 'event',
             mode='plain',polarity='positive',quote=text,predicate='v',roles=roles,links={})])


def social(text,**kwargs):
    pref=text in (PAUSE,WELCOME)
    p={'coverage':[{'unit':0,'kind':'preference' if pref else 'statement'}]}
    if pref:
        p['relations']=[dict(subject='interlocutor',predicate='expression_preference',
                             value='silence' if text==PAUSE else 'welcome',scope='persistent',mode='reported',quote=text)]
    else:
        p['assertions']=[dict(subject='interlocutor',predicate='recent_activity' if text==ACCOUNT else 'stated_return',
                              value=text.strip('。'),mode='reported',quote=text,unit=0)]
    return _validate_proposal(p,language_units(text),_PARTICIPANTS)


def verify(scene, events, messages, sources):
    def details(kind):
        return [e['data'] for e in events if e['kind']==kind]

    views=details('relational_expectation_revised')
    spoken=[m for m in messages if m['meta'].get('intent')=='initiate_contact']
    assert views and all(v['peer_intention']=='unknown' for v in views)
    assert len(spoken)==(0 if scene in ('pause','unrelated') else 1)
    if scene in ('pause','unrelated','decline_after'):
        assert views[-1]['decision']=='respect_boundary'
    if scene=='decline_after':
        assert sources[450] in views[-1]['prior_declines'] and views[-1]['prior_engagement']
    if scene=='reopen':
        assert views[0]['decision']=='respect_boundary' and views[-1]['decision']=='consider_asking'
        assert spoken[0]['seconds']>620 and views[-1]['preference']['source']==sources[620]
    if scene=='return':
        account=next(d for d in details('return_account_remembered') if d['source']==sources[450])
        assert account['quotes']==[ACCOUNT] and account['explains_delay']=='undetermined'
        assert any('上次等回复后' in d['text'] and sources[450] in d['refs'] for d in details('waiting_attention_shifted'))
        assert any(d.get('prior_account_source')==sources[450] for d in details('wait_perspective_reflected'))
    if scene=='quiet':
        phases=[d['phase'] for d in details('wait_perspective_reflected')]
        assert len(phases)==len(set(phases)) and 'anxious' in phases


def run(source,folder,scene):
    folder.mkdir(parents=True,exist_ok=False)
    dest=folder/'db/psyche_history.db'
    dest.parent.mkdir()
    with closing(sqlite3.connect(source.resolve().as_uri()+'?mode=ro',uri=True)) as src, closing(sqlite3.connect(dest)) as dst:
        src.backup(dst)
    subject=Subject(folder)
    try:
        rt=ConversationRuntime(subject.k,subject.session,graph,social)
        with rt.mail.connection() as c:
            cursor=c.execute('select max(rowid) from kernel_transitions').fetchone()[0]
            msg=c.execute('select max(rowid) from messages').fetchone()[0]
        start=1795607304.
        sources={t:str(uuid.uuid5(uuid.NAMESPACE_URL,'phi-relational-wait/'+str(t))) for t in SCENES[scene]}
        with patch('time.time',lambda:start+t),patch('time.monotonic',lambda:float(t)):
            rt.core.cycle.clock=lambda:start+t
            for t in range(0,1020,2):
                if t in SCENES[scene]:
                    rt.mail.receive(SCENES[scene][t],sources[t])
                rt.language_step()
                rt.tick()
        with rt.mail.connection() as c:
            events=[dict(seconds=round(r[2]-start),kind=r[0],data=json.loads(r[1])) for r in c.execute(
                'select kind,detail_json,created_at from kernel_transitions where rowid>? order by rowid',(cursor,))]
            messages=[dict(text=r[0],seconds=round(r[1]-start),meta=json.loads(r[2])) for r in c.execute(
                "select content,timestamp,metadata_json from messages where rowid>? and role='assistant' order by rowid",(msg,))]
            mail=[list(c.execute("select source,status,error from conversation_mail where source=?",(s,)).fetchone()) for s in sources.values()]
        assert all(r[1]=='done' for r in mail) and len(mail)==len(SCENES[scene]),mail
        verify(scene,events,messages,sources)
        restart=None
        if scene=='pause':
            subject.close()
            subject=Subject(folder)
            resumed=ConversationRuntime(subject.k,subject.session,graph,social)
            with patch('time.time',lambda:start+t),patch('time.monotonic',lambda:float(t)):
                resumed.core.cycle.clock=lambda:start+t
                for t in range(1020,1140,2):
                    resumed.tick()
            state=subject.k.state(subject.session)
            with resumed.mail.connection() as c:
                count=c.execute("select count(*) from messages where rowid>? and role='assistant'",(msg,)).fetchone()[0]
            restart=dict(seconds=120,decision=state['relational_expectation']['decision'],messages=count)
            assert restart['decision']=='respect_boundary' and count==0
        result=dict(scene=scene,clock='controlled',seconds=1020,inputs=SCENES[scene],events=events,messages=messages,restart=restart)
        (folder/'report.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
        print(scene,[(m['seconds'],m['meta'].get('intent')) for m in messages])
    finally:
        subject.close()


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('source',type=Path)
    p.add_argument('folder',type=Path)
    p.add_argument('scene',choices=SCENES)
    args=p.parse_args()
    run(args.source,args.folder,args.scene)
