"""Decide whether a presently derivable conclusion belongs in the conversation."""

from psyche import dialogue_time, kernel_communication_affect


def _question(reasoning, head):
    opposite = ('-' if head.startswith('+') else '+') + head[1:]
    return reasoning['questions'].get(head) or reasoning['questions'].get(opposite) or {}


class GroundedExpressionChoice:
    def __init__(self, kernel, session, reasoning, now, candidates):
        self.kernel, self.session, self.reasoning, self.now = kernel, session, reasoning, now
        self.state = kernel.state(session)
        self.person = next((eid for eid, entity in self.state['entities'].items()
                            if entity.get('role') == 'interlocutor'), None)
        needed = {source for candidate in candidates for source in candidate['sources']}
        needed.update(question['source'] for candidate in candidates
                      if (question := _question(reasoning, candidate.get('question_head', candidate['head']))))
        with kernel.db._get_connection() as conn:
            self.speakers = kernel.contact._web_speakers(conn, session)
            binding = conn.execute("""SELECT binding_key,created_at FROM session_bindings
                WHERE internal_session_id=? AND enabled=1 AND channel='web'""", (session,)).fetchone()
            self.binding = tuple(binding) if binding and self.speakers else ()
            fields = 'source,speaker,world,received,status,web_binding_key,web_binding_at'
            self.latest = dict(conn.execute(
                f"""SELECT {fields} FROM reasoning_inbox WHERE session=? AND origin='external'
                    ORDER BY rowid DESC LIMIT 1""", (session,)).fetchone() or {})
            self.receipts = {self.latest['source']: self.latest} if self.latest else {}
            needed = sorted(needed - self.receipts.keys())
            for offset in range(0, len(needed), 400):
                batch = needed[offset:offset + 400]
                marks = ','.join('?' for _ in batch)
                self.receipts.update((row['source'], dict(row)) for row in conn.execute(
                    f"""SELECT {fields} FROM reasoning_inbox WHERE session=? AND origin='external'
                        AND source IN ({marks})""", (session,*batch)))
            mailbox = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='conversation_mail'").fetchone()
            latest_mail = conn.execute('SELECT source FROM conversation_mail ORDER BY seq DESC LIMIT 1').fetchone() if mailbox else None
            self.newer_input = bool(latest_mail and latest_mail['source'] != self.latest.get('source'))
            self.pending_dialogue = bool(conn.execute("""SELECT 1 FROM kernel_inputs
                WHERE session_id=? AND origin='external' AND status IN ('pending','native_pending') LIMIT 1""",
                (session,)).fetchone())

    def _addressable(self, source):
        receipt = self.receipts.get(source, {})
        if not self.binding or receipt.get('speaker') not in self.speakers or receipt.get('status') != 'integrated':
            return False
        if receipt.get('web_binding_key') is not None:
            return (receipt['web_binding_key'],receipt['web_binding_at']) == self.binding
        return bool(receipt.get('received') and receipt['received'] >= self.binding[1])

    def decide(self, candidate):
        latest = self.latest.get('source')
        head = candidate['head']
        base = {'head': head, 'proof': candidate['proof'], 'conclusion_sources': candidate['sources'],
                'encounter_source': latest, 'recipient': self.person or self.latest.get('speaker'),
                'binding': list(self.binding),
                'should_express': False}
        question_head = candidate.get('question_head', head).removeprefix('revision:')
        question = _question(self.reasoning, question_head)
        if question and not self._addressable(question['source']):
            question = {}
        if candidate.get('revision'):
            mode = 'correct_public_conclusion'
        elif candidate.get('asked') and question:
            mode = 'answer_current_question'
        else:
            mode = 'offer_new_connection'
        base['mode'] = mode

        def result(reason, *, express=False, **detail):
            return {**base, 'decision': 'express' if express else 'retain', 'should_express': express,
                    'reason': reason, **detail}

        if not latest or not self._addressable(latest):
            return result('no_current_bound_encounter')
        if any(source in self.receipts and not self._addressable(source) for source in candidate['sources']):
            return result('source_outside_current_contact')
        preference = self.kernel.social.preference(self.state, self.person)
        if self.state.get('dialogue', {}).get('closed') or preference == 'silence':
            return result('explicit_contact_boundary', preference=preference)
        if mode == 'answer_current_question':
            if latest == question['source'] or latest in candidate['sources']:
                return result('bound_question_and_supported_answer', express=True, question_source=question['source'])
            return result('question_not_current', question_source=question['source'])
        if preference == 'ask_first':
            return result('explicit_contact_boundary', preference=preference)
        if self.newer_input:
            return result('newer_external_input_waiting')
        if mode == 'correct_public_conclusion':
            prior = self.reasoning['expressions'].get(head.removeprefix('revision:'), {})
            message = self.kernel.db.get_message(prior['message_id'], self.session) if prior.get('message_id') else None
            prior_binding = prior.get('expression_choice', {}).get('binding')
            if message and (prior_binding == list(self.binding) or
                            prior_binding is None and latest in candidate['sources']):
                return result('revise_previously_shared_claim', express=True, previous_expression=prior['message_id'])
            return result('no_confirmed_public_claim_to_correct')
        if self.reasoning.get('expression_turn') != latest:
            return result('no_active_turn_for_elective_expression')
        if not candidate.get('inferred') or latest not in candidate.get('factual_sources', candidate['sources']):
            return result('no_connection_to_current_material')
        # An unasked inference is a possible topic, not a request or a
        # sufficient reason to interrupt ongoing conversational work.
        occupied = (self.pending_dialogue or dialogue_time.awaiting(self.state)
                    or any(row.get('status') == 'open' and row.get('mode') == 'answer'
                           and not row.get('internal') for row in self.state['needs']))
        if occupied:
            return result('conversation_has_an_unfinished_purpose')
        if any(source.startswith('shelf_study_') for source in candidate['sources']):
            return result('private_study_context')
        own = self.state.get('self_id')
        orientation = [row for row in self.kernel.social.active(self.state, 'values')
                       if row['subject'] == own and row['value'] in ('understanding', 'connection')]
        if not orientation:
            return result('no_owned_reason_to_start_expression')
        drive = self.kernel.orch.id_engine.state.drives
        contact = kernel_communication_affect.approach(
            self.kernel, self.state, self.person, orientation, now=self.now, session=self.session)
        values = {row['value'] for row in orientation}
        mood = self.kernel.orch.situation_engine.store.load_affect_state(self.now)
        initiative = ((drive.eros_connection if 'connection' in values else 0.)
                      + (.45 * drive.eros_curiosity if 'understanding' in values else 0.)
                      + .50 * mood.valence - mood.social_caution)
        if contact:
            initiative = contact['margin']
        alternatives = {'speak': initiative, 'leave_space': drive.thanatos_nirvana,
                        'continue_private': drive.thanatos_compulsion}
        speak = initiative > max(alternatives['leave_space'], alternatives['continue_private'])
        return result('elective_expression_comparison', express=speak, alternatives=alternatives,
                      drive=drive.model_dump(), mood=mood.to_dict(), contact=contact,
                      orientation_sources=[row['source_id'] for row in orientation])
