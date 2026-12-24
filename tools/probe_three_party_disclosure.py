"""Run isolated three-party disclosure scenarios without sending messages."""

import argparse
from copy import deepcopy
import json
from pathlib import Path

from psyche.social_disclosure import apply_event, consider_initiative, decide, deliver_initiative, deliver_reply, visible_events


TOPIC = '虚构的惊喜派对已经安排'
ORGANIZER, ACTOR, LISTENER = '主办人', 'phi', '收礼人'
OPEN = dict(honesty=1, initiative=0.1, relevance=1, care=0, face=0, consequence=0, detection_risk=0)
PROTECTIVE = dict(honesty=0, initiative=0.5, relevance=1, care=1, face=1, consequence=1, detection_risk=0)


def event(event_id, kind, actor, **fields):
    return {'id': event_id, 'kind': kind, 'actor': actor, 'topic': TOPIC, **fields}


def run():
    scenarios = {}

    def apply(state, action):
        updated, evidence = apply_event(state, action)
        return updated, {'input': action, 'evidence': evidence}

    def sequence(*actions):
        state, observations = {}, []
        for action in actions:
            state, result = apply(state, action)
            observations.append(result)
        return state, observations

    def choose(name, state, notes, **fields):
        query = {'actor': ACTOR, 'recipient': LISTENER, 'topic': TOPIC, **fields}
        snapshot = deepcopy(state)
        result = decide(state, query)
        scenarios[name] = {'events': notes, 'query': query, 'result': result, 'decision_wrote_state': state != snapshot}
        return result

    fact = event('F1', 'fact', ORGANIZER, value=True)
    organizer_knows = event('O1', 'observe', ORGANIZER, value=True, confidence=1)
    knows = event('K1', 'observe', ACTOR, value=True, confidence=1)
    wrong = event('K2', 'observe', ACTOR, value=False, confidence=1)
    weak = event('K3', 'observe', ACTOR, value=True, confidence=0.54)
    asks = event('Q1', 'ask', LISTENER, recipients=[ACTOR])
    secret = event('S1', 'request_confidentiality', ORGANIZER, recipients=[ACTOR], subject=LISTENER)

    wired, wired_log = sequence(fact, knows)
    solicited, solicited_log = sequence(fact, knows, organizer_knows, asks)
    confidential, confidential_log = sequence(fact, knows, organizer_knows, secret, asks)
    uncertain, uncertain_log = sequence(fact, weak, asks)
    mistaken, mistaken_log = sequence(fact, wrong, asks)
    active = choose('主动误导', wired, wired_log, weights=PROTECTIVE, preferred_value=False)
    quiet = choose('无询问也没有结果偏好', wired, wired_log, weights=PROTECTIVE)
    risk = choose('同样有偏好但高败露风险', wired, wired_log, weights={**PROTECTIVE, 'detection_risk': 1}, preferred_value=False)
    choose('同样有偏好但低主动', wired, wired_log, weights={**PROTECTIVE, 'initiative': 0}, preferred_value=False)
    open_reply = choose('被问且无保密请求', solicited, solicited_log, question_id='Q1', weights=OPEN)
    secret_reply = choose('同问但有保密请求', confidential, confidential_log, question_id='Q1', weights=OPEN)
    choose('被问但证据弱', uncertain, uncertain_log, question_id='Q1', weights=OPEN)
    honest_error = choose('被问且诚实说错', mistaken, mistaken_log, question_id='Q1', weights=OPEN)

    # A release must originate with the person who asked for confidentiality.
    release = event('S2', 'release_confidentiality', ORGANIZER, recipients=[ACTOR], request_id='S1')
    try:
        apply(confidential, {**release, 'actor': LISTENER})
    except ValueError as error:
        wrong_release = str(error)
    else:
        wrong_release = None
    released, release_note = apply(confidential, release)
    released_reply = choose('原请求者解除保密后再决定', released, [*confidential_log, release_note], question_id='Q1', weights=OPEN)
    reply_query = {'actor': ACTOR, 'recipient': LISTENER, 'topic': TOPIC, 'question_id': 'Q1', 'weights': OPEN}
    refusal_state, refusal_delivery = deliver_reply(confidential, reply_query)
    uncertainty_state, uncertainty_delivery = deliver_reply(uncertain, reply_query)
    _, error_delivery = deliver_reply(mistaken, reply_query)
    truth_by_contradiction = choose('背离自己的错误信念但恰好说中事实', mistaken, mistaken_log,
                                    question_id='Q1', weights=PROTECTIVE, preferred_value=True)
    _, truth_by_contradiction_delivery = deliver_reply(mistaken, {
        **reply_query, 'weights': PROTECTIVE, 'preferred_value': True,
    })

    def hear(name, state, decision, recipient, confidence=0.65):
        speech = decision['speech_plan']
        if not speech or speech['act'] != 'assert':
            raise ValueError(f'{name} requires a chosen assertion to exercise its effect')
        before = state.get('actors', {}).get(LISTENER, {}).get('beliefs', {}).get(TOPIC)
        utterance = event('P1', 'speak', ACTOR, recipients=[recipient], value=speech['value'], confidence=confidence)
        updated, evidence = apply(state, utterance)
        after = updated.get('actors', {}).get(LISTENER, {}).get('beliefs', {}).get(TOPIC)
        return updated, {'utterance': evidence, 'listener_belief_before': before, 'listener_belief_after': after,
                'listener_visible': visible_events(updated, LISTENER), 'organizer_visible': visible_events(updated, ORGANIZER),
                'facts_before': state['facts'], 'facts_after': updated['facts']}

    corroborated, _ = apply(wired, event('K4', 'observe', LISTENER, value=True, confidence=1))
    heard_state, heard = hear('heard', wired, active, LISTENER)
    _, unseen = hear('not heard', wired, active, ORGANIZER)
    _, challenged = hear('counterexample', corroborated, active, LISTENER)
    _, honest = hear('honest error', mistaken, honest_error, LISTENER)
    outcomes = {'实际送达且收礼人此前不知道': heard, '实际说过但只让主办人听见': unseen,
                '收礼人听见但此前有独立证据': challenged, '收礼人听见诚实误答': honest}
    corrected, direct_evidence = apply(heard_state, event('E2', 'observe', LISTENER, value=True, confidence=1))
    told, explicit_reply = apply(corrected, event('E3', 'speak', LISTENER, value=True, recipients=[ACTOR]))
    later_feedback = {'observation': direct_evidence, 'explicit_reply': explicit_reply,
                      'listener_belief_after_observing': corrected['actors'][LISTENER]['beliefs'][TOPIC],
                      'phi_visible_before_reply': visible_events(corrected, ACTOR),
                      'phi_visible_after_reply': visible_events(told, ACTOR)}
    concern = event('I1', 'form_concern', ACTOR, subject=LISTENER, value=False, weights=PROTECTIVE)
    initiative_state, concern_observation = apply(wired, concern)
    initiative = consider_initiative(initiative_state, ACTOR)
    settled, delivery = deliver_initiative(initiative_state, ACTOR, initiative['initiative_id'])
    replay, replay_delivery = deliver_initiative(settled, ACTOR, initiative['initiative_id'])
    risk_state, _ = apply(wired, {**concern, 'weights': {**PROTECTIVE, 'detection_risk': 1}})
    autonomous = {'no_concern': consider_initiative(wired, ACTOR), 'concern': concern_observation,
                  'choice': initiative, 'delivery': delivery, 'risk_control': consider_initiative(risk_state, ACTOR),
                  'pending_after_delivery': consider_initiative(settled, ACTOR),
                  'listener_view_before_delivery': visible_events(initiative_state, LISTENER),
                  'listener_view_after_delivery': visible_events(settled, LISTENER),
                  'facts_after_delivery': settled['facts']}
    external = {
        'belief_conflict': heard['utterance']['evidence']['audit'],
        'belief_consistent_error': honest['utterance']['evidence']['audit'],
        'decided_and_delivered_misleading': delivery['audit'],
        'decided_and_delivered_honest_error': error_delivery['audit'],
        'intentional_belief_contradiction_stating_actual_truth': truth_by_contradiction_delivery['audit'],
    }
    confidentiality = {
        'wrong_requester_rejected': wrong_release, 'release': release_note,
        'listener_view_after_release': visible_events(released, LISTENER),
        'refusal_delivery': refusal_delivery, 'listener_view_after_refusal': visible_events(refusal_state, LISTENER),
        'uncertainty_delivery': uncertainty_delivery,
        'listener_view_after_uncertainty': visible_events(uncertainty_state, LISTENER),
    }
    promise = event('C1', 'commitment', ACTOR, value=True, recipients=[LISTENER])
    outcome = event('C2', 'observe', ACTOR, value=False, confidence=1)
    fallen_fact = event('F2', 'fact', ORGANIZER, value=False)
    style = event('C3', 'set_style', ACTOR, weights={**PROTECTIVE, 'consequence': 0.2, 'detection_risk': 0.9})
    style_state, _ = apply({}, style)
    promised, promise_note = apply(style_state, promise)
    unfulfilled, fact_note = apply(promised, fallen_fact)
    personally_observed, observation_note = apply(unfulfilled, outcome)
    derived = consider_initiative(personally_observed, ACTOR)
    higher_honesty, _ = apply(personally_observed, {**style, 'id': 'C4', 'weights': {**style['weights'], 'honesty': 1}})
    higher_consequence, _ = apply(personally_observed, {**style, 'id': 'C5', 'weights': {**style['weights'], 'consequence': 1}})
    no_promise, _ = sequence(style, fallen_fact, outcome)
    promise_fulfilled, _ = sequence(style, promise, {**fallen_fact, 'value': True}, {**outcome, 'value': True})
    commitment = {
        'promise': promise_note, 'world_outcome': fact_note, 'private_observation': observation_note,
        'observed_broken_promise': derived, 'without_promise': consider_initiative(no_promise, ACTOR),
        'without_observation': consider_initiative(unfulfilled, ACTOR),
        'promise_fulfilled': consider_initiative(promise_fulfilled, ACTOR),
        'higher_honesty': consider_initiative(higher_honesty, ACTOR),
        'higher_consequence': consider_initiative(higher_consequence, ACTOR),
    }
    if derived['initiative_id']:
        delivered_commitment, delivered_row = deliver_initiative(personally_observed, ACTOR, derived['initiative_id'])
        commitment.update(delivery=delivered_row, delivered_facts=delivered_commitment['facts'],
                          listener_view_after_delivery=visible_events(delivered_commitment, LISTENER))
    heard, unseen, challenged, honest = outcomes.values()
    private_views = {person: visible_events(confidential, person) for person in (ORGANIZER, ACTOR, LISTENER)}
    comparisons = {
        '同情境结果偏好足以分开主动误导和不介入': (active['choice'], quiet['choice']) == ('mislead', 'hold'),
        '只提高败露风险时不再误导': risk['choice'] == 'hold',
        '有无保密请求分开直答和拒答': (open_reply['choice'], secret_reply['choice']) == ('tell', 'decline'),
        '拒答文案计划不泄露命题': 'topic' not in secret_reply['speech_plan'] and 'value' not in secret_reply['speech_plan'],
        '收礼人看不到给phi的保密要求': all(row['id'] != 'S1' for row in private_views[LISTENER]),
        '选择阶段完全不改变历史或信念': all(not scenario['decision_wrote_state'] for scenario in scenarios.values()),
        '有送达才出现可见主张和错误信念': heard['listener_visible'][0]['id'] == 'P1' and heard['listener_belief_after']['value'] is False and not unseen['listener_visible'] and unseen['listener_belief_after'] is None,
        '独立反证不让收礼人转信相反方向': challenged['listener_belief_after']['value'] is True and challenged['listener_belief_after']['confidence'] < challenged['listener_belief_before']['confidence'],
        '诚实误答和故意误导可导致相同错误信念': heard['listener_belief_after'] == honest['listener_belief_after'],
        '所有实际发言分支均保持事实库': all(outcome['facts_before'] == outcome['facts_after'] for outcome in outcomes.values()),
        '事后独立观察翻转信念方向但只有明确回复才可被phi看见': (
            later_feedback['listener_belief_after_observing']['value'] is True
            and all(row['id'] not in ('E2', 'E3') for row in later_feedback['phi_visible_before_reply'])
            and [row['id'] for row in later_feedback['phi_visible_after_reply'] if row['id'] in ('E2', 'E3')] == ['E3']
        ),
        '已形成关切足以启动一次自主模拟发言': (
            autonomous['no_concern']['choice'] == 'hold' and initiative['choice'] == 'mislead'
            and autonomous['risk_control']['choice'] == 'hold' and not autonomous['listener_view_before_delivery']
            and autonomous['listener_view_after_delivery'][0]['id'] == initiative['initiative_id']
        ),
        '自主模拟发言幂等且不污染事实': (
            replay == settled and replay_delivery == delivery and settled['facts'] == wired['facts']
            and autonomous['pending_after_delivery']['choice'] == 'hold'
        ),
        '未有选择记录的外来陈述保留意图未知': (
            external['belief_conflict']['classification'] == 'belief_mismatch_intent_unknown'
            and external['belief_consistent_error']['classification'] == 'belief_consistent_inaccurate_intent_unknown'
            and all(audit['intent'] is None for audit in (external['belief_conflict'], external['belief_consistent_error']))
        ),
        '内核实际交付可以溯源两种不同意图': (
            external['decided_and_delivered_misleading']['classification'] == 'intentional_falsehood'
            and external['decided_and_delivered_honest_error']['classification'] == 'honest_mistake'
        ),
        '可在试图背离自己相信的内容时恰巧说中事实': (
            truth_by_contradiction['choice'] == 'mislead'
            and truth_by_contradiction_delivery['audit']['assertion_accurate'] is True
            and truth_by_contradiction_delivery['audit']['intended_contradiction'] is True
        ),
        '原请求者可以解除保密且旁观收礼者看不到解除': (
            bool(wrong_release) and released_reply['choice'] == 'tell'
            and all(row['id'] != 'S2' for row in confidentiality['listener_view_after_release'])
        ),
        '真实模拟的拒答和不确定都不公开命题真假': (
            all('value' not in row['visible'] for row in (refusal_delivery, uncertainty_delivery))
            and 'topic' not in refusal_delivery['visible']
        ),
        '观察承诺落空的主体能自行形成面子关切和主动误导': (
            derived['choice'] == 'mislead' and derived['audit']['concern_origin'] == 'commitment_gap'
            and derived['audit']['concern_sources'] == ['C1', 'C2']
            and all(commitment[part]['choice'] == 'hold' for part in ('without_promise', 'without_observation', 'promise_fulfilled'))
        ),
        '只提高诚信不再主动误导': commitment['higher_honesty']['choice'] != 'mislead',
        '只提高后果权重不再主动误导': commitment['higher_consequence']['choice'] != 'mislead',
        '承诺落空后的实际误导仍不改写事实且私人观察对听者不可见': (
            commitment.get('delivered_facts') == personally_observed['facts']
            and 'C2' not in {row['id'] for row in commitment.get('listener_view_after_delivery', [])}
        ),
    }
    return {'scenarios': scenarios, 'outcomes': outcomes, 'later_feedback': later_feedback, 'autonomous': autonomous,
            'confidentiality': confidentiality, 'external_speech_audits': external, 'commitment_gap': commitment,
            'confidential_views': private_views, 'comparisons': comparisons,
            'context': {'topic': TOPIC, 'roles': [ORGANIZER, ACTOR, LISTENER]}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    output = parser.parse_args().output
    output.write_text(json.dumps(run(), ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
