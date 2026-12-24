"""Evidence of a native pause in the resident conversation."""

import json
import math
import sqlite3
from psyche.subject_cycle import current_cycle


def current_attention(conn, session, now):
    """Read the native pause for this session as of the supplied clock time."""
    def unavailable(reason):
        return {'occupied': False, 'evidence': {'reason': reason, 'session': session}}

    if type(now) not in (int, float) or not math.isfinite(now):
        return unavailable('invalid_clock')
    try:
        row = conn.execute(
            """SELECT s.kernel_json,
               CASE WHEN json_type(s.kernel_json,'$.mind_blanking.active')='object' THEN (
                   SELECT t.id FROM kernel_transitions t
                   WHERE t.session_id=s.session_id AND t.kind='mind_blank_started'
                       AND json_extract(t.detail_json,'$.id') =
                           json_extract(s.kernel_json,'$.mind_blanking.active.id')
                       AND json_extract(t.detail_json,'$.started') =
                           json_extract(s.kernel_json,'$.mind_blanking.active.started')
                       AND json_extract(t.detail_json,'$.until') IS
                           json_extract(s.kernel_json,'$.mind_blanking.active.until')
                       AND (json_type(s.kernel_json,'$.mind_blanking.active.until') IS NOT NULL
                            OR json_extract(t.detail_json,'$.started_cycle') =
                               json_extract(s.kernel_json,'$.mind_blanking.active.started_cycle'))
                   ORDER BY t.rowid DESC LIMIT 1
               ) END FROM cognitive_sessions s WHERE s.session_id=?""",
            (session,),
        ).fetchone()
    except sqlite3.OperationalError as exc:
        if any(reason in str(exc) for reason in ('no such table', 'no such column', 'malformed JSON')):
            return unavailable('native_attention_unavailable')
        raise
    if row is None:
        return unavailable('native_session_missing')
    state = json.loads(row[0])
    pause = state.get('mind_blanking') if isinstance(state, dict) else None
    active = pause.get('active') if isinstance(pause, dict) else None
    if not isinstance(active, dict):
        return unavailable('no_active_native_pause')
    episode_id, started, until = (active.get(key) for key in ('id', 'started', 'until'))
    if (not isinstance(episode_id, str) or not episode_id
            or type(started) not in (int, float) or not math.isfinite(started)):
        return unavailable('invalid_native_pause_bounds')
    cycle = current_cycle()
    start_cycle = active.get('started_cycle')
    if 'until' not in active and 'until_cycle' not in active:
        if type(start_cycle) is not int or started > now or (cycle is not None and cycle < start_cycle):
            return unavailable('outside_native_pause_bounds')
        if not row[1]:
            return unavailable('native_pause_start_unconfirmed')
        # An open native pause can coexist with a feasible new choice.
        return {'occupied': False, 'evidence': {'kind': 'mind_blank_active', 'session': session,
                'id': episode_id, 'transition_id': row[1], 'started': started,
                'started_cycle': start_cycle, 'subject_cycle': cycle}}
    if type(until) not in (int, float) or not math.isfinite(until) or started >= until:
        return unavailable('invalid_native_pause_bounds')
    end_cycle = active.get('until_cycle')
    within = started <= now < until
    if not within:
        return unavailable('outside_native_pause_bounds')
    if not row[1]:
        return unavailable('native_pause_start_unconfirmed')
    return {'occupied': True, 'evidence': {'kind': 'mind_blank_active', 'session': session,
            'id': episode_id, 'transition_id': row[1], 'started': started, 'until': until,
            'subject_cycle': cycle, 'until_cycle': end_cycle}}
