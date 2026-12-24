"""Ground acquired means in an actual delivery, a retained question and its source."""
from hashlib import sha256
import json
import os
from pathlib import Path

from tools import text_file_cli


def _digest(value):
    return sha256(value).hexdigest()


def _desk(kernel):
    return Path(kernel.db.db_path).resolve().parents[1] / 'workspace' / 'text-file-desk'


def _read(kernel, name):
    try:
        return text_file_cli._operate(text_file_cli._root_path(_desk(kernel)), 'read', name, None)
    except text_file_cli.TextFileError:
        return None


def derive_items(state, records, artifact, *, unresolved_only=True):
    """Identify exact existing questions and an independent source excerpt in the same row.

    Access to a prompt by itself gives no new means. Encountering an excerpt
    in a file does not establish its truth, that it was used, or its benefit.
    """
    from psyche.private_study import shelf

    items = {}
    for card_id, reading in state.get('private_study', {}).get('reading', {}).items():
        card = shelf().get(card_id)
        if not card or not reading.get('source'):
            continue
        matching = [record for record in records if card['title'] in record['item']]
        if not matching:
            continue
        for index, (unit, trial) in enumerate(zip(card['units'], reading['trials'])):
            if unresolved_only and (trial.get('correct') or not trial.get('misses')):
                continue
            answer = unit['object']
            left, right = unit['text'].split(answer, 1)
            prompt = left + '〔空〕' + right
            for record in matching:
                if prompt not in record['item'] or answer in record['item']:
                    continue
                for other in card['units']:
                    cue = other['text']
                    if other is unit or cue not in record['item'] or cue in prompt:
                        continue
                    identity = [artifact['receipt_id'], reading['source'], index, cue]
                    key = 'material_' + _digest(json.dumps(identity, ensure_ascii=False).encode())[:32]
                    if key not in items:
                        items[key] = dict(id=key, artifact=artifact['artifact'], sha256=artifact['sha256'],
                                          origin=artifact['origin'], receipt_id=artifact['receipt_id'],
                                          card_id=card_id, source_id=reading['source'], unit_index=index,
                                          prompt=prompt, cue=cue, record_number=record['number'])
    return list(items.values())


def _delivery_fact(feedback, checkpoint):
    outcome = feedback['outcome']
    steps = [s for s in outcome['steps'] if 'action' in s]
    destination = outcome['spec']['destination']
    source = outcome['spec']['source']
    def step_for(phase, action, name):
        return next((s for s in steps if s['phase']==phase and s['action']==action and s['name']==name), {})
    initial = step_for('inspect_destination', 'read', destination)
    create = step_for('create_destination', 'create', destination)
    readback = step_for('readback_destination', 'read', destination)
    final_source = step_for('verify_source', 'read', source)
    verified = outcome['verified'] is True
    new_file = (verified and outcome['status']=='created' and checkpoint.get('destination_absent') is True
                and initial.get('exit_code')==4 and create.get('exit_code')==0
                and readback.get('exit_code')==0 and final_source.get('exit_code')==0
                and initial['step_id'] < create['step_id'] < readback['step_id'] < final_source['step_id']
                and outcome['output_text']==outcome['readback_text'])
    advanced = True if new_file else None
    if not verified and outcome['status'] in ('invalid_inventory','destination_conflict','source_changed',
                                               'source_unreadable'):
        advanced = False
    return dict(used=bool(steps), verified=verified, advanced=advanced, attributable=new_file,
                observed_at=feedback['observed_at'], source_id=feedback['decision_id'],
                opportunity=outcome['status']!='already_complete',
                historical_status=outcome['status'], destination=destination,
                checkpoints=[{k:s[k] for k in ('step_id','phase','action','exit_code','name')}
                             for s in (initial,create,readback,final_source) if s])


def inspect_delivery(kernel, conn, session, order_id, receipt_id):
    row = conn.execute("""SELECT i.state_json, a.session, f.body, s.kernel_json
        FROM interruptible_inventory i JOIN resident_inventory_agenda a ON a.id=i.work_id
        JOIN resident_work_decisions d ON d.order_id=a.id AND d.choice='accept'
        JOIN resident_work_feedback f ON f.decision_id=d.decision_id
        JOIN cognitive_sessions s ON s.session_id=a.session
        WHERE a.id=? AND a.session=? AND f.receipt_id=?""", (order_id, session, receipt_id)).fetchone()
    if row is None:
        return dict(artifact=None, items=[], reason='unbound_receipt', delivery_fact=None)
    checkpoint, _, feedback, snapshot = row
    checkpoint = json.loads(checkpoint)
    feedback = json.loads(feedback)
    outcome = feedback['outcome']
    bound = (checkpoint['phase']=='done' and checkpoint['work_id']==order_id
                and checkpoint['spec']==outcome['spec']
                and checkpoint['root']==os.path.normcase(str(_desk(kernel))))
    fact = _delivery_fact(feedback,checkpoint) if bound else None
    if not bound or not outcome.get('verified') or not checkpoint.get('verified'):
        return dict(artifact=None, items=[], reason='no_verified_delivery', delivery_fact=fact)
    name = checkpoint['spec']['destination']
    material = _read(kernel, name)
    expected = outcome.get('readback_text')
    if material is None or not isinstance(expected, str) or material != expected.encode('utf8'):
        return dict(artifact=None, items=[], reason='delivery_unavailable_or_changed', delivery_fact=fact)
    artifact = dict(id=receipt_id, receipt_id=receipt_id, origin=order_id,
                    artifact=name, sha256=_digest(material), acquired_at=feedback['observed_at'])
    # A verified reference remains accessible even if its question becomes
    # relevant later. The consuming activity checks its own current goal.
    items = derive_items(json.loads(snapshot), outcome['records'], artifact, unresolved_only=False)
    return dict(artifact=artifact, items=items, reason='verified_delivery', delivery_fact=fact)


def verify_material(kernel, item):
    """Verify the still-accessible owned file, digest and co-occurring cues before use."""
    material = _read(kernel, item['artifact'])
    if material is None or _digest(material) != item['sha256']:
        return False
    return any(item['prompt'] in line and item['cue'] in line
               for line in material.decode('utf8').splitlines())
