"""One retained concern chooses between real contacts, without model calls."""
import copy
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from psyche.local_cognitive_kernel import LocalCognitiveKernel
from tests import test_production_desire as production


class ConcernAlternativesTests(unittest.TestCase):
    def setUp(self):
        self.f=production.ProductionDesireTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.k=self.f.k;self.s=self.f.s;self.orch=self.f.orch
        self.requests=[];requests=self.requests;self.search_hits=[];environment=self
        class Server(BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append(self.path)
                payload={'query':{'pages':{'1':{'extract':'植物叶片利用光能。'}}}} if self.path=='/article' else {'query':{'search':environment.search_hits}}
                body=json.dumps(payload).encode()
                self.send_response(200);self.end_headers();self.wfile.write(body)
            def log_message(self,*args):pass
        self.server=ThreadingHTTPServer(('127.0.0.1',0),Server)
        threading.Thread(target=self.server.serve_forever,daemon=True).start()
        self.addCleanup(self.server.server_close);self.addCleanup(self.server.shutdown)

    def frustrate(self):
        for i in range(3):self.f.read('null'+str(i)+'.txt','无关信息。','old-route')
        self.f.f.offer('untried.txt','另一些无关信息。','old-route')

    def enable_discovery(self):
        self.orch.dyn_params.enable_kernel_web_discovery=True
        self.orch.tools.config.allow_web=True
        original=self.k.continuity.discover
        def local_search(state,need):
            choice=original(state,need)
            if choice:choice.update(url=f'http://127.0.0.1:{self.server.server_port}/search')
            return choice
        self.search_patch=patch.object(self.k.continuity,'discover',side_effect=local_search)
        self.search_patch.start();self.addCleanup(self.search_patch.stop)
        execute=self.orch.tools.execute
        def local_environment(name,params,**kwargs):
            if name=='web_fetch' and params['url'].startswith(f'http://127.0.0.1:{self.server.server_port}/'):
                params={**params,'allow_loopback':True}
            return execute(name,params,**kwargs)
        adapter=patch.object(self.orch.tools,'execute',side_effect=local_environment)
        adapter.start();self.addCleanup(adapter.stop)

    def test_frustrated_reading_does_not_hide_an_actual_alternative(self):
        self.frustrate();self.enable_discovery()
        state=self.k.state(self.s)
        need=next(n for n in state['needs'] if n.get('mode')=='inquiry')
        self.assertEqual(self.k.evaluate(state,need)['operation'],'observe')
        selected=self.k.select(state,session=self.s)
        self.assertEqual(selected[0]['id'],need['id'])
        self.assertEqual(selected[1]['operation'],'discover')
        compared=selected[1]['preverbal']['alternatives']
        self.assertTrue(any(c['operation']=='observe' and c['decision']=='primary_wait' for c in compared))
        self.assertEqual(self.requests,[]) # considering a route is not executing it
        result=self.k.advance(self.s)
        self.assertEqual(result['action'],'discover_interest_sources')
        self.assertTrue(result['success'])
        self.assertEqual(self.requests,['/search'])
        self.k.desire.reconcile(self.s)
        self.assertEqual(self.k.state(self.s)['primary']['traces'][-1]['relief'],0)
        # The exhausted search and unchanged failed family do not become a loop.
        self.search_patch.stop()
        self.orch.local_kernel=self.k=LocalCognitiveKernel(self.orch)
        self.assertFalse(self.k.advance(self.s)['handled'])
        self.assertEqual(self.requests,['/search'])
        with self.orch.db._get_connection() as c:
            self.assertEqual(c.execute('select count(*) from model_calls').fetchone()[0],0)

    def test_removing_only_experience_restores_reading_preference(self):
        self.frustrate();self.enable_discovery()
        state=self.k.state(self.s)
        self.assertEqual(self.k.select(state,session=self.s)[1]['operation'],'discover')
        state['primary']['traces']=[];state['primary']['sequence']=0
        self.k.save(self.s,state,'explicit_counterfactual_ablation',{})
        self.assertEqual(self.k.select(state,session=self.s)[1]['operation'],'observe')

    def test_no_available_alternative_does_not_force_an_action(self):
        self.frustrate()
        state=self.k.state(self.s)
        self.assertIsNone(self.k.select(state,session=self.s))
        self.assertFalse(self.k.advance(self.s)['handled'])
        self.assertEqual(self.requests,[])

    def test_new_evidence_context_can_reopen_same_family_without_erasing_failure(self):
        self.frustrate()
        state=self.k.state(self.s);need=next(n for n in state['needs'] if n.get('mode')=='inquiry')
        self.assertIsNone(self.k.select(state,session=self.s))
        chosen=self.k.evaluate(state,need)['subject'];old=copy.deepcopy(state['primary']['traces'])
        state['entities'][chosen]['search_appraisals']={need['id']:{'relation':'direct',
            'basis':'植物叶片的观测材料','source_id':'explicit-interpreted-snippet-fixture','perception_version':2}}
        self.k.save(self.s,state,'explicit_new_evidence_context',{})
        self.assertEqual(self.k.select(state,session=self.s)[1]['subject'],chosen)
        self.assertEqual(self.k.state(self.s)['primary']['traces'],old)
        result=self.k.advance(self.s)
        self.assertEqual(result['action'],'inquiry_contact')
        self.assertEqual(result['resource'],chosen)
        self.k.desire.reconcile(self.s)
        # The favorable snippet did not fabricate knowledge in an empty file.
        self.assertEqual(self.k.state(self.s)['primary']['traces'][-1]['relief'],0)

    def test_waiting_for_interpretation_cannot_be_bypassed_by_search(self):
        self.frustrate();self.enable_discovery()
        state=self.k.state(self.s);need=next(n for n in state['needs'] if n.get('mode')=='inquiry')
        choice={'operation':'inquiry_wait','reason':'integrating_recent_observation','depends_on':[]}
        self.assertEqual(self.k.continuity.alternatives(state,need,choice),[choice])
        self.assertEqual(self.requests,[])

    def test_unrelated_pending_interpretation_does_not_block_an_available_contact(self):
        ready=self.f.f.offer('ready.txt','植物叶片利用光能。','ready-family')
        uncertain=self.f.f.offer('uncertain.txt','未知材料。','unknown-family')
        self.k.continuity.reconcile(self.s);state=self.k.state(self.s)
        need=next(n for n in state['needs'] if n.get('mode')=='inquiry')
        state['source_catalogs']={'waiting':{'need_id':need['id'],'status':'pending',
            'request_id':'explicit-pending-interpretation','payload':{'items':[{'resource_id':uncertain}]}}}
        self.k.save(self.s,state,'independent_language_job_fixture',{})
        self.orch.ego.config.remote_calls_enabled=True
        result=self.k.advance(self.s)
        self.assertEqual(result['action'],'inquiry_contact');self.assertEqual(result['resource'],ready)
        with self.orch.db._get_connection() as c:
            self.assertEqual(c.execute('select count(*) from model_calls').fetchone()[0],0)

    def test_search_fragment_retains_actual_evidence_without_article_boilerplate(self):
        from psyche.experiential_continuity import Reading
        reader=Reading(fragment=True)
        reader.feed('植物<span class="searchmatch">叶片</span>利用光能 &amp; 水。<script>fake</script>')
        self.assertEqual(reader.text(),'植物 叶片 利用光能 & 水。')
        article=Reading();article.feed('<nav>植物目录</nav>outside<p>正文</p>')
        self.assertEqual(article.text(),'正文')

    def test_disqualified_results_resolve_search_without_knowledge_reward(self):
        self.enable_discovery();self.search_hits=[{'title':'植物软件','snippet':'植物软件是一款电脑游戏。'}]
        self.k.continuity.reconcile(self.s)
        result=self.k.advance(self.s);self.assertEqual(result['action'],'discover_interest_sources')
        self.k.desire.reconcile(self.s);self.k.continuity.reconcile(self.s)
        state=self.k.state(self.s);record=next(iter(state['source_catalogs'].values()))
        item=record['payload']['items'][0]
        self.assertEqual(item['snippet'],'植物软件是一款电脑游戏。')
        self.k.source_candidates.adopt(self.s,record['request_id'],{'items':[
            {'resource_id':item['resource_id'],'relation':'unrelated','basis':item['snippet']}]},'explicit-meaning-fixture')
        self.k.desire.reconcile(self.s)
        state=self.k.state(self.s);e=next(iter(state['primary']['episodes'].values()))
        self.assertEqual(e['status'],'integrated');self.assertEqual(e['measured_gain'],0)
        self.assertEqual(e['disqualified_candidates'],[item['resource_id']])
        self.assertEqual(state['primary']['traces'][0]['relief'],0)
        self.assertEqual(self.requests,['/search'])

    def test_context_migration_preserves_old_outcomes_as_unknown_context(self):
        self.frustrate();state=self.k.state(self.s);p=state['primary']
        p['cue_dim']=4
        for e in p['traces']+list(p['episodes'].values()):e['cue']=e['cue'][:4]
        if p.get('frame'):p['frame']['cue']=p['frame']['cue'][:4]
        before=copy.deepcopy(p['traces']);self.k.save(self.s,state,'old_context_fixture',{})
        self.k.desire.ensure(self.s);self.k.desire.ensure(self.s)
        migrated=self.k.state(self.s)['primary']
        self.assertEqual(migrated['cue_dim'],8)
        self.assertEqual(len(migrated['traces']),len(before))
        for old,new in zip(before,migrated['traces']):
            self.assertEqual(new['cue'],old['cue']+[0.]*4)
            self.assertEqual(new['change'],old['change']);self.assertEqual(new['receipt_id'],old['receipt_id'])

    def test_later_actual_reading_revises_prior_search_outcome_once_after_restart(self):
        from tests.test_contact_understanding import finish_reference
        self.test_disqualified_results_resolve_search_without_knowledge_reward()
        state=self.k.state(self.s);record=next(iter(state['source_catalogs'].values()))
        item=record['payload']['items'][0];old=copy.deepcopy(record)
        record.update(request_id=record['request_id']+':corrected-context',status='pending')
        state.setdefault('source_catalog_history',[]).append(old)
        state['entities'][item['resource_id']]['reader_url']=f'http://127.0.0.1:{self.server.server_port}/article'
        self.k.save(self.s,state,'explicit_interpretation_revision_fixture',{})
        self.k.source_candidates.adopt(self.s,record['request_id'],{'items':[
            {'resource_id':item['resource_id'],'relation':'direct','basis':item['snippet']}]},'revised-meaning-fixture')
        # Reinterpreting a hint alone must not create a successful search.
        self.k.desire.reconcile(self.s)
        self.assertEqual(self.k.state(self.s)['primary']['traces'][-1]['relief'],0)
        result=self.k.advance(self.s);self.assertEqual(result['action'],'inquiry_contact')
        finish_reference(self.k,self.s,result['receipt_id'])
        self.k.desire.reconcile(self.s)
        state=self.k.state(self.s);search=next(e for e in state['primary']['episodes'].values() if e['kind']=='seek_source')
        self.assertEqual(search['measured_gain'],0);self.assertEqual(search['reassessed_gain'],1)
        corrections=[t for t in state['primary']['traces'] if t.get('reassessment_of')==search['action_id']]
        self.assertEqual(len(corrections),1);self.assertGreater(corrections[0]['change'][0],0)
        self.assertEqual(self.requests,['/search','/article'])
        before=copy.deepcopy(state['primary']['traces'])
        self.orch.local_kernel=self.k=LocalCognitiveKernel(self.orch)
        self.k.desire.reconcile(self.s)
        self.assertEqual(self.k.state(self.s)['primary']['traces'],before)

    def related_hint(self,resource):
        state=self.k.state(self.s);need=next(n for n in state['needs'] if n.get('mode')=='inquiry')
        state['entities'][resource].setdefault('search_appraisals',{})[need['id']]={
            'relation':'related','basis':'叶片的观测材料','source_id':'explicit-snippet-fixture','perception_version':2}
        self.k.save(self.s,state,'explicit-source-context-fixture',{})

    def interpret_part(self,receipt,related):
        state=self.k.state(self.s)
        record=next(r for r in state['contact_understandings'].values() if r['receipt_id']==receipt)
        p=record['payload'];text=p['source']['text']
        proposal={'object':{'name':'叶片','kind':'器官','quote':text},'relation':'different_object',
            'basis':[{'source_id':receipt,'quote':text}]+p['focus']['grounds'],
            'facts':[{'predicate':'function','value':text,'quote':text}]}
        if related:proposal['focus_relation']={'predicate':'part_of','aspect':'叶片具有光合作用功能','quote':text}
        self.k.referents.adopt(self.s,record['request_id'],proposal,'explicit-part-meaning-fixture')
        with self.k.db._get_connection() as c:c.execute("UPDATE kernel_inputs SET status='integrated' WHERE source_id=?",(record['request_id'],))

    def test_related_body_without_topic_word_is_interpreted_before_any_reward(self):
        resource=self.f.f.offer('leaf.txt','叶片通过光合作用利用光能。','observed')
        self.k.continuity.reconcile(self.s);self.related_hint(resource)
        result=self.k.advance(self.s);self.assertEqual(result['new_observations'],1)
        self.k.desire.reconcile(self.s);state=self.k.state(self.s)
        self.assertFalse(state['primary']['traces'])
        self.interpret_part(result['receipt_id'],True);self.k.desire.reconcile(self.s)
        state=self.k.state(self.s);need=next(n for n in state['needs'] if n.get('mode')=='inquiry')
        self.assertTrue(self.k.referents.knowledge(state,need))
        self.assertGreater(state['primary']['traces'][-1]['change'][1],0)

    def test_related_hint_cannot_force_understanding_when_actual_body_disagrees(self):
        resource=self.f.f.offer('wrong.txt','火星拥有两颗天然卫星。','observed')
        self.k.continuity.reconcile(self.s);self.related_hint(resource)
        result=self.k.advance(self.s);self.assertEqual(result['new_observations'],1)
        self.interpret_part(result['receipt_id'],False);self.k.desire.reconcile(self.s)
        state=self.k.state(self.s);need=next(n for n in state['needs'] if n.get('mode')=='inquiry')
        self.assertFalse(self.k.referents.knowledge(state,need))
        self.assertEqual(state['primary']['traces'][-1]['relief'],0)

    def test_cached_reading_can_be_reconsidered_without_another_tool_call(self):
        resource=self.f.f.offer('cached.txt','叶片通过光合作用利用光能。','observed')
        result=self.k.advance(self.s);self.assertEqual(result['new_observations'],0)
        self.k.desire.reconcile(self.s);self.related_hint(resource)
        with patch.object(self.orch.tools,'execute',side_effect=AssertionError('no repeated IO')):
            self.k.continuity.reconcile(self.s)
            self.orch.local_kernel=self.k=LocalCognitiveKernel(self.orch)
            self.k.continuity.reconcile(self.s)
            self.interpret_part(result['receipt_id'],True);self.k.desire.reconcile(self.s)
            state=self.k.state(self.s);need=next(n for n in state['needs'] if n.get('mode')=='inquiry')
            self.assertEqual(need['contacts'][0]['gain'],0) # original observation retained
            self.assertEqual(len(self.k.referents.knowledge(state,need)),1)
            e=next(e for e in state['primary']['episodes'].values() if e['kind']=='read')
            self.assertEqual(e['measured_gain'],0);self.assertEqual(e['reassessed_gain'],1)
            self.assertEqual(len(e['reassessments']),1)
            before=copy.deepcopy(state['primary']['traces']);self.k.desire.reconcile(self.s)
            self.assertEqual(self.k.state(self.s)['primary']['traces'],before)

    def test_realized_feedback_precedes_more_candidate_interpretations(self):
        self.test_later_actual_reading_revises_prior_search_outcome_once_after_restart()
        state=self.k.state(self.s);meaning=next(iter(state['contact_understandings'].values()))
        catalog=next(iter(state['source_catalogs'].values()));catalog['status']='pending'
        self.k.save(self.s,state,'explicit_reopened_language_jobs',{})
        self.k.ingest(self.s,catalog['request_id'],json.dumps(catalog['payload']),origin='source_candidates')
        with self.orch.db._get_connection() as c:
            c.execute("UPDATE kernel_inputs SET status='pending' WHERE source_id IN (?,?)",(meaning['request_id'],catalog['request_id']))
        self.assertEqual(self.k.desire.language_sources(),[meaning['request_id']])
        with self.orch.db._get_connection() as c:c.execute("UPDATE kernel_inputs SET status='integrated' WHERE source_id=?",(meaning['request_id'],))
        self.assertIn(catalog['request_id'],self.k.desire.language_sources())


if __name__=='__main__':unittest.main()
