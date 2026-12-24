"""Resident structured cognition with shared attention and action selection."""

import json
import math
import re
from dataclasses import asdict, dataclass
from functools import cache

from models.schemas import DriveVector
from psyche.conversation_kernel import encode
from psyche.experienced_drive import enqueue
from psyche.grounded_reasoning import ident
from psyche.situation_engine import AffectState, BASELINE_AROUSAL, BASELINE_CAUTION
from psyche.subject_activation import RECENT_EFFORT_HALF_LIFE, accessibility, activate
from psyche.subject_input import SubjectInput
from psyche.subject_reasoning import next_inferences, relation_key, supported
from psyche import subject_scenarios, subject_works


_FEEDBACK_HALF_LIFE = 120.
_PREFERENCE_HALF_LIFE = 7 * 86400.
_DEFAULT_DRIVES = DriveVector()


@dataclass(frozen=True)
class _RoundState:
    approach: float = 0.
    avoidance: float = 0.
    arousal: float = BASELINE_AROUSAL
    social_caution: float = BASELINE_CAUTION
    curiosity: float = 0.
    connection: float = 0.
    repose: float = 0.
    aggression: float = _DEFAULT_DRIVES.aggression
    compulsion: float = _DEFAULT_DRIVES.thanatos_compulsion
    attention_persistence: float = .5
    caution_tendency: float = .5

    @property
    def activation(self):
        return self.arousal - BASELINE_AROUSAL


@dataclass(frozen=True)
class _Appraisal:
    # Expectations about this action's effect in this situation.
    certainty: float = .9
    control: float = 1.
    exposure: float = 0.
    obstruction: float = 0.
    information: float = 0.

    def __post_init__(self):
        if not all(math.isfinite(value) and 0. <= value <= 1. for value in vars(self).values()):
            raise ValueError('行为的情境评价必须介于 0 和 1 之间。')

    def influences(self, dynamics):
        leverage = self.certainty * self.control
        vulnerability = self.exposure * (1. - leverage)
        information_value = self.information * (1. - self.certainty)
        caution_gain = .5 + dynamics.caution_tendency
        return {
            'activation': dynamics.activation * (.16 * leverage - .15 * vulnerability
                                                   + .08 * information_value),
            'social_caution': -.23 * (dynamics.social_caution - BASELINE_CAUTION)
                              * self.exposure * (1. - .6 * self.certainty) * caution_gain,
            'exposure': -.14 * dynamics.avoidance * vulnerability * caution_gain,
            'obstruction': .24 * (dynamics.aggression - _DEFAULT_DRIVES.aggression)
                           * self.obstruction * leverage * (.35 + .65 * dynamics.avoidance),
            'information': .10 * max(0., dynamics.curiosity - _DEFAULT_DRIVES.eros_curiosity)
                           * information_value * self.control,
        }


def _memory():
    return {key: {} for key in (
        'objects', 'relations', 'links', 'cues', 'cue_sources', 'rules', 'inferences', 'inquiries',
        'inquiry_times', 'recalled', 'preferences',
    )}


def _trace(ledger, key, now, mass, half_life):
    previous, at = ledger.get(key, (0., now))
    anchor = max(at, now)
    admitted = accessibility(mass, anchor - now, half_life)
    ledger[key] = [min(8., accessibility(previous, anchor - at, half_life) + admitted), anchor]


def _amount(trace, now, half_life):
    return accessibility(trace[0], now - trace[1], half_life) if trace else 0.


def _channels(store, legacy, now, half_life):
    if store:
        return tuple(_amount(store.get(name), now, half_life) for name in ('approach', 'avoidance'))
    value = _amount(legacy, now, half_life)
    return max(0., value), max(0., -value)


def _add_appraisal(store, legacy, delta, now, half_life):
    stamp = max([now, *(trace[1] for trace in (store or {}).values()), *([legacy[1]] if legacy else [])])
    approach, avoidance = _channels(store, legacy, stamp, half_life)
    change = accessibility(delta, stamp - now, half_life)
    # Opposed encounters can both leave a decaying trace.
    approach += (1. - approach) * max(0., change)
    avoidance += (1. - avoidance) * max(0., -change)
    return {'approach': [approach, stamp], 'avoidance': [avoidance, stamp]}, [approach - avoidance, stamp]


def mood_channels(state, now):
    return _channels(state.get('mood_channels'), state.get('mood'), now, _FEEDBACK_HALF_LIFE)


def subject_mood(state, now, observed=0.):
    approach, avoidance = mood_channels(state, now)
    return max(-1., min(1., approach - avoidance + observed))


def target_appraisal(memory, node, now):
    return _channels(memory.get('preference_channels', {}).get(node),
                     memory['preferences'].get(node), now, _PREFERENCE_HALF_LIFE)


def target_preference(memory, node, now):
    approach, avoidance = target_appraisal(memory, node, now)
    return approach - avoidance


