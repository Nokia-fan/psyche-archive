"""Auditable LLM wire I/O and kernel transitions, without invented monologue."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
from tools.probe_five_turn_dialogue import billing


def read(path):return json.loads(path.read_text(encoding='utf-8'))
def code(value):return '\n```json\n'+json.dumps(value,ensure_ascii=False,indent=2)+'\n```\n'
def link(label,path):return '['+label+']('+path.resolve().as_posix()+')'


def operation(call,request):
    if call.get('operation'):return call['operation']
    prompt=request['messages'][0]['content']
    if prompt.startswith('只编译'):return 'compile_persona'
    if prompt.startswith('把当前fragment'):return 'symbolize'
    if prompt.startswith('你执行一次局部'):return 'realize_kernel_expression'
    if prompt.startswith('核对一次局部'):return 'align_kernel_expression'
    return 'unclassified'


def export(run,out):
    out.mkdir(parents=True,exist_ok=True);r=read(run/'report.json');b=billing(r['calls']);groups=defaultdict(lambda:{'requests':0,'input':0,'output':0})
    title={'compile_persona':'将既有角色卡编译为内核关系与取向','symbolize':'理解外部输入，提交对象／关系／断言／问题',
           'realize_kernel_expression':'把内核已选内容及表达维度实现成措辞','align_kernel_expression':'独立核对候选表达是否保留内核意义'}
    lines=['# 五轮逐调用审计日志','',f"试验：`{run.name}`；源码：`{r['source_root']}`。",'',
           '本日志展示实际请求、业务返回、用量和已保存的内核处理事件。请求体包含完整 system/user 输入；没有凭据请求头。提供方的隐藏推理正文不导出，已有 reasoning token 统计和长度保留，不把它称为内核思考。',
           '', '## 汇总','',code(b),'', '| 轮次 | 用户输入 | 实际采用输出 |', '|---|---|---|']
    for row in r['rounds']:
        lines.append('| '+str(row['number'])+' | '+row['input'].replace('|','\\|')+' | '+(' / '.join(m['content'] for m in row.get('outputs',[])) or '尚无采用输出').replace('|','\\|')+' |')
    lines += ['', '## 每次模型调用','', '| 次数 | 轮次 | 职责 | 输入 token | 输出 token | 已报告推理 token | 秒 | 详细输入输出 |',
              '|---:|---:|---|---:|---:|---:|---:|---|']
    for c in r['calls']:
        number=c['number'];req=read(run/f'request-{number:02}.json');op=operation(c,req);u=c.get('usage') or {}
        reasoning=u.get('completion_tokens_details',{}).get('reasoning_tokens','未单列')
        g=groups[op]
        if c.get('error')!='TrialBudgetExceeded':g['requests']+=1;g['input']+=u.get('prompt_tokens',0);g['output']+=u.get('completion_tokens',0)
        file=out/f'call-{number:02}.md'
        lines.append(f"| {number} | {c['round']} | {op} | {u.get('prompt_tokens','未知')} | {u.get('completion_tokens','未知')} | {reasoning} | {c.get('seconds',0):.2f} | {link('查看',file)} |")
        body=[f'# 第 {number} 次调用／第 {c["round"]} 轮','',title.get(op,op),'',
              '## 调用与计量记录','',code(c),'## 实际发送的完整请求体','',code(req),
              '## 返回的业务内容与用量','']
        response=run/f'response-{number:02}.json'
        body.append(code(read(response)) if response.exists() else '没有取得可记录的响应；失败或额度拦截见调用记录。')
        canonical=run/c.get('canonical_input_file','missing')
        if canonical.is_file():body += ['', '## 内核编译的原始输入（缩短引用 ID 之前）','',code(read(canonical))]
        snapshot=run/f'call-{number:02}-kernel-before.json'
        if snapshot.exists():body += ['',link('调用前完整内核快照',snapshot)]
        related=[t for row in r['rounds'] for t in row.get('transitions',[])
                 if c.get('local_call_id') and c['local_call_id'] in json.dumps(t.get('detail',{}),ensure_ascii=False)]
        body += ['', '## 与该模型调用 ID 关联的内核事件','',code(related),
                 '这里只列实际记录中引用该 call_id 的事件；完整前后过程见本轮事件日志，不将缺失关联猜成因果。','']
        file.write_text('\n'.join(body),encoding='utf-8')
    lines += ['', '## 按职责计费','',code(dict(groups)),
              '价格沿用已有约定：输入 0.35 元／百万、输出 1.4 元／百万，缓存输入未另扣优惠。未知用量不计为零；本地额度拦截不是提供方调用。','',
              '## 内核逐轮处理','']
    for row in r['rounds']:
        n=row['number'];before=read(run/f'round-{n}-before.json')
        after_file=run/f'round-{n}-after.json';after=read(after_file) if after_file.exists() else {}
        previous={a['id']:a for a in before.get('assertions',[])}
        changed=[a for a in after.get('assertions',[]) if a!=previous.get(a['id'])]
        source=row.get('admission',{}).get('inbound_event_id')
        needs=[x for x in after.get('needs',[]) if x.get('source_id')==source]
        p=out/f'round-{n}-kernel.md'
        content=[f'# 第 {n} 轮内核处理','',row['input'],'',
                 '## 认知变更（当前断言、历史替代和来源）','',code(changed),
                 '## 本轮意图、情感依据、表达词汇与状态','',code(needs),
                 '## 实际保存的全部处理事件，按记录顺序','',code(row.get('transitions',[])),
                 '## 模块记录（原始内部输入／业务输出／解析错误）','',code(row.get('language_operations',[])),
                 link('完整调用前状态',run/f'round-{n}-before.json')+' · '+link('完整调用后状态',after_file),'']
        p.write_text('\n'.join(content),encoding='utf-8')
        lines += [f"- 第 {n} 轮：{link('认知变更、意图和完整事件',p)}；停止原因 `{row.get('stop_reason','未结束')}`。"]
    lines += ['', '## 配置与隔离范围','',code(r.get('configuration',{})),
              '生产服务保持停用。本试验只在隔离库保存输出；不证明 QQ 发送、长时运行或人类主观体验。','']
    (out/'index.md').write_text('\n'.join(lines),encoding='utf-8')
    print(json.dumps({'index':str(out/'index.md'),'calls':len(r['calls']),'rounds':len(r['rounds']),'billing':b},ensure_ascii=False))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--run',type=Path,required=True);p.add_argument('--out',type=Path,required=True)
    a=p.parse_args();export(a.run,a.out)
