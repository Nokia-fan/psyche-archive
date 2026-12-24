"""Audit one archived simulated day, including silent reasoning-cycle returns."""
import argparse
from collections import Counter
from contextlib import ExitStack
import json
from pathlib import Path
import time
from unittest.mock import patch

from psyche.conversation_runtime import ConversationRuntime
from psyche.kernel_native_dialogue import NativeDialogue
from psyche.kernel_reasoning_cycle import ReasoningCycle
from tools.probe_memory_over_time import observe


def category(action):
    name = action['action']
    if name == 'quiet_memory_shifted':
        return 'content' if action.get('focus') else 'memory_availability'
    if name == 'waiting_attention_shifted':
        return 'waiting' if action['kind'] in ('body_notice','clock_glance','count_seconds') else 'content'
    if name in ('waiting_affect_changed','wait_perspective_reflected'):
        return 'waiting'
    if name == 'consider_accessible_evidence':
        return 'scheduled_reasoning'
    return 'content'


def silent_time(active, seconds):
    # Credit the first N seconds after each activity before counting silence.
    # Clip each gap separately so closely spaced events cannot double count.
    edges = [0,*(f['at'] for f in active),seconds]
    intervals = [end-start for start,end in zip(edges,edges[1:])]
    return {str(minutes):sum(max(0,gap-60*minutes) for gap in intervals) for minutes in (1,5,15)}


def main(previous, folder, *, compare=False):
    reference = json.loads(previous.read_text(encoding='utf8'))
    start = reference['start']
    seconds = reference['hours'] * 3600
    frames = []
    original_tick = ConversationRuntime.tick

    def tick(runtime):
        frames.append(dict(at=int(time.time()-start),activities=[]))
        return original_tick(runtime)

    def record(fn):
        def wrapped(*args, **kwargs):
            result = fn(*args, **kwargs)
            if result and frames and result.get('action') not in ('mind_blank_started','mind_blank_ended'):
                entry = dict(category=category(result),action=result['action'])
                if result.get('kind'):
                    entry['kind'] = result['kind']
                if result.get('phase'):
                    entry['phase'] = result['phase']
                focus = result.get('focus') or {}
                if focus.get('private_review'):
                    entry['private_review'] = focus['private_review']['status']
                frames[-1]['activities'].append(entry)
            return result
        return wrapped

    with ExitStack() as stack:
        stack.enter_context(patch.object(ConversationRuntime,'tick',tick))
        stack.enter_context(patch.object(NativeDialogue,'step',record(NativeDialogue.step)))
        stack.enter_context(patch.object(ReasoningCycle,'step',record(ReasoningCycle.step)))
        observe(Path(reference['source']),folder,start,reference['hours'])
    replay = json.loads((folder/f"{reference['hours']}h.json").read_text(encoding='utf8'))
    matches = all(new['transitions']==old['transitions'] and new['focus']==old['focus']
                  and [(m['elapsed'],m['text']) for m in new['messages']]==[(m['elapsed'],m['text']) for m in old['messages']]
                  for new,old in zip(replay['profile'],reference['profile'],strict=True))
    if not compare:
        assert matches
    active = [f for f in frames if f['activities']]
    order = ('content','scheduled_reasoning','waiting','memory_availability')

    def coverage(width):
        groups = [set() for _ in range(seconds//width)]
        for f in active:
            groups[f['at']//width].update(a['category'] for a in f['activities'])
        labels = [next((k for k in order if k in group),'empty') for group in groups]
        return dict(groups=len(groups),counts=dict(Counter(labels)),labels=labels)

    def gaps(categories):
        times = [f['at'] for f in active if any(a['category'] in categories for a in f['activities'])]
        edges = [0,*times,seconds]
        return sorted((dict(start=a,end=b,seconds=b-a) for a,b in zip(edges,edges[1:])),
                      key=lambda g:-g['seconds'])[:5]

    bins = {minutes:coverage(60*minutes) for minutes in (1,5,15,60)}
    minute_labels = bins[1]['labels']
    hourly = [dict(hour=i+1,counts=dict(Counter(minute_labels[i*60:(i+1)*60]))) for i in range(reference['hours'])]
    timeline = dict(reference=str(previous),seconds=seconds,source=reference['source'],clock_start=start,
                    replay_matches_prior_hourly_events=matches,frames=len(frames),empty_frames=len(frames)-len(active),
                    bins={k:{'total':b['groups'],'counts':b['counts']} for k,b in bins.items()},hourly=hourly,
                    longest_gaps=gaps(order),longest_content_gaps=gaps({'content'}),
                    seconds_after_quiet_threshold=silent_time(active,seconds),
                    operations=dict(Counter(a['action'] for f in active for a in f['activities'])),
                    minute_labels=minute_labels,active_frames=active)
    assert sum(bins[1]['counts'].values())==reference['hours']*60
    (folder/'activity-budget.json').write_text(json.dumps(timeline,ensure_ascii=False,indent=2),encoding='utf8')
    print(timeline['bins'],timeline['longest_gaps'][:1],timeline['longest_content_gaps'][:1])


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('previous',type=Path)
    parser.add_argument('folder',type=Path)
    parser.add_argument('--compare',action='store_true',help='allow changed behavior on the identical input snapshot')
    args=parser.parse_args()
    main(args.previous,args.folder,compare=args.compare)
