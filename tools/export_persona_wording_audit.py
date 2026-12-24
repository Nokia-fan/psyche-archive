"""Export paired first-draft results and verify what was actually sent."""
import argparse
import json
import os
from collections import Counter
from pathlib import Path


def export_listener(directory,report):
    review=report['listener_review']
    source=Path(review['source_report'])
    saved=json.loads(source.read_text(encoding='utf8'))
    if not saved.get('reviews'):
        # The first-pass calibrated suite still needs the same real HTTP
        # matching check as the older uncalibrated generation suites.
        drafts={c['operation']:c for c in saved['calls'] if c['operation'].startswith('draft-')}
        material={}
        for n,s in enumerate(saved['samples'],1):
            system,user=drafts[f'draft-{n}']['request']['messages']
            assert json.dumps(saved['styles'][s['expected']].strip(),ensure_ascii=False) in system['content']
            assert material.setdefault(s['scene'],user['content'])==user['content']
    grades={review['key'][row['sample']]:row for result in review['results']
            for row in (result.get('proposal') or {}).get('rows',[])}
    previous={row['sample']:row for result in saved.get('reviews',[])
              for row in (result.get('proposal') or {}).get('rows',[])}
    scores=Counter()
    rows=[]
    for sample in saved['samples']:
        key=sample['sample']; card=sample['expected']
        g=grades.get(key,{})
        ok=(sample['result']['status']=='interpreted' and g.get('profile')==card and g.get('faithful') is True)
        scores[card,'joint']+=ok;scores[card,'n']+=1
        utterance=(sample['result'].get('proposal') or {}).get('text','（无首稿）').replace('\n','<br>').replace('|','\\|')
        reason=g.get('reason','无有效回执').replace('|','\\|').replace('\n',' ')
        rows.append(f"| {sample['scene']} | {card} | {utterance} | {previous.get(key,{}).get('profile','未评')} | {g.get('profile','?')} | {'是' if g.get('faithful') else '否／未知'} | {reason} |")
    counts={card:(scores[card,'joint'],scores[card,'n']) for card in sorted(saved['styles'])}
    original=Path(os.path.relpath(source,directory)).as_posix()
    lines=['# 听者校准后的独立盲评','',f'按卡联合通过 {counts}。','',
           '真实听者仅判过一条音乐样本。评审看得到这条参照、风格说明、匿名首稿与意义依据。受评原句从原始记录读取，未重新措辞；同句校准样本不进入评分。失败和弃权保留在分母。','',
           '| 场景 | 卡 | 真实首稿 | 原盲判 | 校准盲判 | 语义 | 理由 |','|---|---|---|---|---|---|---|',*rows,'',
           f'[生成时的记录]({original}) · [三次评审的完整请求和回执](report.json)']
    (directory/'audit.md').write_text('\n'.join(lines)+'\n',encoding='utf8')
    return counts


def export(directory):
    report=json.loads((directory/'report.json').read_text(encoding='utf-8'))
    if 'listener_review' in report:return export_listener(directory,report)
    calls={c['operation']:c for c in report['calls']}
    samples=report['samples']
    grades={row['sample']:row for review in report.get('reviews',[]) for row in (review.get('proposal') or {}).get('rows',[])}
    user_messages={}
    combinations=Counter()
    results=Counter()
    rows=[]
    for i,sample in enumerate(samples,1):
        scene,card=sample['scene'],sample['expected']
        combinations[scene,card]+=1
        call=calls[f'draft-{i}']
        system,user=call['request']['messages']
        style=report['styles'][card]
        assert system['role']=='system' and json.dumps(style.strip(),ensure_ascii=False) in system['content']
        assert user['role']=='user' and style not in user['content']
        assert user_messages.setdefault(scene,user['content'])==user['content']
        example=sample['frame']['language_task']['expression'].get('voice_example')
        if example:
            assert example not in user['content']
            if '语体节奏：' in system['content']:
                assert json.dumps(example,ensure_ascii=False) not in system['content']
            else:
                assert json.dumps(example,ensure_ascii=False) in system['content']
        grade=grades.get(sample['sample'],{})
        text=(sample['result'].get('proposal') or {}).get('text','（未生成）')
        correct=grade.get('profile')==card
        faithful=grade.get('faithful') is True
        results[card,'n']+=1
        results[card,'tone']+=correct
        results[card,'meaning']+=faithful
        results[card,'joint']+=correct and faithful and sample['result']['status']=='interpreted'
        display=text.replace('|','\\|').replace('\n','<br>')
        reason=grade.get('reason','').replace('|','\\|').replace('\n','<br>')
        rows.append(f"| {sample['sample']} | {scene} | {card} | {display} | {grade.get('profile','未判')} | {'是' if faithful else '否'} | {reason} |")
    assert all(combinations[s,c]==1 for s in user_messages for c in report['styles'])
    lines=['# 三卡逐句盲评','',f"冻结源码 `{Path(report['source']).name}`。A 为端庄卡，B 为 phi，C 为利落卡。",
           '','同一场景的实际 user 消息逐字相同，system 消息包含对应卡片。每一对场景和人格只有一份首稿。',
           '','| 卡 | 首稿 | 认对语气 | 盲评语义通过 | 两项同时通过 |','|---|---:|---:|---:|---:|']
    for card in sorted(report['styles']):
        lines.append('| '+' | '.join(map(str,[card,*[results[card,k] for k in ('n','tone','meaning','joint')]]))+' |')
    lines+=['','| 样本 | 场景 | 真卡 | 实际给出的整句 | 盲判 | 语义通过 | 评审理由 |','|---|---|---|---|---|---|---|',*rows,
            '','| 调用 | 输入 token | 输出 token |','|---|---:|---:|']
    for c in report['calls']:
        usage=c.get('usage') or {}
        lines.append(f"| {c['operation']} | {usage.get('prompt_tokens','未知')} | {usage.get('completion_tokens','未知')} |")
    lines+=['','每次调用的完整系统消息、输入、业务输出及用量见[原始日志](report.json)。']
    (directory/'audit.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    return {c:[results[c,k] for k in ('tone','meaning','joint','n')] for c in sorted(report['styles'])}


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('runs',nargs='+',type=Path)
    for run in parser.parse_args().runs:
        print(run.name,export(run))