def _record_relation(memory, relation, source, now, cue_strengths, attended=None):
    roles = relation['roles']
    key = relation_key(relation['predicate'], roles)
    record = memory['relations'].setdefault(key, {
        'predicate': relation['predicate'], 'roles': roles,
        'positive': [], 'negative': [], 'imagined': [],
    })
    ledger = 'imagined' if relation['mode'] == 'imagined' else 'negative' if relation['negative'] else 'positive'
    if source in record[ledger]:
        return
    record[ledger].append(source)
    nodes = list(dict.fromkeys(roles.values()))
    if attended is not None:
        nodes = [node for node in nodes if node in attended]
    for start in nodes:
        neighbors = memory['links'].setdefault(start, {})
        for end in nodes:
            if end != start:
                links = neighbors.setdefault(end, {})
                if ledger == 'positive':
                    directional = max(0., cue_strengths.get(start, 0.) - cue_strengths.get(end, 0.))
                    _trace(links, key, now, 1. + directional, 7 * 86400.)
                elif ledger == 'imagined':
                    _trace(links, 'imagined:' + key, now, .2, 1800.)


def _ingest(state, source, packet, received, *, attended=None):
    memory = state['scopes'].setdefault(packet['scope'], _memory())
    for item in packet['objects']:
        node = memory['objects'].setdefault(item['id'], {})
        if item['label'] and item['label'] not in node.setdefault('labels', []):
            node['labels'].append(item['label'])
        if item['form'] is not None:
            forms = node.setdefault('forms', [])
            if not any(form['value'] == item['form'] for form in forms):
                forms.append({'value': item['form'], 'source': source})

    cues = set(packet['cues'])
    cue_strengths = {node: 1. for node in cues}
    for relation in packet['relations']:
        for node in relation['roles'].values():
            memory['objects'].setdefault(node, {})
            cue_strengths.setdefault(node, min(1., _amount(memory['cues'].get(node), received, 40.)))
        _record_relation(memory, relation, source, received, cue_strengths, attended)
    for rule in packet['rules']:
        memory['rules'][ident(rule)] = {**rule, 'source': source}
    inquiry = packet['inquiry']
    if inquiry:
        memory['inquiries'][source] = inquiry
        memory.setdefault('inquiry_times', {})[source] = received
    observed = cues or {node for relation in packet['relations'] for node in relation['roles'].values()}
    if inquiry:
        observed.update(inquiry['roles'].values())
    if packet.get('work_offer'):
        observed.add(source)
    observed.update(item['id'] for item in packet['objects'])
    if attended is not None:
        observed.intersection_update(attended)
    for node in sorted(observed):
        memory['objects'].setdefault(node, {})
        _trace(memory['cues'], node, received, 1., 40.)
        memory['cue_sources'][node] = source

    feedback = packet['feedback']
    if feedback:
        action = state['expressions'].get(feedback['action_id'])
        if not action or action['scope'] != packet['scope']:
            raise ValueError('反馈需要引用同范围内已经发生的表达。')
        if feedback['action_id'] in state['feedback']:
            raise ValueError('这次表达已经收到过结构化反馈。')
        kind = feedback['evaluation']
        strength = {'positive': .12, 'negative': -.12, 'corrected': -.08, 'understood': .04}[kind]
        target = feedback['target']
        if target is not None and target not in action['targets']:
            raise ValueError('反馈对象必须参与所引用的实际表达。')
        state['mood_channels'], state['mood'] = _add_appraisal(
            state.get('mood_channels'), state.get('mood'), strength, received, _FEEDBACK_HALF_LIFE)
        if kind in ('positive', 'negative') and target is not None:
            channels = memory.setdefault('preference_channels', {})
            channels[target], memory['preferences'][target] = _add_appraisal(
                channels.get(target), memory['preferences'].get(target), strength, received, _PREFERENCE_HALF_LIFE)
            latest = memory.setdefault('target_feedback_sources', {}).setdefault(target, {})
            latest[kind] = {'source': source, 'expression': feedback['action_id'], 'received': received}
        state['feedback'][feedback['action_id']] = {'source': source, 'kind': kind, 'target': target}


def _attention(memory, now, arousal=BASELINE_AROUSAL, *, approach=0., avoidance=0., persistence=.5):
    seeds = {node: min(1., _amount(trace, now, 40.)) for node, trace in memory['cues'].items()}
    focus = memory.get('focus')
    if focus:
        amount = accessibility(focus['strength'], now - focus['at'], 10. + 16. * persistence)
        seeds[focus['target']] = max(seeds.get(focus['target'], 0.), amount)

    @cache
    def salience(node):
        approach, avoidance = target_appraisal(memory, node, now)
        return 1. + approach + avoidance

    @cache
    def neighbors(node):
        arcs = {}
        for target, links in memory['links'].get(node, {}).items():
            total = 0.
            for key, trace in links.items():
                record = memory['relations'].get(key)
                if record and record['negative']:
                    continue
                half_life = 7 * 86400. if record else 1800.
                total += _amount(trace, now, half_life)
            if total > 0.:
                arcs[target] = total * salience(target)
        return arcs

    # Strong approach or avoidance can narrow the spread at high activation.
    breadth = (2. - 3. * max(approach, avoidance)) * max(0., arousal - BASELINE_AROUSAL)
    floor = .025 / max(.55, 1. + breadth)
    paths = activate(seeds, neighbors, floor=floor)
    scores = {}
    for node, by_cue in paths.items():
        strongest = max(hit[0] for hit in by_cue.values())
        direct = sorted((hit[0] for hit in by_cue.values() if len(hit[1]) == 2), reverse=True)
        # A grouping bonus requires distinct cues directly bound to this
        # object. Indirect paths remain individually useful for association.
        scores[node] = strongest + .4 * sum(direct[1:3])
    return paths, scores


