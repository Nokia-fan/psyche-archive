"""Appraise lived waiting and observe explicit contact deadlines."""
import math
from datetime import datetime

from psyche.attention_time import record_time


def local_time(timestamp):
    current = datetime.fromtimestamp(timestamp).astimezone()
    periods = ((5, '凌晨'), (9, '早上'), (12, '上午'), (14, '中午'), (18, '下午'), (24, '晚上'))
    period = next(name for end, name in periods if current.hour < end)
    weekday = '一二三四五六日'[current.weekday()]
    return f'本机现在是{current.year}年{current.month}月{current.day}日，星期{weekday}，{period}{current:%H:%M}。'


def begin(clock, source, peer, now, kind, interval=None):
    rhythm = clock.get('reply_rhythm', {})
    usual = rhythm.get('seconds') if peer == rhythm.get('peer') and rhythm.get('samples', 0) >= 2 else None
    horizon = (usual or 300.) if kind in ('question', 'inquiry') else 180.
    clock['wait'] = dict(source=source, peer=peer, started=now, kind=kind,
                         interval=interval, horizon=interval or horizon, phase='anticipating', observed=now)
    record_time(clock['wait'], 'started', now)


def appraisal(wait, now):
    anchor = max(wait['observed'], now)
    elapsed = max(0., anchor - wait['started'])
    # An invitation has a loose horizon; an explicit interval gives a firmer expectation.
    horizon = wait['horizon']
    grace = max(10., min(900., horizon / 2))
    deadline = wait['started'] + horizon
    overdue = elapsed > horizon
    overdue_at = wait.get('overdue_observed_at', deadline)
    if 'overdue_observed_at' not in wait and 'overdue_cycle' in wait:
        # Old waits logged the actual observation time separately.
        overdue_at = max(deadline, wait['observed'])
    late_for = max(0., anchor - overdue_at) if overdue else 0.
    late = late_for / grace
    weight = {'question': .45, 'inquiry': .68, 'expected_contact': .85}[wait['kind']]
    tension = weight * -math.expm1(-late) * math.exp(-max(0., late - 4) / 6)
    glance = wait.get('attention', {}).get('last_glance')
    if glance and late > 0:
        tension += .3 * tension * (1 - tension) * glance['lateness'] * math.exp(-max(0., anchor-glance['at']) / grace)
    if not overdue:
        phase = 'anticipating'
    elif late > 4 and tension < .08:
        phase = 'set_aside'
    elif late > 4:
        phase = 'settling'
    elif tension >= .5:
        phase = 'anxious'
    else:
        phase = 'uneasy'
    # Readiness can rise before the expected return, with no conscious clock check.
    # It is a simulated activation signal, not a physical symptom measurement.
    proximity = min(1., elapsed / horizon) * math.exp(-late / 4)
    activation = min(1., .32 * weight * proximity + .8 * tension)
    return dict(phase=phase, elapsed=elapsed, tension=round(tension, 4), activation=round(activation, 4))


def advance(state, now):
    wait = state.get('dialogue_time', {}).get('wait')
    if not wait:
        return None
    deadline = wait['started'] + wait['horizon']
    overdue = (wait['interval'] is not None and 'overdue_observed_at' not in wait
               and max(now, wait['observed']) > deadline)
    if overdue:
        # The deadline can pass while the host is suspended. Register the
        # first actual observation before increasing felt lateness.
        wait['overdue_observed_at'] = max(deadline, wait['observed']) if 'overdue_cycle' in wait else max(now, wait['observed'])
    view = appraisal(wait, now)
    changed = view['phase'] != wait['phase']
    if not (changed or overdue):
        return None
    wait.update(phase=view['phase'], observed=max(now, wait['observed']))
    return dict(source=wait['source'], **view, **({'anchor_only': True} if not changed else {}))


def receive(state, source, peer, received, cue, interval):
    clock = state.setdefault('dialogue_time', {})
    wait = clock.get('wait')
    if wait and wait['peer'] == peer and received >= wait['started']:
        view = appraisal(wait, received)
        outcome = {'cancel': 'cancelled', 'expected_contact': 'rescheduled'}.get(cue, 'contact')
        clock['last_wait'] = {**wait, **view, 'ended': received, 'receipt': source, 'outcome': outcome}
        record_time(clock['last_wait'], 'ended', received)
        if wait['kind'] in ('question', 'inquiry') and outcome == 'contact':
            rhythm = clock.get('reply_rhythm', {})
            samples = rhythm.get('samples', 0) if rhythm.get('peer') == peer else 0
            sample = min(3600., max(30., view['elapsed']))
            seconds = .7 * rhythm['seconds'] + .3 * sample if samples else sample
            clock['reply_rhythm'] = dict(peer=peer, samples=samples + 1, seconds=seconds, receipt=source)
        del clock['wait']
    if cue == 'expected_contact' and (not clock.get('wait') or clock['wait']['peer'] == peer):
        begin(clock, source, peer, received, cue, interval)
    clock['last_contact'] = dict(source=source, peer=peer, received=received)
    record_time(clock['last_contact'], 'received', received)


def awaiting(state):
    wait = state.get('dialogue_time', {}).get('wait')
    return bool(wait and wait['phase'] != 'set_aside')


def duration(seconds):
    if seconds < 60:
        return f'{int(seconds)} 秒'
    if seconds < 3600:
        return f'{int(seconds // 60)} 分钟'
    if seconds < 86400:
        return f'{int(seconds // 3600)} 小时'
    return f'{int(seconds // 86400)} 天'


def observation(state, now, *, recall=False):
    clock = state.get('dialogue_time', {})
    wait = clock.get('wait')
    if wait:
        view = appraisal(wait, now)
        phrase = {'anticipating': '心里还有些期待', 'uneasy': '开始有些挂念',
                  'anxious': '等得有些着急', 'settling': '先前的挂念正在淡下来',
                  'set_aside': '已经把注意力移到别处了'}[view['phase']]
        text = '距离我开始等下一次联系，已经过了约' + duration(view['elapsed']) + '，' + phrase + '。'
        return text, [wait['source']], view
    last = clock.get('last_wait')
    if not last or (not recall and now - last['ended'] >= 600):
        return None
    view = {key: last[key] for key in ('elapsed', 'phase', 'outcome')}
    view['elapsed'] = max(0., last['ended'] - last['started'])
    relief = last['tension'] if last['outcome'] == 'contact' else 0.
    view['relief'] = round(relief * math.exp(-max(0., now - last['ended']) / 120), 4)
    phrase = {'cancelled': '后来这次等待取消了', 'rescheduled': '后来约定的时间变了',
              'contact': '后来收到了你的消息'}[last['outcome']]
    if last['phase'] == 'set_aside':
        text = '从开始等到' + phrase.removeprefix('后来') + '，相隔约' + duration(view['elapsed']) + '。'
        text += '这期间我已经把注意力移到别处了。'
    else:
        text = '上次我等了约' + duration(view['elapsed']) + '，' + phrase + '。'
    if last['outcome'] == 'contact' and view['relief'] >= .15:
        text += '现在松了口气。'
    account = state.get('return_account', {})
    if recall and account.get('source') == last['receipt'] and account.get('wait_source') == last['source']:
        text += '你回来时说过「'+account['quotes'][0].rstrip('。')+'」。'
        view['reported_on_return'] = account['quotes'][0]
    return text, [last['source'], last['receipt']], view
