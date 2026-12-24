"""Interpret search snippets as contact opportunities, never as knowledge."""
import json
import time

PROMPT='''解释搜索结果与当前具体关注的关系，只输出JSON：
{"items":[{"resource_id":"给定ID","relation":"direct|related|unrelated|unclear","basis_unit":1}]}
每个候选恰好一项。direct描述同一具体对象；related有明确相关内容；unrelated只是同名、部分字词匹配或不同作品/人物；unclear是摘要不足。
以focus的实际经历和query为语境，不能把标题含几个相同字当成同一对象。basis_unit为0表示该候选title，1表示snippet，由内核回填原文，不抄写引用。不要选择行动、编造正文、推断情绪。'''


class SourceCandidates:
    def __init__(self,kernel):self.k=kernel

    def prepare(self,session,state,need):
        from psyche.local_cognitive_kernel import key
        from psyche.experiential_continuity import Reading
        tried={c['resource'] for c in need['contacts']}
        focus=self.k.referents.context(state,need);version=key(['source-fragment-v2',focus])
        for discovery in reversed(need.get('discoveries',[])):
            available=[state['entities'][eid] for eid in discovery.get('resources',[]) if eid not in tried]
            slot=key([need['id'],discovery['receipt_id']])
            previous=state.get('source_catalogs',{}).get(slot)
            if not available or previous and previous.get('context_version')==version:continue
            with self.k.db._get_connection() as c:row=c.execute('SELECT result_json FROM actions WHERE action_id=?',(discovery['receipt_id'],)).fetchone()
            try:results=json.loads(json.loads(row[0])['result']['body'])['query']['search'] if row else []
            except (ValueError,KeyError,TypeError):results=[]
            items=[]
            for e in available:
                hit=next((r for r in results if r.get('title')==e['name'] and r.get('snippet')),None)
                if not hit:continue
                # Search snippets are HTML fragments, commonly plain text with
                # inline spans. Article-body extraction silently erased them.
                parser=Reading(fragment=True);parser.feed(hit['snippet'])
                items.append({'resource_id':e['id'],'title':e['name'],'snippet':parser.text()[:400]})
            if not items:continue
            source='sourcecatalog_'+key([slot,version])
            payload={'receipt_id':discovery['receipt_id'],'query':discovery['query'],
                'focus':focus,'items':items}
            if previous:
                state.setdefault('source_catalog_history',[]).append(previous)
                with self.k.db._get_connection() as c:c.execute("UPDATE kernel_inputs SET status='retained_observation' WHERE source_id=? AND status='pending'",(previous['request_id'],))
            state.setdefault('source_catalogs',{})[slot]={'request_id':source,'need_id':need['id'],
                'receipt_id':discovery['receipt_id'],'payload':payload,'context_version':version,'status':'pending','created_at':time.time()}
            self.k.ingest(session,source,json.dumps(payload,ensure_ascii=False),origin='source_candidates')
            return True
        return False

    def interpret(self,session,source,text):
        payload=json.loads(text);expected={e['resource_id']:e for e in payload['items']}
        def validate(proposal):
            rows=proposal.get('items') if isinstance(proposal,dict) else None
            if not isinstance(rows,list) or len(rows)!=len(expected):raise ValueError('candidate_interpretation_coverage')
            seen=set()
            for row in rows:
                if not isinstance(row,dict) or row.get('resource_id') not in expected or row['resource_id'] in seen:raise ValueError('candidate_interpretation_identity')
                seen.add(row['resource_id']);item=expected[row['resource_id']]
                if 'basis_unit' in row:
                    if type(row['basis_unit']) is not int or row['basis_unit'] not in (0,1):raise ValueError('candidate_interpretation_unit')
                    row['basis']=item['title' if row['basis_unit']==0 else 'snippet']
                if row.get('relation') not in ('direct','related','unrelated','unclear'):raise ValueError('candidate_interpretation_relation')
                if not isinstance(row.get('basis'),str) or not row['basis'] or row['basis'] not in item['title']+'\n'+item['snippet']:raise ValueError('candidate_interpretation_source')
        return self.k.symbolizer._request(session,source,json.dumps(payload,ensure_ascii=False,separators=(',',':')),PROMPT,
            'interpret_source_candidates','background',None,500,validate)

    def adopt(self,session,source,proposal,call):
        state=self.k.state(session)
        record=next((r for r in state.get('source_catalogs',{}).values() if r['request_id']==source),None)
        if not record or record['status']=='interpreted':return []
        for row in proposal['items']:
            state['entities'][row['resource_id']].setdefault('search_appraisals',{})[record['need_id']]={**row,
                'source_id':record['receipt_id'],'call_id':call,'request_id':source,'perception_version':2,
                'epistemic_status':'search_hint_not_reading'}
        record.update(status='interpreted',items=proposal['items'],call_id=call)
        self.k.save(session,state,'source_candidates_understood',{'source_id':source,'search_receipt':record['receipt_id'],
            'items':proposal['items'],'knowledge_gain':0,'owner':'kernel'})
        return []
