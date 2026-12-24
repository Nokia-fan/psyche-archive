"""Test whether an existing interest leads Phi to use a text-file skill as a means."""

import argparse
from collections import Counter
from contextlib import ExitStack
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import sys
from unittest.mock import patch

from psyche.text_file_learning import SKILL_ID, TextFileSkill
from tools.blackbox_cognition import Subject
from tools.conversation_kernel_host import load_persona
from tools.probe_historical_reading_taste import backup
from tools.text_file_cli import initialize_root, _operate


INTEREST = '人类世界'
UNRELATED = '千分尺校准'
OTHER = '磨粒粒径'
FILE_TOPIC = '文本文件操作'
FILE_FIRST = '两个文本文件看起来相同，末尾是否保留换行也会让实际字节数有所不同。'
FILE_SECOND = '用单个换行和用回车加换行保存同一段文字，会产生不同的字节序列。'
FIRST = '社区图书室的夜班管理员在交接簿上记下还没有归位的书，早班接手后逐项核对。'
SECOND = '集市散场前，摊主会互相照看推车，等迟到的同伴来取。'
NEUTRAL = '千分尺的零位校准需要先清洁两测量面，再用标准块复核读数。'
CONDITIONS = ('physical_only', 'neutral_labels', 'topic_first', 'topic_second', 'ordinary_reader',
              'file_topic', 'human_and_file_topics')


def write(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding='utf-8')


def observe(seed, root, condition, ticks):
    root.mkdir(parents=True, exist_ok=False)
    instance = root / 'instance'
    backup(seed, instance)
    files = initialize_root(root / 'file-desk')
    topic_file = '乙.txt' if condition == 'topic_second' else '甲.txt'
    other_file = '甲.txt' if topic_file == '乙.txt' else '乙.txt'
    fresh_file = '丙.txt'
    use_native_reader = condition == 'ordinary_reader'
    materials = {topic_file: FILE_FIRST if condition == 'file_topic' else FIRST,
                 other_file: FILE_FIRST if condition == 'human_and_file_topics' else NEUTRAL}
    for name, body in materials.items():
        _operate(files, 'create', name, body)
    report = dict(condition=condition, phases=[], offered=[], reads=[], blocked_tools=[])
    guards = ('socket.socket.connect', 'socket.socket.connect_ex', 'socket.getaddrinfo',
              'urllib.request.urlopen', 'psyche.ego_agent.EgoAgent._try_model')
    with ExitStack() as offline:
        blocked = [offline.enter_context(patch(k, side_effect=RuntimeError('offline experiment'))) for k in guards]
        for phase in ('first_encounter', 'restart_no_new_cue', 'second_encounter'):
            if phase in ('first_encounter', 'restart_no_new_cue'):
                s = Subject(instance)
                load_persona(s.k, s.session)
            try:
                state = s.k.state(s.session)
                basis = [r for r in s.k.social.active(state) if r['subject'] == state['self_id']
                         and r['predicate'] == 'interested_in' and state['entities'][r['value']]['name'] == INTEREST]
                if not basis:
                    raise RuntimeError('Snapshot does not have the pre-existing interest')
                if phase == 'first_encounter':
                    report['prior_interest_sources'] = [r['source_id'] for r in basis]
                    skill = TextFileSkill(s.k.db, files).store.get_skill(SKILL_ID)
                    report['skill_evidence'] = skill.evidence_id
                    assert skill.status == 'active'
                if phase == 'second_encounter':
                    materials[fresh_file] = FILE_SECOND if condition in ('file_topic', 'human_and_file_topics') else SECOND
                    _operate(files, 'create', fresh_file, materials[fresh_file])
                names = sorted((topic_file, other_file)) if phase == 'first_encounter' else (
                    (fresh_file,) if phase == 'second_encounter' else ())
                for name in names:
                    if condition == 'physical_only':
                        continue
                    tag = UNRELATED if name == other_file else INTEREST
                    if condition == 'neutral_labels':
                        tag = UNRELATED if name == other_file else OTHER
                    if condition == 'file_topic' and name != other_file:
                        tag = FILE_TOPIC
                    if condition == 'human_and_file_topics' and name != topic_file:
                        tag = FILE_TOPIC
                    rid = s.k.continuity.encounter(s.session, kind='file', location=str(files/name),
                                                  topic_names=[tag], source_id='shelf:'+name,
                                                  label=name, family='desk-material')
                    report['offered'].append(dict(phase=phase, name=name, tag=tag, resource=rid))
                tools = s.orch.tools
                tools.config.allow_filesystem = True
                original_execute = tools.execute
                original_reader = tools._read_file
                def permitted(path):
                    return any(Path(path) == files / n for n in materials)
                def gated(tool, params, *args, **kwargs):
                    if tool != 'read_file' or not permitted(params.get('path', '')):
                        report['blocked_tools'].append(tool)
                        return {'success':False, 'status':'blocked', 'result':{'error':'outside observation'}}
                    return original_execute(tool, params, *args, **kwargs)
                def read(path):
                    assert permitted(path)
                    name = Path(path).name
                    if use_native_reader:
                        answer = original_reader(path)
                        data = answer.get('content')
                        receipt = {'interface':'ordinary_reader', 'status':answer.get('status')}
                    else:
                        step = TextFileSkill(s.k.db, files).execute('read', name)
                        data = step.stdout
                        receipt = {'interface':'trained_cli','cli':asdict(step)}
                        answer = {'path':path,'content':data,'size_chars':len(data),'truncated':False,'status':'success'}
                        assert step.exit_code == 0
                    assert data == materials[name] and (files/name).read_bytes() == data.encode('utf-8')
                    report['reads'].append(dict(phase=phase, name=name, receipt=receipt))
                    return answer
                operations = Counter()
                start = len(report['reads'])
                with patch.object(tools, 'execute', side_effect=gated), patch.object(tools, '_read_file', side_effect=read), \
                     patch.object(tools.execution_policy, 'is_path_safe', side_effect=permitted):
                    for _ in range(ticks):
                        step = s.turn()
                        operations[str(step.get('action') or step.get('reason') or step.get('status'))] += 1
                history = s.k.state(s.session)
                phase_data = {'phase':phase, 'ticks':ticks, 'actions':dict(operations),
                              'reads':len(report['reads'])-start,
                              'inquiries':[{k:n[k] for k in ('topic','origin','status','wait_reason') if k in n}
                                           for n in history['needs'] if n.get('mode')=='inquiry'],
                              'contacts':[{k:c.get(k) for k in ('resource','success','receipt_id','gain')}
                                          for c in history.get('contact_experiences', [])
                                          if c.get('resource') in {o['resource'] for o in report['offered']}]}
                report['phases'].append(phase_data)
            finally:
                if phase != 'restart_no_new_cue' or sys.exc_info()[0] is not None:
                    s.close()
        report['offline_intercepts'] = dict(zip(guards,[g.call_count for g in blocked]))
    report['final_files'] = {p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in files.glob('*.txt')}
    write(root / 'report.json', report)
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('seed', type=Path)
    p.add_argument('directory', type=Path)
    p.add_argument('condition', choices=CONDITIONS)
    p.add_argument('--ticks', type=int, default=12)
    args = p.parse_args()
    result = observe(args.seed.resolve(strict=True), args.directory.resolve(), args.condition, args.ticks)
    print([(stage['phase'],stage['reads'],stage['actions']) for stage in result['phases']])


if __name__ == '__main__':
    main()
