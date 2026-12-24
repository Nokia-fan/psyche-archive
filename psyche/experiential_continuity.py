"""Interest-led contacts, measured feedback and persistent local commitments.

Novel quoted text is an observation of information gain, not established truth
or a claim of subjective feeling. Tools and action selection belong to the core.
"""
import hashlib
import json
import re
import time
import copy
from html.parser import HTMLParser
from urllib.parse import urljoin,urldefrag,urlsplit,urlencode,quote,unquote

from psyche import object_preference, reading_followups, reading_questions
from psyche.kernel_native_foundation import orientation_row, retained_relation


OBJECT_INVESTMENT_WEIGHT = .35
FOLLOWUP_EFFORT = .18


def identity(value):
    return hashlib.sha256(value.encode('utf-8')).hexdigest()[:24]


class Links(HTMLParser):
    def __init__(self):
        super().__init__();self.items=[];self.href=None;self.label=[]

    def handle_starttag(self,tag,attrs):
        if tag=='a':self.href=dict(attrs).get('href');self.label=[]

    def handle_data(self,data):
        if self.href:self.label.append(data)

    def handle_endtag(self,tag):
        if tag=='a' and self.href:
            self.items.append((self.href,''.join(self.label).strip()));self.href=None


class Reading(HTMLParser):
    """Prefer the article/main body; do not reward navigation boilerplate."""
    def __init__(self,*,fragment=False):
        super().__init__();self.stack=[('__fragment__',False,False,True)] if fragment else []
        self.main=[];self.paragraphs=[]

    def handle_starttag(self,tag,attrs):
        if tag in ('meta','link','img','br','hr','input','source','wbr'):return
        attrs=dict(attrs)
        parent=self.stack[-1] if self.stack else ('',False,False,False)
        main=parent[1] or tag in ('main','article') or attrs.get('role')=='main'
        hidden=parent[2] or tag in ('script','style','nav','header','footer') or attrs.get('role')=='navigation'
        paragraph=parent[3] or tag=='p'
        self.stack.append((tag,main,hidden,paragraph))

    def handle_endtag(self,tag):
        for i in range(len(self.stack)-1,-1,-1):
            if self.stack[i][0]==tag:
                del self.stack[i:];break

    def handle_data(self,data):
        if not self.stack or self.stack[-1][2]:return
        _,main,_,paragraph=self.stack[-1]
        if main:self.main.append(data)
        if paragraph:self.paragraphs.append(data)

    def text(self):return ' '.join(' '.join(self.main or self.paragraphs).split())


