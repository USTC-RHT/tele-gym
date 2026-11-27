"""Single-owner arm maintenance; no ROS or navigation control dependencies."""
import copy
import math
import threading
import time

PREFIX = '/m20_cooperation/arm_maintenance'
OPERATIONS = ('ensure_home', 'gripper_power_cycle')
GRIPPER_IO_LOCK = threading.RLock()


def closed_without_contact(history):
    if len(history)!=3:return False
    return (all(s.get('status')==1 and s.get('enable')==1 and s.get('error')==0 and
                s.get('mode') in (2,4) and type(s.get('actpos')) in (int,float) and
                math.isfinite(s['actpos']) and 0<=s['actpos']<=30 for s in history) and
            max(s['actpos'] for s in history)-min(s['actpos'] for s in history)<15)


def empty_close_candidate(state):
    """Closed-position feedback is only a candidate, never proof of no load."""
    number=lambda value:type(value) in (int,float) and math.isfinite(value)
    return (state.get('status')==1 and state.get('enable')==1 and state.get('error')==0
            and state.get('mode')==4 and number(state.get('actpos')) and 0<=state['actpos']<=30
            and number(state.get('current_force')) and state['current_force']>=0)


def gripper_power_cycle_precheck(state,allow_communication_recovery=False):
    """Allow exact communication faults only for an admitted recovery request."""
    if allow_communication_recovery and type(state.get('error')) is int and state['error']==16:
        return 'communication_fault'
    number=lambda value:type(value) in (int,float) and math.isfinite(value)
    if all(number(state.get(k)) and state[k]==0
           for k in ('status','enable','error','mode','actpos','current_force')):
        return 'uninitialized'
    force=state.get('current_force');position=state.get('actpos')
    if (state.get('status')!=1 or state.get('enable')!=1 or state.get('error')!=0 or
            state.get('mode') not in (1,2,3) or not number(position) or
            not number(force) or abs(force)>=50):
        raise RuntimeError('夹爪受力、运动、故障或反馈无效：'+str(state))
    return 'ready'


def wait_gripper_power_on(query,check,timeout=12.,clock=time.monotonic,sleep=time.sleep,report=None,
                          allow_uninitialized=False):
    """Wait for settled feedback before the existing opening initializer.

    The site's initializer also accepts completely zero, uninitialized feedback.
    That path still requires its real open/online/position verification; returning
    here does not confirm that the gripper is ready or authorize Home by itself.
    """
    started=clock();stable_since=None;anchor=None;count=0;previous=None;history=[]
    # No gripper query during the initial power-on recovery window. Holding
    # the shared channel also keeps the UI/observer polls out of this window.
    while clock()-started<min(2.,timeout):
        check();remaining=min(2.,timeout)-(clock()-started)
        if remaining>0:sleep(min(.1,remaining))
    while True:
        check();state=query('get_gripper_state');now=clock()
        history.append(dict(state));history=history[-10:]
        fields={k:state.get(k) for k in ('status','enable','error','mode','actpos','current_force')}
        if fields!=previous:
            if report:report(fields)
            previous=fields
        force=state.get('current_force');position=state.get('actpos')
        number=lambda value:type(value) in (int,float) and math.isfinite(value)
        ready=(state.get('status')==1 and state.get('enable')==1 and state.get('error')==0
               and state.get('mode') in (1,2,3) and number(position)
               and number(force) and abs(force)<50)
        uninitialized=(allow_uninitialized and all(number(state.get(k)) and state[k]==0
            for k in ('status','enable','error','mode','actpos','current_force'))
            and state.get('temperature',0)==0)
        eligible=ready or uninitialized
        if not eligible:stable_since=None;anchor=None;count=0
        elif stable_since is None or abs(position-anchor)>=15:
            stable_since=now;anchor=position;count=1
        else:count+=1
        # Also exclude stale, seemingly-idle feedback immediately after the
        # voltage ACK. Actual readiness must persist, not just a single poll.
        if eligible and now-started>=2. and count>=3 and now-stable_since>=.5:
            return state
        if now-started>=timeout:
            fault=state.get('error')
            if fault:
                detail='夹爪错误反馈 error=%s%s'%(fault,'（内部通信异常）' if type(fault) is int and fault&16 else '')
            elif state.get('status')!=1:detail='夹爪通信尚未在线'
            elif state.get('enable')!=1:detail='夹爪尚未使能'
            elif state.get('mode') not in (1,2,3):detail='夹爪尚未空闲'
            elif not number(force):detail='夹爪力反馈无效'
            elif abs(force)>=50:detail='自检力反馈尚未回到空载范围，不能据此认定夹持物体'
            elif not number(position):detail='夹爪位置反馈无效'
            else:detail='夹爪反馈尚未连续稳定'
            error=RuntimeError('夹爪上电自检未在 %.1f 秒内稳定就绪：%s；未发送开爪或 Home；最后反馈：%s'%(timeout,detail,state))
            error.gripper_feedback=history
            raise error
        sleep(.1)


class HomeMonitor:
    def __init__(self, names, home, tolerance=math.radians(.5)):
        self.names=tuple(names);self.home=tuple(home);self.tolerance=tolerance
        self.samples=[];self.lock=threading.Lock()

    def update(self,names,positions,stamp,now):
        values=dict(zip(names,positions))
        with self.lock:
            try:q=tuple(float(values[n]) for n in self.names)
            except (KeyError,TypeError,ValueError):self.samples=[];return
            if (not all(math.isfinite(x) for x in q) or not 0<=now-stamp<=.3 or
                    self.samples and stamp<=self.samples[-1][0]):self.samples=[];return
            self.samples=[s for s in self.samples if stamp-s[0]<=.2]+[(stamp,q)]

    def at_home(self,now):
        with self.lock:
            recent=[s for s in self.samples if 0<=now-s[0]<=.2]
            if len(recent)<3 or recent[-1][0]-recent[0][0]<.1:return None
            stable=all(max(s[1][i] for s in recent)-min(s[1][i] for s in recent)<=self.tolerance
                       for i in range(len(self.home)))
            if not stable:return None
            return all(abs(q-h)<=self.tolerance for q,h in zip(recent[-1][1],self.home))


