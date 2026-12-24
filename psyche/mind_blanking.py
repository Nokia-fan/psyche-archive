"""Brief interruptions of reportable thought in the resident subject."""
from psyche.attention_time import elapsed, record_time, remaining, schedule
from psyche.grounded_reasoning import ident


def note_work(book,event,now):
    # Topic changes distinguish, for instance, a new reading from another
    # exercise in the same subject. Scheduler polls never increase exposure.
    topic=event.get('world') or event.get('topic') or event.get('domain') or event['kind']
    history=book.setdefault('attention_history',[])
    entry = dict(activity=event['kind'], topic=topic)
    record_time(entry, 'at', now)
    history.append(entry)
    del history[:-10]


def opportunity(session,state,persistence,now, *, responsive=False):
    book=state.get('private_study',{})
    if not responsive and book.get('next_at', 0.) > now:
        return None
    clock=state.get('dialogue_time',{})
    wait=clock.get('wait')
    if wait and wait['phase']!='set_aside':
        return None
    last_episode=state.get('mind_blanking',{}).get('last',{})
    contact = clock.get('last_contact', {})
    oldest = min(1800., elapsed(contact, 'received', now) if contact else 1800.,
                 elapsed(last_episode, 'ended', now) if last_episode else 1800.)
    history = [(e, age) for e in book.get('attention_history', ())
               if 0 <= (age := elapsed(e, 'at', now)) < oldest]
    if len(history)<5 or history[-1][1]>300:
        return None
    exposure=history[0][1]-history[-1][1]
    variety=len({(e['activity'],e['topic']) for e, _ in history})
    repetition=1-variety/len(history)
    probability=repetition*min(1.,exposure/1200.)*(.65-.48*persistence)
    # One reproducible draw per completed task, independent of polling rate.
    draw=ident([session,'blank',history[-1][0]['at']])
    if int(draw[:8],16)/2**32>=probability:
        return None
    duration=round(10+28*repetition*(1-.45*persistence)+10*int(draw[8:12],16)/65536)
    episode = dict(id='blank_'+draw,persistence=persistence,recent_tasks=len(history),
                   distinct_activities=variety,exposure_seconds=exposure,text='暂时没有可报告的念头。')
    record_time(episode, 'started', now)
    if not responsive:
        schedule(episode, 'until', now, duration)
    return episode


def finish(kernel,session,state,at,reason,source=None,connection=None):
    attention=state.get('mind_blanking',{})
    episode=attention.get('active')
    if not episode or at<episode['started']:
        return None
    bounded = 'until' in episode
    finished = bounded and remaining(episode, 'until', at) <= 0
    ended = min(at, episode['until']) if bounded else at
    detail=dict(id=episode['id'],started=episode['started'],observed_at=at,reason='elapsed' if finished else reason)
    if 'started_cycle' in episode:
        detail['started_cycle'] = episode['started_cycle']
    record_time(detail, 'ended', ended)
    if source and detail['reason']=='contact':
        detail['source']=source
    del attention['active']
    attention['last']=detail
    kernel.save(session,state,'mind_blank_ended',detail,connection=connection)
    return detail
