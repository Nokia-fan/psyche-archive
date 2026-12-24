"""Real web contact, using the already metered personality compilation.

No seeded URLs, chosen actions, injected reward or new language calls.
"""
import json
from pathlib import Path
import sys
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.blackbox_cognition import Subject


def main():
    out=Path(sys.argv[1]).resolve();out.mkdir(parents=True,exist_ok=False)
    previous=ROOT/'runtime_data/meaning-continuity-real-20261115'
    request=json.loads((previous/'request-3.json').read_text(encoding='utf-8'))
    response=json.loads((previous/'response-3.json').read_text(encoding='utf-8'))
    card=json.loads((ROOT/'psyche/psyche_state.json').read_text(encoding='utf-8-sig'))['personality']
    proposal=json.loads(response['choices'][0]['message']['content'])
    s=Subject(out/'run',card=card)
    report={'setup':'reused actual personality compilation from metered request 3; real network; no seed URL',
        'model_calls':0,'steps':[]}
    try:
        s.orch.dyn_params.enable_kernel_web_discovery=True
        s.k.bind_interlocutor(s.session,'Lu','established-participant')
        material=json.dumps(s.k.social.local_persona(s.session),ensure_ascii=False)
        s.k.adopt(s.session,'persona_cached_real',material,proposal,'meaning-continuity-real:3')
        with patch.object(s.orch.ego,'_try_model',side_effect=AssertionError('no LLM in contact probe')):
            for _ in range(5):
                step=s.turn();report['steps'].append(step)
                (out/'progress.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
                if not step.get('handled') or step.get('action')=='inquiry_wait':break
        state=s.k.state(s.session)
        report['inquiries']=[n for n in state['needs'] if n.get('mode')=='inquiry']
        report['passed']=any(x.get('action')=='discover_interest_sources' and x.get('discovered_resources') for x in report['steps']) and any(x.get('action')=='inquiry_contact' and x.get('success') for x in report['steps'])
        report['knowledge_formed']=sum(len(n['knowledge']) for n in report['inquiries'])
    finally:
        s.close();(out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({k:report[k] for k in ('passed','model_calls','knowledge_formed','steps')},ensure_ascii=False))


if __name__=='__main__':main()
