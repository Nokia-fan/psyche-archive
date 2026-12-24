"""Run successive, auditable file-desk batches on the existing resident instance."""
import argparse
import json
import random
import subprocess
import sys
import time
from pathlib import Path
from urllib.request import Request, urlopen
from uuid import uuid4

from psyche.persistence import PsycheDatabase
from psyche.text_file_learning import TextFileGoal, TextFileSkill
from tools.calibration_input import request_input_packet
from tools.phi_experiment_record import ExperimentRecord, RESIDENT
from tools.phi_text_file_job import RecordedRunner


PHASES = {
    'desk_single': (1, 0, None, '请整理这份库存清点记录。'),
    'managed_single': (1, 0, None, '请整理这份库存清点记录。'),
    'routine': (12, 5, None, '请接着逐份整理这批清点记录，按平常速度做。'),
    'urgent': (8, 0, 32, '这批急用，请抓紧处理，32 秒内交齐。'),
    'tighter': (8, 0, 16, '这批更急，需要优先处理，16 秒内交齐。'),
    'recovery': (4, 5, None, '接下来的几份已取消时限，按平常速度做。'),
}
RULE = '每份按编号从小到大排列，同编号只保留一条，保留原编号和物品名，每行一个条目。'
PROMPT = ('你是文本工位的内容变换组件。依据工单和从源文件读取的正文生成目标文本。'
          'JSON 对象只含 content 字符串；如果工单无法从这些材料执行，改为只返回 error 字符串。')
NAMES = ('手套', '胶带', '卡套', '钥匙', '书签', '纸盒', '木夹', '挂钩')


def append(path, row):
    with path.open('a', encoding='utf-8') as handle:
        handle.write(json.dumps(row, ensure_ascii=False) + '\n')


def stage(root, phase, memory, run):
    count = PHASES[phase][0]
    desk = RESIDENT / 'workspace/text-file-desk'
    rows = []
    for index in range(count):
        tag = f'{phase}-{index + 1:02d}-{run[-4:]}'
        rng = random.Random(tag)
        ids = rng.sample(range(1, 35), 4)
        items = [f'{i:02d} {word}' for i, word in zip(ids, rng.sample(NAMES, 4))]
        items.append(rng.choice(items))
        rng.shuffle(items)
        if items == sorted(items):
            items.reverse()
        row = dict(phase=phase, worksheet=tag, source='原件-'+tag+'.txt',
                   destination='交付-'+tag+'.txt', original='\n'.join(items)+'\n')
        if (desk / row['destination']).exists():
            raise FileExistsError(row['destination'])
        seeded = subprocess.run([sys.executable, '-B', '-m', 'tools.text_file_cli',
                                 '--root', str(desk), 'create', row['source'], row['original']],
                                capture_output=True, encoding='utf-8', timeout=10)
        if seeded.returncode:
            raise RuntimeError(seeded.stderr)
        append(root / 'fixtures.jsonl', row)
        memory.append('操作者放入库存原件。', 'fixture_staged', run=run, details=row)
        rows.append(row)
    return rows


def work(skill, desk, row, message):
    source, dest = row['source'], row['destination']
    t = time.time()
    result = {'started': t}
    try:
        if (desk / dest).exists():
            result['status'] = 'already_present'
            return result
        read = skill.achieve(TextFileGoal(source, None, None))
        if not read['verified']:
            raise ValueError('source read failed')
        result['read_ended'] = time.time()
        packet = request_input_packet(PROMPT, {'工单': message, '本件原文': read['observed_text'],
                                              '本件原文件': source, '本件交付文件': dest}, max_tokens=512)
        result.update(model_ended=time.time(), model_output=packet)
        content = packet.get('content')
        if not isinstance(content, str) or len(content) > 1024:
            raise ValueError('no usable content in transformation packet')
        if (desk / dest).exists():
            result['status'] = 'already_present'
            return result
        write = skill.achieve(TextFileGoal(dest, True, content))
        result.update(status='verified' if write['verified'] else 'write_failed',
                      selected_change=write['selected_change'])
    except Exception as exc:
        result.update(status='technical_error', error=str(exc)[:300])
    finally:
        result['ended'] = time.time()
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('phase', choices=PHASES)
    args = parser.parse_args()
    root, phase = args.directory, args.phase
    baseline = json.loads((root / 'baseline.json').read_text(encoding='utf-8'))
    run = baseline['run']
    db = PsycheDatabase(str(RESIDENT / 'db/psyche_history.db'))
    try:
        memory = ExperimentRecord(db)
        # Guard against inadvertently resubmitting a batch or replacing evidence.
        with (root / (phase + '.started')).open('x', encoding='utf-8') as mark:
            mark.write(str(time.time()))
        rows = stage(root, phase, memory, run)
        count, gap, deadline, instruction = PHASES[phase]
        names = f"《{rows[0]['source']}》" if count == 1 else (
            f"从《{rows[0]['source']}》到《{rows[-1]['source']}》的 {count} 份文件")
        message = instruction + '文本工位里' + names + '。' + RULE + '结果另存，把文件名开头的“原件”改为“交付”。'
        sent = time.time()
        session = dict(phase=phase, request_id=str(uuid4()), sent_at=sent, text=message,
                       count=count, operator_gap_seconds=gap, deadline_seconds=deadline)
        append(root / 'sessions.jsonl', session)
        memory.append(message, 'batch_order', run=run, details=session)
        if phase not in ('desk_single','managed_single'):
            request = Request('http://127.0.0.1:8776/api/input',
                              data=json.dumps(dict(text=message,request_id=session['request_id'])).encode(),
                              headers={'Content-Type':'application/json'})
            with urlopen(request, timeout=10) as res:
                memory.append('同一批要求送入会话。', 'batch_mail_receipt', run=run, details=json.load(res))
        for index, row in enumerate(rows):
            if (root / 'pause-dispatch').exists():
                memory.append('操作者暂停派工。', 'dispatch_paused', run=run)
                break
            if index and gap:
                time.sleep(gap)
            job = memory.append('文件工位收到当前原件。', 'desk_dispatch', run=run,
                                details={'worksheet':row['worksheet'], 'source_id':session['request_id']})
            desk = RESIDENT / 'workspace/text-file-desk'
            skill = TextFileSkill(db, desk, runner=RecordedRunner(memory, job))
            result = {**work(skill, desk, row, message), 'phase': phase, 'worksheet':row['worksheet'],
                      'request_id':session['request_id'], 'job':job}
            append(root / 'desk.jsonl', result)
            memory.append('文件工位回执。', 'desk_observation', run=run, details=result)
            print(row['worksheet'], result['status'], round(result['ended']-result['started'],2), flush=True)
    finally:
        db.close()


if __name__ == '__main__':
    main()