def _answers(question, accepted):
    return [
        claim for claim in accepted.values()
        if claim['predicate'] == question['predicate']
        and all(claim['roles'].get(role) == node for role, node in question['roles'].items())
        and (question['ask_for'] is None and claim['roles'].keys() == question['roles'].keys()
             or question['ask_for'] is not None and question['ask_for'] in claim['roles']
             and not claim['negative'])
    ]


def _candidate(kind, scope, basis, *, readiness, relevance, cost, preference=0.,
               drive=0., approach=0., avoidance=0., object_desire=0., persistence=0.,
               appraisal=None, dynamics=None, **detail):
    components = {'readiness': readiness, 'relevance': relevance,
                  'experienced_preference': preference, 'drive': drive,
                  'approach': approach, 'avoidance': avoidance, 'object_desire': object_desire,
                  'persistence': persistence, 'cost': -cost}
    if appraisal is not None:
        components.update(appraisal.influences(dynamics))
        detail['appraisal'] = asdict(appraisal)
    return {'kind': kind, 'scope': scope, 'basis': basis, 'components': components,
            'score': sum(components.values()), **detail}


def _opportunities(scope, memory, now, dynamics, paths, scores):
    recent_work = memory.get('last_created_work')
    if not memory['inquiries'] and not scores and not recent_work:
        return
    accepted, blocked, relevance = supported(memory, scores)
    inferred = next_inferences(memory, accepted, blocked, relevance)
    inquiry_targets = {ref for question in memory['inquiries'].values() for ref in question['roles'].values()}
    for key, proof in inferred.items():
        targets = set(proof['claim']['roles'].values())
        yield _candidate('infer', scope, key[0], readiness=.32,
                         relevance=.45 * proof['priority'] + .18 * bool(targets & inquiry_targets),
                         drive=.10 * dynamics.curiosity,
                         approach=.15 * dynamics.approach, avoidance=-.05 * dynamics.avoidance,
                         appraisal=_Appraisal(certainty=.85, information=.8), dynamics=dynamics,
                         cost=.16, proof=proof)
    for source, inquiry in memory['inquiries'].items():
        answers = _answers(inquiry, accepted)
        competing_proof = any(_answers(inquiry, {key: proof['claim']}) for key, proof in inferred.items())
        arrived = memory.get('inquiry_times', {}).get(source, now)
        urgency = 0. if competing_proof else .72 * (1. - accessibility(1., now - arrived, 5.))
        appraisal = _Appraisal(certainty=.95 if answers else .35, control=.8, exposure=.8)
        yield _candidate('express', scope, source, readiness=.66 if answers and not competing_proof else .09,
                         relevance=(.42 if answers else .17) + urgency,
                         drive=.14 * dynamics.connection,
                         approach=.20 * dynamics.approach, avoidance=-.20 * dynamics.avoidance,
                         appraisal=appraisal, dynamics=dynamics, cost=.10,
                         inquiry=inquiry, answers=answers)
    works = dict.fromkeys(memory.get('admitted_works', ()))
    if recent_work:
        works[recent_work['id']] = None
    for node in works:
        attention = scores.get(node, 0.)
        if recent_work and node == recent_work['id']:
            recent_checks = _amount(memory.get('work_review_effort', {}).get('structure'), now, 600.)
            interest = dynamics.curiosity / (1. + recent_checks)
            attention = max(attention, accessibility(interest, now - recent_work['at'], 40.))
        if attention < .18 or node in memory.get('work_reviews', {}):
            continue
        yield _candidate('review_work', scope, node, readiness=.15, relevance=.45 * attention,
                         drive=.10 * dynamics.curiosity,
                         object_desire=.12 * target_preference(memory, node, now),
                         appraisal=_Appraisal(information=.6), dynamics=dynamics, cost=.15, target=node)
    for node, by_cue in paths.items():
        cue_sources = memory['cue_sources']
        node_source = cue_sources.get(node)
        # Co-present roles still activate one another, but adopting a new
        # observation is already one event. Its own roles are not separate
        # acts of remembering that observation a few seconds later.
        arrivals = {cue: hit for cue, hit in by_cue.items() if cue != node
                    and (node_source is None or cue_sources.get(cue) != node_source)}
        if not arrivals:
            continue
        remembered_paths = memory.get('recall_support', {}).get(node, {})
        # Fading cues can shrink a set of arrivals without supplying a new
        # route to the object. A new cue receipt or a new path can reopen it.
        unseen = object()
        if all(remembered_paths.get(ident([cue, hit[1]]), unseen) == cue_sources.get(cue)
               for cue, hit in arrivals.items()):
            continue
        basis = ident([node, sorted((cue, list(hit[1])) for cue, hit in arrivals.items())])
        version = ident(sorted((cue, cue_sources.get(cue)) for cue in arrivals))
        if memory['recalled'].get(basis) == version:
            continue
        preference = target_preference(memory, node, now)
        propagated = sorted((hit[0] for hit in arrivals.values()), reverse=True)
        relevance = .74 * propagated[0] + .12 * sum(propagated[1:3]) + .15 * (node in inquiry_targets)
        yield _candidate('recall', scope, basis, readiness=.08, relevance=relevance,
                         drive=.10 * dynamics.curiosity,
                         approach=.12 * dynamics.approach, avoidance=-.04 * dynamics.avoidance,
                         object_desire=.28 * preference,
                         appraisal=_Appraisal(certainty=min(1., .5 + .4 * propagated[0]), information=.5),
                         dynamics=dynamics, cost=.12, target=node,
                         paths={cue: list(hit[1]) for cue, hit in arrivals.items()}, evidence_revision=version)


