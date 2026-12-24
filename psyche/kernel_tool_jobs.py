"""Execute a selected operation without retaining the cognitive kernel lock.

The worker only persists its receipt and settles its existing reservation.
The kernel alone integrates outcomes, learns, selects another action or speaks.
"""
import json
import os
import threading
import time


class KernelToolJobs:
    def __init__(self,orch):
        self.orch=orch;self.thread=None;self.action_id=None
        with orch.db._get_connection() as c:
            c.execute('''CREATE TABLE IF NOT EXISTS kernel_tool_jobs (
                action_id TEXT PRIMARY KEY, owner_pid INTEGER, status TEXT,
                created_at REAL, completed_at REAL)''')
            c.execute("UPDATE kernel_tool_jobs SET status='interrupted' WHERE status='running' AND owner_pid!=?",(os.getpid(),))

    @property
    def busy(self):return self.thread is not None and self.thread.is_alive()

    def running(self,action_id):return self.busy and self.action_id==action_id

    def submit(self,session,pending,reservation):
        if self.busy:raise RuntimeError('Tool operation already running')
        self.action_id=pending['action_id']
        with self.orch.db._get_connection() as c:
            c.execute('INSERT INTO kernel_tool_jobs VALUES (?,?,?,?,NULL)',
                (self.action_id,os.getpid(),'running',time.time()))
        self.thread=threading.Thread(target=self.execute,args=(session,pending,reservation),name='kernel-tool',daemon=True)
        self.thread.start()

    def execute(self,session,pending,reservation):
        action=pending['action_id']
        try:
            receipt=self.orch.tools.execute(pending['tool'],pending['params'],action_id=action,execution_context={'session_id':session})
        except Exception as exc:
            receipt={'success':False,'status':'failed','result':{'error':str(exc)}}
        with self.orch.db._get_connection() as c:
            c.execute('UPDATE actions SET status=?,result_json=? WHERE action_id=?',
                (receipt.get('status','unknown'),json.dumps(receipt,ensure_ascii=False),action))
            c.execute("UPDATE kernel_tool_jobs SET status='ready',completed_at=? WHERE action_id=?",(time.time(),action))
        for item in reservation.reservations:self.orch.budget_ledger.settle(item.reservation_id,actual_units=1)
        self.orch.cognition.wake.set()
        return receipt
