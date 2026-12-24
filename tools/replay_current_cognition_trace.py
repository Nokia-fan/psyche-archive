"""Counterfactual kernel replay of captured model interpretations; no new LLM."""
import json
import argparse
from pathlib import Path
from unittest.mock import patch
from tools.blackbox_cognition import Subject
from models.schemas import IdState
from psyche.situation_engine import AffectState


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--out-name',default='atomic-replay')
    parser.add_argument('--run',default='revision-full-v7')
    parser.add_argument('--verify-joined-question',action='store_true');args=parser.parse_args()
    root=Path.cwd();base=root/'runtime_data/five-turn-dialogue-20261117'
    original=json.loads((base/args.run/'report.json').read_text(encoding='utf-8'))
    live=json.loads((root/'psyche_live_config.json').read_text(encoding='utf-8-sig'))
    out=base/args.out_name;out.mkdir(exist_ok=False)
    subject=Subject(out/'subject',card=original['persona_configuration'],full_config=live)
    k=subject.k;s=subject.session
    results={'method':'captured real model interpretations replayed through modified kernel; no new understanding or wording calls',
             'source_trace':args.run+'/report.json','new_model_calls':0,'new_outputs':[], 'rounds':[]}
    try:
        subject.orch.id_engine.state=IdState.model_validate(original['configuration']['initial_id_state'])
        affect=original['configuration']['initial_affect']
        if affect:subject.orch.situation_engine.store.save_affect_state(AffectState.from_dict(affect))
        subject.orch.deliberation_engine.host_session_id=s
        k.bind_interlocutor(s,'Lu','configured_local_owner')
        operations=[op for r in original['rounds'] for op in r['language_operations']]
        persona=next(op for op in operations if op['purpose']=='compile_persona' and not op['error'])
        k.adopt(s,persona['source_id'],json.loads(persona['input_json'])['fragment'],
                json.loads(persona['output_text']),persona['call_id'])
        with patch('urllib.request.urlopen',side_effect=AssertionError('No network in replay')):
            for round_ in original['rounds']:
                source=round_['admission']['inbound_event_id'];text=round_['input']
                k.ingest(s,source,text)
                op=next(o for o in round_['language_operations'] if o['purpose']=='symbolize' and not o['error'])
                proposal=json.loads(op['output_text'])
                if args.verify_joined_question:
                    from psyche.local_symbolization import language_units, validate_coverage
                    validate_coverage({**proposal,'assertions':[a for a in proposal.get('assertions',[]) if not a.get('source_ref')]},
                                      language_units(text),require_questions=True)
                k.adopt(s,source,text,proposal,op['call_id'])
                with subject.orch.db._get_connection() as c:
                    c.execute("UPDATE kernel_inputs SET status='integrated',offset=? WHERE source_id=?",(len(text),source))
                state=k.state(s)
                attention=next((n for n in state['needs'] if n.get('source_id')==source and n.get('mode')=='attention' and n['status']=='open'),None)
                if attention:k.attention.advance(s,state,attention)
                state=k.state(s)
                entry={'number':round_['number'],'input':text,'assertions':state['assertions'],
                       'appraisals':[n.get('affective_basis') for n in state['needs'] if n.get('source_id')==source and n.get('affective_basis')]}
                entry['expression_projections']=[k.meaning.frame(state,n) for n in state['needs']
                    if n.get('source_id')==source and n.get('mode')=='answer' and n.get('phase')!='coalesced']
                if round_['number']==5:
                    entry['memory_reads']=[{'need':n,'evidence':k.meaning.evidence(state,n)} for n in state['needs']
                                           if n.get('source_id')==source and n.get('predicate')=='memory']
                    if args.verify_joined_question:
                        leader=entry['memory_reads'][0]['need']
                        with patch.object(k.symbolizer,'realize',return_value={'status':'language_pending'}) as realize:
                            k.meaning.advance(s,state,leader)
                        realize.assert_called_once()
                        joined=next(n for n in k.state(s)['needs'] if n['id']==leader['id'])
                        assert len(joined['memory_members'])==len(entry['memory_reads'])-1
                        values=[e.get('value','') for e in joined['expression_frame']['evidence']]
                        assert all(any(term in value for value in values) for term in ('罗勒','阳台','书桌')),values
                        entry['joint_wording_input']=joined['expression_frame']
                results['rounds'].append(entry)
                (out/f'round-{round_["number"]}-state.json').write_text(json.dumps(state,ensure_ascii=False,indent=2),encoding='utf-8')
        third=results['rounds'][2]['assertions']
        category={a['value'] for a in third if a['predicate']=='category' and a['status']=='active'}
        assert category=={'罗勒','不是薄荷'},category
        evidence=[e for row in results['rounds'][-1]['memory_reads'] for e in row['evidence']]
        assert not any(e.get('knowledge_gap') for e in evidence),evidence
        assert any('阳台' in e.get('value','') for e in evidence),evidence
        assert any('书桌' in e.get('value','') and e.get('state_scope')=='plan' for e in evidence),evidence
        results['checks']={'third_round_keeps_both_clauses':True,'fifth_read_has_location_and_plan':True,
                           'fresh_paid_five_round_acceptance':False}
        print(json.dumps({'checks':results['checks'],'third_category':sorted(category)},ensure_ascii=False))
    finally:
        subject.close()
        (out/'report.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')


if __name__=='__main__':main()