def _offered_activity(offer, scores, memory, now, dynamics):
    targets = list(dict.fromkeys(offer.get('targets', ())))
    base = [offer[key] for key in ('readiness', 'relevance', 'preference', 'cost')]
    if not all(isinstance(x, (int, float)) and math.isfinite(x) for x in base):
        raise ValueError('活动提供者返回了无效的评分分量。')
    appraisals = []
    grounds = {}
    effects = offer.get('target_effects')
    for node in targets:
        approach, avoidance = target_appraisal(memory, node, now)
        direction = effects.get(node, 0.) if effects is not None else 1.
        if not math.isfinite(direction) or not -1. <= direction <= 1.:
            raise ValueError('候选对目标的接近或退出程度须介于 -1 和 1 之间。')
        if direction < 0.:
            approach, avoidance = avoidance, approach
        weight = abs(direction) * (.15 + .30 * min(1., scores.get(node, 0.)))
        appraisals.append((weight * approach, weight * avoidance))
        if weight and (approach or avoidance):
            grounds[node] = dict(direction=direction, weighted_approach=weight * approach,
                                 weighted_avoidance=weight * avoidance,
                                 latest_targeted_feedback=memory.get('target_feedback_sources', {}).get(node, {}))
    desire = max((a for a, _ in appraisals), default=0.) - max((b for _, b in appraisals), default=0.)
    learning_key = offer.get('learning_key') or ident([offer['kind'], targets[:1]])
    prior = memory.get('skill_effects', {}).get(learning_key, {})
    trend = prior.get('value', 0.)
    repetition = _amount(memory.get('recent_effort', {}).get(learning_key), now, RECENT_EFFORT_HALF_LIFE)
    # The inventory provider already prices the next concrete operation.
    # Charging every checkpoint as a repeat of the whole job double-counts effort.
    opportunity_cost = 0. if offer.get('operation_effort_in_cost') else .34 * -math.expm1(-repetition / 1.6)
    method_effort = offer.get('exploration_exposure', {}).get('recent_method_effort', 0.)
    method_cost = .34 * -math.expm1(-method_effort / 1.6)
    # A new position shares the method, but still offers a fresh problem.
    # Only transfer effort not yet covered by this route's own repetitions.
    transferred_cost = .25 * max(0., method_cost - opportunity_cost)
    opportunity_cost += transferred_cost
    continuation_key = ident([offer['provider'], offer['kind'], targets[:1]])
    attempt_key = ident([offer['provider'], offer['kind'], targets or [offer['basis']]])
    familiar_attempt = _amount(memory.get('attempt_effort', {}).get(attempt_key), now, 25.)
    progress_at = memory.get('current_progress', {}).get(continuation_key)
    continuity = accessibility(.24, now - progress_at, 25. + 20. * dynamics.attention_persistence) if progress_at is not None else 0.
    contact = offer['provider'] == 'contact'
    shared = dynamics.connection if contact else dynamics.curiosity
    default_appraisal = _Appraisal(certainty=.55, control=.65, exposure=.75) if contact else _Appraisal()
    appraisal = _Appraisal(**offer['appraisal']) if 'appraisal' in offer else default_appraisal
    preference = base[2] + .12 * trend
    if offer['provider'] == 'study':
        # The ledger stores (successes - failures) / (observations + 1).
        # Skill predicts delivery of the sought outcome; skill alone has no payoff.
        observations = prior.get('observations', 0)
        successes = (observations + trend * (observations + 1)) / 2.
        reliability = (appraisal.certainty + successes) / (observations + 1)
        preference = base[2] * reliability
    unresolved = max(float(progress_at is not None), -trend)
    repetition_pull = (.20 * (dynamics.compulsion - _DEFAULT_DRIVES.thanatos_compulsion)
                       * familiar_attempt / (1. + familiar_attempt) * (.35 + .65 * unresolved)
                       * (.5 + dynamics.attention_persistence))
    return _candidate(offer['kind'], offer['scope'], offer['basis'],
                      readiness=base[0], relevance=base[1] + continuity + .22 * max(
                          (scores.get(node, 0.) for node in targets), default=0.),
                      preference=preference, drive=.10 * shared,
                      approach=.10 * dynamics.approach, avoidance=-.10 * dynamics.avoidance, object_desire=desire,
                      persistence=repetition_pull, appraisal=appraisal, dynamics=dynamics,
                      cost=base[3] + opportunity_cost, repetition_cost=opportunity_cost,
                      transferred_method_cost=transferred_cost, continuity=continuity,
                      **({'target_appraisals': grounds} if grounds else {}),
                      provider=offer['provider'], offer={**offer, 'learning_key': learning_key,
                                                         'continuation_key': continuation_key,
                                                         'attempt_key': attempt_key})


