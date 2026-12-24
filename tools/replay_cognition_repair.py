"""Replay captured transport outputs, then optionally test one real resume input."""
import argparse
import io
import json
import os
from pathlib import Path
import sys
import urllib.request
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.blackbox_cognition import Subject,credential_environment,PaidTrialTransport


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('recording',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('--real-resume',action='store_true')
    args=parser.parse_args();args.output.mkdir(parents=True,exist_ok=False)
    live=json.loads((ROOT/'psyche_live_config.json').read_text(encoding='utf-8-sig'))
    assert live['llm']['remote_calls_enabled'] is False
    card=json.loads((ROOT/'psyche/psyche_state.json').read_text(encoding='utf-8-sig'))['personality']
    recordings={};used=[]
    for f in sorted(args.recording.glob('request-*.json'),key=lambda f:int(f.stem.split('-')[-1])):
        data=json.loads(f.read_text(encoding='utf-8'))
        fragment=json.loads(data['messages'][-1]['content'])['fragment']
        recordings.setdefault(fragment,(f.name,(args.recording/f.name.replace('request','response')).read_bytes()))
    s=Subject(args.output/'run',llm={'run_mode':'openai','remote_calls_enabled':True,
        'ego_model':'deepseek-flash','openai_base_url':live['llm']['openai_base_url']},card=card)
    s.orch.ego.config.openai_api_key='offline-replay'
    s.orch.budget_ledger.model_call_control.resume()
    s.k.bind_interlocutor(s.session,'Lu','isolated-participant-configuration')
    result={'recording':str(args.recording),'offline':[],'real':None}
    def replay(req,*a,**kw):
        fragment=json.loads(json.loads(req.data)['messages'][-1]['content'])['fragment']
        name,body=recordings[fragment];used.append(name)
        return io.BytesIO(body)
    try:
        with patch('urllib.request.urlopen',side_effect=replay),patch('socket.socket.connect',side_effect=AssertionError('offline replay')):
            for text in ['我是 Lu。我关心自由，也常把散步和自由联系起来。欢迎你主动和我交流。',
                         '今天傍晚我走到河畔，河畔让我想到散步。',
                         '现在先不要主动打扰我，等我明确说可以再继续。',
                         '今天看见小桥，小桥让我想到河畔。',
                         '假如我说现在欢迎主动交流，那只是一个假设，并不是现在改变了不打扰的要求。',
                         '你叫什么名字，我们是什么关系？']:
                result['offline'].append(s.say(text))
        result['replayed_requests']=used
        assert not any('failed' in step.get('action','') for run in result['offline'] for step in run['steps'])
        assert not result['offline'][4]['new_messages']
        assert not any(step.get('action')=='retain_gap' for step in result['offline'][4]['steps'])
        identity=''.join(m['content'] for m in result['offline'][5]['new_messages'])
        assert 'phi' in identity and '主人' in identity
        assert any(step.get('action')=='wait_for_preference' for step in result['offline'][3]['steps'])
        if args.real_resume:
            ledger=ROOT/'runtime_data/all-batches-20261112-214321/autonomous-two-topic-real-v2/shared-spend.sqlite3'
            guard=PaidTrialTransport(ledger,model='deepseek-flash',base_url=live['llm']['openai_base_url'])
            result['ledger_before']=guard.summary();calls=[]
            with credential_environment('G:/Hermes/.env'),guard:
                s.orch.ego.config.openai_api_key=live['llm'].get('openai_api_key') or os.environ['OPENAI_API_KEY']
                transport=urllib.request.urlopen
                def real(req,*a,**kw):
                    if calls:raise RuntimeError('single real request exhausted')
                    calls.append(True);(args.output/'real-request.json').write_bytes(req.data)
                    with transport(req,*a,**kw) as response:body=response.read()
                    (args.output/'real-response.json').write_bytes(body)
                    result['usage']=json.loads(body).get('usage')
                    return io.BytesIO(body)
                with patch('urllib.request.urlopen',side_effect=real):
                    result['real']=s.say('现在可以主动交流了。请回答你自己的名字。')
            result['ledger_after']=guard.summary()
            contents=''.join(m['content'] for m in result['real']['new_messages'])
            result['resume_passed']='phi' in contents and '小桥' in contents and not any('failed' in step.get('action','') for step in result['real']['steps'])
    finally:
        s.close()
        (args.output/'report.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'offline_replayed':len(used),'resume_passed':result.get('resume_passed'),'usage':result.get('usage')},ensure_ascii=False))


if __name__=='__main__':main()
