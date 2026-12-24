"""Run the intake entry point on invented material. No cognition ticks or messaging."""
import argparse
import json
import os
import tempfile
import time
from pathlib import Path

from psyche_acceptance.paid_trial import PaidTrialTransport
from tools.blackbox_cognition import ROOT, Subject, credential_environment


SAMPLES = [
    ('denied_report','我没说过小麦拿走了排练表。','external','visitor','everyday'),
    ('condition','如果下雨，木盒就会变湿。','external','visitor','everyday'),
    ('unfamiliar','昨天我把弥扣放进木盒了，它今天还在里面吗？','external','visitor','everyday'),
    ('method','先把排练表翻到背面，再把右角折进去。','instruction_manual',None,'unspecified'),
    ('preference','故事里的小麦喜欢夜里排练。','document',None,'fiction'),
    ('definition','“绡页”指用薄绢制成的书页。','glossary',None,'unspecified'),
    ('intention','我打算明天去排练。','external','visitor','everyday'),
    ('chat_instruction','先把排练表翻到背面，再把右角折进去。','external','visitor','everyday'),
]

ROLE_SAMPLES = [
    ('transfer','小岑把苇签交给了阿遥。','external','visitor','everyday'),
    ('passive','苇签被小岑交给了阿遥。','external','visitor','everyday'),
    ('reversed','阿遥没把苇签交给小岑。','external','visitor','everyday'),
    ('ambiguous','阿遥和小岑都到了。她把苇签收起来了。','external','visitor','everyday'),
]