def _wording(memory, inquiry, answers):
    if not answers:
        return '我目前还不能确定。'
    requested = inquiry['ask_for']
    if not requested:
        return '按目前的依据，这个关系不成立。' if answers[0]['negative'] else '按目前的依据，这个关系成立。'
    labels = {}
    for answer in answers:
        node = answer['roles'][requested]
        identity = memory['objects'].get(node, {})
        forms = identity.get('forms', ())
        names = identity.get('labels', ())
        labels[node] = names[0] if names else forms[0]['value']['value'] if forms else '一个没有名字的对象'
    if len(labels) == 1:
        return '我能找到的是' + next(iter(labels.values())) + '。'
    return '我想到几个可能：' + '、'.join(labels.values()) + '。'


class SubjectDynamics:
    def __init__(self, session, speaker, *, intent_only=False):
        self.session = session
        self.speaker = speaker
        self.intent_only = intent_only

    @staticmethod
    def install(conn):
        conn.execute("""CREATE TABLE IF NOT EXISTS resident_subject_cognition (
                     session TEXT PRIMARY KEY, state_json TEXT NOT NULL)""")

    def _read(self, conn):
        row = conn.execute('SELECT state_json FROM resident_subject_cognition WHERE session=?',
                           (self.session,)).fetchone()
        return json.loads(row[0]) if row else None

    def active(self, conn):
        return conn.execute('SELECT 1 FROM resident_subject_cognition WHERE session=?',
                            (self.session,)).fetchone() is not None

    @staticmethod
    def _remember_work(state, scope, work, *, attending_to_work=False):
        memory = state['scopes'][scope]
        if work['id'] not in memory.get('admitted_works', ()):
            observation = subject_works.observation(work, state.get('self_id'), scope)
            facts = SubjectInput.model_validate(observation).model_dump(mode='json')
            # Looking at the notes records authorship and material provenance,
            # without stimulating their author or reopening the source book.
            attended = {work['id']} if attending_to_work else None
            _ingest(state, work['receipt'], facts, work['created_at'], attended=attended)
            memory.setdefault('admitted_works', []).append(work['id'])

    def _save(self, conn, state, kind, detail, now):
        state['revision'] += 1
        conn.execute("""INSERT INTO resident_subject_cognition VALUES (?,?)
                     ON CONFLICT(session) DO UPDATE SET state_json=excluded.state_json""",
                     (self.session, encode(state)))
        conn.execute('INSERT INTO kernel_transitions VALUES (?,?,?,?,?)',
                     ('subject_' + ident([self.session, state['revision']]), self.session, kind,
                      encode(detail), now))

    def adopt(self, conn, source, packet, received, *, existing=None, disposition=None):
        state = self._read(conn)
        if state is None:
            state = {'revision': 0, 'scopes': {}, 'expressions': {}, 'feedback': {}}
            if existing:
                state['self_id'], state['scopes']['conversation'] = existing
        references = set(packet['cues'])
        if question := packet['inquiry']:
            references.update(question['roles'].values())
        memory = state['scopes'].setdefault(packet['scope'], _memory())
        if packet['scope'].startswith('scenario:'):
            references.clear()
        if encounter := packet.get('encounter'):
            appraisal, result = subject_scenarios.adopt(memory, source, encounter, received, disposition)
            memory['objects'][appraisal] = {'scenario_appraisal': result}
            roles = {'encounter': source, 'appraisal': appraisal}
            packet = {**packet, 'relations': [{'predicate': 'appraised_encounter', 'roles': roles,
                                               'mode': 'observed', 'negative': False}],
                      'inquiry': packet['inquiry'] or {'predicate': 'appraised_encounter',
                                                    'roles': {'encounter': source}, 'ask_for': 'appraisal'}}
        for node in sorted(references):
            if not node.startswith('work:') or node in memory.get('admitted_works', ()):
                continue
            work = subject_works.lookup(conn, self.session, node)
            if work is None:
                continue
            self._remember_work(state, packet['scope'], work)
        _ingest(state, source, packet, received)
        feedback = packet['feedback']
        if feedback:
            delta = {
                'understood': {'eros_curiosity': .04},
                'positive': {'eros_connection': .07, 'eros_curiosity': .02},
                'negative': {'eros_connection': -.055, 'thanatos_nirvana': .045},
                'corrected': {'eros_curiosity': .07},
            }[feedback['evaluation']]
            enqueue(conn, self.session, 'structured:' + source, received, delta)
        state['scopes'][packet['scope']]['evidence_revision'] = source
        self._save(conn, state, 'structured_experience_absorbed',
                   {'source_id': source, 'speaker': self.speaker, 'scope': packet['scope'],
                    'input_model_calls': 0}, received)

    def step(self, conn, now, *, drives=None, offers=(), affect=None, disposition=None):
        state = self._read(conn)
        if not state:
            return False
        if pending := state.get('pending_activity'):
            return pending
        affect = affect or AffectState()
        approach, avoidance = mood_channels(state, now)
        # Opposing interaction traces can jointly sustain activation as their net approaches zero.
        arousal = min(1., affect.arousal + .60 * min(approach, avoidance))
        profile = getattr(disposition, 'relational_affect_profile', None) or {}
        dynamics = _RoundState(
            approach=min(1., approach + max(0., affect.valence)),
            avoidance=min(1., avoidance + max(0., -affect.valence)),
            arousal=arousal, social_caution=affect.social_caution,
            curiosity=drives.eros_curiosity if drives is not None else 0.,
            connection=drives.eros_connection if drives is not None else 0.,
            repose=drives.thanatos_nirvana if drives is not None else 0.,
            aggression=drives.aggression if drives is not None else _DEFAULT_DRIVES.aggression,
            compulsion=drives.thanatos_compulsion if drives is not None else _DEFAULT_DRIVES.thanatos_compulsion,
            attention_persistence=getattr(disposition, 'attention_persistence', .5),
            caution_tendency=profile.get('caution', .5),
        )
        attention = {scope: _attention(memory, now, dynamics.arousal, approach=dynamics.approach,
                                      avoidance=dynamics.avoidance,
                                      persistence=dynamics.attention_persistence)
                     for scope, memory in state['scopes'].items()}
        options = []
        for scope, memory in state['scopes'].items():
            paths, scores = attention[scope]
            options.extend(_opportunities(scope, memory, now, dynamics, paths, scores))
        study_recovery = {}
        game_followup = None
        for offer in offers:
            scope = offer['scope']
            if offer.get('provider') == 'study' and 'study_recovery' in offer:
                offer = dict(offer)
                study_recovery[scope] = offer.pop('study_recovery')
            memory = state['scopes'].get(scope) or _memory()
            _, scores = attention.get(scope, ({}, {}))
            option = _offered_activity(offer, scores, memory, now, dynamics)
            options.append(option)
            if offer['kind'] == 'study_game_probe' and (transfer := offer.get('game_probe', {}).get('transfer')):
                game_followup = dict(level=offer['game_probe']['index'], position=offer['game_probe']['position'],
                                     source=transfer['initial_trial'], score=option['score'], basis=option['basis'])
        options.append(_candidate('wait', '', '', readiness=.03, relevance=0.,
                                  drive=.10 * dynamics.repose, cost=0.))
        best = max(option['score'] for option in options)
        tied = [option for option in options if math.isclose(option['score'], best, rel_tol=0., abs_tol=1e-12)]
        choice = tied[0]
        if len(tied) > 1:
            evidence = sorted((scope, memory.get('evidence_revision')) for scope, memory in state['scopes'].items())
            choice = min(tied, key=lambda row: ident([self.session, evidence, row['scope'], row['kind'], row['basis']]))
        comparison = {'choice': choice, 'equal_score_count': len(tied), 'round_state': asdict(dynamics),
                      'alternatives': sorted(options, key=lambda row: (row is not choice, -row['score']))[:8]}
        if game_followup:
            comparison['game_followup_opportunity'] = game_followup
        contact_sites = [row for row in options if row['kind'] == 'study_virtual_touch']
        if contact_sites:
            # Many equal-scoring sites may fill the recorded top eight. Preserve
            # the strongest actual competitor of each kind while the desk is open.
            best_by_kind = {}
            for row in options:
                value = best_by_kind.get(row['kind'])
                if value is None or value < row['score']:
                    best_by_kind[row['kind']] = row['score']
            comparison['contact_opportunity'] = {'site_count': len(contact_sites), 'best_scores': best_by_kind}
        if study_recovery:
            comparison['study_recovery'] = study_recovery
        if choice['kind'] == 'wait':
            signature = ident(sorted((row['kind'], row['basis'], round(row['score'], 2))
                                     for row in comparison['alternatives']))
            if state.get('last_wait') != signature and len(options) > 1:
                state['last_wait'] = signature
                self._save(conn, state, 'subject_behavior_selected', comparison, now)
            return False
        state.pop('last_wait', None)
        memory = state['scopes'].setdefault(choice['scope'], _memory())
        source = memory.get('evidence_revision')
        action_id = 'subject_action_' + ident([self.session, state['revision'], choice['kind'], choice['basis']])
        detail = {**comparison, 'action_id': action_id, 'source_id': source}
        if choice.get('provider'):
            pending = {**choice['offer'], 'action_id': action_id}
            if choice['provider'] == 'study' and choice['kind'] == 'study_reading' and 'card_id' in pending:
                # The shelf can change between commitment and execution. Preserve
                # the options this resident could actually choose in this round.
                pending['reading_opportunities'] = [
                    dict(card=row['offer']['card_id'], original_source=row['offer'].get('source_id'),
                         revisit=row['offer'].get('source_id') is not None, score=row['score'], basis=row['basis'],
                         review_gap=row['offer'].get('review_gap'),
                         positive_investment=row['offer'].get('positive_investment', True))
                    for row in options if row.get('provider') == 'study' and row['kind'] == 'study_reading'
                    and row['scope'] == choice['scope'] and 'card_id' in row['offer']]
                detail['reading_opportunities'] = pending['reading_opportunities']
            state['pending_activity'] = pending
            self._save(conn, state, 'subject_behavior_selected', detail, now)
            return pending
        if choice['kind'] == 'infer':
            proof = choice['proof']
            memory['inferences'][proof['id']] = proof
        elif choice['kind'] == 'recall':
            memory['recalled'][choice['basis']] = choice['evidence_revision']
            seen = memory.setdefault('recall_support', {}).setdefault(choice['target'], {})
            for cue, path in choice['paths'].items():
                seen[ident([cue, path])] = memory['cue_sources'].get(cue)
            memory['focus'] = {'target': choice['target'], 'strength': .55, 'at': now}
        elif choice['kind'] == 'review_work':
            target = choice['target']
            work = subject_works.lookup(conn, self.session, target)
            review = memory.setdefault('work_reviews', {})
            review[target] = None
            if work:
                self._remember_work(state, choice['scope'], work, attending_to_work=True)
                result = subject_works.compare(work)
                observation = 'work_structure:' + ident([target, action_id])
                event = {
                    'scope': choice['scope'],
                    'objects': [{'id': observation, 'form': {'kind': 'sequence', 'value': encode(result)}}],
                    'relations': [{'predicate': 'compared_work', 'roles': {'work': target, 'structure': observation},
                                   'mode': 'observed'}],
                }
                facts = SubjectInput.model_validate(event).model_dump(mode='json')
                _ingest(state, action_id, facts, now)
                memory['evidence_revision'] = action_id
                review[target] = action_id
                _trace(memory.setdefault('work_review_effort', {}), 'structure', now, 1., 600.)
                detail['result'] = {'work': target, 'work_receipt': work['receipt'], 'comparison': result}
        else:
            inquiry, answers = choice['inquiry'], choice['answers']
            basis = choice['basis']
            state['expressions'][action_id] = {
                'scope': choice['scope'], 'targets': sorted({
                    *inquiry['roles'].values(), *(answer['roles'][inquiry['ask_for']] for answer in answers
                                               if inquiry['ask_for'] is not None),
                }),
            }
            del memory['inquiries'][basis]
            memory.get('inquiry_times', {}).pop(basis, None)
            meta = {'expression_origin': 'subject_dynamics', 'source_id': basis, 'action_id': action_id,
                    'evidence_refs': sorted({source for answer in answers for source in answer['sources']})}
            if self.intent_only:
                objects = {node for atom in (inquiry, *answers) for node in atom['roles'].values()}
                meta['intent_output'] = {
                    'intent': 'answer_inquiry',
                    'stance': 'supported' if answers else 'unknown',
                    'inquiry': inquiry, 'relations': answers,
                    'objects': {node: {
                        **({'labels': entry['labels']} if entry.get('labels') else {}),
                        **({'forms': [form['value'] for form in entry['forms']]} if entry.get('forms') else {}),
                        **({'scenario_appraisal': entry['scenario_appraisal']} if entry.get('scenario_appraisal') else {}),
                    } for node in sorted(objects) for entry in (memory['objects'].get(node, {}),)},
                         'sources': meta['evidence_refs'],
                }
            text = '' if self.intent_only else _wording(memory, inquiry, answers)
            conn.execute("""INSERT INTO messages(message_id,session_id,seq,role,content,timestamp,metadata_json)
                         VALUES (?,?,(SELECT COALESCE(MAX(seq),0)+1 FROM messages WHERE session_id=?),
                                 'assistant',?,?,?)""",
                         (action_id, self.session, self.session, text, now, encode(meta)))
            detail['result'] = {'message_id': action_id, **meta}
        self._save(conn, state, 'subject_behavior_selected', detail, now)
        return True

    def finish_activity(self, conn, ticket, outcome, now):
        state = self._read(conn)
        if not state or state.get('pending_activity', {}).get('action_id') != ticket['action_id']:
            return False
        state.pop('pending_activity')
        detail = {'action_id': ticket['action_id'], 'basis': ticket['basis'], 'kind': ticket['kind'],
                  'status': 'stale'}
        if outcome is not None:
            result = dict(outcome)
            at = result.get('completed_at', now)
            if not isinstance(at, (int, float)) or not math.isfinite(at) or at > now:
                at = now
            source = result.get('source_id')
            effect = result.get('effect', 'observed')
            memory = state['scopes'][ticket['scope']]
            detail.update(status='observed', source_id=source, effect=effect)
            if ticket['kind'] == 'study_composition' and effect == 'success' and result.get('work_id'):
                work = subject_works.lookup(conn, self.session, result['work_id'], action_id=ticket['action_id'])
                if work and work['material_source'] == source:
                    memory['last_created_work'] = {'id': work['id'], 'at': work['created_at']}
            learning_key = ticket.get('learning_key', ticket['basis'])
            continuation_key = ticket.get('continuation_key')
            if source and effect in ('success', 'failure', 'progress', 'observed') and result.get('status') != 'interrupted':
                _trace(memory.setdefault('recent_effort', {}), learning_key, at, 1., RECENT_EFFORT_HALF_LIFE)
                if attempt_key := ticket.get('attempt_key'):
                    _trace(memory.setdefault('attempt_effort', {}), attempt_key, at, 1., 25.)
            if source and continuation_key:
                progress = memory.setdefault('current_progress', {})
                if effect == 'progress':
                    progress[continuation_key] = at
                elif effect in ('success', 'failure', 'declined'):
                    progress.pop(continuation_key, None)
            if semantic := result.pop('semantic_event', None):
                try:
                    packet = SubjectInput.model_validate(semantic).model_dump(mode='json')
                    if not source or packet['scope'] != ticket['scope'] or any(
                            packet[field] for field in ('feedback', 'inquiry', 'work_offer')):
                        raise ValueError('执行回执包含其他输入用途，或缺少经验归属。')
                except ValueError as error:
                    detail['semantic_status'] = str(error).split('\n')[0]
                else:
                    _ingest(state, source, packet, at, attended=set(packet['cues']) if packet['cues'] else None)
                    memory['evidence_revision'] = source
                    detail['semantic_status'] = 'absorbed'
            if source and effect in ('success', 'failure'):
                delta = 1. if effect == 'success' else -1.
                # Verified outcomes alter the expected result of this action.
                # Object liking still needs separately attributed feedback.
                effects = memory.setdefault('skill_effects', {})
                prior = effects.setdefault(learning_key, {'value': 0., 'observations': 0})
                surprise = delta - prior['value']
                prior['observations'] += 1
                prior['value'] += surprise / (prior['observations'] + 1)
                # Generating another variation of an already available
                # exercise can confirm execution, but supplies no new answer.
                if ticket['kind'] != 'study_composition':
                    enqueue(conn, self.session, 'subject-outcome:' + ticket['action_id'], at,
                            {'eros_curiosity': .055 * surprise})
            if message_id := result.get('message_id'):
                state['expressions'][ticket['action_id']] = {
                    'scope': ticket['scope'], 'targets': ticket.get('targets', []), 'message_id': message_id}
            detail['outcome'] = result
        self._save(conn, state, 'subject_activity_resolved', detail, now)
        return True


