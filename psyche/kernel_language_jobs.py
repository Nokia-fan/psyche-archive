"""A durable mailbox for local language work, outside the kernel's tick.

The worker may return a representation, never mutate needs or send messages.
Only a tick requesting the identical material can adopt a completed result.
"""
import hashlib
import json
import os
import threading
import time
import uuid


class KernelLanguageJobs:
    def __init__(self, db):
        self.db=db
        self.lock=threading.Lock()
        self.thread=None
        with db._get_connection() as c:
            c.execute('''CREATE TABLE IF NOT EXISTS kernel_language_jobs (
                job_id TEXT PRIMARY KEY, request_hash TEXT, session_id TEXT,
                source_id TEXT, purpose TEXT, owner_pid INTEGER, status TEXT,
                result_json TEXT, created_at REAL, completed_at REAL)''')
            c.execute('CREATE INDEX IF NOT EXISTS idx_language_job_material ON kernel_language_jobs(request_hash,created_at)')
            # The service lease permits one kernel process. An interrupted
            # remote request has unknown usage, not a successful empty result.
            c.execute("UPDATE kernel_language_jobs SET status='interrupted' WHERE status='running' AND owner_pid!=?",(os.getpid(),))

    @property
    def busy(self):
        return self.thread is not None and self.thread.is_alive()

    @staticmethod
    def signature(material):
        return hashlib.sha256(json.dumps(material,ensure_ascii=False,sort_keys=True).encode()).hexdigest()

    @classmethod
    def semantic_signature(cls,material):
        # Output allowance changes transport capacity, not the requested
        # meaning. A successful interpretation remains reusable after it grows.
        return cls.signature({k:v for k,v in material.items() if k!='max_tokens'})

    def has_ready(self,material):
        with self.db._get_connection() as c:
            return bool(c.execute("SELECT 1 FROM kernel_language_jobs WHERE request_hash IN (?,?) AND status='ready' LIMIT 1",
                (self.semantic_signature(material),self.signature(material))).fetchone())

    def has_ready_source(self,source,purpose):
        with self.db._get_connection() as c:
            return bool(c.execute("SELECT 1 FROM kernel_language_jobs WHERE source_id=? AND purpose=? AND status='ready' LIMIT 1",(source,purpose)).fetchone())

    def reject(self,call_id):
        if not call_id:return
        with self.db._get_connection() as c:
            c.execute("UPDATE kernel_language_jobs SET status='rejected_by_kernel' WHERE status='ready' AND json_extract(result_json,'$.call_id')=?",(call_id,))

    def request(self, material, perform, *, allow_submit=True):
        signature=self.semantic_signature(material)
        with self.lock:
            with self.db._get_connection() as c:
                row=c.execute("SELECT * FROM kernel_language_jobs WHERE request_hash IN (?,?) AND status='ready' ORDER BY created_at DESC LIMIT 1",
                    (signature,self.signature(material))).fetchone()
                if row:
                    result=json.loads(row['result_json'])
                    # Successful exact-input results remain available across a
                    # crash between receiving them and saving adopted state.
                    if result['status']!='interpreted':
                        c.execute("UPDATE kernel_language_jobs SET status='consumed_failure' WHERE job_id=?",(row['job_id'],))
                    return {**result,'language_job_id':row['job_id']}
            if not allow_submit:return {'status':'model_paused','model_calls':0}
            if self.busy:return {'status':'language_pending','model_calls':0,'submitted':False}
            job_id='language_'+uuid.uuid4().hex
            with self.db._get_connection() as c:
                c.execute('INSERT INTO kernel_language_jobs VALUES (?,?,?,?,?,?,?,NULL,?,NULL)',
                    (job_id,signature,material['session'],material['source_id'],material['purpose'],os.getpid(),'running',time.time()))
            self.thread=threading.Thread(target=self._run,args=(job_id,perform),name='kernel-language',daemon=True)
            self.thread.start()
            return {'status':'language_pending','language_job_id':job_id,'model_calls':0,'submitted':True}

    def _run(self, job_id, perform):
        try:result=perform()
        except Exception as exc:result={'status':'failed','error':'language_worker:'+type(exc).__name__}
        with self.db._get_connection() as c:
            c.execute("UPDATE kernel_language_jobs SET status='ready',result_json=?,completed_at=? WHERE job_id=?",
                (json.dumps(result,ensure_ascii=False),time.time(),job_id))

