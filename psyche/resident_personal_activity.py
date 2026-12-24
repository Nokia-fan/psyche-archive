"""Read the resident's ongoing practice from the native study ledger."""
from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path
import sqlite3
import time
from types import SimpleNamespace

from psyche.grounded_reasoning import ident
from psyche.private_study import (
    compare_readings, game_rules, other_contours, revisit_question, rhythms, shelf, wants_exploration,
)
from psyche.subject_cycle import current_cycle, in_cycle, read_cycle


MUSIC_CARD = 'music-string-2'
READING_NEAR_SECONDS = 90.


class ResidentPersonalActivity:
    def __init__(self, db, session):
        self.uri = Path(getattr(db, 'db_path', db)).resolve().as_uri() + '?mode=ro'
        self.session = session

    def _state(self, conn):
        row = conn.execute(
            'SELECT kernel_json FROM cognitive_sessions WHERE session_id=?', (self.session,)
        ).fetchone()
        return json.loads(row[0]) if row else {}

    def _clock(self, conn, *, live):
        conn.execute('BEGIN')
        cycle = current_cycle()
        if live and cycle is None and conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='resident_subject_clock'").fetchone():
            cycle = read_cycle(conn, self.session)
        return in_cycle(cycle)

    def _drive_snapshot(self, conn, state):
        if current_cycle() is None or 'native_attention_persistence' not in state:
            return None
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='subject_drive_state'").fetchone():
            return None
        row = conn.execute('SELECT state_json FROM subject_drive_state WHERE session=?', (self.session,)).fetchone()
        return SimpleNamespace(**json.loads(row[0])['drives']) if row else None

    def latest_goal(self, *, now=None, include_creative=False):
        """Pin an existing native activity before accepting other work."""
        with closing(sqlite3.connect(self.uri, uri=True, timeout=5)) as conn, self._clock(conn, live=now is None):
            now = time.time() if now is None else now
            state = self._state(conn)
            book = state.get('private_study', {})
            readings = book.get('reading', {})
            rows = conn.execute("""
                SELECT id, detail_json FROM kernel_transitions
                WHERE session_id=? AND kind='private_study_advanced'
                AND json_extract(detail_json,'$.kind') IN ('study_reading','test_reading')
                ORDER BY rowid DESC
            """, (self.session,))
            evidence = {}
            for transition_id, detail_json in rows:
                event = json.loads(detail_json)
                card_id, source = event['card'], event['source']
                if readings.get(card_id, {}).get('source') == source:
                    evidence.setdefault(card_id, (transition_id, event['version']))
            next_trial = min(self._schedule(book, now, evidence), default=None)
            responsive = self._drive_snapshot(conn, state) is not None
            reading_preference = 0. if responsive else READING_NEAR_SECONDS
            if include_creative and (next_trial is None or next_trial[0] > reading_preference):
                creative = self._creative_goal(conn, state, book, now)
                if creative is not None:
                    return creative
            if next_trial is None:
                return None
            _, card_id, index = next_trial
            card = shelf()[card_id]
            record = readings[card_id]
            source = record['source']
            unit = card['units'][index]
            left, right = unit['text'].split(unit['object'], 1)
            transition_id, version = evidence[card_id]
            goal = dict(
                id='study_'+ident([self.session, source, card_id, index, transition_id]),
                kind='private_study', session=self.session, source_id=source,
                card_id=card_id, title=card['title'], unit_index=index,
                prompt=left+'〔空〕'+right,
                objective='spaced_review' if record['trials'][index]['correct'] else 'recall_excerpt',
                source_transition_id=transition_id, baseline_version=version,
            )
            return self._observe(conn, book, goal, now, responsive=responsive)

    @staticmethod
    def _schedule(book, now, anchored=None):
        cards = shelf()
        return ((trial['due'] - now, card_id, index)
                for card_id, record in book.get('reading', {}).items()
                if card_id in cards and (anchored is None or card_id in anchored)
                for index, trial in enumerate(record['trials']) if index < len(cards[card_id]['units']))

    def observe(self, goal, *, now=None):
        """Report observed progress for the exact retained card and exercise."""
        if goal is None:
            return dict(status='unavailable', stage='no_retained_goal', advanced=False,
                        available=False, value=0.)
        observed, _ = self.observe_with_state(goal, now=now)
        return observed

    def observe_with_state(self, goal, *, now=None):
        """Read this session's observation and consequence history in one snapshot."""
        if goal is not None and goal.get('session') != self.session:
            raise ValueError('The retained study goal belongs to another session')
        with closing(sqlite3.connect(self.uri, uri=True, timeout=5)) as conn, self._clock(conn, live=now is None):
            now = time.time() if now is None else now
            state = self._state(conn)
            if goal is None:
                return None, state
            book = state.get('private_study', {})
            if goal['objective'] == 'compose_phrase':
                return self._observe_creative(conn, state, book, goal, now), state
            return self._observe(conn, book, goal, now, responsive=self._drive_snapshot(conn, state) is not None), state

    @staticmethod
    def _music_next(state, book, now, *, responsive=False):
        """Check the native private-study branch order without advancing it."""
        phrase = book.get('next_phrase', 0)
        game = book.get('next_game', 0)
        if phrase > game and game < len(game_rules()):
            return False
        patterns = rhythms()
        capacity = len(patterns) * 3 + sum(
            sum(len(pattern) == length for pattern in patterns) * len(other_contours(length))
            for length in (3, 4, 5)
        )
        next_trial = min(ResidentPersonalActivity._schedule(book, now), default=None)
        if (phrase >= capacity or shelf().keys() - book.get('reading', {}).keys()
                or next_trial is not None and next_trial[0] <= (0. if responsive else max(0., book.get('next_at', 0.) - now))):
            return False
        pending_book = deepcopy(book)
        return revisit_question(state, pending_book) is None and compare_readings(pending_book) is None

    def _music_events(self, conn, source):
        return conn.execute("""
            SELECT id, detail_json, created_at FROM kernel_transitions
            WHERE session_id=? AND kind='private_study_advanced'
                AND json_extract(detail_json,'$.kind')='compose_phrase'
                AND json_extract(detail_json,'$.source')=?
                AND json_extract(detail_json,'$.operation_trace.inputs[0].id')=?
            ORDER BY rowid
        """, (self.session, source, MUSIC_CARD)).fetchall()

    def _creative_goal(self, conn, state, book, now):
        responsive = self._drive_snapshot(conn, state) is not None
        if not self._music_next(state, book, now, responsive=responsive):
            return None
        source = book.get('reading', {}).get(MUSIC_CARD, {}).get('source')
        if not source:
            return None
        events = self._music_events(conn, source)
        phrase = book.get('next_phrase', 0)
        if len(events) < 2 or len(events) != phrase:
            return None
        transition_id, detail_json, _ = events[-1]
        goal = dict(
            id='study_'+ident([self.session, source, MUSIC_CARD, phrase, transition_id]),
            kind='private_study', session=self.session, source_id=source, card_id=MUSIC_CARD,
            title=shelf()[MUSIC_CARD]['title'], objective='compose_phrase', expected_phrase_index=phrase,
            source_transition_id=transition_id, baseline_version=json.loads(detail_json)['version'],
        )
        return self._observe_creative(conn, state, book, goal, now, events=events)

    def _observe_creative(self, conn, state, book, goal, now, *, events=None):
        identity = ('id', 'kind', 'session', 'source_id', 'card_id', 'title', 'objective',
                    'expected_phrase_index', 'source_transition_id', 'baseline_version')
        result = {key: goal[key] for key in identity}
        result.update(status='unavailable', stage='source_unavailable', advanced=False,
                      available=False, value=0.)
        source = book.get('reading', {}).get(MUSIC_CARD, {}).get('source')
        if source != goal['source_id']:
            return result
        if events is None:
            events = self._music_events(conn, source)
        phrase = goal['expected_phrase_index']
        if (len(events) != book.get('next_phrase', 0) or not 0 < phrase <= len(events)
                or events[phrase - 1][0] != goal['source_transition_id']):
            return result
        if phrase < len(events):
            transition_id, detail_json, created_at = events[phrase]
            event = json.loads(detail_json)
            if event['version'] > goal['baseline_version']:
                result.update(status='completed', stage='phrase_composed', advanced=True,
                              progress_transition_id=transition_id, progress_at=created_at,
                              last_result=event['operation_trace']['result'])
            return result
        drives = self._drive_snapshot(conn, state)
        due = book.get('next_at', 0.) if drives is None else None
        next_music = self._music_next(state, book, now, responsive=drives is not None)
        if drives is None:
            due_now = book.get('next_at', 0.) <= now
        else:
            due_now = next_music and wants_exploration(state, drives, state['native_attention_persistence'], now)
        stage = 'waiting_for_composition'
        if due_now:
            stage = 'composition_due' if next_music else 'composition_queued'
        # A quarter for the observed creative recurrence and a quarter for a due turn.
        result.update(status='active', stage=stage, available=due_now and next_music,
                      value=.25 + .25 * (due_now and next_music), due_at=due)
        return result

    def _observe(self, conn, book, goal, now, *, responsive=False):
        identity = ('id', 'kind', 'session', 'source_id', 'card_id', 'title', 'unit_index',
                    'prompt', 'objective', 'source_transition_id', 'baseline_version')
        result = {key: goal[key] for key in identity}
        result.update(status='unavailable', stage='source_unavailable', advanced=False,
                      available=False, value=0.)
        card_id, source = goal['card_id'], goal['source_id']
        record = book.get('reading', {}).get(card_id, {})
        index = goal['unit_index']
        if record.get('source') != source or not 0 <= index < len(record.get('trials', ())):
            return result
        attempt = conn.execute("""
            SELECT id, detail_json, created_at FROM kernel_transitions
            WHERE session_id=? AND kind='private_study_advanced'
                AND json_extract(detail_json,'$.version')>?
                AND json_extract(detail_json,'$.kind')='test_reading'
                AND json_extract(detail_json,'$.card')=?
                AND json_extract(detail_json,'$.source')=?
                AND json_extract(detail_json,'$.prompt')=?
            ORDER BY json_extract(detail_json,'$.correct') DESC, rowid DESC LIMIT 1
        """, (self.session, goal['baseline_version'], card_id, source, goal['prompt'])).fetchone()
        trial = record['trials'][index]
        due = trial['due'] if responsive else max(trial['due'], book.get('next_at', 0.))
        trial_delay = trial['due'] - now
        due_now = due <= now
        next_trial = (trial_delay, card_id, index) == min(self._schedule(book, now), default=None)
        unfinished = sum(not entry['correct'] for entry in record['trials']) / len(record['trials'])
        retry_load = min(trial.get('misses', 0), 3) / 3
        # Bounded opportunity score: up to half for unfinished recall, a quarter
        # for being due, and a quarter for up to three native misses on this unit.
        value = .5 * unfinished + .25 * due_now + .25 * retry_load
        phase = 'review' if goal['objective'] == 'spaced_review' else 'recall'
        stage = f'{phase}_due' if due_now else f'waiting_for_{phase}'
        if due_now and not next_trial:
            stage = f'{phase}_queued'
        result.update(status='active', stage=stage, available=due_now and next_trial,
                      value=value, due_at=due, correct_streak=trial['correct'],
                      last_trial_at=trial['at'], recall_misses=trial.get('misses', 0),
                      unfinished_fraction=unfinished)
        if attempt:
            transition_id, detail_json, created_at = attempt
            event = json.loads(detail_json)
            correct = event['correct']
            result.update(advanced=True, status='completed' if correct else 'active',
                          stage=f'{phase}_matched' if correct else f'{phase}_attempted',
                          progress_transition_id=transition_id, progress_at=created_at,
                          last_result=event['operation_trace']['result'])
            if correct:
                result.update(available=False, value=0.)
        return result
