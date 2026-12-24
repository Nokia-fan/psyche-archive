"""Observe object preferences on a continuing phi snapshot using a simulated thermal contact."""

import argparse
import json
import shutil
import sqlite3
import tempfile
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from psyche.object_preference import appraise
from tools.blackbox_cognition import ROOT, Subject
from tools.observe_translated_shelf import CARD_PATH, load_json


NAMES = {'cup': '青釉陶杯', 'bead': '玻璃珠', 'pad': '软木垫', 'sleeve': '米色编织杯套',
         'pouch': '蓝格布袋', 'loop': '素色棉线圈'}
COMPANIONS = {'cup': ['sleeve'], 'bead': ['pouch']}
KEYS = {k: 'thermal-room:' + k for k in NAMES}
TOOL = 'lab.thermal_contact'


def comfort(temperature):
    return max(0., 1. - abs(temperature - 22.) / 8.)


def action(station, name):
    return {'id': station + '/' + name, 'tool': TOOL, 'params': {'item': name},
            'preference_object': KEYS[name],
            'observable_companions': [KEYS[c] for c in ('sleeve', 'pouch')] if name in COMPANIONS else []}


class ThermalRoom:
    def __init__(self, subject):
        self.subject = subject
        self.temperature = 18.
        self.temperatures = {'cup': 30., 'bead': 14.}
        self.companions = COMPANIONS
        with subject.k.db._get_connection() as conn:
            conn.execute('CREATE TABLE IF NOT EXISTS thermal_touch_receipts '
                         '(action_id TEXT PRIMARY KEY, receipt TEXT NOT NULL)')
        subject.k.primary.register_effector(TOOL, self.touch)

    def touch(self, params, *, action_id, session_id):
        item = params['item']
        with self.subject.k.db._get_connection() as conn:
            existing = conn.execute('SELECT receipt FROM thermal_touch_receipts WHERE action_id=?',
                                    (action_id,)).fetchone()
            if existing:
                return json.loads(existing[0])
            before = self.temperature
            surface = self.temperatures.get(item, before)
            self.temperature += (surface - before) / 3.
            result = {'success': True, 'status': 'success', 'result': {
                'receipt_id': 'thermal_' + action_id, 'contacted_object': KEYS[item],
                'co_present_objects': [KEYS[c] for c in self.companions.get(item, ())],
                'before_temperature': before, 'surface_temperature': surface,
                'after_temperature': self.temperature, 'interoception': [comfort(self.temperature)]}}
            conn.execute('INSERT INTO thermal_touch_receipts VALUES(?,?)', (action_id, json.dumps(result)))
        return result

    def trial(self, station, names, before, observation):
        subject = self.subject
        self.temperature = before
        primary = subject.k.primary
        allowed = [station + '/' + name for name in names]
        for name in names:
            offered = action(station, name)
            if not any(a['id'] == offered['id'] for a in subject.k.state(subject.session)['primary']['actions']):
                primary.offer(subject.session, {**offered, 'source_id': 'workbench:' + station},
                              observation_id=observation)
        primary.perceive(subject.session, cue=[float(before >= 22.)], sensed=[comfort(before)],
                         observation_id=observation, available=allowed)
        state = subject.k.state(subject.session)
        appraisal = primary.evaluate(state)
        # Worker scheduling still belongs to the kernel. No contact is forced.
        step = subject.k.advance(subject.session)
        chosen = step.get('actuator_id')
        if chosen is None:
            if step.get('action') not in ('primary_wait', 'primary_rest'):
                raise RuntimeError(f'Unexpected kernel operation: {step}')
            return {'selected': None, 'operation': step['action'], 'appraisal': appraisal}
        with subject.k.db._get_connection() as db:
            raw = db.execute('SELECT receipt FROM thermal_touch_receipts WHERE action_id=?',
                             (step['action_id'],)).fetchone()
            receipt = json.loads(raw[0])['result']
        return {'selected': chosen.split('/')[-1], 'operation': step['action'], 'appraisal': appraisal,
                'receipt': receipt, 'relief': step['relief']}


def tastes(subject):
    state = subject.k.state(subject.session)
    return {name: appraise(state, oid) for name, oid in KEYS.items()}


def subject_at(path):
    return Subject(path, card=load_json(CARD_PATH)['personality'])


def copy_old_learning(destination):
    source = ROOT / 'runtime_data/phi-open-shelf-20261125/instance'
    shutil.copytree(source, destination, ignore=shutil.ignore_patterns('*.db', '*.db-shm', '*.db-wal'))
    filename = 'db/psyche_history.db'
    old = sqlite3.connect((source / filename).as_uri() + '?mode=ro', uri=True)
    new = sqlite3.connect(destination / filename)
    try:
        old.backup(new)
    finally:
        old.close()
        new.close()


