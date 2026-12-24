"""Run repository unittest modules in a disposable source snapshot."""
import ast
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

ROOT=Path(__file__).resolve().parents[1]


def main():
    out=Path(sys.argv[1]).resolve();out.mkdir(parents=True,exist_ok=False)
    src=out/'source';src.mkdir()
    allowed={'.py','.json','.md','.txt','.html','.js','.css','.bat','.ps1','.toml','.yaml','.yml','.csv','.sql'}
    directories=['psyche','models','devices','embodied','computer_runtime','psyche_acceptance','tests','tools','docs','.agents']
    for base in [ROOT]+[ROOT/d for d in directories]:
        paths=base.glob('*') if base==ROOT else base.rglob('*')
        for path in paths:
            if not path.is_file() or path.suffix not in allowed or '__pycache__' in path.parts:continue
            if path.name in ('psyche_live_config.json','psyche_state.json') or path.name.startswith(('temp_','test_state')):continue
            target=src/path.relative_to(ROOT);target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(path,target)
    fixture=Path('_archive_baseline_20261105/databases/psyche_history_backup.db')
    if (ROOT/fixture).is_file():
        (src/fixture).parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(ROOT/fixture,src/fixture)
    env=os.environ.copy();env['PYTHONUTF8']='1';env['PYTHONPATH']=str(src)
    for key in list(env):
        if key.startswith(('PSYCHE_','OPENAI_','GEMINI_')):env.pop(key,None)
    result={'scope':'isolated source snapshot; unittest modules individually; no paid probe or production startup',
            'started_at':time.time(),'modules':[],'manual_entrypoints':[]}
    selected=set(sys.argv[2:])
    available={'tests.'+p.stem for p in (src/'tests').glob('test_*.py')}
    if selected-available:raise ValueError('Unknown test modules: '+str(sorted(selected-available)))
    result['selection']=sorted(selected) if selected else 'all'
    for module in sorted((src/'tests').glob('test_*.py')):
        if selected and 'tests.'+module.stem not in selected:continue
        tree=ast.parse(module.read_text(encoding='utf-8-sig'))
        if not any(isinstance(node,ast.ClassDef) for node in tree.body):
            result['manual_entrypoints'].append(module.name);continue
        name='tests.'+module.stem;start=time.time()
        log=out/(module.stem+'.log')
        with log.open('wb') as stream:
            process=subprocess.Popen([sys.executable,'-X','utf8','-m','unittest',name],cwd=src,env=env,
                stdout=stream,stderr=subprocess.STDOUT,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            try:code=process.wait(timeout=180)
            except subprocess.TimeoutExpired:
                process.kill();process.wait();code='TIMEOUT'
        text=log.read_text(encoding='utf-8',errors='replace')
        count=re.search(r'Ran (\d+) tests?',text)
        row={'module':name,'exit_code':code,'tests':int(count.group(1)) if count else None,'seconds':round(time.time()-start,2)}
        result['modules'].append(row)
        (out/'suite.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
        print(json.dumps(row),flush=True)
    result['finished_at']=time.time()
    result['failures']=[m for m in result['modules'] if m['exit_code']!=0]
    result['tests']=sum(m['tests'] or 0 for m in result['modules'])
    (out/'suite.json').write_text(json.dumps(result,indent=2),encoding='utf-8')


if __name__=='__main__':main()
