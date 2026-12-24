"""Real language admission and a real background worker; only invented local Web input."""
import argparse
import json
import os
from pathlib import Path
import tempfile
import time
from unittest.mock import patch

from tools.blackbox_cognition import ROOT, Subject, credential_environment, PaidTrialTransport


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('report',type=Path)
    parser.add_argument('--scene',choices=('lamps','window'),default='lamps')
    args=parser.parse_args()
    if args.report.exists():parser.error('choose a new report path')
    llm=json.loads((ROOT/'psyche_live_config.json').read_text(encoding='utf-8-sig'))['llm']
    url=llm['openai_base_url']
    guard=PaidTrialTransport(ROOT/'runtime_data/all-batches-20261112-214321/autonomous-two-topic-real-v2/shared-spend.sqlite3',
        model='deepseek-flash',base_url=url,authorized_profile='language-listener-20261118',token_limit=6500000,call_limit=2500)
    report={'materials':[],'immediate_messages':[]}
    with tempfile.TemporaryDirectory() as folder, credential_environment('G:/Hermes/.env'), guard:
        s=Subject(Path(folder),full_config={'dynamics':{'enable_web_grounded_reasoning':True}},
                  llm={'run_mode':'openai','remote_calls_enabled':True,'ego_model':'deepseek-flash',
                                   'openai_base_url':url,'enable_thinking':False})
        worker=s.orch.deliberation_worker
        try:
            s.orch.ego.config.openai_api_key=llm.get('openai_api_key') or os.environ['OPENAI_API_KEY']
            # The probe budgets only this reader. Skip the unrelated legacy card compiler.
            with patch.object(s.k.symbolizer,'interpret',return_value={'status':'model_paused'}):
                worker.enabled=True
                worker.start()
                materials=(['如果甲灯亮着，乙灯就会亮着。','甲灯亮着。'] if args.scene=='lamps'
                           else ['如果北窗开着，门帘就会晃动。','北窗开着。'])
                for text in materials:
                    admission=s.orch.cognition.accept_web(text)
                    src=admission['inbound_event_id']
                    report['immediate_messages'].append(len(s.messages()))
                    deadline=time.monotonic()+130
                    while time.monotonic()<deadline:
                        with s.orch.db._get_connection() as c:
                            row=c.execute('SELECT status,error FROM reasoning_inbox WHERE source=?',(src,)).fetchone()
                            failed=c.execute('SELECT count(*) FROM local_symbolization_calls WHERE source_id=? AND error IS NOT NULL',(src,)).fetchone()[0]
                        if row and (row['status']=='integrated' or failed>=2):break
                        time.sleep(.1)
                    report['materials'].append(dict(text=text,source=src,status=row['status'],error=row['error']))
                    if row['status']!='integrated':break
                deadline=time.monotonic()+4
                while time.monotonic()<deadline and not s.messages():time.sleep(.1)
                worker.stop()
            report.update(messages=s.messages(),state=s.k.reasoning.state(s.session),worker_errors=worker.errors_count)
            with s.orch.db._get_connection() as c:
                report['calls']=[dict(r) for r in c.execute('''SELECT l.source_id,l.output_text,m.prompt_tokens,m.completion_tokens
                    FROM local_symbolization_calls l LEFT JOIN model_calls m USING(call_id) WHERE l.purpose='information_intake_v1'
                    ORDER BY l.created_at''')]
            args.report.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
            print('integrated',sum(m['status']=='integrated' for m in report['materials']),
                  'messages',len(report['messages']),'calls',len(report['calls']))
        finally:
            worker.stop()
            s.close()


if __name__=='__main__':main()
