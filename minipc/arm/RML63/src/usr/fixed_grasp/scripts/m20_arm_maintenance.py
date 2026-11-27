"""Optional maintenance extension of the existing RML63 single-owner server.

Installed beside server.py; does not replace teaching, drivers or the M20 bridge.
"""
import json
import math
import threading
import time
import uuid
from arm_maintenance_core import HomeMonitor,Maintenance,PREFIX,wait_gripper_power_on,GRIPPER_IO_LOCK,gripper_power_cycle_precheck,empty_close_candidate


def managed_server(base):
    import rospy
    from std_msgs.msg import String,Byte
    from sensor_msgs.msg import JointState
    from fixed_grasp.msg import FixedGraspGoal,FixedGraspResult
    from backend import Gripper,load_settings
    from grasp_profiles import load_task_waypoints
    import rosgraph

    class HomeHandle:
        def __init__(self,progress):
            from types import SimpleNamespace
            self.event=threading.Event();self.result=None;self.success=False;self.progress=progress
            self.goal=FixedGraspGoal(mode=1)
            self.identity=SimpleNamespace(id='maintenance-home-'+str(time.monotonic()))
        def get_goal(self):return self.goal
        def get_goal_id(self):return self.identity
        def set_accepted(self):pass
        def publish_feedback(self,feedback):self.progress('Home: '+feedback.stage)
        def finish(self,result,success=False):self.result=result;self.success=success;self.event.set()
        def set_succeeded(self,result):self.finish(result,True)
        def set_aborted(self,result):self.finish(result)
        def set_rejected(self,result):self.finish(result)
        def set_canceled(self,result):self.finish(result)

    class Adapter:
        def __init__(self,server):
            self.server=server;self.robot=None;self.task=None;self.robot_at=0.;self.task_at=0.
            self.motion_token=None;self.robot_replies={};self.robot_pending=set()
            self.gripper_io_owned=False
            self.startup_maintenance=False;self.gripper_fault_recovery=False
            self.gripper_open_verified=False;self.empty_close_recovery=False
            self.config=load_settings(rospy.get_param('~config'))
            data,_=load_task_waypoints(rospy.get_param('~waypoints'),rospy.get_param('~grasp2_waypoints'),
                                      require_second=False)
            self.monitor=HomeMonitor(data['identity']['joint_names'],data['waypoints']['Home']['joints_rad'])
            self.gripper=Gripper(self.config,self.check)
            self.voltage=rospy.Publisher('/rm_driver/SetToolVoltage',Byte,queue_size=1)
            self.robot_request=rospy.Publisher('/m20_cooperation/robot/request',String,queue_size=1)
            self.subs=[rospy.Subscriber('/joint_states',JointState,self.joints,queue_size=100),
                rospy.Subscriber('/m20_cooperation/robot/status',String,self.robot_cb,queue_size=1),
                rospy.Subscriber('/m20_cooperation/task/status',String,self.task_cb,queue_size=1),
                rospy.Subscriber('/m20_cooperation/robot/feedback',String,self.robot_feedback,queue_size=10)]
        def check(self):
            if rospy.is_shutdown():raise InterruptedError('机械臂服务正在退出，维护已中断')
        def joints(self,msg):
            if getattr(msg,'_connection_header',{}).get('callerid')!='/rm_driver':return
            self.monitor.update(msg.name,msg.position,msg.header.stamp.to_sec(),rospy.Time.now().to_sec())
        def robot_cb(self,msg):
            try:self.robot=json.loads(msg.data);self.robot_at=time.monotonic()
            except (ValueError,TypeError):pass
        def task_cb(self,msg):
            try:self.task=json.loads(msg.data);self.task_at=time.monotonic()
            except (ValueError,TypeError):pass
        def at_home(self):return self.monitor.at_home(rospy.Time.now().to_sec())
        def robot_feedback(self,msg):
            try:
                value=json.loads(msg.data)
                if value['request_id'] in self.robot_pending:self.robot_replies[value['request_id']]=value
            except (ValueError,TypeError,KeyError):pass
        def robot_call(self,operation,**fields):
            rid=uuid.uuid4().hex;now=rospy.Time.now().to_sec()
            if not self.robot_request.get_num_connections():raise RuntimeError('底盘维护互斥接口未连接，请更新协作后端')
            request=dict(schema_version=1,request_id=rid,operation=operation,source='operator',issued_at=now,expires_at=now+5.,**fields)
            self.robot_pending.add(rid)
            self.robot_request.publish(String(data=json.dumps(request)))
            deadline=time.monotonic()+6.
            while time.monotonic()<deadline:
                self.check();reply=self.robot_replies.get(rid,{})
                if reply.get('status')=='succeeded':
                    self.robot_pending.discard(rid);return self.robot_replies.pop(rid)
                if reply.get('status') in ('failed','cancelled'):
                    self.robot_pending.discard(rid);self.robot_replies.pop(rid,None)
                    raise RuntimeError('底盘维护互斥失败：'+reply.get('error_code',''))
                rospy.sleep(.02)
            self.robot_pending.discard(rid);self.robot_replies.pop(rid,None)
            raise RuntimeError('底盘维护互斥结果未知；未执行夹爪或 Home 动作，请核对底盘状态')
        def gripper_ready(self):
            bridge=getattr(self.server,'m20',None)
            return bool(bridge and bridge.local().get('healthy'))
        def motion_allowed(self,startup=False):
            if startup:
                pubs,subs,services=rosgraph.Master(rospy.get_name()).getSystemState()
                nodes={node for group in (pubs,subs,services) for _,owners in group for node in owners}
                if (self.robot is None and self.task is None and
                        not nodes&{'/m20_cooperation_remote','/m20_cooperation_task','/scan_planner_node','/edge_agent_node'}):
                    return True
            robot=self.robot or {};task=self.task or {}
            return bool(time.monotonic()-self.robot_at<1. and time.monotonic()-self.task_at<1. and
                robot.get('healthy') and robot.get('stationary') is True and not robot.get('operation') and
                not robot.get('manual_active') and robot.get('control_owner')!='navigation' and
                task.get('state') in ('IDLE','READY','WAIT_NEXT','COMPLETED','CANCELLED'))
        def reserve(self,startup):
            with self.server.lock:
                if self.server.active is not None or self.server.manual_gripper_busy:
                    raise RuntimeError('机械臂已有作业或夹爪操作，不能抢占')
                bridge=getattr(self.server,'m20',None)
                if bridge:
                    with bridge.engine.lock:
                        if bridge.engine.active or getattr(bridge.ledger,'queued',lambda:[])():
                            raise RuntimeError('机械臂已有受理作业，等待其完成后再维护')
                if not self.motion_allowed(startup):raise RuntimeError('请先结束任务和遥控并确认底盘停稳')
                if self.robot is not None or self.task is not None:
                    self.motion_token=self.robot_call('claim_arm_maintenance')['session_id']
                self.server.manual_gripper_busy=True
                self.startup_maintenance=startup;self.gripper_fault_recovery=False
                self.gripper_open_verified=False;self.empty_close_recovery=False
                # Invalidate planning-only caches without changing any teaching.
                if hasattr(self.server,'preplan_generation'):self.server.preplan_generation+=1
                if hasattr(self.server,'place_cache'):self.server.place_cache.clear()
        def release(self):
            self.release_gripper_io()
            self.startup_maintenance=False;self.gripper_fault_recovery=False
            self.gripper_open_verified=False;self.empty_close_recovery=False
            with self.server.lock:self.server.manual_gripper_busy=False
            if self.motion_token:
                self.robot_call('release_arm_maintenance',session_id=self.motion_token);self.motion_token=None
        def release_gripper_io(self):
            if self.gripper_io_owned:
                GRIPPER_IO_LOCK.release();self.gripper_io_owned=False
        def check_empty(self,allow_communication_recovery=False,confirmed_empty=False):
            self.empty_close_recovery=False
            state=self.gripper.query('get_gripper_state')
            failed_close=(getattr(self.server,'needs_recovery',False) and
                          getattr(self.server,'recovery_stage','')=='CLOSE')
            if failed_close and empty_close_candidate(state):
                if not confirmed_empty or not allow_communication_recovery or self.startup_maintenance:
                    raise RuntimeError('夹爪闭合未夹到物体，请确认空载后点击回 Home')
                # A zero opening plus high force can also be a jam. Require an
                # explicit operator confirmation, a failed CLOSE and stable fresh
                # feedback; never infer empty from force or mode alone.
                history=[state]
                for _ in range(2):
                    self.check();rospy.sleep(.1)
                    history.append(self.gripper.query('get_gripper_state'))
                if (not all(empty_close_candidate(s) for s in history) or
                        max(s['actpos'] for s in history)-min(s['actpos'] for s in history)>=15):
                    raise RuntimeError('夹爪闭合反馈未稳定，未解除闭合或执行 Home')
                self.empty_close_recovery=True
                self.server.maintenance.stage('已确认空载，解除持续闭合')
                rospy.logwarn('人工确认空载，抓空闭合恢复：%s；执行一次断电恢复，状态正常和开爪到位前不执行 Home',history)
                return True
            kind=gripper_power_cycle_precheck(state,
                allow_communication_recovery=self.startup_maintenance or allow_communication_recovery)
            self.gripper_fault_recovery=kind=='communication_fault'
            if self.gripper_fault_recovery:
                self.server.maintenance.stage('夹爪通信故障，执行一次断电恢复')
                rospy.logwarn('维护检测到夹爪内部通信故障；执行一次 0V→24V 恢复，正常状态确认前不发送开爪或 Home：%s',state)
            return kind!='ready'
        def power_off(self):
            # All GripperIO instances share this reentrant channel. Keep
            # observer/UI reads out of off -> quiet boot -> verified opening.
            GRIPPER_IO_LOCK.acquire();self.gripper_io_owned=True
            self.gripper._connected(self.voltage);self.check();self.voltage.publish(Byte(data=0))
            deadline=time.monotonic()+10.
            while True:
                self.check();state=self.gripper.query('get_tool_voltage')
                if state.get('voltage_type')==0:return
                if time.monotonic()>=deadline:raise RuntimeError('夹爪断电未确认：'+str(state))
                rospy.sleep(.1)
        def wait_power_off(self):
            duration=float(rospy.get_param('~gripper_power_off_s',1.))
            if not math.isfinite(duration) or not .1<=duration<=10.:raise RuntimeError('夹爪断电间隔须为 0.1～10 秒')
            end=time.monotonic()+duration
            while time.monotonic()<end:self.check();rospy.sleep(min(.1,max(0.,end-time.monotonic())))
        def initialize_gripper(self):
            from start_system import initialize_gripper
            self.gripper_open_verified=False
            def after_power_on(gripper,check):
                self.server.maintenance.stage('等待夹爪上电恢复')
                ready=wait_gripper_power_on(gripper.query,check,
                    timeout=float(self.config.get('gripper_timeout_sec',12.)),sleep=rospy.sleep,
                    report=lambda state:rospy.loginfo('夹爪上电自检反馈（尚未发送开爪）：%s',state),
                    allow_uninitialized=not (self.gripper_fault_recovery or self.empty_close_recovery))
                if ready.get('status')==0:
                    rospy.loginfo('夹爪反馈为全零未初始化状态；执行一次原开爪初始化，在线和实际开度确认前不执行 Home')
                else:rospy.loginfo('夹爪上电自检已稳定就绪：%s',ready)
                if self.gripper_fault_recovery:
                    rospy.loginfo('夹爪故障恢复确认：在线、使能、无故障、空载空闲且连续稳定；继续原开爪到位验证')
                # This private initializer instance is discarded afterwards.
                # Normal task opens keep their immediate fault handling.
                gripper._startup_gripper_initializing=True
                self.server.maintenance.stage('夹爪开爪及到位确认')
            try:
                initialize_gripper(self.config,self.check,after_power_on=after_power_on,
                    empty_checked_before_power_off=True)
                self.gripper_open_verified=True
            finally:
                # Home runs on the original server's different worker thread.
                self.release_gripper_io()
        def home(self):
            handle=HomeHandle(self.server.maintenance.stage)
            with self.server.lock:
                recovery=bool(getattr(self.server,'needs_recovery',False))
                if recovery and not self.gripper_open_verified:
                    raise RuntimeError('恢复 Home 前尚未完成夹爪开爪及实际到位验证，未派发归位')
                if recovery and gripper_power_cycle_precheck(self.gripper.query('get_gripper_state'))!='ready':
                    raise RuntimeError('恢复 Home 前夹爪状态未就绪，未派发归位')
                self.server.manual_gripper_busy=False
                # Only the verified empty/open result above admits the site's
                # existing recovery Home. Its own fresh empty checks remain.
                base.goal(self.server,handle,'home',confirm_empty=recovery,guard=self.check)
            deadline=time.monotonic()+180.
            while not handle.event.wait(.1):
                self.check()
                if time.monotonic()>=deadline:
                    self.server.cancel(handle,'home');raise RuntimeError('Home 执行超时，已取消本次归位')
            result=handle.result
            if not (handle.success and result.success and result.execution_success and result.stage=='DONE'):
                raise RuntimeError('Home 未成功：'+str(result.reason))
        def verify_home(self):
            deadline=time.monotonic()+3.
            while time.monotonic()<deadline:
                self.check()
                if self.at_home() is True:return
                rospy.sleep(.05)
            raise RuntimeError('Home 动作返回后，真实关节尚未确认归位')

    class ManagedServer(base):
        def __init__(self):
            self.maintenance=None
            super().__init__()
            self.maintenance_io=Adapter(self)
            self.maintenance=Maintenance(self.maintenance_io,clock=lambda:rospy.Time.now().to_sec())
            self.maintenance_status=rospy.Publisher(PREFIX+'/status',String,queue_size=1,latch=True)
            self.maintenance_feedback=rospy.Publisher(PREFIX+'/feedback',String,queue_size=10)
            self.maintenance_request=rospy.Subscriber(PREFIX+'/request',String,self.maintain,queue_size=10)
            self.maintenance_reported={}
            self.maintenance_timer=rospy.Timer(rospy.Duration(.1),self.maintenance_tick)
            if self.m20:
                local=self.m20.local
                def during_maintenance():
                    value=local()
                    if self.maintenance.busy:value.update(ready=False,arm_safe_to_move=False)
                    return value
                self.m20.local=during_maintenance
        def goal(self,handle,*args,**kwargs):
            with self.lock:
                if self.maintenance and self.maintenance.busy:
                    handle.set_rejected(FixedGraspResult(reason='BUSY: arm maintenance in progress'));return
                return super().goal(handle,*args,**kwargs)
        def request_preplan(self,*args,**kwargs):
            with self.lock:
                if self.maintenance and self.maintenance.busy:return
                if hasattr(base,'request_preplan'):return super().request_preplan(*args,**kwargs)
        def maintain(self,msg):
            try:request=json.loads(msg.data)
            except (ValueError,TypeError):return
            if not isinstance(request,dict):return
            result=self.maintenance.submit(request)
            self.maintenance_feedback.publish(String(data=json.dumps(result,ensure_ascii=False)))
        def maintenance_tick(self,_):
            value=self.maintenance.status()
            with self.lock:
                if not self.maintenance.busy:
                    if self.active is not None:value.update(state='executing',phase=getattr(self.runner,'stage',''),busy=True)
                    elif self.needs_recovery and value['state'] not in ('error','interrupted'):
                        value.update(state='interrupted',reason=getattr(self,'recovery_reason','需要恢复'))
                    elif value['at_home'] is None:value.update(state='disconnected',reason='真实关节反馈未更新')
                    elif self.m20:
                        observer=self.m20.observer;now=rospy.Time.now().to_sec()
                        with observer.lock:
                            faults=observer.faults;enabled=observer.enabled
                        if faults and 0<=now-faults[0]<1. and any(faults[1]):
                            value.update(state='error',reason='机械臂关节故障：'+str(faults[1]))
                        elif enabled and 0<=now-enabled[0]<1. and not all(enabled[1]):
                            value.update(state='error',reason='机械臂关节未全部使能')
                value['can_maintain']=not value['busy'] and self.maintenance_io.motion_allowed()
                value['empty_close_recovery_required']=bool(self.needs_recovery and
                    getattr(self,'recovery_stage','')=='CLOSE')
                value['can_execute_task']=bool(value['can_maintain'] and self.m20 and self.m20.local().get('ready'))
            self.maintenance_status.publish(String(data=json.dumps(value,ensure_ascii=False)))
            with self.maintenance.lock:results=list(self.maintenance.results.values())
            for result in results:
                rid=result['request_id']
                if result['status']!=self.maintenance_reported.get(rid):
                    self.maintenance_feedback.publish(String(data=json.dumps(result,ensure_ascii=False)))
                    self.maintenance_reported[rid]=result['status']
            for rid in set(self.maintenance_reported)-set(self.maintenance.results):self.maintenance_reported.pop(rid,None)
    return ManagedServer
