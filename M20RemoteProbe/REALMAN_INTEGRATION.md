# G20 / M20 Pro / RML63 遥控接入方案

更新日期：2026-11-10。

狗与机械臂的模式切换、狗起趴/行走、机械臂遥控已有现场验证。
当前使用双设备实控服务和 device 机械臂速度档，J6 已由现场按零位标记完成调零。
**最新改动见第 23 节；前文保留各阶段记录，启动以 MINIPC_STARTUP_GUIDE.md 为准。**

## 1. 实际设备与已有工程

通过原有 SSH 地址 10.253.0.82 登录 mini PC，以两条只读 JSON 查询核实：

| 项目 | 实际结果 |
| --- | --- |
| mini PC | lw-M9-PRO，Ubuntu 20.04 / ROS Noetic |
| 机械臂型号 | RML63-BI |
| ctrl / plan 固件 | V1.7.1 / V1.7.1，2025-06-16 构建 |
| 算法库 | 1.5.5-c0d52d18 |
| 机械臂地址 | 192.168.1.18:8080 |
| 臂侧 mini PC 网卡 | enx0826ae37ead1，192.168.1.10/24 |
| 实际到臂路由 | 192.168.1.18 的主机路由，经上述 USB 网卡 |
| 狗侧网卡 | enp2s0，10.21.31.100/24 |
| Wi-Fi | wlo1，192.168.1.115/24 |
| 现有机械臂工程 | /home/lw/RML63 |
| 模型基座 / 末端法兰 | rml_base_link / link6 |
| 已有夹爪装配 | 工程记载为 EG2-4C2，实物型号及当前工具坐标仍需复核 |
| 现有功能 | rm_driver、MoveIt、fixed_grasp、抓放点位、Home 点位和协作接口 |

检查时未发现运行中的 rm_driver / 抓取程序；原 m20-posture-app-live.service 为 inactive。
这只是检查时的快照，之后每次接管前仍须检查控制权。
get_current_arm_state 返回 err=[0] 和关节/位姿数据；它不证明工作空间安全、
关节均已使能、处于 Home，或可以立即运动。

无线网与臂侧网卡当前都用 192.168.1.0/24，已有到 .18 的专用主机路由。
不得覆盖该路由。之后如调整 Wi-Fi/热点，应再次核对 ip route get 192.168.1.18。
本次没有改 IP、路由、固件或任何设备配置。

## 2. 建议结构

```text
G20 自研 App：采样摇杆/按键，显示服务端确认的当前模式
    │ 现有 Wi-Fi / mini PC 热点，认证连接与输入时效检查
    ▼
mini PC 统一遥控监督器：模式、控制权、停止、输入过期处理
    ├── DOG：现有 M20 AOS 适配器 → 10.21.31.103
    └── ARM：RML63 遥控适配器 → 单一 rm_driver → 192.168.1.18

fixed_grasp / 导航协作 ── 与手动遥控互斥，不能同时成为运动指令来源
```

现场已经有完整 ROS 工程，因此优先复用它的驱动、装配模型、坐标系和回位配置。
App 不直接连接机械臂，不要求 G20 安装 ROS。
一个明确的服务端模式决定摇杆去向；不能让两条控制路径同时读取同一摇杆并各自执行。

现有 /home/lw/RML63/start.sh 和 start_m20.sh 会初始化末端 24V 并打开空夹爪。
它们不是遥控服务的无动作启动入口。需另建不自动开爪、不执行抓取、不自动回位的
遥控启动文件，显式选择需要的驱动与模型节点。

## 3. 控制接口选择与版本限制

