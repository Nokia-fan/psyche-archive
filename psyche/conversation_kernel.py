"""Kernel-owned input adoption and evidence snapshots for native conversations."""
import copy
import json
import time
from types import SimpleNamespace

from psyche.grounded_reasoning import incorporate, initial
from psyche.information_intake import read_information

WORLD = '校准会话'
SPEAKER = '校准台输入者'

class ConversationError(ValueError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


class ConversationKernel:
    def __init__(self, kernel, session):
        self.kernel = kernel
        self.db = kernel.db
        self.session = session
        self.cycle = kernel.reasoning
        self.cycle.enable(self.session)
        with self.db._get_connection() as conn:
            conn.execute('''CREATE TABLE IF NOT EXISTS calibration_turns (
                seq INTEGER PRIMARY KEY, source TEXT UNIQUE NOT NULL, material TEXT NOT NULL,
                prepared TEXT NOT NULL, raw TEXT)''')

    def integrate(self, source, material, prepared):
        from psyche.alias_inference import declared_units
        packet = prepared['input_packet']
        def cached_packet(*_):
            return dict(status='interpreted', proposal=packet, call_id=source + ':intake')
        intake = SimpleNamespace(orch=SimpleNamespace(db=self.db), _request=cached_packet)
        read = read_information(intake, self.session, source, material, 'external', SPEAKER, WORLD,
                                catalog=prepared['catalog'])
        graph = read['graph']
        self.cycle.admit(self.session, source, material, 'external', SPEAKER, WORLD)
        # One admitted graph can release conclusions from earlier materials. Reach
        # the native rest phase before capturing this turn.
        steps = []
        for _ in range(32 + 8 * (len(prepared['previous_heads']) + len(graph['units'])
                                 + len(self.cycle.state(self.session)['memories']))):
            with self.db._get_connection() as conn:
                row = conn.execute('''SELECT i.status,s.phase FROM reasoning_inbox i
                    JOIN reasoning_sessions s ON s.session=i.session WHERE i.session=? AND i.source=?''',
                                   (self.session, source)).fetchone()
            if tuple(row) == ('integrated', 'rest'):
                break
            step = self.cycle.step()
            if step:
                steps.append(step['action'])
        else:
            raise ConversationError(503, '内核尚未完成这一轮，可用相同的请求编号继续。')
        state = self.cycle.state(self.session)
        now = time.time()
        candidates = self.cycle.consider(self.session,copy.deepcopy(state),now)
        selected = [v for k, v in state['expressions'].items() if k not in prepared['previous_heads']]
        # A selection can remain derivable after publication. Show it only once.
        pending = {k:v for k,v in candidates.items() if k not in state['expressions']}
        handled = incorporate(initial(), graph, material, source, WORLD, SPEAKER, now)
        operator_units = declared_units(self.cycle.operator_context(self.session,state,now),source)
        handled.update(operator_units)
        raw = dict(source_id=source, material=material, speaker=SPEAKER, world=WORLD,
                   input_mode=prepared['input_mode'], input_model_calls=prepared['input_model_calls'],
                   output_model_calls=0, input_packet=packet, graph=graph, handled_units=sorted(handled),
                   input_validation_errors=prepared.get('validation_errors', []),
                   operator_units=sorted(operator_units),
                   assessments=state['assessments'], inquiries=state.get('inquiries', {}),
                   proposals=candidates, pending_proposals=pending, selected_expressions=selected,
                   state=state, steps_observed=steps, recorded_at=now)
        if prepared.get('reference_repairs'):
            raw['reference_repairs'] = prepared['reference_repairs']
        if prepared.get('scope_repairs'):
            raw['scope_repairs'] = prepared['scope_repairs']
        with self.db._get_connection() as conn:
            conn.execute('UPDATE calibration_turns SET raw=? WHERE source=?', (encode(raw), source))
        return raw

    def recover(self):
        with self.db._get_connection() as conn:
            rows = conn.execute('SELECT source,material,prepared FROM calibration_turns WHERE raw IS NULL ORDER BY seq').fetchall()
        for source, material, prepared in rows:
            self.integrate(source, material, json.loads(prepared))
