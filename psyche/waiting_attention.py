"""Private shifts of attention during a real, outstanding conversational wait."""
import re

from psyche.attention_time import record_time
from psyche.dialogue_time import appraisal, duration
from psyche.kernel_native_foundation import active_relation


def _remaining(record, key, now):
    return record.get(key, now) - now


def _schedule(record, key, now, delay):
    record[key] = now + delay
    record.pop(key + '_cycle', None)


def _mentions_number(quote, number):
    if str(number) in re.findall(r'(?<![\d.])\d+(?![\d.])', quote):
        return True
    if not 0 <= number < 100:
        return False
    digits = '零一二三四五六七八九'
    tens, ones = divmod(number, 10)
    label = ((digits[tens] if tens > 1 else '') + '十' + (digits[ones] if ones else '')) if tens else digits[ones]
    return bool(re.search(r'(?<![零一二两三四五六七八九十百千万])' + label + r'(?=岁|秒|分|时|点|次|年|天|个|本|页)', quote))


def _memories(state, wait):
    account = state.get('return_account', {})
    if (account.get('peer') and account['peer'] == wait['peer'] and account['wait_source'] != wait['source']
            and state.get('entities', {}).get(account['person'], {}).get('role') == 'interlocutor'):
        quote = account['quotes'][0]
        yield account['source'], '上次等回复后对方说过的“' + quote.rstrip('。') + '”', [account['person']], quote, 5
    for need in reversed(state.get('needs', [])):
        source, quote = need.get('source_id'), need.get('quote')
        if not source or not quote or source == wait['source'] or need.get('internal') or need['status'] == 'superseded':
            continue
        goal = need.get('learning_goal')
        if goal:
            yield source, '你提过的“' + goal['action'] + '”', goal['topic_ids'], quote, 4
        elif need.get('mode') == 'inquiry' and need['status'] in ('waiting', 'open') and need.get('question'):
            yield source, '还没弄清的问题“' + need['question'] + '”', [need['topic']], quote, 3
        elif (need.get('mode') == 'answer' and not need.get('origin')
              and need.get('expression_frame', {}).get('stance') == 'unknown'):
            yield source, '之前没答上来的“' + quote.strip() + '”', [need['subject']], quote, 2
    for claim in reversed(state.get('assertions', [])):
        if (claim.get('status') == 'active' and claim.get('mode') == 'reported'
                and claim.get('source_kind') == 'external' and claim.get('source_id') and claim.get('quote')):
            yield claim['source_id'], '先前听到的“' + claim['quote'] + '”', [claim['subject']], claim['quote'], 1
    for rel in state.get('relations', []):
        if (rel.get('subject') == state.get('self_id') and rel.get('predicate') == 'interested_in'
                and active_relation(state, rel) and rel.get('source_id')):
            topic = state.get('entities', {}).get(rel['value'], {}).get('name')
            if topic:
                yield rel['source_id'], '自己感兴趣的“' + topic + '”', [rel['value']], topic, 1


def _recall(state, wait, attention, *, number_only=False):
    cue = attention.get('number')
    previous = set(attention.get('topics', ()))
    seen = set(attention.get('seen', ()))
    best = None
    for source, label, topics, quote, priority in _memories(state, wait):
        if source in seen or source == wait['source']:
            continue
        # A shared numeral is a retrieval cue, not evidence that the two events are related.
        numerical = cue is not None and _mentions_number(quote, cue)
        if number_only and not numerical:
            continue
        shared = previous.intersection(topics)
        rank = (numerical, bool(shared), priority)
        if best is None or rank > best[0]:
            best = (rank, source, label, topics)
    if not best:
        return None
    (numerical, shared, _), source, label, topics = best
    refs = [source]
    if numerical:
        text = '刚才看到的数字' + str(cue) + '让我想起' + label + '。'
        basis = 'number_association'
    elif shared:
        text = '顺着刚才的话题，我又想起' + label + '。'
        refs.append(attention['memory_source'])
        basis = 'topic_association'
    else:
        text = '等消息的时候，我想起' + label + '。'
        basis = 'recall'
    attention.update(topics=topics, memory_source=source, number=None)
    attention.setdefault('seen', []).append(source)
    return dict(kind=basis, text=text, refs=refs)


def shift(state, now):
    wait = state.get('dialogue_time', {}).get('wait')
    if not wait or wait['phase'] == 'set_aside':
        return None
    start = wait['started']
    spacing = max(3., min(60., wait['horizon'] / 5))
    attention = wait.get('attention', {})
    counting = (wait['interval'] is not None and wait['interval'] <= 15
                and now - start <= wait['interval'] and not attention.get('count_interrupted'))
    view = appraisal(wait, now)
    next_delay = (_remaining(attention, 'next', now) if 'next' in attention else
                  (1. if counting else min(3., spacing / 2)) - view['elapsed'])
    if next_delay > 0:
        return None
    glance_delay = (_remaining(attention, 'glance_at', now) if 'glance_at' in attention else
                    spacing - view['elapsed'])
    wall_elapsed = max(0., now - start)
    last_activation = attention.get('noticed_activation', 0.)
    if counting:
        event = _recall(state, wait, attention, number_only=True) if attention.get('number') is not None else None
        if event:
            attention['count_interrupted'] = True
        else:
            seconds = int(wall_elapsed)
            event = dict(kind='count_seconds', text='数到了第' + str(seconds) + '秒。', refs=[wait['source']])
            attention['number'] = seconds
            _schedule(attention, 'glance_at', now, spacing)
    elif view['activation'] >= last_activation + .23 and attention.get('focus') != 'body_notice':
        event = dict(kind='body_notice', text='注意力被一阵紧绷感拉了回来。', refs=[wait['source']])
        attention['noticed_activation'] = view['activation']
        _schedule(attention, 'glance_at', now, max(1., min(glance_delay, 2.)))
    elif glance_delay <= 0:
        seconds = int(wall_elapsed)
        event = dict(kind='clock_glance', text='回头看了眼时间，已经过了约' + duration(seconds) + '。',
                     refs=[wait['source']], elapsed=seconds, noticed_tension=view['tension'])
        elapsed = wall_elapsed if wait['interval'] is not None else view['elapsed']
        lateness = min(1., max(0., elapsed - wait['horizon']) / max(10., wait['horizon']))
        attention.update(number=seconds, noticed_activation=view['activation'],
                         last_glance={'lateness':lateness})
        record_time(attention['last_glance'], 'at', now)
        _schedule(attention, 'glance_at', now, spacing / (1 + view['activation']))
    else:
        event = _recall(state, wait, attention)
        if not event:
            return None
    event.update(activation=view['activation'], wait_source=wait['source'])
    record_time(event, 'at', now)
    attention['focus'] = event['kind']
    next_delay = min(3., spacing / 2)
    if event['kind'] == 'count_seconds':
        next_delay = int(wall_elapsed) + 1 - wall_elapsed
    if event['kind'] in ('recall', 'topic_association', 'number_association'):
        if event['kind'] != 'recall' and view['activation'] < .20:
            glance_delay = max(glance_delay, 0.) + min(12., spacing / 2)
            _schedule(attention, 'glance_at', now, glance_delay)
        next_delay = min(glance_delay, max(3., min(18., spacing * .75)))
    # Give a noticeable body cue time to draw attention back to the clock.
    if event['kind'] == 'body_notice':
        next_delay = min(next_delay, _remaining(attention, 'glance_at', now))
    _schedule(attention, 'next', now, next_delay)
    attention.setdefault('history', []).append(event)
    attention['history'] = attention['history'][-12:]
    wait['attention'] = attention
    return event
