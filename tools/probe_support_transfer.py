"""Held-out situations for the sourced planner. Fixtures describe premises and keep oracles separate."""
import argparse
import json
from pathlib import Path
from unittest.mock import patch
from tools.probe_kernel_complex import ROOT, Trial, assert_offline

CASES = [
    dict(title='错页的节目册', person='阿宁', task='排练散场后的说明', goals=['指出正确页码','让演员自行决定何时阅读'],
         easy='把带姓名的勘误页贴在后台公示栏', side='当众点名', parts=['勘误页','可自行拆读的封套'], condition='印刷授权',
         story='排练刚散，阿宁发现独唱者拿错了节目册。她想把正确页码交到对方手里，又答应让他自己挑时间看。勘误页上印着领取人的姓名，贴到后台公示栏，他可以随时看，只是经过的人也会看到他的名字。私下递勘误页可行，但这批谱例要等印刷授权。'),
    dict(title='末班车改道', person='小程', task='为志愿者准备无网返程说明', goals=['读到替代路线','识别末班车时刻'],
         easy='在站厅公示板贴上完整行程单', side='公开个人行程', parts=['纸质绕行图','末班车时刻条'], condition='站务确认改道图有效',
         story='收摊时路口临时封闭。小程手机没电，想带着离线的改道图和末班车时刻离开，站厅公示板可以贴带完整行程的纸单，他却不愿让同行的人都知道自己的落脚处。纸质时刻条在手边，旧绕行图还要请站务核实。')
]

def probe(case, folder):
    t = Trial(folder)
    t.scene_condition = case['task']
    t.labels = dict(lu='Lu', show=case['task'], guest=case['person'], a=case['easy'], b=case['parts'][0], c=case['parts'][1],
                    x=case['goals'][0], y=case['goals'][1], side=case['side'], condition=case['condition'])
    def facts(subject,predicate,*refs):
        return [(subject,predicate,r,True) for r in refs]
    try:
        t.bootstrap()
        t.give('初始处境', facts('show','beneficiary','guest') + facts('guest','preferred_outcome','x','y')
               + sum((facts(r,'option_for','show') for r in ('a','b','c')), [])
               + facts('a','content','x','y') + facts('b','content','x') + facts('c','content','y')
               + facts('a','incurs_outcome','side') + facts('b','requires_condition','condition'),ask=True)
        first=t.choose('尚未获知顾虑')
        t.give('收到当事人明确反馈',facts('guest','avoids_outcome','side'))
        gap=t.choose('不再推荐产生该后果的手段')
        t.give('收到前提已满足的消息',facts('show','established_condition','condition'))
        complete=t.choose('重新组合')
        st=t.s.k.state(t.s.session)
        names=lambda d:[st['entities'][r]['name'] for r in d.get('resources',[])]
        checks=[names(first)==[case['easy']],gap['status']=='no_supported_composition',sorted(names(complete))==sorted(case['parts'])]
        assert all(checks)
        t.report.update(story=case['story'], selected=[names(first),gap['status'],names(complete)],checks=checks)
        t.save()
        return {'title':case['title'],'story':case['story'],'decisions':t.report['selected'],'checks':checks}
    finally:
        t.s.close()

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--out',type=Path,required=True)
    out=parser.parse_args().out
    assert_offline(ROOT)
    out.mkdir(parents=True,exist_ok=False)
    with patch('urllib.request.urlopen',side_effect=AssertionError('offline')):
        records=[probe(case,out/str(i)) for i,case in enumerate(CASES)]
    (out/'results.json').write_text(json.dumps(records,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps(records,ensure_ascii=False))
