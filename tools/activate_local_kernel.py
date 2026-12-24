"""Show or apply the prepared local-kernel configuration; never start services."""
import argparse
from datetime import datetime,timezone
import json
from pathlib import Path
import shutil

ROOT=Path(__file__).resolve().parents[1]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config',type=Path,default=ROOT/'psyche_live_config.json')
    parser.add_argument('--backup-root',type=Path,default=ROOT/'runtime_data/kernel-activation')
    parser.add_argument('--apply',action='store_true')
    parser.add_argument('--enable-remote',action='store_true')
    args=parser.parse_args();path=args.config.resolve()
    config=json.loads(path.read_text(encoding='utf-8-sig'))
    patch={'dynamics':{'enable_local_cognitive_kernel':True,'enable_continuous_cognition':True,
        'enable_deliberation_worker':True,'enable_kernel_web_discovery':True},
        'llm':{'ego_model':'deepseek-flash','meta_model':'deepseek-flash','remote_calls_enabled':args.enable_remote}}
    changes={section+'.'+key:{'before':config.get(section,{}).get(key),'after':value}
        for section,values in patch.items() for key,value in values.items()}
    report={'applied':False,'services_started':False,'config':str(path),'changes':changes}
    if args.apply:
        folder=args.backup_root.resolve()/datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S-%f')
        folder.mkdir(parents=True,exist_ok=False);backup=folder/path.name;shutil.copy2(path,backup)
        for section,values in patch.items():config.setdefault(section,{}).update(values)
        temporary=path.with_name(path.name+'.activation.tmp')
        temporary.write_text(json.dumps(config,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        temporary.replace(path);report.update(applied=True,backup=str(backup))
        (folder/'activation.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