class ExperientialContinuity:
    def __init__(self,kernel):self.kernel=kernel

    def focus_labels(self,state,need):
        """The question and its originating encounter, not a search hit title."""
        labels={state['entities'].get(need['topic'],{}).get('name','')}
        # A related word is not an alias: "physical butterfly" must not gain
        # progress just because a storm/article happens to be called Butterfly.
        labels.update(a['value'] for a in state.get('assertions',[]) if a.get('status')=='active'
            and a.get('subject')==need['topic'] and a.get('predicate') in ('name','also_known_as')
            and a.get('mode')=='reported' and a.get('source_id') and a.get('quote'))
        return sorted(label for label in labels if label)

    def focused_edges(self,state,need):
        anchors={need.get('source_id')}
        anchors.update(s for b in need.get('encounter_bases',{}).values() for s in b.get('source_ids',[]))
        understood=self.kernel.referents.knowledge(state,need)
        anchors.update(v['receipt_id'] for v in understood.values())
        anchors.update(v['understanding']['request_id'] for v in understood.values())
        read_receipts={c['receipt_id'] for n in state['needs'] if n.get('mode')=='inquiry' for c in n.get('contacts',[])}
        # Indirect branches need evidence grounded in this question. A graph
        # path by itself is not evidence that reading its far end advances it.
        edges=[r for r in self.kernel.social.active(state,'associated_with')
            if (r['source_id'] not in read_receipts or r['source_id'] in anchors)
            and (r['source_id'] in anchors or need['topic'] in (r['subject'],r['value']))]
        for item in understood.values():
            r=item['understanding']
            edge={'subject':need['topic'],'predicate':'associated_with','value':r['referent'],
                'source_id':r['request_id'],'quote':r['payload']['source']['text'],'mode':'reported','status':'active',
                'reference_relation':r['relation'],'basis':r['basis']}
            if edge not in edges:edges.append(edge)
        return edges

    def focused_knowledge(self,state,need):
        labels=self.focus_labels(state,need)
        return {k:v for k,v in need.get('knowledge',{}).items()
            if any(label.casefold() in v['quote'].casefold() for label in labels)}

    @staticmethod
    def article_reader(url):
        parsed=urlsplit(url)
        if not parsed.hostname or not parsed.hostname.endswith('.wikipedia.org') or not parsed.path.startswith('/wiki/'):return None
        return 'https://'+parsed.hostname+'/w/api.php?'+urlencode({'action':'query','prop':'extracts',
            'titles':unquote(parsed.path[6:]).replace('_',' '),'explaintext':1,'exintro':1,'exchars':1000,
            'redirects':1,'converttitles':1,'format':'json'})

    def encounter_questions(self,state):
        """An unresolved encountered topic can receive our own investment.

        This is a situated question, not an invented permanent personality
        trait. Its provenance is retained when the inquiry joins the individual.
        """
        own=state.get('self_id')
        if not any(r['subject']==own and r['value']=='understanding' for r in self.kernel.social.active(state,'values')):return []
        formed=[]
        for cid,concern in state.get('ongoing_attention',{}).items():
            # A closure revises prior support; skipping the topic would leave
            # its earlier positive basis active in the shared individual.
            for existing in state['needs']:
                if existing.get('origin')!='own_question_from_encounter':continue
                if concern.get('followup_suspended') or existing.get('topic') in concern.get('closed_topics',[]):
                    existing.setdefault('encounter_bases',{})[cid]={'supported':False,
                        'source_ids':[concern['closed_by']] if concern.get('closed_by') else [],'basis':'encounter_closed'}
            if concern.get('followup_suspended'):continue
            for topic in concern['topics']:
                if topic in concern.get('closed_topics',[]) or topic not in state['entities']:continue
                name=state['entities'][topic]['name']
                grounded_sources=set(concern.get('topic_sources',{}).get(topic,[]))
                evidence=[a for a in state.get('assertions',[]) if a.get('mode')=='reported'
                    and (a.get('status')=='active' or a.get('source_id') in grounded_sources)
                    and a.get('subject')==concern['person']
                    and (a.get('source_id') in grounded_sources or name in a.get('quote',''))
                    and a.get('source_id') in {e['source_id'] for e in concern.get('seen',{}).values()}]
                retired=set(concern.get('retired_sources',[]))
                evidence=[a for a in evidence if a['source_id'] not in retired]
                interests=[r for r in self.kernel.social.active(state,'interested_in') if r['subject']==concern['person'] and r['value']==topic and r.get('source_id') not in retired]
                refs=list(dict.fromkeys(e['source_id'] for e in evidence+interests))
                # A passing noun is not itself a personal question. Explicit
                # interest or recurrence supplies a situated reason to invest.
                supported=bool(interests or len(refs)>=2)
                nid='inquiry_'+identity(str(own)+':'+topic)
                existing=next((n for n in state['needs'] if n['id']==nid),None)
                basis={'supported':supported,'source_ids':refs,'basis':'peer_interest' if interests else 'recurring_experience' if len(refs)>=2 else 'incidental_mention'}
                if existing:
                    if existing.get('origin')=='own_question_from_encounter':existing.setdefault('encounter_bases',{})[cid]=basis
                    continue
                if not supported:continue
                state['needs'].append({'id':nid,'mode':'inquiry','subject':own,'topic':topic,'predicate':'understanding',
                    'status':'open','last_selected':0,'source_id':refs[-1],'quote':(evidence+interests)[-1].get('quote',''),
                    'evidence_refs':refs,'contacts':[],'knowledge':{},'depends_on':[],
                    'question':'关于'+name+'，除了对方已经讲过的经历，还有什么可以实际了解？',
                    'origin':'own_question_from_encounter','encounter_concern':cid,'person':concern['person'],'encounter_bases':{cid:basis}})
                formed.append(nid)
        return formed

    def recover_incomplete_readings(self,state):
        """A truncated sensor is a reason to change representation, not taste."""
        recovered=[]
        for need in state['needs']:
            if need.get('mode')!='inquiry' or need['status']=='superseded':continue
            checked=need.setdefault('reading_recovery_checked',[])
            for contact in need['contacts']:
                if contact['receipt_id'] in checked:continue
                checked.append(contact['receipt_id']);resource=state['entities'].get(contact['resource'],{})
                reader=self.article_reader(resource.get('url',''))
                if not reader or contact['gain']>0:continue
                with self.kernel.db._get_connection() as c:
                    row=c.execute('SELECT result_json FROM actions WHERE action_id=?',(contact['receipt_id'],)).fetchone()
                result=json.loads(row[0]).get('result',{}) if row and row[0] else {}
                if not result.get('truncated'):continue
                contact['reading_incomplete']=True
                for experience in state.get('contact_experiences',[]):
                    if experience['receipt_id']==contact['receipt_id']:experience['reading_incomplete']=True
                eid=self.offer(state,kind='web',location=reader,topics=resource['topics'],source_id=contact['receipt_id'],
                    label=resource['name'],family=resource['family'],preference_object=resource.get('preference_object'))
                state['entities'][eid].update(reading_of=resource['id'],sharing_scope='public_web')
                recovered.append({'resource':eid,'incomplete_receipt':contact['receipt_id']})
        return recovered

    def home(self,session):
        """Private contexts of one QQ account share its own continuing inquiry."""
        host=getattr(self.kernel.orch.deliberation_engine,'host_session_id',None)
        if not host or host==session:return session
        with self.kernel.db._get_connection() as c:
            rows=c.execute("SELECT internal_session_id,bot_account FROM session_bindings WHERE channel='qq' AND internal_session_id IN (?,?)",
                           (session,host)).fetchall()
        accounts={r[0]:r[1] for r in rows}
        return host if session in accounts and accounts.get(host)==accounts[session] else session

    def share(self,session,home):
        """Move self-owned learning forward, preserving receipts and attribution.

        Interlocutor identities, preferences and unfinished requests remain in
        their dialogue. A resource encountered there can still inform the same
        individual's own inquiry elsewhere.
        """
        k=self.kernel;local=k.state(session);shared=k.state(home)
        inquiries=[n for n in local['needs'] if n.get('mode')=='inquiry']
        if local.get('pending_operation',{}).get('need_id') in {n['id'] for n in inquiries}:return
        before=json.dumps(shared,sort_keys=True,ensure_ascii=False)
        for eid,e in local['entities'].items():
            if e.get('kind') in ('concept','file','web') or e.get('role')=='self':
                target=shared['entities'].setdefault(eid,copy.deepcopy(e))
                k.concepts.merge_forms(target,e)
                if e.get('preference_object'):
                    target.setdefault('preference_object',e['preference_object'])
        if local.get('self_id'):shared.setdefault('self_id',local['self_id'])
        for sid,symbol in local.get('context_symbols',{}).items():
            target=shared.setdefault('context_symbols',{}).setdefault(sid,copy.deepcopy(symbol))
            k.concepts.merge_forms(target,symbol)
        for r in k.social.active(local):
            self_interest=(r['subject']==local.get('self_id') and r['predicate'] in ('values','interested_in')
                           and orientation_row(local, r))
            association=r['predicate']=='associated_with' and all(local['entities'].get(e,{}).get('kind')=='concept' for e in (r['subject'],r.get('value')))
            if (self_interest or association) and r not in shared['relations']:shared['relations'].append(copy.deepcopy(r))
        for n in inquiries:
            target=next((x for x in shared['needs'] if x['id']==n['id']),None)
            if target is None:
                target=copy.deepcopy(n);target.update(status='open');target.pop('shared_with',None)
                shared['needs'].append(target)
            for contact in n.get('contacts',[]):
                if not any(c['receipt_id']==contact['receipt_id'] for c in target['contacts']):target['contacts'].append(copy.deepcopy(contact))
            for fingerprint,value in n.get('knowledge',{}).items():target['knowledge'].setdefault(fingerprint,copy.deepcopy(value))
            for d in n.get('discoveries',[]):
                if not any(c['receipt_id']==d['receipt_id'] for c in target.setdefault('discoveries',[])):target['discoveries'].append(copy.deepcopy(d))
            target['evidence_refs']=list(dict.fromkeys(target.get('evidence_refs',[])+n.get('evidence_refs',[])))
            if n.get('encounter_bases'):target.setdefault('encounter_bases',{}).update(copy.deepcopy(n['encounter_bases']))
        for item in local.get('contact_experiences',[]):
            if not any(c['receipt_id']==item['receipt_id'] for c in shared.setdefault('contact_experiences',[])):
                shared['contact_experiences'].append(copy.deepcopy(item))
        for slot,record in local.get('contact_understandings',{}).items():
            previous=shared.setdefault('contact_understandings',{}).get(slot)
            if not previous or record.get('interpreted_at',record['created_at'])>previous.get('interpreted_at',previous['created_at']):
                history=shared.setdefault('contact_understanding_history',[])
                revisions=[r for r in local.get('contact_understanding_history',[]) if r['slot']==slot]
                if previous and previous['request_id']!=record['request_id']:revisions.append(previous)
                for revision in revisions:
                    if not any(r['request_id']==revision['request_id'] for r in history):history.append(copy.deepcopy(revision))
                old_sources={r['request_id'] for r in history if r['slot']==slot and r['request_id']!=record['request_id']}
                for edge in shared['relations']:
                    if edge.get('source_id') in old_sources and edge.get('status')=='active':
                        edge.update(status='superseded',superseded_by=record['request_id'],revision_reason='reference_context_changed')
                for edge in local['relations']:
                    if (edge.get('source_id')==record['request_id'] and retained_relation(local, edge)
                            and edge not in shared['relations']):
                        shared['relations'].append(copy.deepcopy(edge))
                shared['contact_understandings'][slot]=copy.deepcopy(record)
        if shared.get('contact_experiences'):shared['contact_experiences'].sort(key=lambda c:c.get('observed_at',0))
        if json.dumps(shared,sort_keys=True,ensure_ascii=False)!=before:
            k.save(home,shared,'individual_experience_connected',{'from_session':session,'inquiry_ids':[n['id'] for n in inquiries]})
        retired=[]
        for n in inquiries:
            if n.get('shared_with')!=home:
                k.supersede(n,'shared_individual_inquiry');n['shared_with']=home;retired.append(n['id'])
        if retired:k.save(session,local,'self_inquiry_joined',{'home_session':home,'needs':retired})

    def learned_context(self,session,subject):
        state=self.kernel.state(self.home(session));items=[]
        for n in state['needs']:
            if n.get('mode')=='inquiry' and n.get('topic')==subject:
                items.extend({'source_id':v['receipt_id'],'text':v['quote'][:500],
                    'epistemic_status':v['epistemic_status']} for v in self.kernel.referents.knowledge(state,n).values())
        return items[-3:]

    @staticmethod
    def offer(state,*,kind,location,topics,source_id,label='',family=None,preference_object=None):
        """Expose an opportunity, without selecting it or supplying a reward."""
        if kind not in ('file','web'):raise ValueError('contact must have a grounded reader')
        if kind=='web':location=urldefrag(location)[0]
        eid='resource_'+identity(kind+':'+location)
        entity={'id':eid,'kind':kind,'name':label or location,'source_id':source_id,
                'topics':list(topics),'family':family or (urlsplit(location).netloc if kind=='web' else 'local_files')}
        entity['path' if kind=='file' else 'url']=location
        if preference_object is not None and (not isinstance(preference_object,str) or not preference_object.strip()):
            raise ValueError('preference_object must be a nonempty canonical object ID')
        stored=state['entities'].setdefault(eid,entity)
        if preference_object is not None:
            existing=stored.setdefault('preference_object',preference_object)
            if existing!=preference_object:raise ValueError('conflicting canonical object for the same resource')
        return eid

    def offer_resource(self,session,**kwargs):
        with self.kernel.lock:
            state=self.kernel.state(session)
            eid=self.offer(state,**kwargs)
            self.kernel.save(session,state,'contact_opportunity_observed',{'resource':eid,'source_id':kwargs['source_id']})
            return eid

    def encounter(self,session,*,kind,location,topic_names,source_id,label='',family=None,preference_object=None):
        """Admit a perceived resource without asserting a personal interest."""
        with self.kernel.lock:
            return self._encounter(session,kind=kind,location=location,topic_names=topic_names,source_id=source_id,
                                   label=label,family=family,preference_object=preference_object)

    def _encounter(self,session,*,kind,location,topic_names,source_id,label='',family=None,preference_object=None):
        from psyche.local_cognitive_kernel import key
        state=self.kernel.state(session);topics=[]
        for name in topic_names:
            eid='object_'+key(['concept',name]);topics.append(eid)
            state['entities'].setdefault(eid,{'id':eid,'kind':'concept','name':name,'source_id':source_id})
        eid=self.offer(state,kind=kind,location=location,topics=topics,source_id=source_id,label=label,
                       family=family,preference_object=preference_object)
        self.kernel.save(session,state,'contact_opportunity_observed',{'resource':eid,'source_id':source_id})
        return eid

    def observe_object_experience(self, session, resource_id, receipt_id, *,
                                  pleasure=0., discomfort=0., source_id=None, context=None):
        """Bind an internal appraisal signal to the object actually encountered.

        The caller supplies the separately measured feeling. The receipt
        establishes object attribution and does not produce a feeling itself.
        """
        kernel = self.kernel
        with kernel.lock:
            local = kernel.state(session)
            contact = next((c for c in local.get('contact_experiences', ())
                            if c['receipt_id'] == receipt_id and c['resource'] == resource_id), None)
            object_id = contact and contact.get('preference_object')
            if not object_id or contact.get('reading_incomplete'):
                return False
            with kernel.db._get_connection() as conn:
                receipt = conn.execute("SELECT result_json FROM actions WHERE action_id=? AND session_id=?",
                                       (receipt_id, session)).fetchone()
            if receipt is None or not receipt[0]:
                return False
            owner = self.home(session)
            state = local if owner == session else kernel.state(owner)
            if not object_preference.record_experience(
                state, object_id, receipt_id, pleasure=pleasure, discomfort=discomfort,
                source_id=source_id, context=context,
            ):
                return False
            kernel.save(owner, state, 'object_experience_observed',
                        {'object': object_id, 'resource': resource_id, 'receipt_id': receipt_id,
                         'source_id': source_id})
            return True

    def reconcile(self,session):
        k=self.kernel;state=k.state(session);original=json.dumps(state,sort_keys=True,ensure_ascii=False)
        formed=self.encounter_questions(state)
        if json.dumps(state,sort_keys=True,ensure_ascii=False)!=original:
            k.save(session,state,'encounter_questions_formed' if formed else 'encounter_question_support_revised',{'needs':formed,'owner':'kernel','model_calls':0})
        home=self.home(session)
        if home!=session:
            self.share(session,home)
            return
        state=k.state(session);before=json.dumps(state,sort_keys=True,ensure_ascii=False);changed=False
        recovered=self.recover_incomplete_readings(state)
        own=state.get('self_id');active=k.social.active(state)
        oriented=any(r['subject']==own and r['predicate']=='values' and r['value']=='understanding' for r in active)
        interests=[r for r in active if r['subject']==own and r['predicate']=='interested_in' and r.get('value') in state['entities']] if oriented else []
        wanted={r['value'] for r in interests}
        wanted.update(n['topic'] for n in state['needs'] if n.get('mode')=='inquiry' and n.get('origin')=='own_question_from_encounter'
            and oriented and any(b['supported'] for b in n.get('encounter_bases',{}).values()))
        for need in state['needs']:
            if need.get('mode')=='inquiry' and need['topic'] not in wanted and need['status']!='superseded' and (need['status']!='waiting' or need.get('wait_reason')!='interest_no_longer_supported'):
                need.update(status='waiting',wait_reason='interest_no_longer_supported');changed=True
        wanted_receipts={c['receipt_id'] for n in state['needs'] if n.get('mode')=='inquiry' and n['topic'] in wanted for c in n['contacts']}
        wanted_receipts.update(r['request_id'] for r in state.get('contact_understandings',{}).values() if r['topic'] in wanted)
        wanted_ids={n['id'] for n in state['needs'] if n.get('mode')=='inquiry' and n['topic'] in wanted}
        for n in state['needs']:
            if n['id'] in wanted_ids and self.recover_related_readings(session,state,n):changed=True
            if n['id'] in wanted_ids and k.source_candidates.prepare(session,state,n):changed=True
        wanted_receipts.update(r['request_id'] for r in state.get('source_catalogs',{}).values() if r['need_id'] in wanted_ids)
        retained=[];resumed=[]
        with k.db._get_connection() as c:
            rows=c.execute("SELECT source_id,status,error FROM kernel_inputs WHERE session_id=? AND origin IN ('contact_observation','contact_reference','source_candidates') AND status IN ('pending','retained_observation')",(session,)).fetchall()
            for row in rows:
                status='language_unavailable' if 'provider_content_rejected' in str(row['error']) else 'pending' if row['source_id'] in wanted_receipts else 'retained_observation'
                if status!=row['status']:
                    c.execute('UPDATE kernel_inputs SET status=? WHERE source_id=?',(status,row['source_id']))
                    (resumed if status=='pending' else retained).append(row['source_id'])
        if retained or resumed:
            k.save(session,state,'observation_language_demand_revised',{'retained_without_call':retained,'resumed':resumed,
                'raw_receipts_preserved':True,'owner':'kernel'})
        for interest in interests:
            topic=interest['value'];nid='inquiry_'+identity(str(own)+':'+topic)
            need=next((n for n in state['needs'] if n['id']==nid),None)
            if need is None:
                need={'id':nid,'mode':'inquiry','subject':own,'topic':topic,'predicate':'understanding',
                    'status':'open','last_selected':0,'source_id':interest['source_id'],
                    'quote':interest.get('quote',''),'call_id':interest.get('call_id'),
                    'evidence_refs':[interest['source_id']],'contacts':[],'knowledge':{},'depends_on':[],
                    'question':'What can I learn about '+state['entities'][topic]['name']+'?',
                    'origin':'own_sourced_interest'}
                state['needs'].append(need);changed=True
        for need in state['needs']:
            if need.get('mode')=='inquiry' and need['topic'] in wanted and need['status']=='waiting' and self.choose(state,need)['operation'] in ('observe','discover','recall_contact'):
                need['status']='open';need.pop('wait_reason',None);changed=True
        if changed or json.dumps(state,sort_keys=True,ensure_ascii=False)!=before:
            k.save(session,state,'interest_continuation_reconciled',{'topics':list(wanted),'reading_repairs':recovered,'owner':'kernel'})

    def pending_candidates(self,state,need):
        if not self.kernel.orch.budget_ledger.model_call_status()['enabled']:return set()
        return {item['resource_id'] for r in state.get('source_catalogs',{}).values()
            if r['need_id']==need['id'] and r['status']=='pending' for item in r['payload']['items']}

    def choose(self,state,need):
        topic=need['topic'];history=state.get('contact_experiences',[])
        pending_candidates=self.pending_candidates(state,need)
        if need['contacts'] and self.kernel.orch.budget_ledger.model_call_status()['enabled']:
            receipts={c['receipt_id'] for c in need['contacts']}
            receipts.update(r['request_id'] for r in state.get('contact_understandings',{}).values() if r['need_id']==need['id'])
            with self.kernel.db._get_connection() as c:
                pending=any(r[0] in receipts for r in c.execute("SELECT source_id FROM kernel_inputs WHERE origin IN ('contact_observation','contact_reference') AND status='pending'"))
            if pending:return {'operation':'inquiry_wait','depends_on':[],'reason':'integrating_recent_observation','candidates':[]}
        tried={c['resource'] for c in need['contacts']}
        candidates=[]
        plain_revisits=[]
        edges=self.focused_edges(state,need)
        for eid,e in state['entities'].items():
            if e.get('kind') not in ('file','web') or not e.get('topics'):continue
            preference_object = e.get('preference_object')
            if eid in pending_candidates:continue
            appraisal=e.get('search_appraisals',{}).get(need['id'],{})
            if appraisal.get('relation')=='unrelated':continue
            paths=[self.kernel.social.path(edges,topic,t) for t in e['topics'] if t!=topic]
            linked=next((p for p in paths if p),None)
            if topic not in e['topics'] and not linked:continue
            revisit = eid in tried
            appraisal_object = preference_object or (eid if revisit else None)
            preference = object_preference.appraise(state, appraisal_object) if appraisal_object else None
            followup = reading_followups.propose(self.kernel, state, need, e, preference) if revisit else None
            plain_revisit = bool(
                revisit and not followup and preference_object and preference['direct'] > 0 and preference['value'] > 0
                and reading_followups.allowed(self.kernel, state, need, e, local_only=False)
                and any(c['resource'] == eid and c.get('success') and not c.get('reading_incomplete')
                        and c.get('preference_object') == preference_object for c in need['contacts'])
                and not any(c.get('object_revisit') and c.get('preference_object') == preference_object
                            for c in need['contacts'])
            )
            if revisit and not (followup or plain_revisit):
                continue
            past=[c for c in history if c['topic']==topic and c['family']==e['family']
                  and not c.get('reading_incomplete') and not c.get('reading_followup')]
            weights=[.8**i for i in range(len(past)-1,-1,-1)]
            support=sum(weights)
            focused=set(self.kernel.referents.knowledge(state,need))
            def goal_gain(contact):
                original=contact.get('new_observations',[])
                items=[need['knowledge'][x] for x in original if x in need['knowledge']]
                understood=all(self.kernel.referents.record(state,need,v) for v in items)
                # Before words are interpreted, raw novelty may invite another
                # contact; it is not credited as understanding by the primary
                # feedback loop and cannot itself create a speech act.
                gain=contact.get('perception_gain',contact['gain'])
                return gain if items and not understood else gain*sum(x in focused for x in original)/max(1,len(original))
            predicted=(.5+sum(w*goal_gain(c) for w,c in zip(weights,past)))/(1+support)
            visited_topics={t for c in need['contacts'] for t in state['entities'][c['resource']].get('topics',[])}
            perspective=.1 if linked and any(t not in visited_topics for t in e['topics']) else 0
            investment=predicted+.2/(1+len(past))+perspective-.15
            candidate={'resource':eid,'expected_gain':predicted,'investment':investment,
                'experience_receipts':[c['receipt_id'] for c in past],
                'new_perspective':perspective,
                'association_sources':[r['source_id'] for r in linked] if linked else []}
            if preference_object or followup:
                weight = OBJECT_INVESTMENT_WEIGHT * preference['value']
                candidate.update(preference_object=appraisal_object, object_appraisal=preference,
                                 object_investment=weight)
                candidate['investment'] += weight
            if followup:
                candidate.update(object_revisit=True, reading_followup=followup, followup_effort=FOLLOWUP_EFFORT)
                candidate['investment'] -= FOLLOWUP_EFFORT
            if plain_revisit:
                candidate['object_revisit'] = True
                plain_revisits.append(candidate)
            else:
                candidates.append(candidate)
        if not candidates:
            if pending_candidates:return {'operation':'inquiry_wait','depends_on':[],
                'reason':'understanding_source_candidates','candidates':[]}
            discovery=self.discover(state,need)
            if discovery:return discovery
            if plain_revisits:
                selected = max(plain_revisits, key=lambda c: (c['investment'], c['resource']))
                if selected['investment'] > 0:
                    return self.contact_choice(state, need, selected, plain_revisits)
            return {'operation':'inquiry_wait','depends_on':[],'reason':'no_untried_contact','candidates':[]}
        selected=max(candidates,key=lambda c:(c['investment'],c['resource']))
        if selected['investment']<=0:
            return {'operation':'inquiry_wait','depends_on':[],'reason':'no_supported_investment','candidates':candidates}
        return self.contact_choice(state,need,selected,candidates)

    def contact_choice(self,state,need,selected,candidates):
        history=state.get('contact_experiences',[])
        remembered=next((c for c in reversed(history) if c['resource']==selected['resource'] and c['success'] and not c.get('reading_incomplete')),None)
        if remembered and not selected.get('object_revisit'):
            with self.kernel.db._get_connection() as c:
                row=c.execute('SELECT result_json FROM actions WHERE action_id=?',(remembered['receipt_id'],)).fetchone()
            if row and row[0]:
                choice = {'operation':'recall_contact','subject':selected['resource'],'predicate':'content','depends_on':[],
                    'selected':selected,'receipt_id':remembered['receipt_id'],'why':'previous_actual_contact_available'}
                if any(c.get('preference_object') for c in candidates):
                    choice['candidates'] = candidates
                return choice
        followup = selected.get('reading_followup')
        return {'operation':'observe','subject':selected['resource'],'predicate':'content',
            'depends_on':[],'selected':selected,'candidates':candidates,
            'why':followup['question']['question'] if followup else need['question']}

    def alternatives(self,state,need,choice):
        """Keep grounded means available until experiential comparison is done.

        Choosing a resource locally must not hide other routes if the shared
        individual has learned to decline that resource family. No trial is
        performed here and an unresolved observation is not bypassed.
        """
        if choice['operation'] not in ('observe','recall_contact','discover') or need.get('instrumental_plan'):
            return [choice]
        options=[choice]
        if choice['operation'] in ('observe','recall_contact'):
            for candidate in choice.get('candidates',[]):
                if candidate['resource']==choice['subject'] or candidate['investment']<=0:continue
                options.append(self.contact_choice(state,need,candidate,choice['candidates']))
            discovery=None if self.pending_candidates(state,need) else self.discover(state,need)
            if discovery:options.append(discovery)
        return options

    def discover(self,state,need):
        """A sourced interest supplies the search, never an LLM action plan."""
        if not getattr(self.kernel.orch.dyn_params,'enable_kernel_web_discovery',True):return None
        if not self.kernel.orch.tools.config.allow_web:return None
        edges=self.focused_edges(state,need)
        topics=[need['topic']]+[eid for eid,e in state['entities'].items() if e.get('kind')=='concept'
            and eid!=need['topic'] and self.kernel.social.path(edges,need['topic'],eid)]
        history={item['topic']:item for item in need.get('discoveries',[])}
        def available(t):
            item=history.get(t)
            if item is None:return True
            if item.get('error'):return item.get('retry_after',0)<=time.time()
            return item.get('next_offset') is not None
        # New observed associations open another perspective before paging the
        # same source again. Time passing alone does not reset a finished query.
        topics.sort(key=lambda t:t in history)
        topic=next((t for t in topics if available(t)),None)
        if topic is None:return None
        name=state['entities'][topic]['name']
        language='zh' if re.search(r'[\u4e00-\u9fff]',name) else 'en'
        prior=history.get(topic,{})
        offset=prior.get('offset',0) if prior.get('error') else prior.get('next_offset',0) or 0
        url='https://'+language+'.wikipedia.org/w/api.php?'+urlencode({
            'action':'query','list':'search','srsearch':name,'format':'json','utf8':1,'srlimit':3,'sroffset':offset})
        return {'operation':'discover','subject':topic,'predicate':'content','depends_on':[],
            'url':url,'language':language,'query':name,'offset':offset,'why':need['question']}

    def integrate_discovery(self,session,state,need,pending,receipt):
        choice=pending['choice'];action=pending['action_id'];found=[];error=None;next_offset=None
        result=receipt.get('result',{})
        try:
            if not receipt.get('success') or result.get('error'):raise ValueError(result.get('error','search_failed'))
            data=json.loads(result.get('body',''))
            if 'search' not in data.get('query',{}):raise ValueError('search_response_missing_results')
            next_offset=data.get('continue',{}).get('sroffset')
            if type(next_offset) is not int or next_offset<=choice.get('offset',0):next_offset=None
            for item in data['query']['search'][:3]:
                title=item.get('title')
                if not isinstance(title,str) or not title:continue
                found.append(self.offer(state,kind='web',location='https://'+choice['language']+'.wikipedia.org/wiki/'+quote(title.replace(' ','_'),safe=''),
                    topics=[choice['subject']],source_id=action,label=title))
                state['entities'][found[-1]]['sharing_scope']='public_web'
                state['entities'][found[-1]]['reader_url']=self.article_reader(state['entities'][found[-1]]['url'])
        except (ValueError,TypeError) as exc:error=str(exc)
        attempts=sum(d['topic']==choice['subject'] for d in need.get('discoveries',[]))+1
        need.setdefault('discoveries',[]).append({'topic':choice['subject'],'query':choice['query'],
            'receipt_id':action,'resources':found,'error':error,'offset':choice.get('offset',0),'next_offset':next_offset,
            'retry_after':time.time()+min(3600,30*2**min(attempts,7)) if error else None})
        need.update(status='open',reflection={'question':need['question'],'discovery_receipt':action,
            'discovered_resources':found,'search_is_not_reading':True})
        state.pop('pending_operation',None)
        self.kernel.save(session,state,'interest_source_discovery',{'need_id':need['id'],
            'receipt_id':action,'query':choice['query'],'resources':found,'error':error,'owner':'kernel'})
        return {'handled':True,'action':'discover_interest_sources','receipt_id':action,
            'discovered_resources':found,'success':error is None,'model_calls':0}

    @staticmethod
    def reading_text(resource,result):
        text=result.get('snippet',result.get('content',''))
        if resource['kind']=='web' and isinstance(result.get('body'),str):
            if resource.get('reader_url') or resource.get('reading_of'):
                try:text='\n'.join(p.get('extract','') for p in json.loads(result['body'])['query']['pages'].values())
                except (ValueError,KeyError,TypeError):text=''
            else:
                reading=Reading();reading.feed(result['body']);text=reading.text()
        return text

    def reading_quotes(self,state,need,resource,text):
        labels=self.focus_labels(state,need)
        hint=resource.get('search_appraisals',{}).get(need['id'],{})
        related=hint.get('perception_version')==2 and hint.get('relation') in ('direct','related') and hint.get('basis') and hint.get('source_id')
        material=text[:900] if related else text
        return [s.strip() for s in re.split(r'(?<=[。.!?！？])\s*|[\r\n]+',material)
            if s.strip() and (related or any(label.casefold() in s.casefold() for label in labels))]

    def recover_related_readings(self,session,state,need):
        """Revisit a real receipt when a prior lexical gate lost evidence.

        This admits observations, not understanding, and preserves the original
        outcome. Later interpretation can generate an explicit reassessment.
        """
        changed=False
        for contact in need.get('contacts',[]):
            if not contact['success'] or contact.get('reading_incomplete') or contact.get('new_observations'):continue
            resource=state['entities'][contact['resource']]
            hint=resource.get('search_appraisals',{}).get(need['id'],{})
            if hint.get('perception_version')!=2 or hint.get('relation') not in ('direct','related') or not hint.get('basis'):continue
            context=identity(json.dumps(hint,sort_keys=True,ensure_ascii=False))
            if contact.get('material_review_context')==context:continue
            with self.kernel.db._get_connection() as c:
                row=c.execute('SELECT result_json FROM actions WHERE action_id=?',(contact['receipt_id'],)).fetchone()
            if not row or not row[0]:continue
            receipt=json.loads(row[0])
            if not receipt.get('success'):continue
            text=self.reading_text(resource,receipt.get('result',{}));quotes=self.reading_quotes(state,need,resource,text)
            novel=[]
            for quote in quotes:
                fingerprint=identity(' '.join(quote.split()).casefold())
                if fingerprint in need['knowledge']:continue
                need['knowledge'][fingerprint]={'quote':quote,'source_text':text[:900],'resource':resource['id'],
                    'receipt_id':contact['receipt_id'],'epistemic_status':'observed_text_not_verified_truth'}
                novel.append(fingerprint)
            contact.update(material_review_context=context,new_observations=novel,
                perception_gain=len(novel)/max(1,len(quotes)))
            for experience in state.get('contact_experiences',[]):
                if experience['receipt_id']==contact['receipt_id']:experience.update(contact)
            changed=True
            if novel:
                record,_=self.kernel.referents.request(session,state,need,need['knowledge'][novel[0]])
                need['reflection']={'question':need['question'],'receipt_id':contact['receipt_id'],
                    'new_observations':novel,'reconsidered_from_actual_receipt':True,'interpretation_request':record['request_id']}
                need['status']='open'
        return changed

    def integrate(self,session,pending,receipt):
        k=self.kernel;state=k.state(session)
        need=next(n for n in state['needs'] if n['id']==pending['need_id'])
        if pending['choice']['operation']=='discover':
            return self.integrate_discovery(session,state,need,pending,receipt)
        action=pending['action_id'];state.pop('pending_operation',None)
        if any(c['receipt_id']==action for c in need['contacts']):
            return {'handled':True,'action':'contact_already_integrated','model_calls':0}
        resource=state['entities'][pending['choice']['subject']]
        result=receipt.get('result',{})
        ok=bool(receipt.get('success')) and not result.get('error') and result.get('status') not in ('failed','error')
        text=self.reading_text(resource,result) if ok else ''
        if followup := pending['choice']['selected'].get('reading_followup'):
            answer = reading_questions.evaluate_answer(
                followup['question'], content=text, success=ok, truncated=bool(result.get('truncated')),
            )
            reading_questions.compare_other_readings(k, session, followup['question'], answer, action)
            source_observations = reading_followups.new_source_observations(k, state, followup, answer, text, action)
            verification = {**followup, 'answer':answer, 'verification_receipt_id':action,
                            'new_source_observations':source_observations}
            contact = {'resource':resource['id'], 'family':resource['family'], 'topic':need['topic'],
                       'receipt_id':action, 'observed_at':time.time(), 'success':ok, 'gain':0.,
                       'new_observations':[], 'reading_incomplete':bool(result.get('truncated')),
                       'preference_object':followup['object_id'], 'object_revisit':True,
                       'reading_followup':verification}
            state.setdefault('contact_experiences', []).append(contact)
            need['contacts'].append(contact)
            k.save(session, state, 'reading_followup_integrated', {'need_id':need['id'], **verification})
            return {'handled':True, 'action':'inquiry_contact', 'tool':pending['tool'],
                    'resource':resource['id'], 'receipt_id':action, 'success':ok, 'gain':0.,
                    'new_observations':0, 'object_revisit':True, 'preference_object':followup['object_id'],
                    'reading_followup':verification, 'new_source_observations':len(source_observations),
                    'model_calls':0}
        topic_name=state['entities'][need['topic']]['name']
        # A grounded candidate may concern an instance without repeating the
        # category's name. Observation is admitted before semantic judgement.
        labels=self.focus_labels(state,need)
        chunks=self.reading_quotes(state,need,resource,text)
        novel=[]
        for quote in chunks:
            fingerprint=identity(' '.join(quote.split()).casefold())
            if fingerprint not in need['knowledge']:
                need['knowledge'][fingerprint]={'quote':quote,'resource':resource['id'],
                    'receipt_id':action,'source_text':text[:900],'epistemic_status':'observed_text_not_verified_truth'}
                novel.append(fingerprint)
        gain=len(novel)/max(1,len(chunks))
        if novel:
            quote=need['knowledge'][novel[-1]]['quote']
            state['observations'][k.slot(need['topic'],'latest_observed_text')]={
                'value':quote[:240],'receipt_id':action,'complete':len(quote)<=240,
                'epistemic_status':'observed_text_not_verified_truth','resource':resource['id']}
        contact={'resource':resource['id'],'family':resource['family'],'topic':need['topic'],
            'observed_at':time.time(),
            'receipt_id':action,'success':ok,'gain':gain,'new_observations':novel,'reading_incomplete':bool(result.get('truncated')),
            'expected_gain':pending['choice']['selected']['expected_gain'],
            'prediction_error':gain-pending['choice']['selected']['expected_gain']}
        if resource.get('preference_object'):
            contact['preference_object'] = resource['preference_object']
            if pending['choice']['selected'].get('object_revisit'):
                contact['object_revisit'] = True
        contact['question_focus']=labels
        contact['unfocused_material_retained']=bool(text and not chunks)
        state.setdefault('contact_experiences',[]).append(contact);need['contacts'].append(contact)
        need['evidence_refs']=list(dict.fromkeys(need['evidence_refs']+[action]))
        discovered=[]
        if ok and resource['kind']=='web' and isinstance(result.get('body'),str):
            parser=Links();parser.feed(result['body'])
            for href,label in parser.items:
                url=urldefrag(urljoin(resource['url'],href))[0]
                if topic_name.casefold() not in label.casefold() or urlsplit(url).scheme not in ('http','https'):continue
                known=set(state['entities'])
                found=self.offer(state,kind='web',location=url,topics=[need['topic']],source_id=action,label=label)
                if found not in known:discovered.append(found)
        # The next question is grounded in the contact outcome, not a timer.
        need['question']=('Where can I find another independent observation about ' if novel else 'Which other source could help me understand ')+topic_name+'?'
        need['status']='open'
        need['reflection']={'question':need['question'],'receipt_id':action,'new_observations':novel,
                            'prediction_error':contact['prediction_error'],'discovered_resources':discovered}
        k.save(session,state,'contact_experience_integrated',{'need_id':need['id'],**contact,
               'reflection':need['reflection'],'owner':'kernel'})
        if novel:
            # New source text is a local meaning gap, even before another
            # opportunity has been supplied. Preserve the document title so a
            # fictional use of a familiar word is not stripped of its context.
            state=k.state(session);need=next(n for n in state['needs'] if n['id']==pending['need_id'])
            record,created=k.referents.request(session,state,need,need['knowledge'][novel[0]])
            if created:k.save(session,state,'contact_reference_requested',{'request_id':record['request_id'],
                'receipt_id':action,'question_progress':'not_yet_established','owner':'kernel'})
        result = {'handled':True,'action':'inquiry_contact','tool':pending['tool'],'resource':resource['id'],
            'receipt_id':action,'success':ok,'gain':gain,'new_observations':len(novel),
            'discovered_resources':discovered,'question':need['question'],'model_calls':0}
        if 'preference_object' in contact:
            result['preference_object'] = contact['preference_object']
            result['object_revisit'] = contact.get('object_revisit', False)
        return result
