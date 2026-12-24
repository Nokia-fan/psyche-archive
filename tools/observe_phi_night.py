"""Collect bounded local evidence from one resident session without stepping it."""
import argparse
from collections import Counter
from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import time


GAME_OFFERS = {'study_investigation', 'study_game_openings', 'study_game_probe'}


def game_option(row):
    offer = row.get('offer', {})
    level = offer.get('game_index', offer.get('game_probe', {}).get('index'))
    if row['kind'] in GAME_OFFERS and isinstance(level, int):
        return dict(kind=row['kind'], level=level, score=row['score'])
    return None


def snapshot(db, session, marker, begin, end, output):
    # Read only committed rows after the marker. A retry or a process restart
    # reconstructs the same windows without writing any state to the resident.
    now = min(time.time(), end)
    seen, native, resolved = {}, {}, {}
    reviews, creations, inquiry_events = [], {}, []
    plans, game_tests, resolutions = {}, [], {}
    game_menus, game_execution_levels = {}, {}
    reading_tickets, reading_executions, recall_trials = {}, {}, {}
    first_read_sources, attempted_units, recent_reread = set(), set(), {}
    shortlists = {}
    touch_tickets, touch_readings, settled_touch = {}, {}, {}
    touch_visible = Counter()
    touch_offered = Counter()
    gaps, last_event_at = [], begin
    windows = {}
    with closing(sqlite3.connect(db.resolve().as_uri() + '?mode=ro', uri=True, timeout=5)) as c:
        c.execute('BEGIN')
        actual_session, pid, beat = c.execute('SELECT session,pid,heartbeat FROM conversation_service WHERE id=1').fetchone()
        if actual_session != session:
            raise RuntimeError('观察会话与正式宿主不符')
        for rid, stamp, kind, raw in c.execute("""SELECT rowid,created_at,kind,detail_json
            FROM kernel_transitions NOT INDEXED WHERE rowid>? AND session_id=? AND created_at>=? AND created_at<?
            AND kind IN ('subject_behavior_selected','private_study_advanced','subject_activity_resolved')
            ORDER BY rowid""", (marker, session, begin, now)):
            d = json.loads(raw)
            if stamp - last_event_at > 180:
                gaps.append(dict(start=last_event_at, end=stamp, next_row=rid))
            last_event_at = max(last_event_at, stamp)
            if kind == 'subject_behavior_selected':
                if d.get('contact_opportunity'):
                    touch_offered[d['choice']['kind']] += 1
                if any(row['kind'] == 'study_virtual_touch' for row in d['alternatives']):
                    touch_visible[d['choice']['kind']] += 1
            action = d.get('shared_action_id') if kind == 'private_study_advanced' else d.get('action_id')
            if not action:
                continue
            if kind == 'subject_behavior_selected':
                seen[action] = (rid, d['choice']['kind'])
                if d['choice']['kind'] == 'study_virtual_touch':
                    offer = d['choice']['offer']
                    contact = d.get('contact_opportunity', {})
                    rivals = {kind: score for kind, score in contact.get('best_scores', {}).items()
                              if kind != 'study_virtual_touch'}
                    rival = max(rivals, key=rivals.get) if rivals else None
                    margin = d['choice']['score'] - rivals[rival] if rival else None
                    touch_tickets[action] = dict(site=offer['targets'][1], tile=offer['tile'],
                        point=offer['point'], offer=offer['station_offer'], reading=offer['source_id'],
                        comparison=dict(at=stamp, available=contact.get('site_count'), strongest_other=rival,
                                        other_margin=margin, equal_winners=d.get('equal_score_count')))
                if d['choice'].get('provider') == 'study':
                    shortlists[action] = {row['kind'] for row in d['alternatives']}
                if selected_game := game_option(d['choice']):
                    game_menus[action] = dict(choice=selected_game, visible=[
                        option for row in d['alternatives'] if (option := game_option(row))])
                if 'reading_opportunities' in d:
                    reading_tickets[action] = d['reading_opportunities']
                if plan := d['choice'].get('offer', {}).get('game_probe'):
                    plans[action] = plan
                if d['choice']['kind'] == 'review_work' and d.get('result', {}).get('work_receipt'):
                    reviews.append((rid, stamp, d['result']['work_receipt'], action))
            elif kind == 'private_study_advanced':
                if (level := d.get('shared_result', {}).get('game_index')) is not None:
                    game_execution_levels[action] = level
                if d['kind'] == 'study_reading' and d.get('previously_read') is False:
                    first_read_sources.add(d.get('source'))
                elif d['kind'] == 'study_reading' and d.get('previously_read') is True:
                    recent_reread[d.get('source')] = stamp
                native[action] = (rid, stamp, d['kind'], d.get('card'), d.get('source'),
                                  d.get('recall_access'), d['operation_trace']['result'].get('status'),
                                  d.get('activity_context'))
                if d['kind'] == 'compose_phrase':
                    creations[d.get('shared_action_id')] = (d.get('source'), rid)
                reading_choice = d.get('voluntary_choice') or {}
                if reading_choice.get('comparison_origin') == 'shared_selection':
                    reading_executions[action] = reading_choice
                if d['kind'] == 'test_reading':
                    unit = (d.get('source'), d.get('prompt'))
                    anchor = d.get('interval_anchor', 'unknown')
                    interval = d.get('retention_interval')
                    if anchor in ('prior_trial','legacy_unresolved') and unit not in attempted_units and unit[0] in first_read_sources:
                        if unit[0] in recent_reread:
                            anchor, interval = 'rereading', max(0., stamp - recent_reread[unit[0]])
                        else:
                            anchor = 'initial_reading'
                    attempted_units.add(unit)
                    recall_trials[action] = dict(anchor=anchor, recorded_anchor=d.get('interval_anchor'),
                        correct=d['correct'], interval=interval, card=d.get('card'), row=rid)
                if hypothesis := d.get('hypothesis'):
                    inquiry_events.append(dict(row=rid, action=action, hypothesis=hypothesis['id'],
                        lane=hypothesis['lane'], question=hypothesis['question'], status=hypothesis['status'],
                        route=hypothesis.get('test', {}).get('route'), checked=len(hypothesis.get('checked', []))))
                measured = d['operation_trace']['result']
                if d['kind'] == 'sample_virtual_surface':
                    touch_readings[action] = dict(reading=measured, inputs=d['operation_trace']['inputs'])
                if d['kind'] == 'check_game_prediction' and action in plans:
                    plan = plans[action]
                    # Independent validation: mark positions that can move to each losing position.
                    n = plan['position']
                    winning = [False] * (n + 1)
                    for pos in range(n):
                        if not winning[pos]:
                            for m in plan['moves']:
                                if pos + m <= n:
                                    winning[pos + m] = True
                    game_tests.append(dict(action=action, native=rid, position=n, moves=plan['moves'],
                        disagreement=len({p['wins'] for p in plan['predictions']}) > 1,
                        matches_legal_game=winning[n] == measured['winning'],
                        exclusions_correct=set(measured['contradicted_at_position']) ==
                            {p['source'] for p in plan['predictions'] if p['wins'] != winning[n]}))
                for key in ('earlier_test','followup_test'):
                    if confirm := measured.get(key):
                        resolutions[confirm['source']] = dict(row=rid, agrees=confirm['agrees'], action=action)
            elif d.get('status') == 'observed':
                resolved[action] = (rid, d['kind'], d.get('outcome', {}).get('work_id'))
                if d['kind'] == 'study_virtual_touch':
                    settled_touch[action] = (d.get('outcome', {}), d.get('semantic_status'))
        mail = [t for t, in c.execute('SELECT received FROM conversation_mail WHERE received>=? AND received<?',
                                      (begin, now))]
    def window(stamp):
        label = datetime.fromtimestamp(int(stamp // 1800) * 1800).isoformat(timespec='minutes')
        return windows.setdefault(label, dict(completed=Counter(), recall=Counter(), mail=0, examples={}))
    for t in mail:
        window(t)['mail'] += 1
    competition, game_transitions = {}, Counter()
    game_methods = {'solve_game','check_game_prediction','compare_game_openings'}
    previous_game = None
    for action, (rid, at, kind, card, source, access, status, context) in native.items():
        if action not in seen or action not in resolved or seen[action][1] != resolved[action][1]:
            continue
        w = window(at)
        w['completed'][kind] += 1
        if action in shortlists:
            group = competition.setdefault(kind, Counter())
            group['completed'] += 1
            group.update(shortlists[action])
            if shortlists[action] & {'study_investigation','study_game_openings','study_game_probe'}:
                group['any_game'] += 1
        if kind in game_methods and context:
            if previous_game:
                old_method, old_context = previous_game
                relation = ('同关' if old_context==context else '换关') + ('同法' if old_method==kind else '换法')
                game_transitions[relation] += 1
            previous_game = (kind, context)
        else:
            previous_game = None
        if access:
            w['recall'][access['reason']] += 1
        w['examples'].setdefault(kind, dict(action=action, selected=seen[action][0], native=rid,
            resolved=resolved[action][0], card=card, source=source, context=context, status=status))
    own_works = {row[2]: a for a, row in resolved.items() if row[2] and a in creations and a in seen}
    matched_reviews = [dict(review=rid, at=at, action=action, work='work:'+receipt,
                       created=creations[own_works['work:'+receipt]][1]) for rid, at, receipt, action in reviews
                       if 'work:'+receipt in own_works]
    game_tests = [item for item in game_tests if item['action'] in resolved]
    for item in game_tests:
        action = item['action']
        resolution = resolutions.get(action)
        complete = resolution and resolution['action'] in seen and resolution['action'] in resolved
        item.update(selected=seen[action][0], resolved=resolved[action][0],
                    full_solution=resolution if complete else None)
    reading_counts, opportunities = {}, []
    for action, choice in reading_executions.items():
        options = choice['options']
        if action not in resolved or options != reading_tickets.get(action) or len(options) < 2:
            continue
        opportunities.append(dict(selected=seen[action][0], native=native[action][0], resolved=resolved[action][0],
                                  card=choice['selected'], count=len(options)))
        for option in options:
            count = reading_counts.setdefault(option['card'], dict(offered=0, positive_investment=0, chosen=0,
                                                                    chosen_rereading=0, chosen_low=0))
            count['offered'] += 1
            ordinary = option.get('positive_investment', True)
            count['positive_investment'] += int(ordinary)
            if option['card'] == choice['selected']:
                count['chosen'] += 1
                count['chosen_rereading'] += int(option['revisit'])
                count['chosen_low'] += int(not ordinary)
    if now - last_event_at > 180:
        gaps.append(dict(start=last_event_at, end=now, next_row=None))
    touch_checks = []
    # Independently specified raised points on the two fixed software fixtures.
    raised = {'virtual_touch:v1:tile-a': {1, 3, 5}, 'virtual_touch:v1:tile-b': {2, 3, 4}}
    for action, ticket in touch_tickets.items():
        if action not in settled_touch or action not in touch_readings:
            continue
        row = touch_readings[action]
        value = row['reading']
        outcome, semantic_status = settled_touch[action]
        point, tile = ticket['point'], ticket['tile']
        inputs = {item['kind']: item for item in row['inputs']}
        valid = (seen[action][0] < native[action][0] < resolved[action][0] and tile in raised
                 and 1 <= point <= 6 and value['tile'] == tile and value['site'] == ticket['site']
                 and value['site'] == f'{tile}:point-{point}' and value['channel'] == 'software_contact'
                 and value['station'] == inputs['virtual_fixture']['id'] == 'virtual_touch:v1'
                 and value['level'] == ('virtual_touch:raised' if point in raised[tile] else 'virtual_touch:flat')
                 and (value['row'], value['column']) == ((point-1)%3+1, (point-1)//3+1)
                 and inputs['virtual_fixture']['offer_id'] == ticket['offer']
                 and inputs['selected_site']['id'] == value['site']
                 and inputs['reading_context']['source_id'] == ticket['reading']
                 and outcome.get('source_id') == action and outcome.get('effect') == 'observed'
                 and outcome.get('contact_reading') == value)
        touch_checks.append(dict(action=action, selected=seen[action][0], native=native[action][0],
            resolved=resolved[action][0], site=value['site'], level=value['level'], verified=valid,
            absorbed=semantic_status == 'absorbed', comparison=ticket['comparison']))
    route_choices = []
    for action, menu in game_menus.items():
        chosen = menu['choice']
        if (action not in native or action not in resolved or resolved[action][1] != chosen['kind']
                or game_execution_levels.get(action) != chosen['level']):
            continue
        peers = [r for r in menu['visible'] if r['kind'] != chosen['kind']]
        route_choices.append(dict(action=action, selected=seen[action][0], native=native[action][0],
            resolved=resolved[action][0], **menu, other_method_same_level=any(r['level']==chosen['level'] for r in peers),
            other_method_other_level=any(r['level']!=chosen['level'] for r in peers)))
    result = dict(session=session, start=begin, as_of=now, end=end, pid=pid, heartbeat=beat,
                  received=len(mail), total_native=len(native), paired=sum(sum(w['completed'].values()) for w in windows.values()),
                  windows=windows, reviews=len(reviews), linked_review_count=len(matched_reviews),
                  gaps=gaps, reading_choices=opportunities, reading_counts=reading_counts,
                  competing_actions=competition, adjacent_game_methods=game_transitions, game_route_choices=route_choices,
                  virtual_touch=touch_checks, touch_shortlist=touch_visible, touch_offered=touch_offered,
                  recall_trials=[trial for action, trial in recall_trials.items() if action in seen and action in resolved],
                  review_examples=matched_reviews[:8], inquiry_events=inquiry_events, game_tests=game_tests)
    tmp = output.with_suffix('.tmp')
    tmp.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf8')
    tmp.replace(output)
    return result


def write_summary(path, data):
    as_of = datetime.fromtimestamp(data['as_of']).strftime('%Y-%m-%d %H:%M:%S')
    labels = {
        'study_reading': '阅读', 'test_reading': '复习', 'compose_phrase': '作曲',
        'solve_game': '求解游戏', 'compare_game_openings': '比较首步',
        'check_game_prediction': '检验预测', 'private_why_hypothesis': '形成猜想',
        'private_why_revision': '修订猜想', 'compare_readings': '比较材料', 'sample_virtual_surface': '采样软件触面',
    }
    def describe(counts):
        return '、'.join(f'{labels.get(k, k)} {v}' for k, v in counts.items()) or '无'
    text = ['# Φ 正式运行分时记录', '', f'北京时间截至 {as_of}。仅统计同一会话的已提交回执。',
            '', '| 半小时起点 | 收件 | 选择、执行和结算均可对齐的活动 | 复习提取结果 |',
            '| --- | ---: | --- | --- |']
    for label, row in sorted(data['windows'].items()):
        text.append(f"| {label.replace('T', ' ')} | {row['mail']} | {describe(row['completed'])} | {describe(row['recall'])} |")
    text.extend(['', f"共对齐 {data['paired']} 笔原生学习活动。另有 {data['linked_review_count']} 笔回看"
                 '可追溯到窗口内本主体完成的作品。收件数帮助识别受提示的时段。'
                 '本表不把一次选择当作一项已形成的爱好。', ''])
    tests = data['game_tests']
    if tests:
        valid = sum(t['disagreement'] and t['matches_legal_game'] and t['exclusions_correct'] for t in tests)
        followed = sum(bool(t['full_solution'] and t['full_solution']['agrees']) for t in tests)
        text.append(f'游戏累计完成 {len(tests)} 次事前预测检查，其中 {valid} 次通过独立合法落子复算；'
                    f'{followed} 次另有随后完整求解的相符回执。')
    if data['recall_trials']:
        text.extend(['', '按实际间隔起点统计原文提取。'])
        names = {'unknown': '旧记录未区分', 'legacy_unresolved':'旧计时起点不明','initial_reading':'首次读后首次自测',
                 'rereading': '期间重读', 'prior_trial': '上次自测后无已记录重读'}
        for anchor in sorted({item['anchor'] for item in data['recall_trials']}):
            trials = [item for item in data['recall_trials'] if item['anchor'] == anchor]
            text.append(f"- {names.get(anchor, anchor)}，{sum(t['correct'] for t in trials)}/{len(trials)} 题正确。")
    if data['reading_choices']:
        text.extend(['', f"有 {len(data['reading_choices'])} 次主动选书同时保存了所选材料、其他真正可选材料及执行回执。",
                     '下面的分母限于已经决定读书且至少有两份材料可选的回合。', '',
                     '| 材料 | 可读次数 | 其中基础动机为正 | 选中 | 其中重读 | 低基础动机仍选中 |',
                     '| --- | ---: | ---: | ---: | ---: | ---: |'])
        for card, counts in sorted(data['reading_counts'].items(), key=lambda item: (-item[1]['chosen'], item[0])):
            text.append(f"| {card} | {counts['offered']} | {counts['positive_investment']} | "
                        f"{counts['chosen']} | {counts['chosen_rereading']} | {counts['chosen_low']} |")
    if data['competing_actions']:
        text.extend(['', '以下只计实际完成的主动活动。数字表示在当轮保存的前八个候选中，'
                     '有多少次能直接看见所列替代项。未进入前八的候选仍可能可用。','',
                     '| 选择 | 完成 | 阅读可见 | 作曲可见 | 至少一项游戏可见 | 触面可见 |',
                     '| --- | ---: | ---: | ---: | ---: | ---: |'])
        for kind in ('study_reading','compose_phrase','check_game_prediction','solve_game','compare_game_openings','sample_virtual_surface'):
            row = data['competing_actions'].get(kind)
            if row:
                text.append(f"| {labels.get(kind,kind)} | {row['completed']} | {row.get('study_reading',0)} | "
                            f"{row.get('study_composition',0)} | {row.get('any_game',0)} | {row.get('study_virtual_touch',0)} |")
    if data['touch_offered']:
        probes = data['virtual_touch']
        text.extend(['', f"有 {sum(data['touch_offered'].values())} 份已保存的行动比较包含软件触面，"
                     f"其中 {sum(data['touch_shortlist'].values())} 轮进入前八。"
                     f"自主采样 {len(probes)} 笔，涉及 {len({p['site'] for p in probes})} 个不同位置。"
                     f"其中 {sum(p['verified'] for p in probes)} 笔的行动、位置、高度、书卡来源与结算回执相符。"
                     f"可用触面时留存的选择分布为 {describe(data['touch_offered'])}。相同等候状态会合并记录。"])
    if data['adjacent_game_methods']:
        text.extend(['', '相邻两笔已核对的原生学习活动都是游戏时，'+describe(data['adjacent_game_methods'])+
                     '。两笔之间可能另有等待或回想。可用路线也受当前关卡进度限制。'])
    if choices := data.get('game_route_choices'):
        text.extend(['', f"有 {len(choices)} 次游戏选择可以核对所选方法、关卡和执行回执。"
                     f"在同一轮保存的前八名里，{sum(r['other_method_same_level'] for r in choices)} 次还出现过同关的另一种方法，"
                     f"{sum(r['other_method_other_level'] for r in choices)} 次出现过另一关的其他方法。这两类可重叠。"
                     "当前机制先完成一关才开放这关的首步比较，不能据完成顺序推断对整条路线的偏爱。"])
    if data['gaps']:
        text.extend(['', '以下时段相邻行为记录超过三分钟，期间的活动状态需要其他证据。', ''])
        for gap in data['gaps']:
            bounds = [datetime.fromtimestamp(gap[key]).strftime('%H:%M:%S') for key in ('start', 'end')]
            text.append(f"- {bounds[0]} 至 {bounds[1]}。")
    tmp = path.with_suffix('.tmp')
    tmp.write_text('\n'.join(text), encoding='utf8')
    tmp.replace(path)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--db', type=Path, required=True)
    p.add_argument('--session', required=True)
    p.add_argument('--marker', type=int, required=True)
    p.add_argument('--begin', type=float, required=True)
    p.add_argument('--end', type=float, required=True)
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--summary', type=Path)
    args = p.parse_args()
    if args.end <= args.begin:
        p.error('end must follow begin')
    args.out.parent.mkdir(parents=True, exist_ok=True)
    while True:
        final = time.time() >= args.end
        try:
            result = snapshot(args.db, args.session, args.marker, args.begin, args.end, args.out)
            if args.summary:
                write_summary(args.summary, result)
        except sqlite3.OperationalError as exc:
            if 'locked' not in str(exc).lower() or final:
                raise
        if final:
            break
        time.sleep(min(900., max(0., args.end - time.time())))