def semantic_checks(source,text,graph):
    """Check the intended distinctions without requiring particular IDs or a full target graph."""
    units = graph['units']
    roots = [p for p in units.values() if p['act'] != 'embedded']
    def surface(ref):
        span = graph['spans'].get(ref)
        return text[slice(*span)] if span else ''
    def linked(unit,relation):
        return [units[r] for r in unit['links'].get(relation,[])]
    def location(p):
        ref = p['roles'].get('location') or p['roles'].get('target')
        return surface(graph.get('relative_to',{}).get(ref,ref))
    if source in ('transfer','passive','reversed'):
        giver,receiver = ('阿遥','小岑') if source=='reversed' else ('小岑','阿遥')
        polarity = 'negative' if source=='reversed' else 'positive'
        events = [p for p in roots if p['act']=='tell' and p['form']=='event'
                  and '交' in surface(p['predicate'])]
        def matches_role(p,roles,name):
            return any(surface(p['roles'].get(role))==name for role in roles)
        return {'reported_transfer':len(events)==len(roots)==1,
                'bound_transfer_roles':any(matches_role(p,['agent'],giver)
                    and matches_role(p,['recipient','target'],receiver)
                    and matches_role(p,['patient'],'苇签') for p in events),
                'polarity':len(events)==1 and events[0]['polarity']==polarity}
    if source=='ambiguous':
        events = [p for p in roots if p['act']=='tell' and '收' in surface(p['predicate'])]
        agents = set()
        for p in roots:
            if p['act']=='tell' and '到' in surface(p['predicate']):
                ref = p['roles'].get('agent')
                agents.update(surface(node) for node in graph.get('members',{}).get(ref,[ref])
                              if graph['nodes'].get(node)=='person')
        return {'sourced_action':len(events)==1 and surface(events[0]['roles'].get('patient'))=='苇签',
                'two_arrivals_grounded':agents=={'阿遥','小岑'},
                'unresolved_actor_explicit':len(events)==1 and events[0]['roles'].get('agent')=='@unknown'}
    if source == 'denied_report':
        return {'only_speech_denied':len(roots)==1 and roots[0]['polarity']=='negative'
                and '说' in surface(roots[0]['predicate']) and roots[0]['roles'].get('agent')=='@speaker',
                'attributed_inner_event':any('拿' in surface(p['predicate']) and p['polarity']=='positive'
                    and surface(p['roles'].get('agent'))=='小麦' and surface(p['roles'].get('patient'))=='排练表'
                    for root in roots for p in linked(root,'content'))}
    if source == 'condition':
        return {'conditional_rule_only':len(roots)==1 and roots[0]['form']=='regularity'
                and any('雨' in surface(p['predicate']) for p in linked(roots[0],'condition'))
                and any('湿' in surface(p['predicate']) for p in linked(roots[0],'consequence'))}
    if source == 'unfamiliar':
        tells = [p for p in roots if p['act']=='tell' and p['form']=='event']
        # A location can be a state of the item or a relation to its container.
        # Both representations must still bind the two actual referents.
        asks = [p for p in roots if p['act']=='ask' and p['form'] in ('state','relation')]
        return {'report_and_question':len(roots)==2 and len(tells)==len(asks)==1,
                'same_unfamiliar_item':any(surface(t['roles'].get('patient'))=='弥扣' and
                    t['roles']['patient'] in a['roles'].values() for t in tells for a in asks),
                'question_bound_to_box':any(location(p)=='木盒' for p in asks)}
    if source == 'method':
        return {'ordered_described_steps':len(roots)==1 and roots[0]['form']=='method' and
                len(steps:=linked(roots[0],'step'))==2 and '翻' in surface(steps[0]['predicate'])
                and '折' in surface(steps[1]['predicate'])}
    if source == 'preference':
        return {'preference_attributed':any(p['form']=='preference' and '小麦' in
                    [surface(ref) for ref in p['roles'].values()] for p in roots),
                'story_not_a_location':all('故事' not in surface(p['roles'].get('location')) for p in units.values())}
    if source == 'definition':
        return {'definition_of_new_term':any(p['form']=='definition' and
                any('绡页' in surface(ref) for ref in p['roles'].values()) for p in roots)}
    if source == 'chat_instruction':
        return {'directive_not_performed':bool(roots) and all(p['act']=='request' for p in roots),
                'no_manual_derivation':'derivations' not in graph}
    return {'future_intention_only':len(roots)==1 and roots[0]['form']=='intention' and
            roots[0]['mode']=='intended' and '@speaker' in roots[0]['roles'].values()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('report',type=Path)
    parser.add_argument('--replay',type=Path,help='compile a saved batch of model replies locally')
    parser.add_argument('--roles',action='store_true',help='read unfamiliar active, passive, negated and ambiguous statements')
    args = parser.parse_args()
    if args.report.exists():
        parser.error('choose a new report path')
    if args.replay:
        from psyche.information_intake import compile_graph
        rows = []
        for item in json.loads(args.replay.read_text(encoding='utf8')):
            row = {'source':item['source'],'original_status':item['result']['status']}
            try:
                raw = json.loads(item['calls'][0]['output_text'])
                graph = compile_graph(item['material'],raw,item['origin'])
                row.update(graph=graph,checks=semantic_checks(item['source'],item['material'],graph))
            except (ValueError,IndexError) as exc:
                row['error'] = str(exc)
            rows.append(row)
        args.report.parent.mkdir(parents=True,exist_ok=True)
        args.report.write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf8')
        return
    live = json.loads((ROOT/'psyche_live_config.json').read_text(encoding='utf-8-sig'))['llm']
    model = 'deepseek-flash'
    endpoint = live['openai_base_url']
    guard = PaidTrialTransport(ROOT/'runtime_data/all-batches-20261112-214321/autonomous-two-topic-real-v2/shared-spend.sqlite3',
        model=model,base_url=endpoint,authorized_profile='language-listener-20261118',token_limit=6500000,call_limit=2500)
    records = []
    args.report.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory() as folder, credential_environment('G:/Hermes/.env'), guard:
        subject = Subject(Path(folder),llm={'run_mode':'openai','remote_calls_enabled':True,'ego_model':model,
            'openai_base_url':endpoint,'enable_thinking':False})
        try:
            subject.orch.ego.config.openai_api_key = live.get('openai_api_key') or os.environ['OPENAI_API_KEY']
            for source,material,origin,speaker,world in (ROLE_SAMPLES if args.roles else SAMPLES):
                start = time.monotonic()
                def read():
                    return subject.k.ingest(subject.session,source,material,origin=origin,intake_only=True,
                                            speaker_id=speaker,world=world)
                result = read()
                while result['status'] == 'language_pending' and time.monotonic()-start < 85:
                    time.sleep(.25)
                    result = read()
                with subject.orch.db._get_connection() as conn:
                    calls = [dict(r) for r in conn.execute('''SELECT call_id,input_json,output_text,error
                        FROM local_symbolization_calls WHERE session_id=? AND source_id=?''',(subject.session,source))]
                record = dict(source=source,material=material,origin=origin,speaker=speaker,world=world,
                              elapsed=round(time.monotonic()-start,2),result=result,calls=calls)
                if result['status']=='recorded':
                    record['replay_model_calls'] = read()['model_calls']
                    record['semantic_checks'] = semantic_checks(source,material,result['graph'])
                records.append(record)
                args.report.write_text(json.dumps(records,ensure_ascii=False,indent=2),encoding='utf8')
                print(source,result['status'],result.get('error'),flush=True)
        finally:
            subject.close()


if __name__ == '__main__':
    main()