def run(out):
    instance = out / 'instance'
    copy_old_learning(instance)
    subject = subject_at(instance)
    try:
        old = subject.k.state(subject.session)
        inherited = sum(len(n['contacts']) for n in old['needs'] if n.get('mode') == 'inquiry')
        assert inherited == 18 and not old.get('primary')
        blank = tastes(subject)
        assert all(not row['known'] for row in blank.values())
        room = ThermalRoom(subject)
        subject.k.primary.configure(subject.session, setpoints=[1.], cue_dim=1,
                                    actions=[action('desk', name) for name in ['cup', 'bead', 'pad']])
        contacts = [room.trial('desk', [name], 18., 'first-' + name) for name in ('cup', 'bead', 'pad')]
        learned = tastes(subject)
    finally:
        subject.close()
    subject = subject_at(instance)
    try:
        assert tastes(subject) == learned
    finally:
        subject.close()

    branches = {}
    with tempfile.TemporaryDirectory(dir=out) as temp:
        # Change only what was seen beside each object in earlier receipts.
        # Rebuild the history from actual contacts, keeping effects and order fixed.
        for label, pairings in [('no_pairing', {}), ('swapped_pairing', {'cup': ['pouch'], 'bead': ['sleeve']})]:
            path = Path(temp) / label
            copy_old_learning(path)
            subject = subject_at(path)
            try:
                room = ThermalRoom(subject)
                room.companions = pairings
                subject.k.primary.configure(subject.session, setpoints=[1.], cue_dim=1,
                                            actions=[action('desk', name) for name in ('cup','bead','pad')])
                history = [room.trial('desk', [name], 18., 'first-' + name) for name in ('cup','bead','pad')]
                assert [row['relief'] for row in history] == [row['relief'] for row in contacts]
                before = tastes(subject)
                readout = room.trial('window', ['loop','sleeve','pouch'], 18., 'choose-accessory')
                branches[label] = {'history': history, 'prechoice': before, 'choice': readout}
            finally:
                subject.close()
        assert branches['no_pairing']['choice']['selected'] == 'loop'
        assert all(not branches['no_pairing']['prechoice'][k]['known'] for k in ('loop','sleeve','pouch'))
        assert branches['swapped_pairing']['choice']['selected'] == 'pouch'
        for order in ('forward', 'reverse'):
            for label, names, before in [('direct', ['bead', 'pad', 'cup'], 18.),
                                         ('associated', ['pouch', 'loop', 'sleeve'], 18.),
                                         ('avoid_associated', ['pouch', 'loop'], 18.),
                                         ('new_context', ['cup', 'bead'], 26.)]:
                path = Path(temp) / (order + label)
                shutil.copytree(instance, path)
                subject = subject_at(path)
                try:
                    room = ThermalRoom(subject)
                    if order == 'reverse':
                        names = list(reversed(names))
                    branches[order + '_' + label] = room.trial('window', names, before, label)
                finally:
                    subject.close()
        # Independent projections must change when the physical circumstances
        # change. Both contacts are seen for the first time in this warm context.
        # Use a fresh subject per presentation for the adverse first exposure.
        for name in ('cup', 'bead'):
            path = Path(temp) / ('warm-' + name)
            shutil.copytree(instance, path)
            subject = subject_at(path)
            try:
                room = ThermalRoom(subject)
                branches['warm_' + name] = room.trial('window', [name], 26., 'warm-' + name)
            finally:
                subject.close()
        # A neutral sleeve acquires personal negative evidence here. Test the
        # later choice on a further fresh route, with its old association intact.
        path = Path(temp) / 'conflict'
        shutil.copytree(instance, path)
        subject = subject_at(path)
        try:
            room = ThermalRoom(subject)
            room.temperatures['sleeve'] = 10.
            adverse = room.trial('window', ['sleeve'], 18., 'cold-wet-sleeve')
            after = tastes(subject)['sleeve']
            choice = room.trial('door', ['sleeve', 'loop'], 18., 'next-day-choice')
            branches['conflict'] = {'measured': adverse, 'after': after, 'choice': choice}
        finally:
            subject.close()

    for order in ('forward', 'reverse'):
        assert branches[order + '_direct']['selected'] == 'cup'
        assert branches[order + '_associated']['selected'] == 'sleeve'
        assert branches[order + '_avoid_associated']['selected'] == 'loop'
        assert all(abs(c['object_appraisal']['value']) < 1e-12
                   for c in branches[order + '_new_context']['appraisal']['candidates'])
    assert branches['warm_cup']['relief'] < 0 < branches['warm_bead']['relief']
    assert branches['conflict']['after']['direct'] < 0 < branches['conflict']['after']['indirect']
    assert branches['conflict']['choice']['selected'] == 'loop'
    # Continue the saved learner with a genuine two-way decision, keeping
    # counterfactual outcomes in the independent branches above.
    subject = subject_at(instance)
    try:
        chosen = ThermalRoom(subject).trial('window', ['pad', 'cup'], 18., 'free-return')
        assert chosen['selected'] == 'cup'
        final = tastes(subject)
        with subject.k.db._get_connection() as conn:
            calls = conn.execute('SELECT count(*) FROM model_calls').fetchone()[0]
        assert calls == 0
    finally:
        subject.close()
    return {'inherited_shelf_receipts': inherited, 'names': NAMES, 'room': {'comfort_temperature': 22.,
            'body_start': 18., 'cup': 30., 'bead': 14., 'contact_fraction': 1/3},
            'initial': blank, 'first_contacts': contacts, 'after_restart': learned,
            'counterfactuals': branches, 'saved_free_return': chosen, 'saved_inventory': final,
            'model_calls': calls}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output_dir', type=Path)
    args = parser.parse_args()
    out = args.output_dir.resolve()
    out.mkdir(parents=True, exist_ok=False)
    with ExitStack() as stack:
        guards = [stack.enter_context(patch(name, side_effect=RuntimeError('offline experiment')))
                  for name in ('socket.socket.connect', 'socket.getaddrinfo', 'urllib.request.urlopen',
                               'psyche.ego_agent.EgoAgent._try_model')]
        report = run(out)
        assert not any(guard.called for guard in guards)
    (out / 'results.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print({k: round(v['value'], 4) for k, v in report['saved_inventory'].items()})