class Maintenance:
    """Adapter owns reservation, actual feedback and all hardware operations."""
    def __init__(self,arm,clock=time.time,launch=None):
        self.arm=arm;self.clock=clock;self.lock=threading.RLock();self.busy=False
        self.launch=launch or (lambda target:threading.Thread(target=target,daemon=True).start())
        self.state='idle';self.phase='';self.reason='';self.request_id=None;self.results={}

    def status(self):
        with self.lock:
            return dict(schema_version=1,sample_stamp=self.clock(),state=self.state,busy=self.busy,
                phase=self.phase,reason=self.reason,request_id=self.request_id,at_home=self.arm.at_home(),
                gripper_ready=self.arm.gripper_ready(),enabled=True)

    def submit(self,request):
        rid=request.get('request_id');op=request.get('operation');now=self.clock()
        confirmed_empty=request.get('confirmed_empty',False)
        if type(confirmed_empty) is not bool or (confirmed_empty and
                (op!='ensure_home' or request.get('source')!='operator')):
            return dict(request_id=rid,status='rejected',reason='空载恢复仅用于人工确认后的回 Home')
        if not isinstance(rid,str) or not rid or len(rid)>200 or op not in OPERATIONS:
            return dict(request_id=rid,status='rejected',reason='无效的机械臂维护请求')
        issued=request.get('issued_at');expires=request.get('expires_at')
        with self.lock:
            if rid in self.results:
                old=self.results[rid]
                if old['operation']!=op or old['confirmed_empty']!=confirmed_empty:
                    return dict(request_id=rid,status='rejected',reason='请求 ID 已用于其他操作')
                return copy.deepcopy(old)
        if (type(issued) not in (int,float) or type(expires) not in (int,float) or
                not math.isfinite(issued) or not math.isfinite(expires) or not issued-.1<=now<=expires or expires-issued>120):
            return dict(request_id=rid,status='rejected',reason='机械臂维护请求已过期或时间无效')
        with self.lock:
            if rid in self.results:
                old=self.results[rid]
                if old['operation']!=op or old['confirmed_empty']!=confirmed_empty:
                    return dict(request_id=rid,status='rejected',reason='请求 ID 已用于其他操作')
                return copy.deepcopy(old)
            if self.busy:return dict(request_id=rid,status='rejected',reason='机械臂维护执行中')
            try:self.arm.reserve(request.get('source')=='startup')
            except Exception as error:return dict(request_id=rid,status='rejected',reason=str(error))
            self.busy=True;self.state='executing';self.phase='检查 Home' if op=='ensure_home' else '检查夹爪'
            self.reason='';self.request_id=rid
            self.results[rid]=dict(request_id=rid,operation=op,confirmed_empty=confirmed_empty,status='accepted',reason='')
        try:self.launch(lambda:self.run(rid,op,confirmed_empty))
        except Exception as error:
            self.arm.release()
            with self.lock:
                self.busy=False;self.state='error';self.reason=str(error)
                self.results[rid].update(status='failed',reason=str(error))
        return self.result(rid)

    def result(self,rid):
        with self.lock:return copy.deepcopy(self.results.get(rid))

    def stage(self,phase):
        with self.lock:self.phase=phase

    def run(self,rid,op,confirmed_empty=False):
        status='succeeded';reason='已在 Home，未执行归位或夹爪重启'
        home=False
        try:
            if op=='ensure_home':
                home=self.arm.at_home()
                if home is None:raise RuntimeError('缺少新鲜且稳定的真实关节反馈，无法判断 Home')
            self.stage('断电前检查夹爪')
            # An explicit Home may recover error=16 after the normal motion
            # reservation. Power-only requests keep their existing admission.
            options=dict(allow_communication_recovery=op=='ensure_home')
            if confirmed_empty:options['confirmed_empty']=True
            needs_initialization=self.arm.check_empty(**options)
            if home and not needs_initialization:return
            self.stage('夹爪断电确认');self.arm.power_off()
            self.stage('等待夹爪断电');self.arm.wait_power_off()
            self.stage('夹爪上电及初始化');self.arm.initialize_gripper()
            if op=='ensure_home':
                # Even at the Home pose, a failed CLOSE must finish the site's
                # recovery transaction before its recovery latch can clear.
                if not home or getattr(self.arm,'empty_close_recovery',False):
                    self.stage('规划并执行 Home');self.arm.home()
                self.stage('实测确认 Home');self.arm.verify_home()
                reason='夹爪恢复并实测确认 Home，未重复移动机械臂' if home else '夹爪重启并回 Home 完成'
            else:reason='夹爪断电上电完成，未执行机械臂运动'
        except InterruptedError as error:status='cancelled';reason=str(error)
        except Exception as error:status='failed';reason=str(error)
        finally:
            try:self.arm.release()
            except Exception as error:status='failed';reason=str(error)
            with self.lock:
                self.busy=False;self.state={'succeeded':'idle','failed':'error','cancelled':'interrupted'}[status]
                self.reason=reason;self.phase='';self.results[rid].update(status=status,reason=reason)
                # Bounded request deduplication, never an automatic execution retry.
                while len(self.results)>100:self.results.pop(next(iter(self.results)))
