"""Controlled experience histories with actual readers and process restart."""
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.blackbox_cognition import Subject


def persona(s,interested=True):
    text='我是 phi。我重视理解。我喜欢植物。'
    s.orch.ego.self_concept=text
    relations=[{'subject':'s','predicate':'values','value':'understanding','mode':'reported','quote':'我重视理解','source':'personality_card'}]
    if interested:relations.append({'subject':'s','predicate':'interested_in','value':'t','mode':'reported','quote':'我喜欢植物','source':'personality_card'})
    s.k.adopt(s.session,'persona_experiment',text,{'entities':[{'id':'s','kind':'person','role':'self','name':'phi'},
        {'id':'t','kind':'concept','name':'植物'}],'relations':relations},'declared-fixture-compilation')


def offer(s,name,content,family):
    path=Path(s.orch.tools.workspace_root)/name;path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(content,encoding='utf-8')
    return s.k.continuity.encounter(s.session,kind='file',location=str(path),topic_names=['植物'],
        family=family,source_id='environment:'+name)


def contact(s):
    result=s.turn()
    assert result.get('action')=='inquiry_contact',result
    return result


def family(s,step):return s.k.state(s.session)['entities'][step['resource']]['family']


def experiments(out):
    report={'setup':'fixture persona compilation; no injected need, reward or chosen action','pairs':[]}
    with patch('urllib.request.urlopen',side_effect=AssertionError('offline')),patch('psyche.ego_agent.EgoAgent._try_model',side_effect=AssertionError('no LLM')):
        for seed in range(4):
            pair=[]
            for good in ('a','b'):
                s=Subject(out/f'{seed}-{good}');persona(s)
                try:
                    history=[]
                    for n in range(4):
                        for route in ('a','b'):
                            offer(s,f'h{n}-{route}.txt',f'植物经历 {seed}-{route}-{n}。' if route==good else '没有相关材料。',route)
                            history.append(contact(s))
                    for route in ('a','b'):offer(s,f'choice-{route}.txt',f'植物新材料 {route}。',route)
                    choice=contact(s);observed=family(s,choice)
                    # Consume the remaining contact, then acquire reversed
                    # outcomes by ordinary reads of newly encountered files.
                    contact(s)
                    for n in range(4):
                        for route in ('a','b'):
                            offer(s,f'r{n}-{route}.txt',f'植物反转 {seed}-{route}-{n}。' if route!=good else '没有相关材料。',route)
                            contact(s)
                    for route in ('a','b'):offer(s,f'after-{route}.txt',f'植物后续 {route}。',route)
                    later=contact(s);reversed_choice=family(s,later)
                    pair.append({'good_history':good,'selected':observed,'after_reversal':reversed_choice,
                                 'passed':observed==good and reversed_choice!=good})
                finally:s.close()
            report['pairs'].append({'seed':seed,'subjects':pair,'passed':all(p['passed'] for p in pair)})
        s=Subject(out/'no-interest');persona(s,False);offer(s,'same.txt','植物需要水。','a')
        report['no_interest']=not s.turn()['handled'];s.close()
        s=Subject(out/'restart');persona(s)
        offer(s,'first.txt','植物需要水。','a');first=contact(s)
        second=offer(s,'second.txt','植物叶片进行光合作用。','a')
        state=s.k.state(s.session);own=state['self_id'];s.close()
        child=subprocess.run([sys.executable,__file__,'--child',str(out/'restart'),str(out/'child.json')],
            cwd=ROOT,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=45)
        assert child.returncode==0,child.stderr[-1500:]
        resumed=json.loads((out/'child.json').read_text(encoding='utf-8'))
        report['restart']={'parent_pid':os.getpid(),**resumed,'passed':resumed['pid']!=os.getpid()
            and resumed['self_id']==own and resumed['step'].get('resource')==second
            and first['receipt_id'] in resumed['receipts'] and resumed['knowledge_count']==2}
    return report


def main():
    if sys.argv[1]=='--child':
        s=Subject(Path(sys.argv[2]))
        with patch('urllib.request.urlopen',side_effect=AssertionError('offline')),patch('psyche.ego_agent.EgoAgent._try_model',side_effect=AssertionError('no LLM')):
            step=s.turn();state=s.k.state(s.session)
            need=next(n for n in state['needs'] if n.get('mode')=='inquiry')
            result={'pid':os.getpid(),'self_id':state['self_id'],'step':step,
                'knowledge_count':len(need['knowledge']),'receipts':[c['receipt_id'] for c in need['contacts']]}
        s.close();Path(sys.argv[3]).write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8');return
    out=Path(sys.argv[1]);out.mkdir(parents=True,exist_ok=False)
    report=experiments(out)
    (out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False))


if __name__=='__main__':main()
