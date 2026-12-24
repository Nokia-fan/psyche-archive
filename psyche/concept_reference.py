"""Sourced expressions address persistent referents, not spelling identities.

Retrieval supplies candidates; it never decides that similar descriptions are
identical. Local interpretation supplies a correspondence, retained with the
experience that supported it. Established correspondences work without LLMs.
"""
import re
import unicodedata
import time
from datetime import datetime,timedelta,timezone
from psyche.kernel_native_foundation import active_relation


def normalized(text):
    return ''.join(unicodedata.normalize('NFKC',str(text)).casefold().split())


def context_of(item,entity=None):
    result=dict((entity or {}).get('context') or {})
    result.update(item.get('context') or {})
    return {k:v for k,v in result.items() if k in ('world','condition','time','perspective') and isinstance(v,str) and v}


def applicable(claim,query):
    """A qualified statement cannot silently become an unqualified fact."""
    return all(query.get(k)==v for k,v in claim.items()) and claim.get('world')==query.get('world')


class ConceptReference:
    def __init__(self,kernel):self.k=kernel

    @staticmethod
    def context_catalog(state):
        """Build stable context referents, including pre-indexed memories."""
        from psyche.local_cognitive_kernel import key
        catalog={sid:dict(s) for sid,s in state.get('context_symbols',{}).items()}
        facts=[f for r in state.get('contact_understandings',{}).values() for f in r.get('facts',[])]
        for item in list(state['entities'].values())+state.get('assertions',[])+state.get('needs',[])+facts:
            context=item.get('context',{})
            if item.get('state_scope')=='current' and re.fullmatch(r'\d{4}-\d{2}-\d{2}(?: .*)?',str(context.get('time',''))):
                item['observed_context_time']=context.pop('time')
                item.get('context_refs',{}).pop('time',None)
            for dimension,value in context.items():
                world=context.get('world') if dimension!='world' else None
                sid='context_'+key([dimension,world,value])
                catalog.setdefault(sid,{'id':sid,'dimension':dimension,'meaning':value,'world':world,'designations':[]})
        return catalog

    def prepare_contexts(self,state,proposal,text,source_id,call_id,*,anchor_relative_time=True):
        """Bind new context wording to an interpreted context referent.

        No fuzzy label equality: an unfamiliar expression needs an explicit
        local correspondence; established expressions resolve deterministically.
        """
        from psyche.local_cognitive_kernel import key
        catalog=self.context_catalog(state)
        for item in proposal.get('entities',[])+proposal.get('assertions',[])+proposal.get('needs',[]):
            relative=item.get('time_ref')
            if relative and anchor_relative_time:
                with self.k.db._get_connection() as c:
                    event=c.execute('SELECT timestamp FROM inbound_events WHERE event_id=?',(source_id,)).fetchone()
                    material=c.execute('SELECT created_at FROM kernel_inputs WHERE source_id=?',(source_id,)).fetchone()
                when=event[0] if event else material[0] if material else self.k.symbolizer.material_time('',source_id)
                day=datetime.fromtimestamp(when,timezone(timedelta(hours=8)))-timedelta(days=relative['days_ago'])
                if item.get('state_scope')!='current':
                    item.setdefault('context',{})['time']=day.date().isoformat()+(' '+relative['part'] if relative.get('part') else '')
                else:
                    item['observed_context_time']=item.get('context',{}).pop('time',day.date().isoformat())
                item.setdefault('context_refs',{}).pop('time',None)
                item['time_basis']={'source_id':source_id,'experienced_at':when,'days_ago':relative['days_ago']}
            elif relative:
                item.setdefault('context',{}).update(time='叙述时点尚未定位',perspective=source_id)
                item['time_basis']={'source_id':source_id,'status':'unresolved_document_time','relative':relative}
            context=item.get('context',{})
            if not context:continue
            surface=dict(context);refs=item.get('context_refs',{});resolved={}
            for dimension in sorted(context,key=lambda d:d!='world'):
                value=context[dimension];world=context.get('world') if dimension!='world' else None
                symbol=catalog.get(refs.get(dimension))
                if symbol and (symbol['dimension']!=dimension or symbol.get('world')!=world):symbol=None
                if symbol is None:
                    matches=[c for c in catalog.values() if c['dimension']==dimension and c.get('world')==world
                        and normalized(value) in {normalized(c['meaning'])}|{normalized(b['text']) for b in c.get('designations',[]) if b.get('status')=='active'}]
                    symbol=matches[0] if len(matches)==1 else None
                if symbol is None:
                    sid='context_'+key([dimension,world,value])
                    symbol=catalog.setdefault(sid,{'id':sid,'dimension':dimension,'meaning':value,'world':world,'designations':[]})
                # Keep the actual clause as the witness, not invented evidence
                # that the isolated context label occurred literally.
                quote=item.get('quote')
                if isinstance(quote,str) and quote and quote in text:
                    self.learn(symbol,{'surface':value,'quote':quote},text,source_id,call_id)
                elif value in text:self.learn(symbol,{'surface':value},text,source_id,call_id)
                context[dimension]=symbol['meaning'];resolved[dimension]=symbol['id']
            item['context_surface']=surface;item['context_refs']=resolved
        if catalog:state['context_symbols']=catalog

    @staticmethod
    def forms(entity):
        forms=[entity.get('name',''),entity.get('path','')]
        forms.extend(b['text'] for b in entity.get('designations',[]) if b.get('status')=='active')
        return list(dict.fromkeys(f for f in forms if f))

    def candidates(self,state,fragment,limit=8):
        text=normalized(fragment)
        grams=lambda s:set(re.findall(r'[a-z0-9_]+',s))|{s[i:i+2] for i in range(len(s)-1)}
        query=grams(text);ranked=[]
        active={n.get('topic',n.get('subject')) for n in state.get('needs',[]) if n.get('status') not in ('satisfied','superseded')}
        descriptions={}
        for a in state.get('assertions',[]):
            if a.get('status')=='active':descriptions.setdefault(a['subject'],[]).append(a['quote'])
        for i,(eid,e) in enumerate(state['entities'].items()):
            forms=self.forms(e);exact=[f for f in forms if len(normalized(f))>1 and normalized(f) in text]
            description=' '.join(descriptions.get(eid,[])[-3:]+[e.get('definition_quote','')])
            overlap=len(query & grams(normalized(description)))
            # A small salient shortlist permits local interpretation of a new
            # paraphrase with no shared spelling. It is explicitly not a match.
            score=(100+max(map(len,exact))) if exact else min(overlap,30)+(3 if eid in active else .5 if description else 0)
            if score:ranked.append((score,i,eid,{'kind':'designation' if exact else 'description_or_concern',
                'expressions':exact,'shared_features':overlap}))
        ranked.sort(reverse=True)
        return [(eid,basis) for _,_,eid,basis in ranked[:limit]]

    def resolve(self,state,entity,session,source_id):
        from psyche.local_cognitive_kernel import key
        requested=entity.get('id');world=context_of(entity).get('world');role=entity.get('role')
        instance = entity.get('referent_kind') in ('individual', 'event')
        if requested in state['entities']:
            old=state['entities'][requested]
            if (not world or world==context_of(old).get('world')) and not (instance and old.get('preference_quality')):
                return requested,[]
        if entity.get('new_instance') is True:return None,[]
        if role in ('self','interlocutor'):return None,[]
        surface=normalized(entity.get('name',''))
        matches=[eid for eid,e in state['entities'].items() if surface and not e.get('role')
            and e.get('kind')==entity.get('kind','concept') and context_of(e).get('world')==world
            and not e.get('reference_candidates') and surface in {normalized(f) for f in self.forms(e)}]
        reserved = [eid for eid in matches if instance and state['entities'][eid].get('preference_quality')]
        if reserved:
            matches = [eid for eid in matches if eid not in reserved]
            if not matches:
                return 'object_'+key(['individual',session,source_id,requested]),[]
        parents={r['value']:r['subject'] for r in state.get('relations',[]) if active_relation(state, r)
            and r.get('predicate')=='same_referent'}
        roots=[]
        for eid in matches:
            seen=set()
            while eid in parents and eid not in seen:seen.add(eid);eid=parents[eid]
            if eid in state['entities'] and context_of(state['entities'][eid]).get('world')==world:roots.append(eid)
        matches=list(dict.fromkeys(roots))
        # A source-scoped referent requires its explicit ID when a generic
        # topic has the same name. Source objects are never collapsed into it.
        if len(matches)==1:return matches[0],[]
        if len(matches)>1:return 'object_'+key(['unresolved_reference',session,source_id,surface,world]),matches
        if world:return 'object_'+key([entity.get('kind','concept'),world,entity.get('name',requested)]),[]
        return None,[]

    @staticmethod
    def learn(entity,proposal,text,source_id,call_id,state=None):
        surface=proposal.get('surface') or proposal.get('name')
        if not isinstance(surface,str) or not surface or surface not in text:return
        quote=proposal.get('quote') or surface
        if not isinstance(quote,str) or surface not in quote or quote not in text:return
        replaced=proposal.get('revises_reference')
        if replaced and state:
            for other in state['entities'].values():
                for record in other.get('designations',[]):
                    if record['source_id']==replaced and record['text']==surface and record.get('status')=='active':
                        record.update(status='superseded',superseded_by=source_id,revision_quote=quote,revised_at=time.time())
        records=entity.setdefault('designations',[])
        if not any(r['text']==surface and r['source_id']==source_id for r in records):
            records.append({'text':surface,'quote':quote,'source_id':source_id,'call_id':call_id,'status':'active'})

    def summary(self,state,eid,basis):
        e=state['entities'][eid]
        result={k:e[k] for k in ('id','kind','name','role','path','url','topics','context','identity_basis','referent_kind','source_id','reference_candidates') if k in e}
        result['expressions']=self.forms(e)[-5:]
        result['expression_sources']=[{k:b[k] for k in ('text','source_id','quote')} for b in e.get('designations',[]) if b.get('status')=='active'][-3:]
        result['retrieval_basis']=basis
        descriptions=[{'text':a['value'],'predicate':a['predicate'],'source_id':a['source_id'],'context':a.get('context',{})}
            for a in state.get('assertions',[]) if a.get('subject')==eid and a.get('status')=='active']
        if descriptions:result['descriptions']=descriptions[-8:]
        if e.get('definition_quote'):result['definition_quote']=e['definition_quote'][:220]
        return result

    @staticmethod
    def merge_forms(target,source):
        for record in source.get('designations',[]):
            records=target.setdefault('designations',[])
            old=next((r for r in records if (r['text'],r['source_id'])==(record['text'],record['source_id'])),None)
            if old is None:records.append(dict(record))
            elif record.get('revised_at',0)>old.get('revised_at',0):old.update(record)
