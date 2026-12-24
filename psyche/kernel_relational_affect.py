"""Appraise admitted dialogue and revisit its implications in private thought."""

import json
import re
import time

from psyche import object_preference
from psyche.relational_affect import CONTEXT_MODIFIERS, CONTEXTS, MEANINGS, SIGNALS, affect_age, apply_event, current_feeling
from psyche.subject_cycle import current_cycle


REFLECTION_HALF_LIFE_SECONDS = 1800
OBJECT_MEMORY_REFLECTION_WEIGHT = .20


def _recent_reflections(conn, session, person, now, half_lives, concern=None):
    span = half_lives * REFLECTION_HALF_LIFE_SECONDS
    return (json.loads(row[0]) for row in conn.execute('''SELECT reflection_json
        FROM kernel_affect_reflections WHERE session_id=? AND person=?
        AND (? IS NULL OR concern_id=?) AND formed_at BETWEEN ? AND ?
        ORDER BY formed_at DESC,rowid DESC''', (session, person, concern, concern, now - span, now)))


ANNOTATION_PROMPT = '''
可选 relational_affect={signal,context,direction:"interlocutor_to_self",quote:逐字原文,unit:序号}。
只在此刻当前说话人实际朝向本体的交流姿态有可引用依据时填，诸如接近 approach、赞许 praise、批评 criticism、退出 withdrawal、修复 repair 或澄清 clarification。整个虚构场景、第三人关系、转达材料或回忆旧事省略。当前把一句话拿来引用或拿来开玩笑，可在仍对本体构成一个当下交流姿态时标 quoted 或 playful。context 其他值为 direct、public、repeated、ambiguous；repeated 指重新说了一次。无法确定场景可用 ambiguous。
可独立添加 audience=private|public 和 response_space=offered|pressured。每项都必须有此 fragment 内逐字线索，分别填 audience_quote、response_space_quote。旁人实际能看到或听到才标 public；明确只在双方之间才标 private；允许以后答、也可不答才标 offered；明确施加催答要求才标 pressured。与 quoted、playful 等交流含义同时成立时分别标注。昵称、称呼、过去经历和对意图的猜测不能用来补足线索。缺少逐字线索就省略该项。不要用旧 context=public 代替新字段。
只有当前说话人明确说明自己先前那次表达的含义，且可从 relational_affect_sources 确定对应 ID 时用 clarification，加 clarifies:先前source_id 和 meaning:quoted|playful|sincere。不要猜 ID、人物心理、感受、回应或人格。没有合格证据时省略 relational_affect。
configured_interlocutor 若存在，是经配置和实际绑定核验的当前对话者。问双方角色关系或主体对当前对话者的持久亲近、仰慕取向时用 relationship；问此刻体验仍用 feeling。'''


ANNOTATION_PROMPT += '''
如果说话人明确核对自己此前接近或暂退的目的，可在 clarification 且 meaning=sincere 时附 reported_aim=contact（想靠近）、care（想给对方空间）或 guard（自己需要距离），以及 aim_quote（当前原文中表达这个目的的完整逐字措辞）。主语不明、猜别人的动机或只确认「我是认真的」时省略这两项。'''

OBJECT_EVALUATION_PROMPT = '''
当前说话人明确用一句「我喜欢X」「我推荐X」「我讨厌X」「我不喜欢X」「我不再喜欢X」「我不再推荐X」直接评价一个实指对象时，在 entities 声明该对象并可填 object_evaluation={object:实体ID,quote:逐字整句}。复用已有指代 ID。转述、引语、问题、比喻、假设、同名或复数指代不明时省略。'''

_OBJECT_EVALUATION = re.compile(
    r"我(?P<stance>不再喜欢|不再推荐|不喜欢|喜欢|推荐|讨厌)(?P<label>[^。！？!?，,；;\r\n]+)[。！!]?"
)

_DIRECT_CLARIFICATION = {
    'playful': re.compile(r'我刚才(?:只)?(?:是|在|是在)?开玩笑[。！!.]*'),
    'sincere': re.compile(r'我刚才(?:是)?认真的[。！!.]*'),
}


def _object_memory(state, topic_id):
    appraisal = object_preference.appraise(state, topic_id)
    direct = appraisal["evidence"]["direct"]
    indirect = appraisal["evidence"]["indirect"]
    references = [value for row in direct for value in (row["receipt_id"], row["source_id"]) if value]
    for row in indirect.values():
        references.append(row["association_id"])
        references.extend(value for anchor in row["anchor_experiences"]
                          for value in (anchor["receipt_id"], anchor["source_id"]) if value)
    channels = {
        name: OBJECT_MEMORY_REFLECTION_WEIGHT * min(
            1., appraisal["direct_channels"][name] + appraisal["indirect_channels"][name])
        for name in ("pleasure", "discomfort")
    }
    return channels, list(dict.fromkeys(references))


