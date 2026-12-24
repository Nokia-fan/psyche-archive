"""Probe or continuously monitor Psyche, QQ and computer interaction services."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from psyche.service_monitor import probe_services,watch

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--watch',action='store_true')
    parser.add_argument('--interval',type=float,default=15)
    parser.add_argument('--observe-only',action='store_true')
    args=parser.parse_args()
    result=watch(interval=max(1,args.interval),recover=not args.observe_only) if args.watch else probe_services()
    print(json.dumps(result,ensure_ascii=False,indent=2))
