"""Standalone, persisted calibration session around Psyche's native reasoning cycle."""
import copy
import json
import threading
import time
import uuid
from pathlib import Path
from tempfile import TemporaryDirectory
from psyche.conversation_kernel import ConversationKernel, WORLD, SPEAKER

from psyche.grounded_reasoning import incorporate, initial, reference_catalog
from psyche.information_intake import compile_graph
from tools.blackbox_cognition import Subject
from tools.calibration_input import InputTranslationError, translate
from tools.calibration_organizer import organize




class CalibrationError(ValueError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def check_order(order):
    if order not in ('SVO', 'SOV'):
        raise CalibrationError(400, '语序请选择 SVO 或 SOV。')


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


class CalibrationSession:
    """Synchronous replay adapter for frozen examples and input calibration tests."""
    def __init__(self, root, translator=translate, input_mode='live_llm'):
        self.lock = threading.RLock()
        self.translator = translator
        self.input_mode = input_mode
        self.subject = Subject(Path(root) / 'instance')
        self.session = self.subject.session
        self.core = ConversationKernel(self.subject.k, self.session)
        self.db = self.core.db
        self.cycle = self.core.cycle
        self._recover()

    def close(self):
        with self.lock:
            self.subject.close()

    def _finish(self, source, material, prepared):
        return self.core.integrate(source, material, prepared)

    def _recover(self):
        self.core.recover()

    def _graphs(self):
        with self.db._get_connection() as conn:
            rows = conn.execute('''SELECT source_id,material,graph_json,world,speaker FROM information_intake_v1
                WHERE session_id=? AND graph_json IS NOT NULL''',(self.session,)).fetchall()
        return {s:dict(material=m, graph=json.loads(g), world=w, speaker=p) for s,m,g,w,p in rows}

    @staticmethod
    def _render(raw, order, graphs):
        lines = organize(raw['material'], raw['graph'], raw['state'], raw['handled_units'], raw['proposals'],
                         source_id=raw['source_id'], order=order, graphs=graphs, selected=raw['selected_expressions'])
        # Assessments persist across turns. Only project judgments triggered by
        # this source or linked to a new expression; the snapshot keeps them all.
        source = raw['source_id']
        local = initial()
        incorporate(local, raw['graph'], raw['material'], source, raw['world'], raw['speaker'], raw['recorded_at'])
        selected_atoms = {row['head'].removeprefix('revision:').lstrip('+-') for row in raw['selected_expressions']}
        def relevant(line):
            if line['kind'] == 'proposal':
                return line['atom'] in raw['pending_proposals']
            if line['kind'] in ('judgment', 'inquiry'):
                evidence = line['proof'] + line['supporting_material']
                return (line['source_id'] == source or line['atom'] in local['questions']
                        or line['atom'].lstrip('+-') in selected_atoms
                        or any(source in item.get('sources', ()) for item in evidence))
            return True
        lines = [line for line in lines if relevant(line)]
        # ReasoningCycle.step enqueues the whole source if any root unit was
        # left to the social/action kernel. This workbench steps reasoning only.
        forwarded = [uid for uid, unit in raw['graph']['units'].items()
                     if unit['act'] != 'embedded' and uid not in raw['handled_units']]
        if forwarded:
            lines.append(dict(kind='runtime', status='forwarded_to_social_queue', source_id=source,
                              unit_ids=forwarded, queue='kernel_inputs',
                              text='已转入社交与行动队列。本校准台只运行知识推理，这部分输入尚未由社交与行动模块处理。'))
        if not raw['selected_expressions']:
            lines.append(dict(kind='runtime', text='本轮内核没有选定表达。'))
        return dict(id=raw['source_id'], text=raw['material'], order=order, lines=lines,
                    input_mode=raw['input_mode'], saved=True, raw=raw)

    def history(self, order='SVO'):
        check_order(order)
        with self.lock:
            with self.db._get_connection() as conn:
                rows = conn.execute('SELECT raw FROM calibration_turns WHERE raw IS NOT NULL ORDER BY seq').fetchall()
            if not rows:
                return []
            graphs = self._graphs()
            return [self._render(json.loads(row[0]), order, graphs) for row in rows]

    def submit(self, text, request_id, order='SVO'):
        check_order(order)
        if not isinstance(text, str) or not text.strip() or len(text) > 3000:
            raise CalibrationError(400, '请输入 1 至 3000 字的内容。')
        try:
            source = str(uuid.UUID(str(request_id)))
        except ValueError:
            raise CalibrationError(400, '请求编号需要使用 UUID。') from None
        with self.lock:
            self._recover()
            with self.db._get_connection() as conn:
                existing = conn.execute('SELECT material,raw FROM calibration_turns WHERE source=?', (source,)).fetchone()
            if existing:
                if existing[0] != text:
                    raise CalibrationError(409, '这个请求编号已经关联到另一条原文。')
                return self._render(json.loads(existing[1]), order, self._graphs())
            before = self.cycle.state(self.session)
            catalog = reference_catalog(before, WORLD, time.time())
            feedback = None
            validation_errors = []
            for attempt in (1, 2):
                try:
                    packet = self.translator(text, catalog, feedback=feedback)
                except InputTranslationError as exc:
                    raise CalibrationError(502, str(exc)) from exc
                try:
                    compile_graph(text, packet, 'external', catalog)
                    break
                except (ValueError, TypeError, KeyError, RecursionError) as exc:
                    feedback = str(exc)
                    validation_errors.append(dict(attempt=attempt, error=feedback[:200]))
                    if attempt == 2:
                        raise CalibrationError(422, '模型连续两次生成了内核无法接收的输入图。原因：' + feedback[:160]) from exc
            prepared = dict(input_packet=packet, catalog=catalog, previous_heads=list(before['expressions']),
                            validation_errors=validation_errors,
                            input_model_calls=attempt if self.input_mode == 'live_llm' else 0, input_mode=self.input_mode)
            with self.db._get_connection() as conn:
                conn.execute('INSERT INTO calibration_turns(source,material,prepared) VALUES (?,?,?)',
                             (source, text, encode(prepared)))
            raw = self._finish(source, text, prepared)
            return self._render(raw, order, self._graphs())


def _demo_packet(text, catalog, **_):
    nodes = []
    for key, label, kind in [('s','小禾','person'), ('v','喜欢','concept'), ('o','木刻','object')]:
        node = dict(id=key, quote=label, kind=kind)
        for ref, previous in catalog.items():
            if previous['label'] == label and previous['kind'] == kind:
                node['ref'] = ref
                break
        nodes.append(node)
    ask = text.endswith('？')
    return dict(nodes=nodes, units=[dict(id='u', act='ask' if ask else 'tell', form='preference',
                mode='plain', polarity='open' if ask else 'positive', quote=text, predicate='v',
                roles=dict(experiencer='s', target='o'), links={})])


_demo_views = {}
_demo_lock = threading.Lock()


def demo(order='SVO'):
    check_order(order)
    with _demo_lock:
        if not _demo_views:
            with TemporaryDirectory(prefix='psyche-calibration-demo-') as folder:
                session = CalibrationSession(folder, _demo_packet, 'recorded_demo')
                try:
                    for number, material in enumerate(('小禾喜欢木刻。','小禾喜欢木刻吗？'), 1):
                        session.submit(material, str(uuid.UUID(int=number)))
                    for choice in ('SVO', 'SOV'):
                        _demo_views[choice] = session.history(choice)[-1]
                finally:
                    session.close()
        return copy.deepcopy(_demo_views[order])
