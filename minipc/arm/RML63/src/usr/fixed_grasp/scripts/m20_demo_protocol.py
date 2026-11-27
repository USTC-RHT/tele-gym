"""Independent demo execute/done adapter; no dog heartbeat subscriptions.

The existing runner still owns all hardware operations and driver protections.
The ledger retains duplicate suppression; every new job executes action 1.
"""
import json
import time
from m20_ledger import Ledger, canonical, digest
from m20_protocol import Coordinator


class DemoLedger(Ledger):
    """Separate demo database, fixed action 1 with no 1 -> 2 cursor."""
    def enqueue(self, request, signature):
        with self.db:
            self.db.execute('INSERT INTO transactions (tx,signature,request,block,status,error_code,message,updated,generation) '
                            'VALUES (?,?,?,?,?,?,?,?,?)', (request['transaction_id'],signature,canonical(request),
                            1,'queued','WAIT_READY','Received; waiting for local readiness',time.time(),self.generation))
        return self.transaction(request['transaction_id'])

    def queued(self):
        return [dict(r) for r in self.db.execute("SELECT * FROM transactions WHERE status='queued' ORDER BY updated")]

    def cancel_queued(self, job):
        with self.db:
            self.db.execute("UPDATE transactions SET status='cancelled',error_code='CANCELLED_BEFORE_EXECUTION', "
                            "message='Cancelled before execution',updated=? WHERE tx=? AND status='queued'",(time.time(),job))

    def accept(self, request, signature):
        if self.transaction(request['transaction_id']):
            with self.db:
                changed=self.db.execute("UPDATE transactions SET status='accepted',error_code='OK',message='Accepted action 1',updated=? "
                                        "WHERE tx=? AND status='queued'",(time.time(),request['transaction_id'])).rowcount
                if changed != 1:raise RuntimeError('demo job is no longer queued')
                self.db.execute('INSERT INTO requests VALUES (?,?,?,?)',
                                (request['request_id'],digest(request),request['transaction_id'],request['operation']))
            return self.transaction(request['transaction_id'])
        with self.db:
            self.db.execute('INSERT INTO transactions (tx,signature,request,block,status,error_code,message,updated,generation) '
                            'VALUES (?,?,?,?,?,?,?,?,?)', (request['transaction_id'], signature, canonical(request),
                            1, 'accepted', 'OK', 'Accepted action 1', time.time(), self.generation))
            self.db.execute('INSERT INTO requests VALUES (?,?,?,?)',
                            (request['request_id'], digest(request), request['transaction_id'], request['operation']))
        return self.transaction(request['transaction_id'])

    def finish(self, tx, status, success, code, message, stage=''):
        with self.db:
            self.db.execute("UPDATE transactions SET status=?,task_success=?,error_code=?,message=?,stage=?,updated=? "
                            "WHERE tx=? AND status IN ('accepted','running')",
                            (status,int(success),code,message,stage,time.time(),tx))


class DemoCoordinator(Coordinator):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.done_waiting = None
        self.done_sent = set()

    def _authorization(self, request, wait_allowed=False):
        pass  # Dog confirms crouch before execute. No continuing remote lease.

    def _watchdog(self):
        pass  # Robot/SLAM/task state cannot cancel an admitted arm operation.

    def handle(self, request):
        with self.lock:
            return self._handle(request)

    def _internal(self, job):
        now=self.clock()
        return dict(schema_version=1,request_id=job,run_id=job,mission_id=job,waypoint_id=job,
                    transaction_id=job,operation='execute',source='task',task_type='place',
                    robot_state_ref=dict(boot_id='demo',seq=0),payload={},issued_at=now,expires_at=now+45.)

    def _report(self, record):
        if record['status']=='queued':
            self.outbox.append(dict(job_id=record['tx'],status='accepted',phase='waiting_ready',
                                    reason='已接收，等待机械臂本机就绪'))
        else:self.replay(json.loads(record['request']),record)

    def _start_queued(self):
        if self.closed or self.active or not self.local.get('healthy') or not self.local.get('ready'):return None
        queued=self.ledger.queued()
        if not queued:return None
        # Queue residence is not an execution timeout. The original job identity is retained.
        return 'execute',self._admit(self._internal(queued[0]['tx']))

    def _handle(self, request):
        if self.closed:return None
        job=request.get('job_id');op=request.get('operation')
        if not isinstance(job,str) or not job or len(job)>200 or op not in ('execute','query','cancel_pending'):
            self.outbox.append(dict(job_id=job,status='rejected',reason='job_id and execute/query/cancel_pending required'))
            return None
        if op=='execute' and (type(request.get('action')) is not int or request['action']!=1):
            self.outbox.append(dict(job_id=job,status='rejected',reason='action must be integer 1'))
            return None
        prior=self.ledger.transaction(job)
        if op=='cancel_pending':
            # Persist even an unseen job as a tombstone: a delayed execute cannot revive it.
            if prior is None:prior=self.ledger.enqueue(self._internal(job),self.signature(self._internal(job)))
            self.ledger.cancel_queued(job)
            self._report(self.ledger.transaction(job))
            return None  # Never cancel an admitted/running physical operation.
        if prior:
            self._report(prior)
            return None
        if op=='query':
            self.outbox.append(dict(job_id=job,status='unknown',reason='job not found; no execution replay'))
            return None
        internal=self._internal(job)
        if self.active or self.ledger.queued():
            self.outbox.append(dict(job_id=job,status='rejected',error_code='BUSY',reason='another job is pending or active'))
            return None
        record=self.ledger.enqueue(internal,self.signature(internal))
        self._report(record)  # Durable receipt, even while local readiness is false.
        return self._start_queued()

    def feedback(self, request, status, success, code, message, record=None):
        job=request.get('transaction_id')
        if status=='succeeded' and success:
            # Fold actual safe Home confirmation into ONE done event.
            self.done_waiting=job
            self.done_sent.discard(job)  # Query can re-deliver a lost terminal event.
            return
        self.outbox.append(dict(job_id=job,status=status,reason=message,error_code=code))

    def tick(self, local):
        with self.lock:
            if self.closed:return None
            self.local=dict(local)
            if self.done_waiting and not self.active and local.get('arm_safe_to_move'):
                job=self.done_waiting
                if job not in self.done_sent:
                    self.outbox.append(dict(job_id=job,status='done'))
                    self.done_sent.add(job)
                self.done_waiting=None
            return self._start_queued()
