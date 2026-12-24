"""Keep a request connected to its interpretation, work and actual outcome.

Language proposes local meanings; the kernel decides whether those meanings
were adopted, need clarification, lack an operation, or have an observed result.
"""
from collections import Counter
import json
import re
import time
from psyche.local_symbolization import language_units


_WORD_RETENTION = re.compile(
    r'\s*(?P<request>(?:请你|请|你)?(?:先)?(?P<remember>记(?:住|下))'
    r'(?P<target>(?:这|那)(?:个)?(?:词|词语|词汇|单词))(?:吧)?)'
    r'(?:[，,]\s*(?P<expectation>(?P<later>以后|之后)(?:你)?(?:会|可以)?慢慢'
    r'(?P<understand>理解|明白)的?))?\s*[。！!；;]?\s*'
)


class KernelRequests:
    def __init__(self,kernel):self.k=kernel

    def recover_followups(self):
        """Locally recover a last short topic integrated by the older adopter."""
        with self.k.db._get_connection() as c:
            rows=c.execute("""SELECT i.* FROM kernel_inputs i WHERE i.origin='external' AND i.status='integrated'
                AND NOT EXISTS(SELECT 1 FROM kernel_inputs newer WHERE newer.session_id=i.session_id
                    AND newer.origin='external' AND newer.created_at>i.created_at)""").fetchall()
        for row in rows:
            state=self.k.state(row['session_id'])
            existing=[n for n in state['needs'] if n.get('source_id')==row['source_id']]
            with self.k.db._get_connection() as c:
                restored={nid for r in c.execute("SELECT detail_json FROM kernel_transitions WHERE session_id=? AND kind='dialogue_question_context_restored'",(row['session_id'],))
                    for nid in json.loads(r[0]).get('needs',[])}
            repaired=[]
            for need in existing:
                label=need.get('quote','').strip(' \r\n。！？!?，,「」“”"')
                short_topic=bool(label and not any(a.get('source_id')==row['source_id'] for a in state.get('assertions',[]))
                    and any(state['entities'].get(t,{}).get('name')==label for t in need.get('topic_ids',[])))
                if not short_topic and need['id'] in restored and need.get('question_context')==need.get('prior_material') and need.get('question_context'):
                    old=need.pop('question_context')
                    need['withdrawn_context_link']={'text':old,'reason':'complete_statement_is_not_a_bare_topic'}
                    if not need.get('expression_receipt'):
                        if need.get('draft'):need.setdefault('unadopted_expressions',[]).append({'text':need['draft'],'reason':['incorrect_recovered_question_context']})
                        need.pop('draft',None);need.pop('draft_signature',None);need.pop('expression_frame',None)
                        need.update(status='open',phase='consider',retry_after=0)
                    self.k.save(row['session_id'],state,'dialogue_context_link_withdrawn',{'need_id':need['id'],'reason':'complete_statement_is_not_a_bare_topic'})
                if short_topic and need.get('prior_material') and not need.get('question_context'):
                    need['question_context']=need['prior_material'];repaired.append(need['id'])
                    if need.get('draft'):
                        need.setdefault('previous_expressions',[]).append({'text':need['draft'],'receipt':need.get('expression_receipt')})
                        self.k.supersede(need,'question_context_completed')
                        need.update(status='open',phase='consider',autonomous_revision=True)
                        need.pop('draft',None);need.pop('draft_signature',None)
            if repaired:self.k.save(row['session_id'],state,'dialogue_question_context_restored',{'needs':repaired})
            if existing:continue
            with self.k.db._get_connection() as c:
                call=c.execute('SELECT call_id,output_text FROM local_symbolization_calls WHERE source_id=? AND error IS NULL ORDER BY created_at DESC LIMIT 1',
                               (row['source_id'],)).fetchone()
            if not call:continue
            try:proposal=json.loads(call['output_text'])
            except (ValueError,TypeError):continue
            if not isinstance(proposal,dict):continue
            formed=self.adopt(state,proposal,row['text'],row['source_id'],call['call_id'])
            if formed:self.k.save(row['session_id'],state,'dialogue_followup_recovered',{'source_id':row['source_id'],'formed_needs':formed})

    def adopt(self,state,proposal,text,source,call):
        from psyche.local_cognitive_kernel import key
        units=language_units(text);requests=state.setdefault('requests',{})
        retention=self.adopt_word_retention(state, units, source, call)
        if retention:
            proposal={**proposal, 'coverage':[entry for entry in proposal.get('coverage', [])
                if entry.get('unit') not in retention]}
        formed=list(retention.values())
        formed.extend(self.close_topic(state,proposal,text,source,call))
        formed.extend(self.followup(state,proposal,text,source,call));current=[]
        for entry in proposal.get('coverage',[]):
            index=entry.get('unit')
            if (entry.get('kind') not in ('request','question') and not entry.get('contextual_request')) or not isinstance(index,int) or not 0<=index<len(units):continue
            quote=units[index];rid='request_'+key([source,quote,index])
            if rid in requests:
                if entry.get('kind') == 'request':
                    self.retain_learning(state, requests[rid])
                current.append(rid);continue
            needs=[n['id'] for n in state['needs'] if n.get('source_id')==source and n.get('quote') and n['quote'] in quote]
            updates=[r for r in state['relations']+state.get('assertions',[]) if r.get('source_id')==source
                and r.get('predicate') in ('expression_preference','expression_style') and r.get('quote') and r['quote'] in quote]
            targets={n.get('expected') for n in proposal.get('needs',[]) if n.get('mode')=='withdraw'
                and n.get('unit')==index and isinstance(n.get('expected'),str)}
            withdrawals=[n['id'] for n in state['needs'] if n.get('withdrawal_source')==source and n['id'] in targets]
            record={'id':rid,'source_id':source,'quote':quote,'call_id':call,'need_ids':needs,
                'context_source_id':proposal.get('dialogue_continuation_of'),
                'treatment':'needs' if needs else 'preference_applied' if updates else 'withdrawal_applied' if withdrawals else 'unresolved_interpretation',
                'created_at':time.time()}
            if not needs and not updates and not withdrawals:
                need=self.clarification(state,rid,source,quote,'尚未确定你希望处理的对象和具体内容')
                record['need_ids']=[need['id']];formed.append(need['id'])
            requests[rid]=record;current.append(rid)
            if entry.get('kind') == 'request':
                self.retain_learning(state, record)
        parent=proposal.get('continuation_of')
        if parent in requests and current:
            previous=requests[parent]
            if previous['source_id']!=source and (proposal.get('dialogue_continuation_of')==previous['source_id'] or self.outcome(state,previous)['state'] in ('awaiting_clarification','blocked')):
                previous['continued_by']=current
                for need in state['needs']:
                    if need['id'] in previous['need_ids'] and need['status']!='superseded':
                        self.k.supersede(need,current)
        formed.extend(self.engage(state,proposal,text,source,call) or [])
        # Applying a style correction and continuing the same conversation is
        # one encounter, not an unknown factual query plus another invitation.
        style=any(a.get('source_id')==source and a.get('predicate')=='expression_style' and a.get('status')=='active'
                  for a in state.get('assertions',[]))
        conversational=[n for n in state['needs'] if n.get('source_id')==source and n.get('mode')=='answer'
            and n.get('predicate') in ('expression_style','conversation')]
        if style:
            for need in conversational:need.update(mode='attention',response_kind='continue_conversation')
        return formed

    @staticmethod
    def has_word_retention(text):
        return any(_WORD_RETENTION.fullmatch(unit) for unit in language_units(text))

    @staticmethod
    def word_retention_packet(text):
        """Interpret a complete, narrowly recognized directive without a model."""
        units = language_units(text)
        if units and all(_WORD_RETENTION.fullmatch(unit) for unit in units):
            return {'entities': [], 'assertions': [], 'relations': [], 'needs': [],
                    'coverage': [{'unit': i, 'kind': 'request'} for i in range(len(units))]}
        return None

    @staticmethod
    def word_retention_graph(text, catalog):
        """Build a source-local graph for a complete recognized directive."""
        fragments = language_units(text)
        matches = [_WORD_RETENTION.fullmatch(fragment) for fragment in fragments]
        if not matches or not all(matches):
            return None

        def anchored(match, field, offset):
            quote = match[field]
            start = offset + match.start(field)
            occurrence = 0
            position = text.find(quote)
            while position < start:
                occurrence += 1
                position = text.find(quote, position+1)
            return {'quote':quote,'occurrence':occurrence}

        def predicate(node_id, anchor):
            node = {'id':node_id,'kind':'concept',**anchor}
            if any(t['label'] == anchor['quote'] and 'roles_seen' in t for t in catalog.values()):
                # Exact surface identity alone cannot choose among catalog meanings.
                node['identity'] = 'unresolved'
            return node

        nodes, units = [], []
        cursor = 0
        for index, (fragment, match) in enumerate(zip(fragments, matches)):
            offset = text.index(fragment, cursor)
            cursor = offset + len(fragment)
            action, target, later, understand = (prefix+str(index) for prefix in ('remember','target','later','understand'))
            roles = {'agent':'@addressee','patient':target}
            nodes.extend([predicate(action,anchored(match,'remember',offset)),
                          {'id':target,'kind':'concept','identity':'unresolved',**anchored(match,'target',offset)}])
            units.append({'id':'request'+str(index),'act':'request','form':'event','mode':'plain',
                          'polarity':'positive','predicate':action,'roles':roles,
                          'links':{'before':['expectation'+str(index)]} if match['expectation'] else {},
                          **anchored(match,'request',offset)})
            if match['expectation']:
                roles = {'experiencer':'@addressee','target':target,'time':later}
                nodes.extend([predicate(understand,anchored(match,'understand',offset)),
                              {'id':later,'kind':'time',**anchored(match,'later',offset)}])
                units.append({'id':'expectation'+str(index),'act':'tell','form':'event','mode':'possible',
                              'polarity':'positive','predicate':understand,'roles':roles,'links':{},
                              **anchored(match,'expectation',offset)})
        return {'nodes':nodes,'units':units}

    def without_word_retention_units(self, state, source, text, proposal):
        units = language_units(text)
        handled = {i for i, unit in enumerate(units) if _WORD_RETENTION.fullmatch(unit)}
        if not handled or self.word_antecedents(state, source) is None:
            return proposal

        def handled_row(row):
            indexes = {i for i, unit in enumerate(units) if row.get('quote') and row['quote'] in unit}
            index = row.get('unit')
            return index in handled and index in indexes or bool(indexes and indexes <= handled)

        return {**proposal, **{field:[row for row in proposal.get(field, []) if not handled_row(row)]
                              for field in ('needs','assertions','relations')}}

    def word_antecedents(self, state, source):
        """Read actual nearby peer inputs and match their adopted concepts."""
        with self.k.db._get_connection() as c:
            if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='conversation_mail'").fetchone():
                return None
            current = c.execute('SELECT seq FROM conversation_mail WHERE source=?', (source,)).fetchone()
            if not current:
                return None
            rows = c.execute('''SELECT m.source,m.material,i.status FROM conversation_mail m
                LEFT JOIN kernel_inputs i ON i.source_id=m.source AND
                    i.session_id=(SELECT session_id FROM kernel_inputs WHERE source_id=?)
                WHERE m.seq<? ORDER BY m.seq DESC LIMIT 2''', (source, current['seq'])).fetchall()
        candidates = {}
        for row in rows:
            if row['status'] != 'integrated':
                break
            matches = []
            for prior in state['needs']:
                quote = prior.get('quote')
                if prior.get('source_id') != row['source'] or prior.get('internal') or not quote or quote not in row['material']:
                    continue
                if goal := prior.get('learning_goal'):
                    refs = goal['topic_ids']
                elif prior.get('predicate') in ('definition', 'meaning'):
                    refs = [prior['subject']]
                else:
                    continue
                for ref in refs:
                    concept = state['entities'].get(ref, {})
                    label = concept.get('name')
                    if concept.get('kind') == 'concept' and label and label in quote:
                        evidence = {'source_id': row['source'], 'need_id': prior['id'], 'quote': quote}
                        matches.append((ref, evidence))
            if not matches:
                break
            for ref, evidence in matches:
                candidates.setdefault(ref, []).append(evidence)
        return candidates

    def adopt_word_retention(self, state, units, source, call):
        from psyche.local_cognitive_kernel import key

        matches = {i: match for i, unit in enumerate(units) if (match := _WORD_RETENTION.fullmatch(unit))}
        if not matches:
            return {}
        candidates = self.word_antecedents(state, source)
        if candidates is None:
            return {}
        formed = {}
        for index, match in matches.items():
            quote = match['request']
            rid = 'request_'+key([source, units[index], index])
            if rid in state['requests']:
                continue
            if len(candidates) == 1:
                ref, evidence = next(iter(candidates.items()))
                nid = 'word_retention_'+key([source, index])
                state['needs'].append({'id':nid,'subject':state['self_id'],'mode':'answer',
                    'predicate':'word_retention','quote':quote,'source_id':source,'call_id':call,
                    'unit':index,'status':'open','phase':'consider','last_selected':0,'failures':[],
                    'depends_on':[],'word_retention':{'state':'retained','concept_id':ref,
                        'word':state['entities'][ref]['name'],'antecedents':evidence,
                        'future_understanding':{'state':'pending','expectation_quote':match['expectation']}}})
                treatment = 'word_retained'
            else:
                need = self.clarification(state,rid,source,quote,'你说的这个词是哪一个？')
                need['selected_question'] = '你说的这个词是哪一个？'
                need['word_reference'] = {'state':'ambiguous' if candidates else 'unresolved',
                    'candidates':candidates,'expectation_quote':match['expectation']}
                nid = need['id']
                treatment = 'unresolved_interpretation'
            state['requests'][rid] = {'id':rid,'source_id':source,'quote':quote,'call_id':call,
                'need_ids':[nid],'treatment':treatment,'created_at':time.time()}
            formed[index] = nid
        return formed

    @staticmethod
    def retain_learning(state, request):
        """Bind an addressed learning directive to its original wording and concept IDs."""
        changed = False
        for need in state['needs']:
            if (need['id'] not in request['need_ids'] or need.get('learning_goal')
                    or need.get('subject') != state.get('self_id') or need.get('mode') != 'answer'):
                continue
            action = need.get('expected')
            quote = need.get('quote', '').strip().rstrip('。！!')
            if not isinstance(action, str) or not action.strip() or action not in quote:
                continue
            # Older translators returned only a generic action. Upgrade unambiguous,
            # affirmative directives; retain questions and quoted speech as recorded.
            if need['predicate'] != 'learning_goal' and not (
                    need['predicate'] in ('requested_action', 'action')
                    and action.startswith(('学会', '学习', '练习'))
                    and quote in {prefix + action for prefix in ('你要','请你','请','希望你','你需要','你应该')}):
                continue
            topic_ids = [e['id'] for e in state['entities'].values() if e.get('kind') == 'concept'
                         and e.get('source_id') == need['source_id'] and e.get('name') and e['name'] in action]
            need['learning_goal'] = {'action': action, 'topic_ids': topic_ids, 'request_id': request['id']}
            need['response_kind'] = 'acknowledge_learning_goal'
            changed = True
        return changed

    def revisit_learning_request(self, session, source, proposal):
        """Reappraise the last unanswered directive while preserving the earlier reply."""
        requested = {entry.get('unit') for entry in proposal.get('coverage', []) if entry.get('kind') == 'request'}
        if not requested:
            return
        with self.k.lock:
            state = self.k.state(session)
            repaired = []
            for request in state.get('requests', {}).values():
                if request['source_id'] != source:
                    continue
                for need in state['needs']:
                    if (need['id'] not in request['need_ids'] or need.get('unit') not in requested
                            or need.get('status') != 'satisfied' or not need.get('expression_receipt', {}).get('message_id')
                            or need.get('expression_frame', {}).get('stance') != 'unknown'):
                        continue
                    if self.retain_learning(state, {**request, 'need_ids':[need['id']]}):
                        need.update(status='open', phase='consider', autonomous_revision=True)
                        repaired.append(need['id'])
            if repaired:
                self.k.save(session, state, 'learning_request_reconsidered', {'source_id':source, 'need_ids':repaired})

    @staticmethod
    def receive_learning_example(state, prompt_source, reply_source, material):
        if material.rstrip().endswith(('？','?','吗','呢')) or material.strip(' ，,。！!\r\n') in ('比如','例如','比如说','举个例子'):
            return
        candidates = [n for n in state['needs'] if n.get('source_id') == prompt_source and n.get('learning_goal')
                      and n.get('expression_frame', {}).get('intent') == 'acknowledge_learning_goal'
                      and n.get('expression_receipt', {}).get('state') == 'stored']
        if len(candidates) == 1:
            candidates[0]['learning_goal'].setdefault('example', {'source_id':reply_source, 'quote':material})

    def close_topic(self,state,proposal,text,source,call):
        from psyche.local_cognitive_kernel import key
        formed=[]
        turns=self.dialogue_context(state,exclude_source=source).get('recent_turns',[])
        for item in proposal.get('needs',[]):
            if item.get('mode')!='withdraw' or item.get('predicate')=='reminder':continue
            target=item.get('expected')
            encounter=target=='current_dialogue'
            if target=='current_dialogue':target=turns[-1]['source_id'] if turns else None
            if target not in {t['source_id'] for t in turns}:continue
            targets=[n for n in state['needs'] if n.get('source_id')==target and n.get('mode')=='answer' and not n.get('internal')]
            for n in targets:
                self.k.supersede(n,source);n['withdrawal_source']=source
                concern=state.get('ongoing_attention',{}).get(n.get('attention_concern'))
                if concern is not None:
                    concern['closed_by']=source
                    topics=n.get('topic_ids',[])
                    if topics:concern['closed_topics']=list(dict.fromkeys(concern.get('closed_topics',[])+topics))
                    else:concern['followup_suspended']=True
            state.setdefault('dialogue_closures',{})[target]={'closed_by':source,'quote':item['quote'],
                'topic_quotes':[n['quote'] for n in targets],'scope':'encounter' if encounter else 'topic'}
            if encounter:self.close_encounter(state,source)
            state['dialogue']={'opened_by':source,'last_source':source,'last_material':text,'closed':True}
            nid='closure_'+key([source,target])
            if any(n['id']==nid for n in state['needs']):continue
            state['needs'].append({'id':nid,'mode':'answer','predicate':'conversation_closed','subject':state.get('self_id'),
                'source_id':source,'quote':item['quote'],'call_id':call,'status':'open','phase':'consider','last_selected':0,
                'response_kind':'acknowledge_withdrawal','closed_source':target,'depends_on':[],'failures':[]})
            formed.append(nid)
        return formed

    def close_encounter(self,state,source):
        """A changed conversation retires its old conversational investment.

        Retain receipts and independent tasks. Later experiences can establish
        fresh support for a topic; its old mentions do not silently reopen it.
        """
        with self.k.db._get_connection() as c:
            event=c.execute('SELECT session_id,created_at FROM kernel_inputs WHERE source_id=?',(source,)).fetchone()
            dates={r[0]:r[1] for r in c.execute('SELECT source_id,created_at FROM kernel_inputs WHERE session_id=?',(event['session_id'],))} if event else {}
            dates.update({r[0]:r[1] for r in c.execute('SELECT action_id,timestamp FROM actions')})
        cutoff=event['created_at'] if event else time.time()
        retired=[]
        for concern in state.get('ongoing_attention',{}).values():
            sources={r['source_id'] for r in concern.get('seen',{}).values()}
            old={sid for sid in sources if dates.get(sid,cutoff)<=cutoff}
            concern['retired_sources']=list(dict.fromkeys(concern.get('retired_sources',[])+sorted(old)))
            concern['closed_by']=source;concern['closed_at']=cutoff
            closed=[]
            for topic in concern.get('topics',[]):
                name=state['entities'].get(topic,{}).get('name','')
                fresh=any(a.get('source_id') in sources-old and name and name in a.get('quote','') for a in state.get('assertions',[]))
                if not fresh:closed.append(topic)
            concern['closed_topics']=list(dict.fromkeys(concern.get('closed_topics',[])+closed))
        for need in state['needs']:
            if need.get('internal') or need.get('expression_receipt') or need['status'] in ('satisfied','superseded'):continue
            conversational=need.get('mode')=='attention' or need.get('response_kind') in ('share_learning','continue_conversation','acknowledge_experience','initiate_contact','clarify_request')
            if not conversational or need.get('observation_needs') or need.get('depends_on'):continue
            if need.get('source_id')==source or dates.get(need.get('source_id'),0)>cutoff:continue
            self.k.supersede(need,source);need['withdrawal_source']=source;retired.append(need['id'])
        state.setdefault('encounter_closures_applied',{})[source]={'cutoff':cutoff,'retired_needs':retired}
        return retired

    def followup(self,state,proposal,text,source,call):
        """A named topic narrows an existing recall, even without a model need.

        Entity recognition remains language work; selecting the existing recall
        and inheriting its time scope are local dialogue operations.
        """
        from psyche.local_cognitive_kernel import key
        if any(n.get('source_id')==source for n in state['needs']) or proposal.get('assertions'):return []
        turns=self.dialogue_context(state).get('recent_turns',[])
        if not turns or turns[-1]['predicate'] not in ('memory','interaction'):return []
        entries=proposal.get('coverage',[])
        if len(entries)!=1 or entries[0].get('kind')!='statement':return []
        label=text.strip(' \r\n。！？!?，,「」“”"')
        topics=[e['name'] for e in state['entities'].values() if e.get('source_id')==source
            and not e.get('role') and e.get('kind') in ('person','concept') and e.get('name')==label]
        if not topics:return []
        previous=turns[-1]
        predicate=previous['predicate']
        recall={**(previous.get('recall') or {}),'terms':topics}
        if predicate=='interaction':recall.update(participant=topics[0],terms=[])
        proposal['dialogue_continuation_of']=previous['source_id']
        parent=next((r['id'] for r in state.get('requests',{}).values() if r['source_id']==previous['source_id']),None)
        if parent:proposal['continuation_of']=parent
        nid='recall_topic_'+key([source,previous['source_id'],topics])
        state['needs'].append({'id':nid,'subject':state['self_id'],'mode':'answer','predicate':predicate,
            'source_id':source,'quote':text,'call_id':call,'status':'open','phase':'consider',
            'recall':recall,'last_selected':0,'failures':[],'depends_on':[],
            'context_source_id':previous['source_id'],'formed_by':'kernel_dialogue_topic_followup'})
        entries[0]['contextual_request']=True
        return [nid]

    def clarification(self,state,rid,source,quote,reason):
        from psyche.local_cognitive_kernel import key
        person=next((e['id'] for e in state['entities'].values() if e.get('role')=='interlocutor'),state.get('self_id'))
        nid='clarification_'+key(rid)
        need={'id':nid,'mode':'answer','predicate':'clarification','subject':person,
            'quote':quote,'source_id':source,'status':'open','phase':'consider','last_selected':0,'failures':[],
            'response_kind':'clarify_request','clarification_reason':reason,'request_id':rid,'depends_on':[]}
        state['needs'].append(need);return need

    def engage(self,state,proposal,text,source,call):
        from psyche.local_cognitive_kernel import key
        own=state.get('self_id');new=[n for n in state['needs'] if n.get('source_id')==source]
        addressed=any(n.get('mode') in ('answer','attention') for n in new)
        if addressed:
            if not all(n.get('response_kind')=='acknowledge_withdrawal' for n in new):
                state['dialogue']={'opened_by':source,'last_source':source,'last_material':text}
            return
        if new:return
        if not any(c.get('kind') in ('statement','preference','request') for c in proposal.get('coverage',[])):return
        person=next((e['id'] for e in state['entities'].values() if e.get('role')=='interlocutor'),None)
        if self.k.social.preference(state,person) in ('silence','ask_first'):return
        claims=[a for a in state.get('assertions',[]) if a.get('source_id')==source and a.get('status')=='active']
        topics=[e['id'] for e in state['entities'].values() if e.get('source_id')==source and not e.get('role')
                and e.get('kind') in ('person','concept') and e.get('name')==text.strip(' \r\n。！？!?，,「」“”"')]
        if not claims and not (topics and state.get('dialogue')):return
        nid='dialogue_'+key([source,text])
        if any(n['id']==nid for n in state['needs']):return
        state['needs'].append({'id':nid,'mode':'attention','predicate':'conversation_turn','subject':person,
            'quote':text,'source_id':source,'call_id':call,'status':'open','phase':'consider','last_selected':0,'failures':[],
            'response_kind':'continue_conversation','prior_material':state.get('dialogue',{}).get('last_material'),
            'question_context':state.get('dialogue',{}).get('last_material') if topics else None,
            'claim_ids':[a['id'] for a in claims],'topic_ids':topics,'depends_on':[]})
        state.setdefault('dialogue',{'opened_by':source}).update(last_source=source,last_material=text)
        state['dialogue'].pop('closed',None)
        return [nid]

    def outcome(self,state,request,seen=None):
        seen=set() if seen is None else set(seen)
        if request['id'] in seen:return {'state':'blocked','reason':'continuation_cycle'}
        seen.add(request['id'])
        if request.get('continued_by'):
            children=[self.outcome(state,state['requests'][rid],seen) for rid in request['continued_by']]
            statuses=[c['state'] for c in children]
            return {'state':'completed' if all(s=='completed' for s in statuses) else next((s for s in statuses if s!='completed'),'active'),
                'continued_by':request['continued_by']}
        if request['treatment'] in ('preference_applied','withdrawal_applied'):return {'state':'completed','effect':request['treatment']}
        if request['treatment'] == 'word_retained':
            return {'state':'completed','effect':'word_retained','need_ids':request['need_ids']}
        needs=[n for n in state['needs'] if n['id'] in request['need_ids']]
        if any(n.get('learning_goal') for n in needs):
            return {'state':'learning_pending','need_ids':[n['id'] for n in needs if n.get('learning_goal')]}
        gap=next((n for n in state['needs'] if n['id']==request.get('gap_need')),None)
        if gap and gap.get('response_kind')=='clarify_request':needs.append(gap)
        if not needs:return {'state':'blocked','reason':'missing_adopted_need'}
        states=[n['status'] for n in needs]
        if any((n.get('response_kind')=='clarify_request' or n.get('expression_frame',{}).get('intent')=='clarify_request') and n['status']!='superseded' for n in needs):
            return {'state':'awaiting_clarification','need_ids':[n['id'] for n in needs],
                'response_states':[n.get('expression_receipt',{}).get('state',n.get('phase')) for n in needs]}
        if 'blocked' in states:return {'state':'blocked','need_ids':[n['id'] for n in needs if n['status']=='blocked']}
        if all(s=='satisfied' for s in states):return {'state':'completed'}
        if all(s in ('satisfied','superseded') for s in states):return {'state':'superseded'}
        if any(n.get('phase') in ('await_receipt','await_delivery') for n in needs):
            return {'state':'awaiting_receipt'}
        return {'state':'waiting' if all(s in ('waiting','satisfied') for s in states) else 'active'}

    def context(self,state):
        rows=[]
        for request in state.get('requests',{}).values():
            outcome=self.outcome(state,request)
            if not request.get('continued_by') and outcome['state'] in ('awaiting_clarification','blocked'):
                rows.append({'id':request['id'],'quote':request['quote'],'state':outcome['state']})
        return rows[-3:]

    def dialogue_context(self,state,exclude_source=None):
        turns=[]
        for n in state['needs']:
            if (n.get('mode')!='answer' or n.get('internal') or not n.get('quote')
                    or n['status']=='superseded' or n.get('source_id')==exclude_source):continue
            receipt=n.get('expression_receipt',{})
            delivery=receipt.get('state','not_sent');spoken=''
            if delivery=='stored' and receipt.get('message_id'):
                with self.k.db._get_connection() as c:
                    message=c.execute('SELECT content FROM messages WHERE message_id=?',(receipt['message_id'],)).fetchone()
                if message:spoken=message[0]
            if receipt.get('intent_id'):
                intent=self.k.db.get_expression_intent(receipt['intent_id'])
                if intent:
                    delivery=intent.status
                    if delivery in ('accepted','delivered'):spoken=intent.content
            initiated=n.get('response_kind') in ('initiate_contact','share_learning')
            # Authorization and unspoken drafts are not peer utterances.
            # Keep the authorization in its own durable request, not dialogue.
            if initiated and not spoken:continue
            turns.append({'source_id':n['source_id'],
                'question':(spoken if initiated else n['quote'])[-350:],
                'question_speaker':'self' if initiated else 'interlocutor',
                'origin':n.get('expression_origin','kernel_self_continuation') if initiated else 'external',
                'predicate':n['predicate'],'recall':n.get('recall'),
                'delivery_state':delivery,'selected_expression':spoken[-350:]})
        context={'recent_turns':turns[-2:]} if turns else {}
        if exclude_source:
            # Ordinary statements remain experiences even when they formed no
            # answer need. Recall the actual encounter before interpreting its
            # pronouns; pending tasks are not a substitute for dialogue memory.
            experiences=self.k.recall.context({'source_id':exclude_source})
            if experiences:context['recent_experiences']=experiences
        if state.get('dialogue'):context['last_material']=state['dialogue']['last_material'][-300:]
        return context

    def summary(self,state):
        return dict(Counter(self.outcome(state,r)['state'] for r in state.get('requests',{}).values()))

    def reconcile(self,session):
        k=self.k;state=k.state(session);formed=[]
        repaired=[]
        for closure in state.get('dialogue_closures',{}).values():
            source=closure['closed_by']
            if source in state.get('encounter_closures_applied',{}):continue
            broad=closure.get('scope')=='encounter'
            if 'scope' not in closure:
                with k.db._get_connection() as c:row=c.execute("SELECT output_text FROM local_symbolization_calls WHERE source_id=? AND purpose='symbolize' AND error IS NULL ORDER BY created_at DESC LIMIT 1",(source,)).fetchone()
                try:proposal=json.loads(row[0]) if row else {}
                except ValueError:proposal={}
                broad=any(n.get('mode')=='withdraw' and n.get('expected')=='current_dialogue' for n in proposal.get('needs',[]))
                closure['scope']='encounter' if broad else 'topic'
            if broad:repaired.extend(self.close_encounter(state,source));repaired.append(source)
        if repaired:k.save(session,state,'encounter_closure_reconnected',{'retired':repaired,'history_preserved':True})
        for request in state.get('requests',{}).values():
            if request.get('continued_by'):continue
            blocked=[n for n in state['needs'] if n['id'] in request['need_ids'] and n['status']=='blocked'
                and n.get('gap',{}).get('kind') in ('missing_grounded_operation','incomplete_observation')]
            if not blocked:continue
            unresolved_reference=all(n.get('gap',{}).get('kind')=='missing_grounded_operation'
                and n.get('mode')=='observe' and n.get('predicate')=='content'
                and state['entities'].get(n['subject'],{}).get('kind')=='concept'
                and not any(state['entities'][n['subject']].get(field) for field in ('path','url','reader_url'))
                for n in blocked)
            if request.get('gap_need'):
                existing=next((n for n in state['needs'] if n['id']==request['gap_need']),None)
                if (unresolved_reference and existing and existing.get('response_kind')=='explain_action_gap'
                        and not existing.get('expression_receipt')):
                    if existing.get('draft'):existing.setdefault('unadopted_expressions',[]).append({
                        'text':existing['draft'],'reason':['unresolved_reference_is_not_general_incapacity']})
                    for field in ('draft','draft_signature','expression_frame','reviewed_expression','expression_mismatch','expression_review_error'):
                        existing.pop(field,None)
                    existing.update(response_kind='clarify_request',clarification_reason='待查看对象的具体位置或可访问材料',
                        phase='consider',status='open',retry_after=0)
                    formed.append(existing['id'])
                continue
            need=self.clarification(state,request['id'],request['source_id'],request['quote'],'capability_or_evidence_gap')
            need.update(response_kind='clarify_request' if unresolved_reference else 'explain_action_gap',blocked_need_ids=[n['id'] for n in blocked],
                gaps=[n['gap']['kind'] for n in blocked])
            if unresolved_reference:need['clarification_reason']='待查看对象的具体位置或可访问材料'
            request['gap_need']=need['id'];formed.append(need['id'])
        if formed:k.save(session,state,'request_gap_retained',{'formed_needs':formed,'completed':False})
