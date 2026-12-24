"""Run conversation cognition independently of web clients and the HTTP adapter."""
import argparse
import json
import logging
import os
import threading
import time
from pathlib import Path

from api import PsycheAgentAPI
from psyche.kernel_native_foundation import install as install_foundation
from psyche.native_personality import configure
from psyche.conversation_runtime import ConversationRuntime
from psyche.private_study import restore_exploration_attention
from tools.calibration_input import translate
from tools.calibration_social_input import translate_social


def initialize_resident(kernel, session):
    """Restore the resident and admit its structured starting concepts."""
    configure(kernel)
    kernel.prepare_session(session)
    installed = install_foundation(kernel, session)
    restore_exploration_attention(kernel, session, kernel.state(session), time.time())
    return installed


# Existing experiments import this entry point when resuming a resident.
load_persona = initialize_resident


def run(root):
    instance = root / "instance"
    cfg = instance / "config" / "psyche_config.json"
    if not cfg.exists():
        cfg.parent.mkdir(parents=True,exist_ok=True)
        cfg.write_text(json.dumps({"llm":{"run_mode":"mock","remote_calls_enabled":False},
            "dynamics":{"enable_local_cognitive_kernel":True,"enable_continuous_cognition":True,
                        "enable_kernel_web_discovery":False,"enable_deliberation_worker":False}}), encoding="utf-8")
    api=PsycheAgentAPI(run_root=str(instance),instance_id="blackbox",auto_load=False)
    try:
        orch=api.orchestrator
        session=orch.cognition.web_session()
        initialize_resident(orch.local_kernel,session)
        runtime=ConversationRuntime(orch.local_kernel,session,translate,translate_social,intent_only=True)
        with runtime.mail.connection() as c:
            c.execute("""CREATE TABLE IF NOT EXISTS conversation_service
                      (id INTEGER PRIMARY KEY,session TEXT,pid INTEGER,heartbeat REAL)""")
            c.execute("INSERT OR REPLACE INTO conversation_service VALUES(1,?,?,?)",(session,os.getpid(),time.time()))
        def heartbeat():
            while not runtime.stop.wait(3):
                try:
                    with runtime.mail.connection() as c:
                        c.execute("UPDATE conversation_service SET heartbeat=? WHERE id=1 AND pid=?",(time.time(),os.getpid()))
                except Exception:
                    logging.exception("Conversation heartbeat")
        thread=threading.Thread(target=heartbeat,daemon=True)
        thread.start()
        from tools.resident_inventory_service import inventory_station
        try:
            with inventory_station(instance,os.getpid(),runtime.stop) as station:
                if station is not None:
                    runtime.run(settle_drives=orch.settle_subject_drives, work_step=station, check_owner=True)
        finally:
            runtime.stop.set()
            thread.join()
            with runtime.mail.connection() as c:
                c.execute("UPDATE conversation_service SET heartbeat=0 WHERE pid=?",(os.getpid(),))
    finally:
        api.close()


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root",type=Path,required=True)
    run(parser.parse_args().root.resolve())