def resident_memory(conn, session, world, speaker):
    """Read structured anchors from the resident's history without copying utterances."""
    subject = conn.execute('SELECT kernel_json FROM cognitive_sessions WHERE session_id=?', (session,)).fetchone()
    reasoning = conn.execute('SELECT state FROM reasoning_sessions WHERE session=?', (session,)).fetchone()
    resident = json.loads(subject[0]) if subject else {}
    previous = json.loads(reasoning[0]) if reasoning else {}
    by_source = dict(conn.execute("""SELECT source,received FROM reasoning_inbox
                        WHERE session=? AND world=? AND speaker=? AND status='integrated'
                        AND origin='external' AND received IS NOT NULL""", (session, world, speaker)))
    memory = _memory()
    own = resident.get('self_id')
    owner = resident.get('native_foundation', {}).get('owner_id')
    for ref, node in resident.get('entities', {}).items():
        if ref == own or ref == owner:
            label = node.get('name')
            memory['objects'][ref] = {'labels': [label]} if label else {}
    terms = previous.get('terms', {})
    for record in previous.get('memories', {}).values():
        head = record.get('head', '')
        if record.get('body') or record.get('variables') or record.get('world') != world:
            continue
        # Reasoning snapshots use signed atoms. Accept either representation
        # used by the legacy state and require an actual external receipt.
        atom = previous.get('atoms', {}).get(head) or previous.get('atoms', {}).get(head[1:])
        if not atom:
            continue
        roles = atom.get('roles', {})
        predicate_ref = atom.get('predicate')
        if not roles or not isinstance(predicate_ref, str) or not all(
                isinstance(value, str) and value in terms and not terms[value].get('unresolved')
                for value in roles.values()):
            continue
        for identifier in [*roles.values(), predicate_ref]:
            label = terms.get(identifier, {}).get('label', '')
            node = memory['objects'].setdefault(identifier, {})
            if label and len(label) <= 96:
                node['labels'] = [label]
        label = terms.get(predicate_ref, {}).get('label', '')
        predicate = label if re.fullmatch(r'[\w.:-]{1,96}', label) else predicate_ref
        relation = {'predicate': predicate, 'roles': roles,
                    'negative': head.startswith('-'), 'mode': 'reported'}
        for source in record.get('sources', ()):
            if source in by_source:
                _record_relation(memory, relation, source, by_source[source], {})
    return own, memory
