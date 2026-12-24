"""Render measured trial records, preserving failures and incomplete rounds."""
import argparse
import json
from pathlib import Path
from tools.probe_five_turn_dialogue import billing


def load(path):return json.loads(path.read_text(encoding='utf-8'))


def render(base,run,target):
    report=load(base/run/'report.json');bill=billing(report['calls'])
    baseline=load(base/'run/report.json');old=billing(baseline['calls'])
    lines=['# 同一场景五轮：当前认知、情感与消耗验收','',
           '此报告直接整理隔离运行记录。中间过程是程序状态、模型结构化输出及核对结果，不是模型隐藏思维过程。',
           '',f"源码快照：`{report['source_root']}`。生产停用；隔离试验没有 QQ 或外部工具执行权限。",'',
           '完整配置指生产动态配置、现有人格卡、驱力及情感初始状态；本场景使用新的记忆库，没有复制整个生产聊天历史。',
           '', '## 实际五轮','']
    for number in range(1,6):
        rows=[r for r in report['rounds'] if r['number']==number]
        lines += [f'### 第 {number} 轮','',f"输入：{report['inputs'][number-1]}",'']
        if not rows:
            lines += ['未执行，不能作为通过证据。',''];continue
        r=rows[0];state=r.get('state_summary',{});claims=state.get('assertions',[])
        source=r.get('admission',{}).get('inbound_event_id')
        lines += ['内核实际摄入／改变：','']
        fresh=[a for a in claims if a.get('source_id')==source]
        for a in fresh:
            lines.append(f"- `{a['subject']}`／`{a['predicate']}` → {a['value']}；范围 `{a.get('state_scope','未标注')}`；状态 `{a['status']}`；来源 `{a['source_id']}`。")
        if not fresh:lines.append('- 本轮没有新增断言；问题可读取已有统一认知。')
        chosen=[n for n in state.get('needs',[]) if n.get('source_id')==source]
        for n in chosen:
            a=n.get('affective_basis')
            if a:
                lines += [f"- 内核情感决策：`{a['decision']}`；关系依据 {a['relationships']}；人格来源 {a['persona_sources']}。",
                          f"- 本轮选择的表达意义：{json.dumps(n.get('expression_frame',{}).get('speech_meanings',[]),ensure_ascii=False)}"]
            lines.append(f"- 意图 `{n['id']}`：{n.get('mode')}/{n.get('predicate')}，最终 `{n.get('status')}` / `{n.get('phase')}`。")
        outputs=[m['content'] for m in r.get('outputs',[])]
        lines += ['', '实际输出：'+(' / '.join(outputs) if outputs else '无已采用并存储的输出。'),'',
                  '停止原因：`'+r.get('stop_reason','尚未结束')+'`。','']
        b=billing([c for c in report['calls'] if c['round']==number])
        lines.append(f"本轮实际请求 {b['requests']} 次；已知输入 {b['input_tokens']:,}、输出 {b['output_tokens']:,} token；估算 {b['estimated_rmb']:.8f} 元；未知用量 {b['unknown_usage_calls']} 次；本地拦截 {b['blocked_before_transport']} 次。")
        lines.append('')
    complete=len(report['rounds'])==5 and all(r.get('outputs') and r.get('stop_reason')=='input_integrated_and_expression_stored' for r in report['rounds'])
    reduction=1-bill['total_tokens']/old['total_tokens'] if old['total_tokens'] else 0
    measurable=complete and not bill['unknown_usage_calls']
    lines += ['## 消耗对照','', '| 运行 | 实际请求 | 已知输入 | 已知输出 | 已知合计 | 已知费用（元） | 未知用量次数 |',
              '|---|---:|---:|---:|---:|---:|---:|']
    for label,b in [('修改前原五轮',old),('本次修改版',bill)]:
        lines.append(f"| {label} | {b['requests']} | {b['input_tokens']:,} | {b['output_tokens']:,} | {b['total_tokens']:,} | {b['estimated_rmb']:.8f} | {b['unknown_usage_calls']} |")
    lines += ['',f"五轮均有采用输出：{complete}。完整且用量全部已知：{measurable}。",
              f"消耗目标（≤17 次请求、减少至少 30%）通过：{measurable and bill['requests']<=17 and reduction>=.3}。",
              ('可比较 token 降幅：'+f'{reduction:.1%}。') if measurable else '运行不完整或存在未知用量时，不把已知小计较少解释为达成降耗目标。',
              '', '## 开发过程费用，单独计入','', '| 试验 | 请求 | 已知 token | 已知费用（元） | 未知用量 | 本地拦截 |',
              '|---|---:|---:|---:|---:|---:|']
    totals={'tokens':0,'rmb':0.,'unknown':0}
    for name in dict.fromkeys(['revision-full','revision-full-v2','revision-full-v3','revision-full-v4','revision-full-v5','revision-full-v6',run]):
        p=base/name/'report.json'
        if not p.exists():continue
        b=billing(load(p)['calls']);totals['tokens']+=b['total_tokens'];totals['rmb']+=b['estimated_rmb'];totals['unknown']+=b['unknown_usage_calls']
        lines.append(f"| {name} | {b['requests']} | {b['total_tokens']:,} | {b['estimated_rmb']:.8f} | {b['unknown_usage_calls']} | {b['blocked_before_transport']} |")
    lines += ['',f"上述开发试验已知合计 {totals['tokens']:,} token，估算 {totals['rmb']:.8f} 元，另有 {totals['unknown']} 次未知用量。未知用量保留原账本预留，不当作零费用。",'',
              '单价沿用用户给定：输入 0.35 元／百万、输出 1.4 元／百万，未扣缓存折扣；这是用量估算，不是提供方账单。',
              '',f"原始记录：[report.json]({(base/run/'report.json').resolve().as_posix()})。各轮 before/after、请求与响应保存在同目录。模型隐藏推理内容不导出。",'']
    target.write_text('\n'.join(lines),encoding='utf-8')
    return {'five_rounds_have_adopted_outputs':complete,'usage_complete':measurable,'billing':bill,'known_development_totals':totals}


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--run',required=True);a=p.parse_args()
    result=render(Path('runtime_data/five-turn-dialogue-20261117'),a.run,
                  Path('docs/verification/current_cognition_five_turn_results_2026-11-17.md'))
    print(json.dumps(result,ensure_ascii=False))