官方 ROS 入门支持 RML63 及 Ubuntu 20.04 / Noetic：
[ROS 快速开始](https://develop.realman-robotics.com/robot/ros/getStarted/)。

官网目前列出了 rm_set_movev_canfd_init / rm_movev_canfd，可发送笛卡尔速度，
顺序是 vx, vy, vz, wx, wy, wz，单位为 m/s 和 rad/s。
**尚未确认实机 V1.7.1 支持这个接口**；不能仅凭网页存在就对本机启用。
接口、SDK 与控制器需配套：
[轨迹接口](https://develop.realman-robotics.com/robot/apipython/classes/movePlan/)、
[版本对应表](https://develop.realman-robotics.com/robot/releaseNotes/releaseNotes/)。

已在 mini PC 现有驱动源码核实：

| ROS 话题 | 消息 | 用途 |
| --- | --- | --- |
| /rm_driver/Arm_PosTeach | rm_msgs/Pos_Teach | 笛卡尔位置单轴示教 |
| /rm_driver/Arm_OrtTeach | rm_msgs/Ort_Teach | 笛卡尔姿态单轴示教 |
| /rm_driver/Arm_StopTeach | rm_msgs/Stop_Teach | 停止示教 |
| /rm_driver/Emergency_Stop | std_msgs/Empty | 驱动的软件停止入口 |

Pos_Teach / Ort_Teach 字段为 teach_type、direction、v。
它们是按轴的示教接口，不能通过同时发送三个单轴请求假装实现三轴矢量速度。
若先采用这条路径，第一版应明确为“笛卡尔单轴遥控”，同一时刻选一个轴，换轴先停止。
连续组合平移/旋转需另行核实速度透传支持，或实现有模型与碰撞检查的本地笛卡尔伺服。
不能通过不断排队 MoveL 目标实现松杆即停。

后续只读核对发现现有 rm_driver 已实现 `/rm_driver/MoveP_Fd_Custom_Cmd` →
`movep_canfd`，以及 `/rm_driver/MoveJ_Fd_Custom_Cmd`。这证明源码包含透传发送路径，
尚不证明本次实体连续运动、停止效果或最坏通信延迟已通过验证。
官方协议定义了位姿和关节透传，但要求调用者保证轨迹连续、平滑：
[JSON 运动协议](https://develop.realman-robotics.com/robot/json/motionConfig/)。
当前 ROS 透传订阅队列大小为 10，消息没有输入过期时间；直接把 Wi-Fi 摇杆值发布到
该话题不足以实现端到端超时停止。实体适配层需在最终发送处检查有效期，不能积压旧目标。

已有工程可复用 `fast_ik.CalibratedIK`、`kinematics_config.load_config` 和
`RobotSession.check_state` 的标定模型与碰撞检查。若采用本地笛卡尔伺服，应以实测关节为
初始状态，限制每周期关节变化、目标相对反馈的超前量，并在计算/碰撞检查超时后丢弃目标。
不能将旧 Z1 的关节范围或角速度在前的 twist 顺序复用于 RML63。

官方还在 V1.7.4 变更记录中提到修复 1% 示教姿态控制的超速/报错问题；
当前 V1.7.1 不宜直接套用“1% 一定安全”的假设。本次没有升级固件。

示教接口及停止函数说明：
[示教控制](https://develop.realman-robotics.com/robot/apipython/classes/teachMove/)、
[运动停止](https://develop.realman-robotics.com/robot/apipython/classes/motionControl/)。
软件停止、请求 ACK 和实体停稳是不同事件；不能用发布话题成功替代停止确认。
尤其要验证 mini PC 进程退出和网线断开时控制器自身的停止行为。

## 4. 拟定的遥控映射

所有组合键均在摇杆回中时按住 0.6 秒，然后松开；长按只产生一次请求。

| 输入 | 请求 |
| --- | --- |
| L1 + R1 | 机器狗模式 DOG |
| L2 + R2 | 机械臂模式 ARM，合并平移和旋转 |
| STOP | 结束当前遥控并请求停止；高于模式切换 |

不用持续按 R1 作使能。组合键选择目标模式，与“是否开启运动输出”分开管理。
短按、偏杆、额外按键、输入中断不完成模式切换。

| 模式 | 左杆前后 | 左杆左右 | 右杆前后 | 右杆左右 |
| --- | --- | --- | --- | --- |
| DOG | 前后 | 侧移 | 暂不使用 | 转向 |
| ARM 默认 | 末端 X | 末端 Y | 末端 Z | 绕 Z 偏航 |
| ARM 内按住 L1 | 绕 Y 俯仰 | 绕 X 滚转 | 暂不使用 | 绕 Z 偏航 |

两个摇杆只有四个独立轴，因此默认同时覆盖 X/Y/Z 和偏航；其余两个旋转自由度
通过 L1 临时改变摇杆含义获得，目标模式始终为 ARM。取消独立的 L1 + R2 旋转模式。
L1 不是持续使能键：不按 L1 也能使用默认映射。
按下或松开 L1 时先清零输出，四轴回中后才允许使用新的映射；偏杆时切换不能把旧输入
解释为新的运动方向。退出 ARM、断联或重连时清除临时映射状态。

上表映射已接入监督器和预览后端。监督器只在已确认的 ARM 模式允许 L1 修饰键，
STOP 和切换组合键优先，出现其他肩键时先停止臂输出。DOG 模式不启用这个修饰功能。
`realman_teleop.py` 输出顺序为 vx/vy/vz/wx/wy/wz；当前线速度合成上限 0.03 m/s、
角速度合成上限 0.12 rad/s，均为待实测的低速配置，不是厂家性能上限。
四轴组合输出仍以第 3 节的矢量接口核实为前提，不能用多个单轴示教请求代替。

臂模式先使用经核对的机械臂基座坐标，不等于世界坐标，也不自动等于狗的坐标。
正负方向需现场低速验证；夹爪开合另设明确按键/按钮，型号和参数核对后再绑定。
狗的归一化 100% 输出不复用为机械臂 100% 速度。

## 5. 切换事务

1. 检测组合键后立即抑制旧对象的摇杆非零输出。
2. 松开组合键才产生目标模式请求；服务端发旧对象停止并等待停止过程完成。
3. 停稳可沿用现场人工确认；有限的速度估计偏差仅作提示，不能重新造成此前的永久锁定。
4. 通信新鲜、控制权唯一、无故障、坐标/模型和目标模式条件有效后，服务端确认模式。
5. App 显示服务端确认结果，再由明确开启操作进入连续遥控。切换、断联、重连都不恢复旧指令。

臂工作时狗保持停止；切回狗前需把臂放到已确认适合行走的收纳姿态。
狗起立/趴下也会改变臂的姿态和环境间隙，双设备模式下必须经过监督器，
不能保留一条绕过臂状态检查的起趴路径。
不能把“狗模式”解释成自动让臂回 Home，也不能把“臂模式”解释成自动让狗趴下。

已有 Home 点位能复用作目标，但“从任意遥控位置回 Home 的路径”需要重新规划并检查；
原抓取流程的回撤路径不一定适合任意起始位姿。回位期间摇杆、STOP 或链路异常应能取消，
取消后不自动继续，也不自动松爪。

## 6. 当前代码与接入工作

新增 tools/g20_mode_switch.py：纯组合键识别，不联网、不发布 ROS 消息、不发送运动命令。
新增 tools/test_g20_mode_switch.py：16 项离线测试，覆盖组合键、错开按放、持续按住、
切换一次、STOP 优先、偏杆、异常数据、输入中断和重新连接需要回中。

```bash
cd /home/jiangyi/Downloads/M20RemoteProbe
python3 tools/g20_mode_switch.py
python3 -m unittest discover -s tools -p test_g20_mode_switch.py -v
```

识别模块仅产生 requested_mode，不能直接作为实际输出路由器使用；
inhibit_motion=False 也不表示获准启动。调用者还必须验证现有会话、票据和采样时效，
并在没有新输入时定期调用 tick。每次新会话应新建识别器。

已接入：

1. `m20_dual_control.py` 包装原 Controller，狗的起趴和连续遥控继续使用原实现。
   新握手能力为 `m20-realman-dual-v1`，旧 App 不能连接双设备服务。
   每次动作请求包含模式和 mode_epoch；旧模式的排队请求不会被当作新对象的开启请求。
   狗侧仍接收真实输入，不能用伪造的中位心跳绕过原输入检查。
2. App 显示 DOG / ARM、切换中、停稳待确认、设备在线状态；ARM 内显示默认或 L1 姿态映射。
   起趴只交给狗路径；机械臂按钮与请求不能被旧服务误解。
3. 20Hz 监督线程检查输入期限和模式；线程停止更新后，即使 TCP 仍收到包也不能维持运动。
   机械臂输入过期、STOP、断联均需重新确认开启，松杆仅清零、不中断连续遥控。

仍需完成：

1. 机械臂实体适配层和独立停止监视；避免 SDK/ROS 调用阻塞已有 20Hz 狗侧发送线程。
   机械臂的本地发送周期根据最终接口确定，不由 Wi-Fi 报文到达节奏直接驱动。
2. 与现有 fixed_grasp / 导航控制权互斥。已确认原启动脚本持有 `/tmp/fixed_grasp_startup.lock`
   和 `/tmp/fixed_grasp_robot.lock`，原 server.py 持有后者。遥控应加入这些既有锁，
   并核对实际 ROS 运动发布者；仅创建自己的新锁不等于独占。
3. 完成实体方向、松杆停止、网络断开停止和切换验收。不能用预览测试代替实体结果。
4. Home 路径、夹爪操作作为后续独立功能接入，不随模式切换自动执行。

## 7. 当前预览部署（2026-11-07）

本节纯模拟预览服务已停止；当前运行的是第 9 节的真实反馈预览服务。
两个服务使用同一个 TCP 端口，不能同时启动。

独立目录 `/home/lw/m20_dual_preview_20261107`，服务 `m20-dual-preview.service`。
原 `/home/lw/m20_posture_test` 实控文件保持原样。App 仍连接 `192.168.1.115:5006`，
本次 G20 地址为 `192.168.1.45`；再次联网后必须核对地址。

```bash
systemd-run --user --unit=m20-dual-preview \
  --property=WorkingDirectory=/home/lw/m20_dual_preview_20261107 \
  /usr/bin/python3 -u /home/lw/m20_dual_preview_20261107/m20_posture_service.py \
  --bind 192.168.1.115 --source-ip 192.168.1.45 \
  --token-file /home/lw/m20_posture_test/posture.token --arm-preview
```

这个命令不带任何狗侧 `--allow-*` 参数：只读取 AOS 状态、收发 G20 遥测，臂输出仅预览。
`--arm-preview` 本身不会覆盖狗侧启用参数，不能随意加上实控标志。
当前 AOS 曾报告 `Sleep must be reported as 0`，因此现场停稳确认可能不可用；
这不是速度反馈静止阈值锁定，也不能为了预览而静默绕过设备健康状态。

```bash
systemctl --user status m20-dual-preview.service --no-pager
journalctl --user -u m20-dual-preview.service -n 30 --no-pager
systemctl --user stop m20-dual-preview.service
```

重启 mini PC 后此临时服务不会自动运行，需重新启动。当前未启动 ROS、未改变夹爪、
未下发狗或臂的运动。新版 App 可识别原狗侧协议，以便回退到原狗侧服务。

## 8. RML63 只读诊断（2026-11-07）

用户反馈示教界面未看到错误。通过现有 SSH 单独进行两个只读 TCP 查询，
获得原始响应如下，与此前 UDP 反馈一致：

```json
{"brake_state":[0,0,0,0,0,1],"err_flag":[0,0,0,0,0,32768],"state":"joint_err_flag"}
{"en_state":[1,1,1,1,1,0],"state":"joint_en_state"}
```

查询命令分别是 `get_joint_err_flag` 和 `get_joint_en_state`。
第 6 关节未使能；中文官方协议将 `brake_state=1` 定义为抱闸未打开。
系统级 `err:[0]` 不能代替逐关节健康检查。

官方第三代控制器错误表将 `32768 / 0x8000` 定义为“多圈关节丢圈数”，
列出的排查方向为编码器电池缺电或电池接口松动。这是文档解释，
电池实际状态和这台 V1.7.1 控制器所需恢复步骤仍需厂商核实。
未执行清错、使能、零位写入、抱闸操作或运动命令。
实体遥控需等待这一状态恢复；模式预览和无动作软件测试可以继续。

- https://develop.realman-robotics.com/robot/json/errorList/
- https://develop.realman-robotics.com/robot/json/jointParameter/
- https://develop.realman-robotics.com/joints/faq/errorcode/

## 9. 真实反馈预览部署（2026-11-07）

当前服务：`m20-dual-feedback-preview.service`，仍使用独立预览目录。
`realman_feedback_backend.py` 只接收现有 UDP，不发送机械臂控制或配置命令。
参数 `--arm-feedback-preview` 禁止与狗侧动作启用参数组合。

```bash
systemd-run --user --unit=m20-dual-feedback-preview \
  --property=WorkingDirectory=/home/lw/m20_dual_preview_20261107 \
  /usr/bin/python3 -u /home/lw/m20_dual_preview_20261107/m20_posture_service.py \
  --bind 192.168.1.115 --source-ip 192.168.1.45 \
  --token-file /home/lw/m20_posture_test/posture.token --arm-feedback-preview
```

反馈源为 `192.168.1.18`，本地接收地址 `192.168.1.10:8089`。
现场 `get_realtime_push` 返回推送启用、cycle=1、目标地址和端口一致，未修改配置。
接收使用 Linux 内核时间戳，超过 150ms 的反馈不能用于就绪判断。
断流、未知来源、无效报文、关节未使能或错误码非零不会被视作机械臂可用。
此后端的 `stop_complete` 只表示模拟输出为零，不证明实体机械臂已停稳。
实体后端仍需实现运动命令、独立停止监视和控制权互斥，不能直接将其改成实控。

验证结果：

- 本地 Python 全部 220 项测试通过；mini PC 上新增状态/接收模块 15 项测试通过。
- 已实际接收到 J6=32768、J6 未使能；接收时间龄约 3ms。
- 更新的 App 已安装到 G20，并现场截图核对其显示同样的真实错误码和使能状态。
- G20 已连接当前预览服务；控制对象未选择，真实动作禁用。
- AOS 同时报告 `Sleep must be reported as 0`，此状态仍需在实际狗侧测试前处理。
- 一次 TCP 查询曾短暂拒绝连接，随后恢复；在关闭只读 TCP 查询连接后，
  UDP 反馈仍继续到达，不能将此次瞬断归因为 TCP 会话依赖或断电。

```bash
systemctl --user status m20-dual-feedback-preview.service --no-pager
journalctl --user -u m20-dual-feedback-preview.service -n 30 --no-pager
systemctl --user stop m20-dual-feedback-preview.service
```

服务为临时单元，重启后需手动启动。与原狗侧实控服务互斥运行；
不得把预览成功当作机械臂实体动作验收完成。

## 10. 笛卡尔模型计算及故障恢复注意事项（2026-11-07）

新增 `realman_cartesian.py`：基坐标系 XYZ 速度及三轴角速度，绕现有 TCP 旋转；
复用冻结 URDF、标定修正和 KDL IK，核对原示教点中的模型身份哈希。
输出先量化到控制器的毫度单位，再检查关节范围、速度及相对实测关节的目标超前量。
模型碰撞回调检查实测值到目标之间的插值状态，包括名义和标定修正后的配置。
该模块本身没有机器人通信，也尚未接入实体输出线程。

`realman_model_check.py` 在 mini PC 的隔离 ROS master（11321）中启动仅规划 MoveIt，
持有原 fixed_grasp 两个互斥锁，不加载 rm_driver 或夹爪初始化。
使用一组记录的姿态验证了六轴正反共 12 个小步目标，全部通过 IK 和模型碰撞检查，
单步约 2–8ms；部分偏航目标缩小为半步以满足关节速度约束。
运行完已关闭此次创建的 ROS 进程。此结果仅证明记录姿态附近的计算可行性，
不证明实体安全、完整工作空间可达或当前零位有效。

用户联系工作人员后确认 J6 有故障，需要通过后台处理并调整零位。
已只读验证 mini PC 可访问 `http://192.168.1.18/`（HTTP 200，睿尔曼示教器）。
未登录修改任何机械臂参数。后台登录应由现场按工作人员提供的步骤操作。
调零可能改变关节角度参考，处理后需要重新核对实测姿态、标定适用性及保存的 Home 等点位；
文件哈希未变不能证明硬件零位未变。不得仅因错误码清零就自动恢复遥控或运行旧归位点。

工作人员随后提供的截图说明是“关节 6 清错，然后上使能”；尚未确认用户实际执行。
本次再次只读查询仍为 J6 错误码 32768、使能 0、抱闸状态 1。
不要根据早先口头描述自行更改零位；若确实需要调零，应先明确物理对齐方法。

## 11. 后台执行器和影子模式（2026-11-07）

新增模块：

- `realman_command_gate.py`：发送前重新校验输入代次、命令版本、租约、反馈和量化后的关节步幅。
  STOP 或切换使未发送的计算结果失效；部分写入不能重试或跨连接重放。
  停止应答超时保留未知状态，不自动恢复。停止应答不替代现场停稳确认。
- `realman_motion_backend.py`：分离反馈接收、逆解计算与非阻塞发送线程。
  默认为影子模式，完全不创建机械臂 TCP 命令连接。实体构造需显式参数和零位/模型核对；
  当前未提供实体模式命令行入口，也未在硬件上运行这个发送器。
- `realman_planning_runtime.py`：隔离 master 11321 上的仅规划 MoveIt，持有原 fixed_grasp 锁，
  不运行驱动、夹爪初始化或轨迹执行。
- `realman_shadow_backend.py`：将真实 UDP、模型规划和模拟发送连接到双设备监督程序。

本地完整测试 244 项通过。mini PC 上 32 项执行器/状态测试、6 项额外笛卡尔测试通过。
另用记录姿态和明确模拟的健康反馈完成完整影子执行：混合 X 平移与偏航生成 7 个目标，
停止后不再发送模拟命令。测试进程已退出。此模拟没有使用真实 J6 状态作为健康依据，
也没有发送任何实体运动指令。日志为独立目录下 `cartesian-shadow-check.log`。

后续影子模式可在停止现有预览服务后运行；先加载 ROS 环境：

```bash
source /opt/ros/noetic/setup.bash
source /home/lw/RML63/devel/setup.bash
cd /home/lw/m20_dual_preview_20261107
python3 -u m20_posture_service.py \
  --bind 192.168.1.115 --source-ip 192.168.1.45 \
  --token-file /home/lw/m20_posture_test/posture.token --arm-cartesian-shadow
```

此模式禁止所有狗侧运动启用参数，且机械臂命令只在内存模拟。
默认还要求零位/模型核对：只有现场完成维护并确认原模型仍适用后，才添加
`--arm-model-reviewed` 让影子规划进入就绪。此参数不会清除硬件故障，也不代表开启实体输出。
当前实际服务仍为第 9 节的真实反馈预览，尚未切换到影子模式。

剩余验收：维护后的零位/标定核对；实体发送器部署入口及全局控制权互斥；
硬件停止应答和松杆/断联停止；六方向实际动作；狗/臂互斥切换及正常服务启动文档。

## 12. J6 维护后验证及当前启动方式（2026-11-07）

用户确认已对齐工作人员要求的机械零位标记后设置 J6 零位。
维护后只读记录中，六关节错误码均为 0、使能均为 1、抱闸状态均为 0；
J6 读数为 1 毫度。记录文件为 mini PC 独立部署目录中的
`post_zero_readonly_state.json`。这证明该次读取时的状态，不保证后续一直正常。
首次遥控从当前反馈关节位置开始；旧 Home/抓取点不自动调用，仍须重新核对。
用户的物理对齐确认支持继续影子验证，不能替代实际方向和工具坐标检查。

当前服务为 `m20-dual-cartesian-shadow.service`，此前反馈预览服务已停止。
2026-11-07 21:23 已核对服务 active，G20 App 已连接，尚未选择控制对象。
启动命令（仅影子，无实体输出）：

```bash
systemd-run --user --unit=m20-dual-cartesian-shadow \
  --property=WorkingDirectory=/home/lw/m20_dual_preview_20261107 \
  /bin/bash /home/lw/m20_dual_preview_20261107/start_dual.sh \
  shadow 192.168.1.115 192.168.1.45 --arm-model-reviewed
```

两个 IP 分别是 mini PC 的监听地址和 G20 的来源地址，换网络后需核对。
该命令供服务未运行时启动使用；已有同名临时单元时应先检查状态，避免重复运行。
`start_dual.sh` 加载 ROS 和机械臂工程环境；不使能、不清错、不调零、不归位。
`--arm-model-reviewed` 是操作者核对声明，不是校准操作，也不会绕过硬件故障。

```bash
systemctl --user status m20-dual-cartesian-shadow.service --no-pager
journalctl --user -u m20-dual-cartesian-shadow.service -n 30 --no-pager
systemctl --user stop m20-dual-cartesian-shadow.service
```

影子验收：回中 → L2+R2 按住约 1 秒后松开 → 现场停稳确认 → 单独开启 ARM →
轻推摇杆后回中，检查模式、输入和规划结果。影子目标不会被实体跟随，长时间推杆可能
触发目标超前限制，因此此阶段使用短促小幅输入，不用持续满杆测试来判断实体能力。

实体入口 `start_dual.sh live ... --arm-model-reviewed` 已实现，尚未进行 RML63 实控验收。
默认仍关闭狗侧动作；狗侧实体姿态和连续遥控需要各自显式启用参数。
即使使用实体入口，连接和切换也不会自动运动，仍需选择对象、确认停稳和单独开启。

新增 `m20_control_lease.py` 同时锁定全局 AOS 控制锁、当前目录锁和旧狗程序目录锁；
机械臂规划进程持有原 fixed_grasp 的两个锁。锁仅约束遵守这些约定的程序，
不能阻止其他任意 SDK 客户端或网页示教器，因此实体接管前还需检查其他控制源。

机器狗反馈 MotionState=4 且 Sleep=1 时，仅允许 ARM 模式通过休眠状态检查。
DOG 模式的条件不变；急停、充电、未知状态和过期反馈继续阻止开启。
后台故障需满足停止应答和新反馈条件，再由现场明确确认恢复；不会自动重启运动。

最新本地完整测试 251 项通过；后台和笛卡尔模拟验证记录见
`validation/20261107/`。实体停止应答、实际运动和双方切换仍待现场验收。

21:27 更新：用户反馈没有机械臂开启选项。原界面在未选对象/待切换时仍写着
“开启机器狗连续遥控”，现已分别显示未选对象、待确认切换和已选对象的准确按钮文字；
双设备模式隐藏旧单轴试验按钮。确认按钮在 pending ARM 时显示“确认切换到机械臂”。
同时在服务状态和日志增加切换取消原因与当时的输入年龄、票据年龄、收包间隔、
监督循环间隔。取消切换会推进模式代次，使已打开的旧确认弹窗失效。
新增测试证明持续新鲜的回中输入不会因为等待 15 秒而取消切换，过期输入会留下诊断。
最新完整 Python 测试 253 项通过，App 构建安装成功，影子服务已重启；
尚未据此认定现场此前取消的具体原因，需要下一次操作日志。

## 13. 采样延迟修正及首轮仅机械臂实控（2026-11-07）

21:30 实测一次取消时 SDK 样本年龄为 179ms（超过 150ms），但收包间隔 54.5ms、
票据年龄 113.4ms、监督循环年龄 36.4ms。App 原先等下一次 render 才转交新样本。
现改为 SDK 回调收到后立即交给通信模块，保留原始到达时间；UI 重绘降至最多 10Hz，
先安排下一次采样再重绘，不放宽服务端超时限制。
构建及 App 单元测试通过；用户随后确认切换可一次完成，日志显示 ARM → ACTIVE。

真实 G20 输入产生 19 个影子输出后，模拟目标累计超前约 0.0249rad，接近 0.025rad 上限。
使用相同模型回放：原实测反馈会触发目标超前限制；假设反馈已跟随前一目标时同一步可解。
这解释了影子模式的停止，不能据此断言实体跟随性能已经验证。
日志与回放结果：`validation/20261107/g20-shadow-after-sampling-fix.log`、
`validation/20261107/shadow-lead-replay.json`。
已将该影子错误单独说明为“影子目标达到超前上限”，不再只显示笼统的 ValueError。

21:35 只读查询六关节使能均为 1、错误均为 0；使用当时关节读数验证六轴正反共 12 个
小步，均通过逆解和模型碰撞检查，约 2–7ms。新增目标超前回归测试后笛卡尔测试共 7 项通过。
安装的 rm_driver 源码确认 movej_canfd 的毫度单位、follow/trajectory_mode/radio 字段，
以及 set_arm_stop 的 arm_stop 布尔应答，与发送器编码一致。

用户已确认首轮实控现场准备好，并停止网页示教器控制操作。21:40 已停止影子服务并启动：

```bash
systemd-run --user --unit=m20-dual-arm-live \
  --property=WorkingDirectory=/home/lw/m20_dual_preview_20261107 \
  /bin/bash /home/lw/m20_dual_preview_20261107/start_dual.sh \
  live 192.168.1.115 192.168.1.45 --arm-model-reviewed
```

这是实体机械臂服务，非影子。未传狗侧运动启用参数，因此狗侧起趴和行走均关闭。
当前末端平移指令上限 0.03m/s、角速度 0.12rad/s；各关节目标速度上限 0.15rad/s。
连接不启动运动；G20 必须选择 ARM、确认停稳、单独开启。首次只轻推左杆约半秒再回中。
服务日志增加 arm_motion_start、arm_stop_sent、arm_stop_ack 及关节读数，
用于核对实际发送和停止应答；应答不等同于现场观察停止。

```bash
systemctl --user status m20-dual-arm-live.service --no-pager
journalctl --user -u m20-dual-arm-live.service -n 30 --no-pager
systemctl --user stop m20-dual-arm-live.service
```

该服务仍为临时单元，重启后不会自行开启运动。首轮实际移动和松杆停止结果尚待确认，
不得将仅机械臂部署等同于双设备全部验收完成。

21:43 首轮实控进展：用户确认已经可以控制机械臂；日志记录真实输出累计 553 个目标，
关节反馈随之变化，多次收到 `arm_stop=True` 应答。记录保存在
`validation/20261107/rml63-first-live.log`。之后遥控进入 STOPPING，界面原因为
`invalid controller sample`，后端 fault=null，六关节错误码均为 0。
用户澄清“超幅”是较大推杆时退出控制并点亮停稳确认，并非报告机械臂持续失控。
当时没有保存 ACTIVE 停止瞬间的详细样本年龄，因此不能仅凭感觉归因于杆量超限。

21:51 更新：新增 `ChannelPoller.kt`，SDK 轮询移到独立线程，最多一个请求在途；
SDK 回调直接向通信模块发布，UI 只读取快照。时间戳取该次 SDK 请求发起时间，
保守计入 SDK 延迟，不用迟到回调刷新旧样本年龄。停止/重启代次隔离迟到回调；
SDK 请求超时及失败使数据失效。4 项新增 JVM 测试、全部 App 单元测试和构建通过，
已安装实机并确认 SDK 正常回包。未提高机械臂速度或放宽输入超时。
服务记录并保留 ACTIVE 停止瞬间的输入诊断，停止后不再沿用“遥控已开启”的说明。
新增 Python 回归测试通过，仅机械臂实控服务已更新重启，等待新版本连续操作复测。

21:53 独立采样版本实控复测：用户反馈“成功了”。日志显示 21:53:00 进入 ACTIVE，
21:53:02–21:53:35 多次推杆累计发送 845 个真实关节目标，并收到多次停止应答；
期间没有输入失效退出、规划错误或后端故障。21:53:49 的 STOPPING 原因明确为
“操作员停止遥控”，当时样本年龄 54ms、票据年龄 62.5ms、收包间隔 62.6ms，
输入 accepted=true，后端 fault=null。这一轮未复现此前自动退出，尚不代表长期可靠性验证。
日志备份：`validation/20261107/rml63-independent-sampler-live.log`。
此次保留原速度和超时限制，仅机械臂服务仍在运行，狗侧输出仍关闭。
后续尚需分别核对平移与旋转方向、L1 姿态修饰键，以及狗/臂切换的实体联调。

21:58 后续方向测试再次退出，原因是“机械臂发送监视线程未就绪或超时”，
不是杆量越界：样本年龄 29ms、票据年龄 60.7ms、输入 accepted=true，停止应答已收到。
代码回归复现了相同误报：调用方取得 now 后，I/O 线程在 snapshot 获锁前更新
last_io，导致 now-last_io 为负，被误判超时。修复为在后端锁内读取单调时钟后检查
同一份受保护状态；保持 150ms 超时及反馈检查，不把负年龄直接夹成零。
新增回归覆盖正常并发更新、真实 I/O 超时、真实反馈过期；本机相关 31 项通过，
mini PC 后端 7 项通过。服务已同步重启，仍仅机械臂输出，需手动重连/开启复测。
停止诊断增加后端 I/O 年龄、快照延迟、反馈年龄，以区分后续真实停顿和其他原因。
现场当时未记录 I/O 年龄，因此时序问题是已复现的代码缺陷，不能仅凭旧日志排除所有其他停顿。

狗侧只读查询 Type=1101/Command=7 返回 Sleep=1、Auto=true、Time=30；
基础状态为 MotionState=4、Sleep=1、HES=0、Charge=0。未发送休眠设置/唤醒命令。
当前缺少此固件休眠设置的完整参数说明，不能套用其他型号的命令号。

22:02 时序修复后复测：用户确认“现在可以了”，此前请求包含短促直推、轻微斜推及松杆停止。
日志累计 1278 个真实运动目标，多次停止应答，观察区间没有监视线程误报或规划失败。
保存于 `validation/20261107/rml63-snapshot-clock-fix-live.log`。
完整 Python 回归 256 项通过；App 操作说明已补齐双设备/旋转映射并构建通过，
该文字更新尚未安装，不影响当前正在测试的遥控逻辑。
启动手册已补充当前仅臂版本与待联调的完整双设备启动参数，并同步到 mini PC。
当前部署的 Python、Shell、Markdown 文件已备份到
`validation/20261107/deployment-backup/minipc-dual-clockfix.tar.gz`，不含认证令牌或 ROS 系统依赖。


## 14. 显式唤醒与旧狗侧功能复用（2026-11-07）

原有起立、趴下、连续行走代码继续复用。当前 Sleep=1 是独立休眠状态，
因此增加 App “唤醒机器狗”，不要求退出自研流程使用原厂 App。

协议依据为 G20 已安装的 `com.bdca.yunshenchu.app.ca9.pad` 程序代码：
APK SHA256 `eba49453bb7c5e9840b19079e6ba801faf6306b96eae766afb8dd259b1daa851`。
`CommandId.SLEEP_MODE_MSG_ID` 为 (1101,6)，`MessageUtils.changeSleepModeMsg` 只构造 Sleep 布尔字段，
`SleepModeDialog.exitSleepMode` 调用 false。原厂响应解析把 1101/6 与 1101/7 一同作为
配置数据处理，读取 Auto/Time；不能强制要求所有响应都有 ErrorCode。
这里只记录互操作事实，不分发原厂 APK。

新增 m20_wake.py：仅显式请求、健康且趴下休眠时发送一次 Sleep=false；
匹配响应后还需新的 Sleep=0、MotionState=4 健康反馈才能报告成功。
失败/断线不重试、不自动起立，不修改 Auto/Time。
DOG 切换允许健康的趴下休眠状态，运动仍需清醒；ARM 或待切换状态不能发唤醒。
App 对起趴/唤醒弹窗绑定模式代次，阻止旧弹窗跨模式执行。
本地完整 Python 262 项通过，App 单元测试和构建通过；实际唤醒待用户操作验证。

22:17 部署完成：mini PC 的 24 项唤醒/双模式回归测试通过；新版 APK 已安装 G20。
停止旧 m20-dual-arm-live，启动 m20-dual-live，带 --allow-posture --allow-continuous-teleop。
启动日志 mode=null、arm_phase=READY、arm_commands=0，等待用户手动连接和请求。
当前部署文件已回传备份至 validation/20261107/deployment-backup/minipc-dual-wake-20261107.tar.gz。
此时未发送唤醒/起立/行走命令，实际唤醒响应仍待验证。

22:19 已恢复 G20 采样并连接完整服务，界面实测：控制对象未选择、机械臂 READY、
六关节使能均 true、错误码全 0；AOS 状态 4、Sleep=1。未开启遥控或发送动作。
截图：validation/20261107/dual-wake-connected-before-selection.png。
等待现场完成 DOG 组合键选择及显式唤醒；当前没有完成双向实体切换验收。

22:20 首次双设备服务 DOG 唤醒实测通过：22:20:12 pending_mode=DOG，
22:20:16 mode=DOG；22:20:18 收到 wake 请求，22:20:19 单次发送，
22:20:20 STABLE，新的反馈确认退出休眠且 MotionState=4。
用户确认“已唤醒，仍趴稳”；本服务 arm_commands=0，无自动起立或行走。
证据：validation/20261107/dual-wake-live.log。接下来核对完整服务内的起趴与双向切换。

22:21 完整双设备服务内起趴通过：request 3 stand 从状态4到17，
22:21:37 STABLE（高度约0.549m）；request 4 lie-down 从17到4，
22:21:48 STABLE（高度约0.087m）。用户确认两次正常、已趴稳。
该轮未开启行走，继续进行 DOG→ARM→DOG 双向实控切换。

22:22–22:23 DOG→ARM→DOG 实控切换通过：22:22:37 ARM，
22:22:39 ACTIVE，累计307个真实机械臂目标，多次停止应答；
22:23:08 pending DOG，22:23:11 DOG/arm READY，命令计数仍307。
用户确认机械臂正常、松杆停止、已切回 DOG。未出现后端故障。
尚待切回 DOG 后的连续行走/停止集成验证。


## 15. 最终现场验收（2026-11-07 22:25）

G20 自研 App → mini PC → M20 Pro / RML63，按组合键分别控制两设备的目标已完成。
对应当前运行服务为 m20-dual-live.service，程序目录 /home/lw/m20_dual_preview_20261107。

| 要求 | 证据与结果 |
| --- | --- |
| G20 App 通过网络连接 mini PC | 当前 App 实际连接 TCP5006，服务接收真实摇杆及模式请求 |
| DOG 肩键选择 | L1+R1 的 pending DOG、确认 DOG 日志；现场完成 |
| ARM 肩键选择 | L2+R2 的 pending ARM、确认 ARM、ACTIVE 日志；现场完成 |
| 狗唤醒及起趴 | wake 后 STABLE/state4；stand 后 STABLE/state17；lie-down 后 STABLE/state4；用户确认 |
| RML63 末端遥控 | 本轮307个非模拟目标、反馈变化、多次停止应答；用户确认正常、松杆停止 |
| 两杆平移/偏航及 L1 姿态映射 | realman_teleop.py；回归验证 XYZ/yaw 同时映射、L1 roll/pitch/yaw 及按放回中；现场已操作机械臂，未单独量测全部轴精度 |
| 双向切换不自动运动 | DOG→ARM→DOG 实测，模式确认与开启分离；日志及旧模式请求/失联回归测试覆盖 |
| 切回 DOG 连续控制 | 22:24:14 开启，705帧中302帧非零；22:24:49 手动停止确认，22:24:58 趴下STABLE |
| 狗动作期间臂不被摇杆驱动 | 臂命令计数始终307，无后续 arm_motion_start；用户确认机械臂未动 |
| 停止与恢复 | 本轮停止原因为操作员停止；输出归零、现场确认、另行趴下；测试覆盖超时不自动恢复 |
| 部署、重启说明及备份 | 新 APK 已安装；mini PC 服务已运行；MINIPC_STARTUP_GUIDE.md 已更新；最终服务归档和 APK 保存于开发机 |

用户最终确认：“全部正常，机械臂未动，已趴稳”。末状态 DOG，臂 READY/fault=null，
狗状态4，行走DONE且 x/y/yaw=0。完整日志：validation/20261107/dual-full-live-acceptance.log。
本轮用户实际进行了更充分的连续操作：归一化输出峰值约0.902，日志运动反馈峰值
前后约0.444m/s、侧移约0.024m/s、转向约1.544rad/s；这些是本轮观测，不是额定上限。

验证范围是当前硬件与网络的现场功能链路，并非长时间可靠性、所有姿态/地形验收。
机械臂仍采用0.03m/s平移、0.12rad/s旋转输入限幅及0.15rad/s关节限制。
未实现自动归位：J6已重新调零，旧归位点不适用；本次目标的模式切换要求人工收纳确认。
未开启关机后自动启动、自动使能、自动清错或自动恢复运动。
本地完整Python回归262项通过；部署机相关24项通过；Android单元测试及构建通过。


## 16. 按用户要求取消首轮调试限速

使用 M20_ARM_SPEED_PROFILE=device，映射、规划、发送守卫共同采用启动时固定档位。
未发布中间2倍档。slow仍保留原0.03/0.12/0.15限制，默认不设置环境变量时为slow。
设备只读返回：arm_line_speed=250、arm_angular_speed=600，按官方0.001m/s及
0.001rad/s换算为0.25m/s和0.6rad/s；joint_speed=[30000,30000,37500,37500,37500,37500]，
单位0.001RPM，均高于当前冻结URDF的1rad/s，规划继续取模型限制。
线加速度1600、角加速度4000；没有修改任何控制器参数。
每次live启动先重新查询速度配置，低于所选档位或返回格式不明时停止启动。
依据：https://develop.realman-robotics.com/robot/json/armConfig/ ，
https://develop.realman-robotics.com/robot/json/jointParameter/ 。
原movej_canfd低跟随模式与周期不变；未扩大0.025rad跟随误差或关闭碰撞检查。
软件输入斜推采用向量限幅，小杆量按比例；原约0.5秒渐增、回中归零、换向过零保留。
Android显示速度档与实际指令上限，断线/重启后需重新选择模式并开启。
本地266项测试中265通过、1项因缺NumPy/SciPy跳过；该规划测试已在mini PC执行，
mini PC相关35项全部通过；Android单元测试与打包通过。

22:36 device档已部署并启动，启动日志arm_speed_verified确认0.25m/s、0.6rad/s、
1rad/s；mode=null、arm READY、fault=null、arm_commands=0，未自动运动。
真实姿态13组无动作规划检查全部通过：scale在0.25–1之间，耗时约2.6–11.1ms，
输出经最终关节帧检查，未放宽碰撞、跟随误差或失联保护。
证据：validation/20261107/device-speed-plan-check.log。新速度实体效果尚待现场操作。
备份：validation/20261107/deployment-backup/minipc-dual-device-speed-20261107.tar.gz
及 M20RemoteProbe-device-speed-20261107.apk；此前低速验收版仍保留。

## 17. 连续操作的跟随等待与调度修正

22:36 后的现场日志共出现 15 次 `no step within measured joint target lead limit`。
停止样本的输入、反馈和发送线程心跳正常；原程序把有限目标窗口暂时已满视为致命规划失败。
本次把这一结果区分为 `TrackingLeadLimited`：实控保持当前有限目标，等待反馈，再规划新点。
不重发旧目标、不累计被拒绝的笛卡尔增量，不放大 0.025 rad 窗口；持续无跟随进展 1 秒仍停止。
只由当前有效规划结果刷新规划看门狗；过期输入、卡死规划线程、关节错误及碰撞仍停止。
影子模式由于实体不会跟随，仍明确提示超前达到上限。

调度改为提前计算下一点、发送端维持至少 20ms 间隔；相同且未过期的输入续期不再丢弃计算结果。
改变输入、停止、切换和过期规划仍作废旧结果。速度档和控制器参数未改变。
固定 10ms 规划耗时、5ms I/O 调度的 10秒离线比较：旧版26.4Hz，新版41.0Hz；
这是调度仿真，不能据此宣称实体速度提升同样比例。
新增 `arm_motion_metrics` 每秒记录发送频率、跟随等待、逆解缩放、真实关节和目标，供后续现场量测。

本地274项回归中273通过、1项因本地缺NumPy/SciPy跳过；该依赖测试在mini PC另行运行。
使用真实标定与运行中的只读碰撞检查服务重放15组失败姿态：均复现等待，
假定反馈追上原目标后15组均可继续，恢复scale为0.5或1；重放未发送机器人动作。
证据保存在 `validation/20261107/tracking-fix/`。实体连续操作效果待现场复测。

mini PC 最终相关44项回归全部通过。修正版已部署并重启 `m20-dual-live`，
仍为 `device` 档；启动后 mode=null、ARM READY、fault=null、arm_commands=0。
G20 App 无需重装，重新连接后手动选模式并开启。当前程序另存为
`validation/20261107/deployment-backup/minipc-dual-tracking-fix-20261107.tar.gz`；
修改前版本另存为 `m20-before-tracking-fix-20261107.tar.gz`。

## 18. 发送阶段跟随等待与无解方向的回中恢复

后续真实日志在前一修正版上记录了3次发送阶段 `target too far ahead of feedback`，
5次 `no bounded accurate Cartesian IK step`。前者是最后一道发送复查仍把短暂超前锁定；
后者5次均在J3约-3.10676～-3.10695rad、冻结模型下限-3.107rad附近。
没有把这些问题当成网络超时，也没有删除模型边界。

- `TrackingLeadLimited` 贯穿规划、接收规划结果和最终发送复查，未发送点被丢弃后重算。
- 已发送有限目标偏差0.025～0.05rad时等待；超过0.05rad仍故障停止。
  新指令窗口仍为0.025rad，持续不跟随、数据/规划超时保护保留。
- 无有界IK小步返回 `CartesianDirectionBlocked`：发送停止、等待ACK与新反馈，保持ARM ACTIVE。
  监督层要求实际摇杆回中，然后允许另一个方向；不能靠渐变过程中产生的零向量绕过回中。
  不自动重启持续顶杆方向，不要求人点击停稳按钮。碰撞、模型错误和关节报错仍故障停止。
- App沿用已有 `arm.reason` 展示提示，无需重装。

本地280项测试：279通过、1项缺本地规划依赖跳过；mini PC相关84项全部通过。
5组真实边界姿态经只读碰撞服务重放，均正确暂停，停止后从反馈位置反向规划均可行(scale=1)。
重放没有发送实体动作；现场恢复体验仍待本轮复测。
证据目录 `validation/20261107/direction-recovery/`。

已部署至 mini PC 并重启同一 `m20-dual-live` 服务，device档参数保持不变。
启动核验：ARM READY、fault=null、mode=null、arm_commands=0；本轮不自动发起实机运动。
部署归档 `validation/20261107/deployment-backup/minipc-dual-direction-recovery-20261107.tar.gz`。

## 19. 冷启动休眠状态 0 的模式切换兼容（2026-11-10）

现场确认机器狗趴地停稳时，反馈为 Sleep=1、MotionState=0、Height约0.082m。
旧判断仅允许休眠趴下状态4，导致组合键能生成待切换，但确认按钮不可用。
现在状态0还需高度0.04～0.15m、横滚/俯仰绝对值小于0.20rad；
新鲜度、急停、充电、错误码与电量检查保留。状态4维持原行为。
ARM/DOG选择仍要求现场手动确认，不发送唤醒、起立或运动指令。
显式唤醒也支持上述低姿态状态0，但仍需命令确认及新的清醒反馈。
未修改速度、跟随、碰撞边界、输入超时或自动归位行为。

本地283项通过、1项依赖缺失跳过；mini PC最终候选284项全部通过，文件校验和一致。
已部署并启动原m20-dual-live服务，ARM READY、fault=null、arm_commands=0。
修改前备份和测试日志：`validation/20261110/coldboot-switch/`。
App无需重装；重新连接后，操作员现场复测L2+R2，确认切换按钮已可点击。
本轮未发起机器人运动。

## 20. 关节反馈限位容差与逆解兼容（2026-11-10）

日志中的推杆退出是 measured J3=-178.346° 超出模型下限约-178.018°，
失败发生在首个目标发送前（command_count=0），不是输入超时。
只读查询控制器J3下限-178°，驱动器下限-183°；未修改这些参数。
操作员用原厂界面将J3移回约-174°，查询值-174.564°，错误码0。

按用户要求，对反馈与初始种子增加1°容差；不钳制实际反馈，生成的目标仍严格
处于原标定IK范围内，碰撞、目标超前与速度检查不变。容差内无可行目标时沿用
方向暂停/回中恢复，不转成规划故障；容差不保证越界姿态能朝任意方向移动。
超过容差时提前显示关节号、当前角度及允许范围，禁止开启ARM；不因此禁止选择DOG。

真实模型回放另发现 fast_ik.py 使用 SciPy 1.10.1 已移除的 Rotation.from_dcm；
改为等价 from_matrix，模型、零位与示教点均未修改。该文件位于
/home/lw/RML63/src/usr/fixed_grasp/scripts/fast_ik.py。
备份及修复源码在 validation/20261110/joint-feedback-tolerance/。

4项针对性测试通过。旧故障姿态6个平移方向均暂停而非锁定退出；
用户调整后的姿态6个平移方向均可生成有界目标，经过现有只读碰撞检查。
这些是纯规划回放，未发送机器人运动指令，实体遥控效果待现场复测。

## 21. 实测跟随瓶颈加速（2026-11-10）

实控日志：满杆请求-0.25m/s，但command_hz约23、step_scale=0.0625，
目标与反馈相差约0.023rad，持续tracking_wait；规划计算约4ms。
因此device档TARGET_LEAD从0.025改0.075rad，TRACKING_DIVERGENCE从0.05改0.10rad。
目标有限超前余量约4.3°/关节，若停止无法送达残余运动预算会比旧版大。
slow档仍保留0.025/0.05；单步1rad/s、位置边界/1°反馈容差、碰撞检查、
输入/反馈超时、停止ACK及持续不跟随检测保持。仍follow=False；未切换要求
更短周期的高跟随模式。

device摇杆改12%死区后的线性响应，缓升由0.5秒改0.25秒；满杆请求仍
0.25m/s、0.6rad/s，控制器参数不改，机器狗输入映射不变。
6项针对性测试通过。6组真实记录只读回放中，原1/16步幅或等待的样本
新版可到1/2，另两组到完整步幅；规划4～10ms。
回放没有实际运动，不能据此宣称实体速度提高8倍；需要现场推杆复测。
证据：validation/20261110/responsive-speed/。

## 22. 偶发规划超时恢复与进一步提速（2026-11-10）

用户确认第 21 节更新已明显提速，但中途一次跳回现场确认。
日志 command_count=1873 是 `cartesian planning deadline expired`，当时 SDK 样本约21ms、
收包年龄约30.5ms、I/O年龄约5.2ms、反馈约9.9ms，未见通信断流证据。
现将本地规划期限耗尽区分为 PlanningDeadlineExpired：仅确已过期且任务仍属于当前输入时
丢弃重算，记录 arm_plan_expired，不刷新 last_send/last_plan_activity。
持续无有效输出的150ms监测、输入/反馈过期、普通TimeoutError及碰撞失败仍按原逻辑停止。
旧输入/旧任务异常不能影响新的控制输入。

device 规划步幅增加 .75/.375/.1875/.09375 档，保留旧档；延迟重算的积分间隔使用已过去时间，
限制20～50ms，不按上一周期预测、不补更久的积压运动。停止后重启仍20ms。
积分间隔较长时同时保留原20ms对应的小目标，避免扩大最小步导致原可行方向反而等待。
关节速率、末端请求上限、跟随窗口与碰撞检查不变，slow 参数不变。

14项针对性测试通过。12组真实记录姿态只读回放：4组同周期小步增加50%，8组保持，
模拟40ms延迟时所有12组仍有可行小步；新规划耗时约3.8～15.2ms。
回放不发送运动命令，实机速度及连续操作表现需更新后现场复测。
证据：validation/20261110/responsive-speed2/；无需更新 App，启动命令不变。

## 23. G20 夹爪开合（2026-11-10）

沿用安装工程的 EG2-4C2 接口，在同一个双控服务和 App 中增加 ARM 模式的打开、
单次力控闭合及空载初始化按钮，不新增独立驱动服务。正常开合要求摇杆回中、
臂停止应答与新反馈到齐；开合期间暂停臂移动，结束后实际回中即可继续已开启的遥控，
不因正常夹爪开合跳转到现场停稳确认。

只读查询发现末端24V、夹爪状态完整全零；旧工程明确记录其首次命令前可能如此。
仅这种状态提供“初始化并打开夹爪（空载）”，需操作员确认后才发送714位置目标，
按旧工程70毫米换算约50毫米。不会在启动或模式切换时自动供电、初始化、使能或清错。
闭合使用 `set_gripper_pick`（speed=100、force=200），不使用持续力控 `pick_on`。
这些数值是协议量，不宣称为毫米/秒或牛顿。

请求受会话、模式代次、票据时效和去重限制。命令ACK仅表示接收；完成需要命令之后
发起查询得到的连续3个新鲜稳定反馈。停止/断线取消未发送请求，不重试已发送动作，
也不自动松开夹持物；已发出的有限动作可能继续到位或力控停止。

原冻结URDF将夹爪关节固定在闭合位。现在每次只读碰撞查询附加7个保守包围盒，
包含CAD全行程及采样间隔的运动界限，不修改冻结模型、原碰撞矩阵或全局场景。
CAD主动关节最大0.82rad，模型开口66.217毫米，与旧工程70毫米协议换算不一致；
目标仍714，反馈超模型范围时暂停运动。开合前在独立规划线程检查当前姿态的整个开合范围。

夹爪协议参考：[睿尔曼末端工具 JSON 协议](https://develop.realman-robotics.com/robot4th/json/endTool/)。
部署与针对性验证记录保存在 `validation/20261110/gripper/`；首次实体开合由现场操作员
通过 App 确认执行。启动方法仍见 `MINIPC_STARTUP_GUIDE.md`，不运行旧工程自动开爪的启动脚本。

已完成部署：mini PC 41项针对性测试通过，App相关5项通过，碰撞包络的451个CAD姿态
包含验证通过；真实当前姿态及标定姿态查询均有效，负例被拒绝且全局场景未改。
最终APK SHA256为 `ffe89cf601692da216c97b6656f676a606f5047c108940bd2821ee43c11ee630`。
服务启动后ARM READY、臂动作计数0、夹爪UNINITIALIZED且动作计数0。

现场随后出现“连接上但无法确认切换”：TCP连接已建立，真正阻塞是AOS
33026/0x8102、component=3。官方Android SDK将其定义为左右电池低电量预警；
只读采样电量为左9%、右12%。已将现有阻塞提示改为中文并显示两侧电量，
保留原错误检查和20%电量门槛；提示修改后原姿态检查14项通过。
首次实体夹爪开合尚未完成，需充电/换电并恢复反馈后，由现场操作员在App确认测试。

## 24. G20 按钮全灰与积压输入恢复（2026-11-11）

本次故障日志中机械臂停止命令已有 ACK，随后服务记录了两次未分类的
`ValueError` 并断开 G20；现有记录不足以确定这两次异常的具体原因。
当日只读检查两侧电量均 65%、AOS 无错误，夹爪就绪且不忙，不能归因于前次低电量问题。
重新连接后，用户已确认模式切换的停稳确认按钮恢复可点击。

代码审查发现独立问题：`serve_connection` 将一次收到超过 4 条完整输入报文
直接视为异常并关闭连接，而正常 TCP 合并也能产生这种情况。新版在已认证会话中
丢弃整批积压输入并停止遥控，清除旧票据与停稳许可、取消待切换，保留 TCP 和反馈。
积压的半帧保留到补齐后丢弃，已发送一部分的状态 JSON 继续发送完，不截断报文。
未接受的合法按钮请求消耗其 ID 并返回对应 `REJECTED`，使 App 清除等待；
不自动执行或重试。已经发送的狗起趴动作保留其真实执行状态。
认证失败、畸形报文、错误会话及超大报文仍拒绝；本次不修改速度和输入时效门槛。

新增 `input_backlog_dropped` 日志，并为连接异常增加不包含令牌或报文内容的
`reason` 分类。启动命令、协议和 App 均不需要更换。原始日志及验证记录保存于
`validation/20261111/connection-recovery/`。

## 25. 机械臂短暂输入抖动的回中恢复（2026-11-11）

新日志定位两次非主动停止：command_count=703 时 sample_age=13ms、ticket_age=267.5ms，
超过250ms票据门槛；command_count=3897 时最后票据年龄114.8ms，之后191.6ms没有新输入，
原 ticket_at+300ms 的运动许可到期。第二次机械臂反馈年龄7.8ms、I/O年龄3.4ms、无故障。
本轮未出现 input_backlog_dropped 或连接异常，因此与上一节合包修复属于不同路径。

保持原票据/SDK样本/输出许可期限：短暂延迟后先停止输出、清除待发规划并请求停止，
ARM保留ACTIVE、标记input_paused；只在新鲜实体回中样本和停止ACK/新反馈同时满足时
解除暂停，下一次推杆才运动。持续顶杆不会恢复，旧票据不刷新last_rx或有效期，
过期按钮请求仍明确拒绝。最后有效输入之后500ms仍无恢复就转STOPPING，
设备故障、监督循环超时、主动STOP、模式切换和断开连接保持原确认流程。
狗侧输入策略未修改。dual_state新增arm_input_paused及arm_input_reason便于追踪。

mini PC wlo1只读检查原为Power save:on；已实时关闭，且在MCC-5G配置中保存powersave=2，
不重连接口、不改IP。G20服务端TCP增加TCP_NODELAY；App端此前已有该设置。
节能可能影响延迟，但日志不足以证明它是每次抖动的唯一来源。

8项新增无设备回放加3项原有针对性检查通过，覆盖上述两次时序、停止ACK与实体回中、
持续断流锁定、L1/组合键、旧请求拒绝以及故障与监督循环检查。无需重装App。
记录位于validation/20261111/input-jitter/；实际连续遥控效果仍需现场复测。
