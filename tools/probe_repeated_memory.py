"""Counterbalance spaced exposures, cues and delayed use of a premise."""
import argparse
from collections import Counter
from copy import deepcopy
from itertools import permutations
import json
from pathlib import Path
from types import SimpleNamespace

from psyche import quiet_memory
from psyche.grounded_reasoning import incorporate, initial, reference_catalog, think
from psyche.information_intake import compile_graph


HOUR = 3600
DAY = HOUR * 24
START = 10 * DAY
HORIZONS = (0, HOUR, 6*HOUR, DAY, 3*DAY, 7*DAY, 30*DAY, 90*DAY)
OBJECTS = [('蓝册','铜钥匙'),('紫匣','银书签'),('灰柜','木印章')]
WORLD = '独立的记忆试验'


def material(subject, verb, obj, catalog, conditional=False):
    fragment = subject+verb+obj
    text = '如果'+fragment+'，那么白灯需要复核。' if conditional else fragment+'。'
    refs = {v['label']:k for k,v in catalog.items()}

    def node(key, quote, kind='object'):
        n = dict(id=key,quote=quote,kind=kind)
        if quote in refs:
            n['ref'] = refs[quote]
            n['kind'] = catalog[n['ref']]['kind']
        return n

    nodes = [node('s',subject),node('p',verb,'concept'),node('o',obj)]
    first = dict(id='fact',act='embedded' if conditional else 'tell',form='relation',mode='plain',
                 polarity='positive',quote=fragment,predicate='p',roles={'agent':'s','patient':'o'},links={})
    units = [first]
    if conditional:
        nodes.extend([node('lamp','白灯'),node('review','需要复核','concept'),node('if','如果','concept')])
        units.extend([dict(id='head',act='embedded',form='state',mode='plain',polarity='positive',quote='白灯需要复核',
                           predicate='review',roles={'patient':'lamp'},links={}),
                      dict(id='rule',act='tell',form='regularity',mode='plain',polarity='positive',quote=text,
                           predicate='if',roles={},links={'condition':['fact'],'consequence':['head']})])
    graph=compile_graph(text,dict(nodes=nodes,units=units),'external',catalog)
    return text, graph


def admit(st, subject, verb, obj, source, at, conditional=False):
    text,graph=material(subject,verb,obj,reference_catalog(st,WORLD,at),conditional)
    incorporate(st,graph,text,source,WORLD,'test-reader',at)


def window(st, state, begin, end):
    # Production private attention / reinforcement, with an in-memory storage adapter.
    kernel=SimpleNamespace(reasoning=SimpleNamespace(state=lambda _:st),social=SimpleNamespace(active=lambda *_:[]),
                           save=lambda *_:None)
    events=[]
    for now in range(begin,end,35):
        step=quiet_memory.advance(kernel,'retention',state,None,now)
        if step and step['focus']:
            events.append(step['focus'])
    return events


def run():
    result=[]
    for schedule in permutations((1,3,6)):
        st=initial()
        for slot in reversed(range(6)):
            for i,(subject,obj) in enumerate(OBJECTS):
                if slot<schedule[i]:
                    admit(st,subject,'收着',obj,f'{subject}-{slot}',START-slot*6*HOUR)
        targets={m['quote']:mid for mid,m in st['memories'].items()}
        state={'entities':{},'needs':[]}
        previous=0
        for elapsed in HORIZONS:
            uninterrupted=window(st,state,START+previous,START+elapsed)
            background=Counter(e['id'] for e in uninterrupted)
            for i,(subject,obj) in enumerate(OBJECTS):
                mid=targets[subject+'收着'+obj]
                assert len(set(st['memories'][mid]['sources']))==schedule[i]
                row=dict(schedule=schedule,subject=subject,exposures=schedule[i],age_hours=elapsed/HOUR,
                         background_recalls=background[mid],previous_hours=previous/HOUR,archive_present=mid in st['memories'])
                for cue in ('none','related','unrelated'):
                    branch=deepcopy(st)
                    if cue!='none':
                        admit(branch,subject if cue=='related' else '橙盒','贴着','新标签','probe-cue',START+elapsed)
                    events=window(branch,deepcopy(state),START+elapsed,START+elapsed+600)
                    selected=[e for e in events if e['id']==mid]
                    row[cue]=len(selected)
                    row[cue+'_linked']=sum(e['shared_cue'] for e in selected)
                    assert branch['memories'][mid]['sources']==st['memories'][mid]['sources']
                branch=deepcopy(st)
                admit(branch,subject,'收着',obj,'new-condition',START+elapsed,conditional=True)
                conclusions=think(branch,START+elapsed)
                proof=next((m for m in conclusions.values() if m['quote']=='白灯需要复核' and mid in m['proof']),None)
                row['used_as_premise']=bool(proof)
                absence=deepcopy(branch)
                del absence['memories'][mid]
                assert not think(absence,START+elapsed)
                result.append(row)
            previous=elapsed
    return result


def publication_controls(folder):
    """Exercise real admission, background selection and local expression in separate Web sessions."""
    from unittest.mock import patch
    from tools.blackbox_cognition import Subject

    folder.mkdir(parents=True,exist_ok=False)
    result=[]
    for age in (7,30,90):
        for exposures in (0,1,3,6):
            subject=Subject(folder/f'day{age}-{exposures}')
            try:
                cycle=subject.k.reasoning
                cycle.enable(subject.session)
                now=START
                cycle.clock=lambda:now
                def consume(source,rule=False):
                    catalog=reference_catalog(cycle.state(subject.session),WORLD,now)
                    text,graph=material('蓝册','收着','铜钥匙',catalog,rule)
                    cycle.admit(subject.session,source,text,'external','test-reader',WORLD)
                    with patch('psyche.kernel_reasoning_cycle.read_information',return_value={'status':'recorded','graph':graph}):
                        for _ in range(12):
                            cycle.step()
                for slot in reversed(range(exposures)):
                    now=START-slot*6*HOUR
                    consume(f'observation-{slot}')
                assert not subject.messages()
                now=START+age*DAY
                consume('new-conditional',True)
                messages=subject.messages()
                with subject.k.db._get_connection() as conn:
                    meta=[json.loads(r[0]) for r in conn.execute("SELECT metadata_json FROM messages WHERE session_id=? AND role='assistant'",(subject.session,))]
                if meta:
                    assert len(meta)==1 and meta[0]['inferred'] and not meta[0]['asked']
                    assert 'new-conditional' in meta[0]['sources'] and len(meta[0]['sources'])==2
                if exposures==0:
                    assert not messages
                result.append(dict(days=age,exposures=exposures,messages=messages,metadata=meta))
            finally:
                subject.close()
    (folder/'report.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output',type=Path)
    parser.add_argument('--publication',action='store_true')
    args=parser.parse_args()
    if args.publication:
        publication_controls(args.output)
    else:
        rows=run()
        with args.output.open('x',encoding='utf8') as handle:
            json.dump(rows,handle,ensure_ascii=False,indent=2)