class KernelRelationalAffect:
    def native_clarification_packet(self, session, source, text, speaker):
        """Bind an explicit clarification to the speaker's last gesture only."""
        quote = text.strip()
        meaning = next((label for label, pattern in _DIRECT_CLARIFICATION.items() if pattern.fullmatch(quote)), None)
        if meaning is None:
            return None
        with self.kernel.db._get_connection() as conn:
            if speaker not in self.kernel.contact._web_speakers(conn, session):
                return None
            current = conn.execute("SELECT seq FROM conversation_mail WHERE source=? AND material=?",
                                   (source, text)).fetchone()
            if not current:
                return None
            prior = conn.execute("""SELECT m.source,t.speaker_id FROM conversation_mail m
                LEFT JOIN kernel_native_turns t ON t.source_id=m.source AND t.session_id=?
                WHERE m.seq<? ORDER BY m.seq DESC LIMIT 1""", (session, current['seq'])).fetchone()
            if not prior or prior['speaker_id'] != speaker:
                return None
            gesture = self._ledger(conn).get('events', {}).get(prior['source'], {})
            if (gesture.get('signal') in (None, 'clarification') or not gesture.get('changed')
                    or gesture.get('person') != self._participant(conn, session, None)):
                return None
        return {'relational_affect': {'direction': 'interlocutor_to_self', 'signal': 'clarification',
                                      'context': 'direct', 'unit': 0, 'quote': quote,
                                      'clarifies': prior['source'], 'meaning': meaning},
                'coverage': [{'kind': 'statement', 'unit': 0}]}

    def __init__(self, kernel):
        self.kernel = kernel
        with kernel.db._get_connection() as conn:
            conn.execute('''CREATE TABLE IF NOT EXISTS kernel_relational_affect (
                id INTEGER PRIMARY KEY CHECK (id=1), ledger_json TEXT NOT NULL)''')
            conn.execute('''CREATE TABLE IF NOT EXISTS kernel_affect_reflections (
                id TEXT PRIMARY KEY, session_id TEXT NOT NULL, person TEXT NOT NULL,
                concern_id TEXT NOT NULL, formed_at REAL NOT NULL, reflection_json TEXT NOT NULL)''')
            conn.execute('''CREATE INDEX IF NOT EXISTS kernel_affect_reflections_scope
                ON kernel_affect_reflections(session_id,person,formed_at)''')

    def _reflection_candidates(self, state, preference_state=None):
        from psyche.kernel_primary_affect import primary_recollections

        if preference_state is None:
            preference_state = state
        entities = state['entities']
        for concern_id, concern in state.get('ongoing_attention', {}).items():
            if (entities.get(concern.get('person'), {}).get('role') != 'interlocutor'
                    or concern.get('followup_suspended')):
                continue
            topics = set(concern.get('topics', ())) - set(concern.get('closed_topics', ()))
            sources = {sid for episode in concern.get('episodes', ()) for sid in episode.get('source_ids', ())}
            names = {entities.get(topic, {}).get('name') for topic in topics}
            for note_id, note in concern.get('associations', {}).items():
                thought = note.get('thought', {})
                path, topic = thought.get('path', ()), thought.get('topic')
                anchors = sources.intersection([note.get('source_id'), *note.get('evidence_refs', ())])
                if (thought.get('kind') != 'association_question' or not topic or len(set(path)) < 2
                        or not names.intersection([topic, *path]) or not anchors):
                    continue
                yield dict(kind='association', concern_id=concern_id,
                           signature=[topic, path], source_ids=sorted(anchors),
                           evidence_refs=[note_id, *note.get('evidence_refs', ())],
                           thought={'topic': topic, 'path': path, 'interpretation': 'possible_connection'},
                           impulse={'pleasure': .10, 'discomfort': 0., 'arousal': .17})

            for root in state['needs']:
                topic_id, source_id = root.get('topic'), root.get('source_id')
                if (root.get('mode') != 'inquiry' or root.get('status') not in ('open', 'waiting', 'blocked')
                        or root.get('driving_concern') or root.get('verified_receipt')
                        or root.get('wait_reason') in ('interest_no_longer_supported', 'aim_already_met')
                        or topic_id not in topics or source_id not in sources):
                    continue
                basis = next((n['affective_basis'] for n in state['needs']
                              if n.get('attention_concern') == concern_id
                              and n.get('affective_basis', {}).get('owner') == 'kernel'
                              and source_id in n['affective_basis'].get('source_ids', ())), {})
                curiosity = basis.get('disposition', {}).get('curiosity', 0.)
                topic = entities.get(topic_id, {}).get('name')
                question = state.get('concerns', {}).get(root['id'], {}).get('question')
                if curiosity > 0 and topic and question:
                    baseline = {'pleasure': .14 * curiosity, 'discomfort': 0., 'arousal': .40 * curiosity}
                    memory, memory_refs = _object_memory(preference_state, topic_id)
                    thought = {'topic': topic, 'topic_id': topic_id, 'question': question,
                               'interpretation': 'question_still_open'}
                    if any(memory.values()):
                        thought['object_memory'] = {'contribution': memory, 'evidence_refs': memory_refs}
                    yield dict(kind='curiosity', concern_id=concern_id, signature=[topic_id, question],
                               source_ids=[source_id],
                               evidence_refs=[root['id'], *basis.get('claim_ids', ()), *memory_refs],
                               thought=thought, baseline_impulse=baseline,
                               impulse={name: value + memory.get(name, 0.) for name, value in baseline.items()})
                    for experience in reversed(state.get('contact_experiences', ())):
                        receipt = experience.get('receipt_id')
                        if (not receipt or experience.get('topic') != topic_id or not experience.get('success')
                                or not experience.get('new_observations') or experience.get('gain', 0.) <= 0):
                            continue
                        yield dict(kind='reading_recollection', concern_id=concern_id,
                                   signature=[topic_id, sorted(experience['new_observations'])], source_ids=[],
                                   evidence_refs=[root['id'], receipt],
                                   thought={'topic': topic, 'receipt_id': receipt,
                                            'resource_id': experience.get('resource'),
                                            'interpretation': 'question_still_open_after_reading'},
                                   impulse={'pleasure': .12 * curiosity, 'discomfort': 0.,
                                            'arousal': .50 * curiosity})

        latest = state.get('relational_affect_latest')
        if latest and latest.get('interpretation', {}).get('hypothesis') != 'quoted':
            experience = latest.get('impulse', {})
            pleasure = max(0., experience.get('pleasure', 0.))
            # A remembered boundary or loss derives from the earlier gesture.
            # Uncertainty about someone's intention supplies no adverse event.
            uncertain = latest.get('appraisal', {}).get('uncertainty_discomfort', 0.)
            discomfort = max(0., experience.get('discomfort', 0.) - uncertain)
            if max(pleasure, discomfort) >= .10:
                interpretation = 'valued_contact_recalled' if pleasure >= discomfort else 'unease_recalled'
                yield dict(kind='relational_recollection', concern_id='relationship',
                           signature=[latest['signal'], latest['evidence']['quote']],
                           source_ids=[latest['id']], evidence_refs=[],
                           person=latest['person'],
                           thought={'interpretation': interpretation},
                           impulse={'pleasure': min(.12, .25 * pleasure),
                                    'discomfort': min(.10, .22 * discomfort),
                                    'arousal': min(.10, .20 * max(pleasure, discomfort))})
        yield from primary_recollections(state)

    def reflect_pending(self, session):
        """Give one retained implication affective weight without another encounter."""
        from psyche.local_cognitive_kernel import key

        state = self.kernel.state(session)
        experience_home = self.kernel.continuity.home(session)
        preference_state = self.kernel.state(experience_home) if experience_home != session else state
        candidates = list(self._reflection_candidates(state, preference_state))
        if not candidates:
            return None
        with self.kernel.db._get_connection() as conn:
            person = self._participant(conn, session, None)
            if person is None:
                return None
            now = time.time()
            cycle = current_cycle()
            for candidate in candidates:
                concern = candidate['concern_id']
                reflection_id = 'affect_reflection_' + key([session, person, concern, candidate['kind'],
                                                           candidate['signature']])
                if conn.execute('SELECT 1 FROM kernel_affect_reflections WHERE id=?', (reflection_id,)).fetchone():
                    continue
                if not self._verify_reflection(conn, session, person, candidate):
                    continue
                previous = _recent_reflections(conn, session, person, now, 8, concern)
                habituation = sum(2 ** (-affect_age(now, row['formed_at'])
                                         / REFLECTION_HALF_LIFE_SECONDS) for row in previous)
                damping = 1 + .30 * habituation
                baseline = candidate.get('baseline_impulse', candidate['impulse'])
                if max(baseline.values()) / damping < .02:
                    continue
                impulse = {name: value / damping for name, value in candidate['impulse'].items()}
                if not conn.in_transaction:
                    conn.execute('BEGIN IMMEDIATE')
                    if person != self._participant(conn, session, None):
                        return None
                    if not self._verify_reflection(conn, session, person, candidate):
                        continue
                sources = candidate['source_ids']
                reflection = dict(id=reflection_id, formed_at=now, kind=candidate['kind'],
                                  thought=candidate['thought'], concern_id=concern, source_ids=sources,
                                  evidence_refs=list(dict.fromkeys([*sources, *candidate['evidence_refs']])),
                                  person=person, impulse=impulse, habituation=habituation,
                                  epistemic_status='internal_appraisal')
                if cycle is not None:
                    reflection['formed_cycle'] = cycle
                serialized = json.dumps(reflection, ensure_ascii=False, allow_nan=False)
                result = conn.execute('INSERT OR IGNORE INTO kernel_affect_reflections VALUES (?,?,?,?,?,?)',
                                      (reflection_id, session, person, concern, now, serialized))
                if result.rowcount:
                    if candidate["kind"] == "reading_recollection":
                        self._record_reading_appraisal(conn, session, experience_home, reflection)
                        conn.execute("UPDATE kernel_affect_reflections SET reflection_json=? WHERE id=?",
                                     (json.dumps(reflection, ensure_ascii=False, allow_nan=False), reflection_id))
                    conn.execute('INSERT INTO kernel_transitions VALUES (?,?,?,?,?)', (
                        reflection_id, session, 'internal_affect_reflected',
                        json.dumps(reflection, ensure_ascii=False, allow_nan=False), now))
                    return {'handled': True, 'action': 'reflect_affect', 'reflection': reflection, 'model_calls': 0}
        return None

    def _verify_reflection(self, conn, session, person, candidate):
        from psyche.kernel_primary_affect import verify_primary_recollection

        binding = conn.execute('''SELECT created_at FROM session_bindings
            WHERE internal_session_id=? AND enabled=1''', (session,)).fetchone()
        binding_created_at = binding[0] if binding else 0
        if candidate['kind'] == 'reading_recollection':
            return self._verify_reading(conn, session, candidate, binding_created_at)
        if candidate['kind'] == 'primary_recollection':
            return verify_primary_recollection(conn, session, candidate)
        sources = candidate['source_ids']
        return bool(sources) and candidate.get('person', person) == person and all(conn.execute(
            """SELECT 1 FROM kernel_inputs
                WHERE session_id=? AND source_id=? AND origin='external'
                AND (created_at>=? OR EXISTS (SELECT 1 FROM inbound_events WHERE event_id=?))""",
            (session, source_id, binding_created_at, source_id),
        ).fetchone() and self._participant(conn, session, source_id) == person for source_id in sources)

    @staticmethod
    def _verify_reading(conn, session, candidate, binding_created_at):
        thought = candidate['thought']
        row = conn.execute("""SELECT result_json FROM actions
            WHERE session_id=? AND action_id=? AND tool_name='read_file' AND status='success' AND timestamp>=?""",
                           (session, thought['receipt_id'], binding_created_at)).fetchone()
        if not row or not row[0]:
            return False
        receipt = json.loads(row[0])
        result = receipt.get('result') or {}
        content = result.get('content')
        return (receipt.get('action_id') == thought['receipt_id'] and receipt.get('success') is True
                and isinstance(content, str) and thought['topic'] in content)

    @staticmethod
    def _record_reading_appraisal(conn, session, home, reflection):
        """Ground the recollection's enjoyment in the actual resource and excerpt."""
        from psyche.experiential_continuity import identity

        thought = reflection["thought"]
        resource_id, receipt_id = thought.get("resource_id"), thought["receipt_id"]
        if not resource_id:
            return
        source = conn.execute("SELECT kernel_json FROM cognitive_sessions WHERE session_id=?", (session,)).fetchone()
        selected = conn.execute("""SELECT params_json,result_json FROM actions
            WHERE session_id=? AND action_id=? AND tool_name='read_file' AND status='success'""",
                                (session, receipt_id)).fetchone()
        if not source or not selected or not all(selected):
            return
        state = json.loads(source[0])
        resource = state.get("entities", {}).get(resource_id, {})
        path = resource.get("path")
        params, receipt = (json.loads(field) for field in selected)
        result = receipt.get("result") or {}
        path_matches = (resource.get("kind") == "file" and bool(path)
                        and resource_id == "resource_" + identity("file:" + path)
                        and params.get("path") == path)
        if (not path_matches or receipt.get("success") is not True or result.get("truncated")
                or result.get("error") or result.get("exists") is False):
            return
        contact = next((row for row in state.get("contact_experiences", ())
                        if row.get("receipt_id") == receipt_id and row.get("resource") == resource_id
                        and row.get("success") and not row.get("reading_incomplete")), None)
        if not contact or (contact.get("preference_object")
                           and contact["preference_object"] != resource.get("preference_object")):
            return
        excerpts = [observation["quote"] for need in state.get("needs", ())
                    if need.get("topic") == contact["topic"]
                    for fingerprint, observation in need.get("knowledge", {}).items()
                    if fingerprint in contact.get("new_observations", ())
                    and observation.get("resource") == resource_id
                    and observation.get("receipt_id") == receipt_id and observation.get("quote")
                    and observation["quote"] in result["content"]]
        if not excerpts:
            return
        if home != session:
            previous = conn.execute("SELECT kernel_json FROM cognitive_sessions WHERE session_id=?", (home,)).fetchone()
            if not previous:
                return
            state = json.loads(previous[0])
        object_id = contact.get("preference_object") or resource_id
        impulse = reflection["impulse"]
        changed = object_preference.record_experience(
            state, object_id, receipt_id, pleasure=impulse["pleasure"], discomfort=impulse["discomfort"],
            source_id=reflection["id"], context={"kind": "reading_recollection", "resource_id": resource_id,
                                                  "path": path, "excerpts": excerpts},
        )
        if changed:
            state["version"] += 1
            conn.execute("UPDATE cognitive_sessions SET kernel_json=?,updated_at=? WHERE session_id=?",
                         (json.dumps(state, ensure_ascii=False), reflection["formed_at"], home))
        reflection["object_appraisal"] = {"object_id": object_id, "receipt_id": receipt_id, "recorded": changed}

    def internal_feeling(self, session, now, *, source_id=None):
        """Read the decaying contributions of the session's recent recollections."""
        with self.kernel.db._get_connection() as conn:
            if source_id is not None and not conn.execute(
                "SELECT 1 FROM kernel_inputs WHERE session_id=? AND source_id=? AND origin='external'",
                (session, source_id),
            ).fetchone():
                return None
            person = self._participant(conn, session, source_id)
            recent = list(_recent_reflections(conn, session, person, now, 7))
            latest_contact = float('-inf')
            if any(r['kind'] == 'relational_recollection' for r in recent):
                latest_contact = max((e['at'] for e in self._ledger(conn).get('events', {}).values()
                                      if e['person'] == person and e.get('evidence', {}).get('session') == session
                                      and e['at'] <= now),
                                     default=latest_contact)
        feeling = {'pleasure': 0., 'discomfort': 0., 'arousal': 0.}
        contributing = []
        refs = []
        for r in recent:
            if r['kind'] == 'relational_recollection' and r['formed_at'] < latest_contact:
                continue
            decay = 2 ** (-affect_age(now, r['formed_at'])
                          / REFLECTION_HALF_LIFE_SECONDS)
            if max(r['impulse'].values()) * decay < .01:
                continue
            contributing.append(r)
            refs.extend(r['evidence_refs'])
            for name, level in feeling.items():
                feeling[name] = level + (1. - level) * r['impulse'][name] * decay
        if not contributing:
            return None
        return {**contributing[0], 'feeling': feeling, 'contributing_ids': [r['id'] for r in contributing],
                'evidence_refs': list(dict.fromkeys(refs))}

    @staticmethod
    def _ledger(conn):
        row = conn.execute("SELECT ledger_json FROM kernel_relational_affect WHERE id=1").fetchone()
        return json.loads(row[0]) if row else {}

    @staticmethod
    def _admission_order(conn, row):
        evidence = row["evidence"]
        ordinal = evidence.get("admission_rowid")
        if ordinal is None:
            admitted = conn.execute("SELECT rowid FROM kernel_inputs WHERE source_id=?", (row["id"],)).fetchone()
            ordinal = admitted[0] if admitted else 0
        return evidence["received_at"], ordinal

    def _owner(self, conn, session):
        from psyche.local_cognitive_kernel import key
        from psyche.native_personality import parameters

        configured = getattr(parameters(self.kernel), "relational_affect_owner", None)
        if configured is None:
            return None
        engine = getattr(self.kernel.orch, "deliberation_engine", None)
        host = getattr(engine, "host_session_id", None)
        if host and host != session:
            return None
        trusted = getattr(self.kernel, 'native_owner_binding', None)
        required_keys = {value for value in (configured.binding_key, trusted) if value is not None}
        if not required_keys and not host:
            return None
        rows = conn.execute(
            "SELECT binding_key,channel,bot_account,sender_id FROM session_bindings "
            "WHERE internal_session_id=? AND enabled=1", (session,),
        ).fetchall()
        if len(rows) != 1:
            return None
        binding = rows[0]
        if (binding["bot_account"] == binding["sender_id"]
                or required_keys and required_keys != {binding["binding_key"]}):
            return None
        identity = tuple(binding[name] for name in ("channel", "bot_account", "sender_id"))
        return {"display_name": configured.display_name, "role": "owner",
                "initial_closeness": configured.initial_closeness, "admiration": configured.admiration,
                "person": "peer_" + key(identity),
                "source_id": "configured_owner:" + key([configured.model_dump(), identity])}

    def sync_owner(self, session, state):
        """Reflect the current configured relationship in trusted role metadata."""
        with self.kernel.db._get_connection() as conn:
            owner = self._owner(conn, session)
        projection = state.get("relational_affect", {})
        prior = projection.get("owner")
        entity = next((entity for entity in state["entities"].values()
                       if entity.get("role") == "interlocutor"
                       and entity.get("identity_basis") == "explicit_session_binding"), None)
        if not owner:
            if prior:
                projection.pop("owner")
            if entity and "name_before_owner_config" in entity:
                entity["name"] = entity.pop("name_before_owner_config")
                return True
            return prior is not None
        state.setdefault("relational_affect", {})["owner"] = owner
        if entity and entity.get("name") != owner["display_name"]:
            entity.setdefault("name_before_owner_config", entity.get("name", ""))
            entity["name"] = owner["display_name"]
            return True
        return prior != owner

    def owner_for_answer(self, session, source_id):
        with self.kernel.db._get_connection() as conn:
            owner = self._owner(conn, session)
            if not owner:
                return None
            admitted = conn.execute(
                "SELECT text FROM kernel_inputs WHERE session_id=? AND source_id=? AND origin='external'",
                (session, source_id),
            ).fetchone()
            native = conn.execute("SELECT speaker_id FROM kernel_native_turns WHERE source_id=? AND session_id=?",
                                  (source_id, session)).fetchone()
            web_speakers = self.kernel.contact._web_speakers(conn, session)
            if native and web_speakers and native['speaker_id'] not in web_speakers:
                return None
            if admitted and self._participant(conn, session, source_id, admitted["text"]) == owner["person"]:
                return owner
        return None

    def adopt_object_evaluation(self, session, state, source_id, text, annotation, mapping):
        """Use a directly reported evaluation and its independent relational history."""
        if not isinstance(annotation, dict) or set(annotation) != {"object", "quote"}:
            return None
        proposed = annotation["object"]
        if (not isinstance(proposed, str) or annotation["quote"] != text.strip()
                or source_id in state.get("attachments", {})):
            return None
        match = _OBJECT_EVALUATION.fullmatch(annotation["quote"])
        object_id = mapping.get(proposed)
        entity = state["entities"].get(object_id, {})
        label = match["label"].strip() if match else ""
        if label.startswith("《") and label.endswith("》"):
            label = label[1:-1].strip()
        if (not match or not label or not object_id or entity.get("name") != label
                or entity.get("role") or entity.get("reference_candidates")
                or entity.get("context", {}).get("world")
                or any(eid != object_id and other.get("name") == label
                       for eid, other in state["entities"].items())):
            return None
        with self.kernel.db._get_connection() as conn:
            admitted = self._authenticated_input(conn, session, source_id)
            if not admitted or admitted["text"].strip() != text.strip():
                return None
            speaker = self._participant(conn, session, source_id, text)
            if not speaker:
                return None
            owner = self._owner(conn, session)
            if owner and owner["person"] != speaker:
                owner = None
            admitted_order = (admitted["created_at"], admitted["admission_rowid"])
            closeness_change, relationship_sources = self._learned_closeness(
                conn, session, speaker, admitted_order, established=owner is not None,
            )
        if owner:
            closeness = max(0., min(1., owner["initial_closeness"] + closeness_change))
            affinity = .5 * closeness + .5 * owner["admiration"]
        else:
            affinity = max(0., .65 * closeness_change)
        prior = state.get("social_object_evaluations", {}).get(speaker, {}).get(object_id)
        if not prior:
            legacy = state.get("owner_object_evaluations", {}).get(object_id)
            if legacy and legacy["person"] == speaker:
                prior = legacy
        if prior and (prior["source_id"] == source_id or tuple(prior["admission_order"]) >= admitted_order):
            return None
        if prior and prior.get("anchor_id"):
            object_preference.revoke_association(
                state, object_id, prior["anchor_id"], prior["source_id"], revocation_id=source_id,
            )
        stance = match["stance"]
        report = {"source_id": source_id, "admission_order": admitted_order, "person": speaker,
                  "stance": stance, "quote": annotation["quote"], "object_id": object_id,
                  "relationship_sources": relationship_sources, "closeness_change": closeness_change}
        if affinity and stance not in ("不再喜欢", "不再推荐"):
            from psyche.local_cognitive_kernel import key

            anchor = "social_object_appraisal_" + key([speaker, source_id, object_id])
            positive = stance in ("喜欢", "推荐")
            object_preference.record_experience(
                state, anchor, source_id, source_id=owner["source_id"] if owner else None,
                pleasure=affinity if positive else 0., discomfort=0. if positive else affinity,
                required_sources=relationship_sources, context={"kind": "confirmed_peer_stance", **report},
            )
            object_preference.associate(state, object_id, anchor, source_id)
            report["anchor_id"] = anchor
        state.setdefault("social_object_evaluations", {}).setdefault(speaker, {})[object_id] = report
        return report

    def _authenticated_input(self, conn, session, source_id):
        web_speakers = self.kernel.contact._web_speakers(conn, session)
        if web_speakers:
            native = conn.execute("""SELECT i.rowid AS admission_rowid,i.text,i.created_at,t.speaker_id
                FROM kernel_inputs i JOIN kernel_native_turns t ON t.source_id=i.source_id AND t.session_id=i.session_id
                WHERE i.session_id=? AND i.source_id=? AND i.origin='external'""", (session, source_id)).fetchone()
            if native and native['speaker_id'] in web_speakers:
                return native
        row = conn.execute(
            """SELECT i.rowid AS admission_rowid,i.text,i.created_at,b.content
            FROM kernel_inputs i JOIN inbound_events b ON b.event_id=i.source_id
            WHERE i.session_id=? AND i.source_id=? AND i.origin='external'""", (session, source_id),
        ).fetchone()
        return row if row and row["text"].strip() == row["content"].strip() else None

    def _learned_closeness(self, conn, session, speaker, before, *, established):
        # The ledger's relationship field is a baseline. Retained shifts in
        # openness and boundary response provide the experiential component.
        history = []
        events = self._ledger(conn).get("events", {})
        for row in events.values():
            evidence = row.get("evidence", {})
            if (row.get("person") != speaker or evidence.get("session") != session
                    or not row.get("changed") or row.get("duplicate_of")):
                continue
            admitted = self._authenticated_input(conn, session, row["id"])
            quote = evidence.get("quote")
            if (not admitted or not quote
                    or quote.strip().rstrip("。！？.!?") != admitted["text"].strip().rstrip("。！？.!?")
                    or self._participant(conn, session, row["id"], quote) != speaker):
                continue
            order = (admitted["created_at"], admitted["admission_rowid"])
            if order < before:
                history.append((order, row))
        clarifications = {row["interpretation"]["clarifies"]: row
                          for _, row in sorted(history) if row["signal"] == "clarification"}
        shifts = []
        seen = set()
        for _, row in sorted(history, reverse=True):
            if (row["signal"] == "clarification" or row["context"] not in ("direct", "repeated")
                    or row["interpretation"]["evidence_hypothesis"] != "sincere"):
                continue
            clarification = clarifications.get(row["id"])
            if clarification and clarification["feedback"]["meaning"] != "sincere":
                continue
            quote = row["evidence"]["quote"].strip()
            if quote in seen:
                continue
            seen.add(quote)
            shift = row["openness_change"]
            if row["signal"] in ("criticism", "withdrawal"):
                shift -= .18 * row["appraisal"]["wish_discomfort"]
            if shift:
                sources = [row["id"], clarification["id"]] if clarification else [row["id"]]
                shifts.append((shift, sources))
        # A single encouraging line cannot establish an ongoing relationship.
        if not established and sum(shift > 0 for shift, _ in shifts) < 2:
            return 0., []
        return (max(-.45, min(.45, sum(shift for shift, _ in shifts))),
                list(dict.fromkeys(sid for _, sources in shifts for sid in sources)))

    @staticmethod
    def _participant(conn, session, source_id, fragment=None):
        from psyche.local_cognitive_kernel import key

        inbound = conn.execute(
            "SELECT channel,bot_account,sender_id,session_type,content "
            "FROM inbound_events WHERE event_id=?", (source_id,),
        ).fetchone()
        bindings = conn.execute(
            "SELECT channel,bot_account,sender_id FROM session_bindings "
            "WHERE internal_session_id=? AND enabled=1", (session,),
        ).fetchall()
        if inbound:
            if inbound["session_type"] != "private" or (fragment and fragment not in inbound["content"]):
                return None
            identity = tuple(inbound[name] for name in ("channel", "bot_account", "sender_id"))
            if identity[1] == identity[2] or not any(tuple(binding) == identity for binding in bindings):
                return None
        elif bindings:
            identities = {tuple(binding) for binding in bindings}
            if len(identities) != 1:
                return None
            identity = identities.pop()
            if identity[1] == identity[2]:
                return None
        else:
            identity = ("internal_session", session)
        return "peer_" + key(identity)

    @staticmethod
    def _annotation(text, annotation):
        from psyche.local_symbolization import language_units

        allowed = {"direction", "signal", "context", "quote", "unit", "clarifies", "meaning",
                   "reported_aim", "aim_quote"}
        modifier_keys = {key for name in CONTEXT_MODIFIERS for key in (name, name + "_quote")}
        if (not isinstance(annotation, dict) or annotation.keys() - (allowed | modifier_keys)
                or annotation.get("direction") != "interlocutor_to_self"):
            raise ValueError("unsupported annotation or direction")
        signal, context = annotation.get("signal"), annotation.get("context")
        if not isinstance(signal, str) or signal not in SIGNALS:
            raise ValueError("unsupported relational signal")
        if not isinstance(context, str) or context not in CONTEXTS:
            raise ValueError("unsupported relational context")
        quote, unit = annotation.get("quote"), annotation.get("unit")
        units = language_units(text)
        if (not isinstance(quote, str) or not quote.strip() or type(unit) is not int
                or not 0 <= unit < len(units) or quote not in units[unit]):
            raise ValueError("annotation lacks a verbatim quotation in its source unit")
        fields = {"signal": signal, "context": context, "text": quote}
        for name in CONTEXT_MODIFIERS:
            evidence_key = name + "_quote"
            if name not in annotation and evidence_key not in annotation:
                continue
            clue = annotation.get(evidence_key)
            if name not in annotation or not isinstance(clue, str) or not clue.strip() or clue not in text:
                raise ValueError("relational " + name + " requires a verbatim clue in the external fragment")
            fields[name] = annotation[name]
            fields[evidence_key] = clue
        if signal == "clarification":
            if (annotation.get("meaning") not in MEANINGS or not isinstance(annotation.get("clarifies"), str)
                    or not annotation["clarifies"]):
                raise ValueError("clarification requires a sourced earlier encounter and a reported meaning")
            fields.update(meaning=annotation["meaning"], clarifies=annotation["clarifies"])
        elif "clarifies" in annotation or "meaning" in annotation:
            raise ValueError("clarification fields require a clarification signal")
        if "reported_aim" in annotation or "aim_quote" in annotation:
            from psyche.dyadic_perspective import GOALS
            clue = annotation.get("aim_quote")
            if (signal != "clarification" or fields.get("meaning") != "sincere"
                    or annotation.get("reported_aim") not in GOALS or not isinstance(clue, str)
                    or not clue.strip() or clue not in text):
                raise ValueError("reported aim requires the speaker's own sourced clarification")
            fields.update(reported_aim=annotation["reported_aim"], aim_quote=clue)
        return fields

    def adopt(self, session, state, source_id, text, annotation, call_id):
        """Return a small audit record and update the per-session projection."""
        from psyche.local_cognitive_kernel import key
        from psyche.native_personality import parameters

        try:
            fields = self._annotation(text, annotation)
            with self.kernel.db._get_connection() as conn:
                conn.execute("BEGIN IMMEDIATE")
                admitted = conn.execute(
                    "SELECT rowid AS admission_rowid,text,created_at,origin FROM kernel_inputs WHERE session_id=? AND source_id=?",
                    (session, source_id),
                ).fetchone()
                dialogue = conn.execute(
                    "SELECT role FROM messages WHERE session_id=? AND message_id=?",
                    (session, source_id),
                ).fetchone()
                if (not admitted or admitted["origin"] != "external" or not text or text not in admitted["text"]
                        or (dialogue and dialogue["role"] != "user")
                        or source_id in state.get("attachments", {})):
                    raise ValueError("relational annotation has no matching admitted external source")
                speaker = self._participant(conn, session, source_id, text)
                if not speaker:
                    raise ValueError("source speaker not bound to the current private dialogue")
                native = conn.execute("SELECT speaker_id FROM kernel_native_turns WHERE source_id=? AND session_id=?",
                                      (source_id, session)).fetchone()
                web_speakers = self.kernel.contact._web_speakers(conn, session)
                if native and web_speakers and native['speaker_id'] not in web_speakers:
                    raise ValueError("native affect needs a verified speaker")
                ledger = self._ledger(conn)
                if fields.get("clarifies"):
                    target = ledger.get("events", {}).get(fields["clarifies"])
                    if not target or self._admission_order(conn, target) >= (
                            admitted["created_at"], admitted["admission_rowid"]):
                        raise ValueError("clarification does not cite a prior external encounter")
                card = parameters(self.kernel)
                profile = getattr(card, "relational_affect_profile", None) or {}
                affinities = getattr(card, "relational_affect_relationships", None) or {}
                affinity = affinities.get(speaker, affinities.get(session, 0.0))
                event = {"id": source_id, "person": speaker, "profile": profile,
                         "relationship": affinity, **fields}
                owner = self._owner(conn, session)
                if owner and owner["person"] == speaker:
                    event.update(configured_affinity=owner["initial_closeness"], admiration=owner["admiration"])
                existing = ledger.get("events", {}).get(source_id)
                if existing and existing.get("evidence", {}).get("input") == fields:
                    # Recovery is keyed to admitted content. A later personality
                    # configuration cannot reapply that same lived material.
                    row = existing
                    if row["person"] != speaker:
                        raise ValueError("recorded source belongs to a different speaker")
                else:
                    previous = state.get("relational_affect_latest") or {}
                    ledger, row = apply_event(ledger, event, admitted["created_at"], cycle=current_cycle())
                    row["evidence"].update(input=fields, call_id=call_id, session=session,
                                           quote=fields["text"], received_at=admitted["created_at"],
                                           admission_rowid=admitted["admission_rowid"])
                    if owner and owner["person"] == speaker:
                        row["evidence"]["affinity_source"] = owner["source_id"]
                    if (fields["signal"] in ("approach", "withdrawal")
                            and fields["context"] in ("direct", "public", "ambiguous", "repeated")):
                        from psyche.dyadic_perspective import estimate_intent
                        # Only the listener's own dispositions and the previous
                        # reading of this same person are available in real life.
                        prior = None
                        if (previous.get("person") == speaker and self._admission_order(conn, previous)
                                < (admitted["created_at"], admitted["admission_rowid"])):
                            prior = previous.get("possible_peer_aim", {}).get("weights")
                        own = {"contact": profile.get("closeness", .5),
                               "care": (ledger["people"][speaker]["relationship"] + 1) / 2,
                               "guard": profile.get("caution", .5)}
                        move = "pause" if fields["signal"] == "withdrawal" else "approach"
                        row["possible_peer_aim"] = estimate_intent(move, own, prior)
                    elif fields.get("reported_aim") and target.get("possible_peer_aim"):
                        from psyche.dyadic_perspective import weigh_gesture
                        move = "pause" if target["signal"] == "withdrawal" else "approach"
                        row["possible_peer_aim"] = weigh_gesture(
                            move, target["possible_peer_aim"]["prior"], fields["reported_aim"])
                    ledger["events"][source_id] = row
                    conn.execute('''INSERT INTO kernel_relational_affect VALUES(1,?)
                        ON CONFLICT(id) DO UPDATE SET ledger_json=excluded.ledger_json''',
                                 (json.dumps(ledger, ensure_ascii=False, allow_nan=False),))
                latest = state.get("relational_affect_latest")
                is_latest = latest is None or self._admission_order(conn, row) >= self._admission_order(conn, latest)
            if is_latest:
                state["relational_affect_latest"] = row
            projection = state.setdefault("relational_affect", {})
            if latest and latest["person"] != speaker:
                projection.pop("sources", None)
                projection.pop("people", None)
            entity_id = next((entity["id"] for entity in state["entities"].values()
                              if entity.get("role") == "interlocutor"),
                             "object_" + key([session, "interlocutor"]))
            person = ledger["people"][speaker]
            projection.setdefault("people", {})[entity_id] = {
                name: person[name] for name in ("relationship", "disclosure_tendency", "feeling", "updated_at")
            }
            projection["people"][entity_id]["person"] = speaker
            if "affect_balance" in person:
                projection["people"][entity_id]["affect_balance"] = person["affect_balance"]
            active = state["relational_affect_latest"]
            if active["person"] == speaker and active.get("possible_peer_aim"):
                projection["people"][entity_id]["possible_peer_aim"] = active["possible_peer_aim"]
            if row["signal"] != "clarification" and state["relational_affect_latest"]["person"] == speaker:
                references = projection.setdefault("sources", {})
                references[row["id"]] = row["evidence"]["quote"]
            return {"status": "already_recorded" if existing else "recorded", "id": source_id,
                    "choice": row["choice"]}
        except ValueError as exc:
            return {"status": "rejected", "id": source_id, "reason": str(exc)}

    def self_evidence(self, session, state, source_id, now):
        latest = state.get("relational_affect_latest")
        if not latest:
            return None
        with self.kernel.db._get_connection() as conn:
            person = self._participant(conn, session, source_id)
            if person != latest["person"]:
                return None
            ledger = self._ledger(conn)
        return current_feeling(ledger, person, now)

    def references(self, session, state, source_id):
        latest = state.get("relational_affect_latest")
        if not latest:
            return []
        with self.kernel.db._get_connection() as conn:
            if self._participant(conn, session, source_id) != latest["person"]:
                return []
        sources = state.get("relational_affect", {}).get("sources", {})
        return [{"source_id": sid, "quote": quote}
                for sid, quote in list(sources.items())[-5:] if sid != source_id]
