# RML63 机械臂协作修改（2026-11-04）

日期：2026-11-04。本目录无 git，改动只在本机。导航/协作仓已推 `litong/`，见 `omni_ws` 协作包 `docs/LW_POINT_TASKS_DEBUG_20261104.md`。当晚边端累计延迟、LIO 独立 `/rgb_img`、目标点 ±40s，见 `docs/LW_EDGE_TELEMETRY_20261104.md`。

**结论：第一次协作通过。** Job Goal 完成到点、趴下、place（抓 1）、收臂，进入 `WAIT_NEXT`。夹爪空载判据未改：`|current_force| < 50`。

本机与导航共用 ROS Master `127.0.0.1`。机械臂 UDP 仍走 `192.168.1.10`。

## 1. 启动

```bash
# 先停旧进程，空夹爪确认后开 M20 接口
bash /home/lw/RML63/start_m20.sh --confirm-empty --m20 --udp-ip 192.168.1.10
```

`start_m20.sh` 已写死本机 Master，并带上 `--confirm-empty --m20 --udp-ip 192.168.1.10`。另开终端再启导航：

```bash
bash /home/lw/omni_ws/start_nav_arm.sh
```

等日志出现 `MoveIt planning group warmed`，且 `/m20_cooperation/arm/status` 为 `ready=true`、`arm_safe_to_move=true` 后再点 Job Goal。M20 模式下不要用 `client.py --home --execute` 做联调作业。

## 2. 当天挡住作业的问题

| 现象 | 实际含义 | 处理 |
| --- | --- | --- |
| `URDF has no valid base-to-tip chain` | 狗模型与臂抢 `base_link` / `/robot_description` | 狗改发 `m20_description`；臂基座改 `rml_base_link` |
| `second grasp model/shared teaching changed; teach grasp 2 again` | 改基座后示教哈希没跟上 | 只改 `calibration_sha256`，不重教关节 |
| `ROBOT_NOT_CROUCHED` / `WAIT_REFERENCE` | 第一次建 MoveIt 堵 rospy 约 1–2 s，趴稳状态看起来过期 | 新鲜度放到 5 s；未就绪先等，不立刻失败 |
| `ARM_UNHEALTHY` / 任务侧“心跳丢失” | 同一段阻塞里 `healthy` 被打成 false | 启动线程预热 MoveIt；不健康 5 s 才算真故障 |
| 台账一直抓 2 | 上次成功的抓 1 把 cursor 推到 1 | 增加 `reset_sequence`；导航启停会发这个请求回到抓 1 |
| 夹爪 `actpos=0`、`current_force` 300–500，启动失败 | 空载检查没过（受力或未张开） | 不降低阈值；人工/TCP 开爪后再启 |
| J6 `32768` / 使能 false | 关节故障或掉使能 | 现场消故障后再作业，代码不自动忽略 |

台账：`~/.ros/fixed_grasp/m20_transactions.sqlite3`。示教：`src/usr/fixed_grasp/config/waypoints.yaml`、`waypoints_2.yaml`。

## 3. 本目录已改

### 本机入口

- `start_m20.sh`：`ROS_MASTER_URI` / `ROS_IP` 用 `127.0.0.1`，默认 `--confirm-empty --m20 --udp-ip 192.168.1.10`。

### 坐标系与示教身份

- 臂 URDF / 运动学基座：`base_link` → `rml_base_link`（`runtime_kinematics.yaml`、`runtime_defaults.yaml`、`fixed.yaml`、`kinematics_chain.py`）。
- 示教 `base_frame` 同步为 `rml_base_link`。
- `calibration_sha256` 改为 `e4ca10056b3638738c85fc58ecee3dfd37260d7369509a4d7cbf0fb81031c56d`，与当前标定文件对齐。关节偏置未重教。

### M20 协议（`fixed_grasp/scripts/m20_protocol.py`）

- `STATUS_FRESH_SEC = 5.0`：机器人状态、任务租约、`basic_age_s` / `motion_age_s`、参考等待都用 5 秒。
- 未看到新鲜趴下/心跳/手臂 ready 时回 `WAIT_REFERENCE`，短等后重试，不立刻 `ROBOT_HEARTBEAT_LOST`。
- `healthy` 连续缺失满 5 秒才判作业中不健康。
- 新操作 `reset_sequence`：cursor 回 0，generation +1，旧事务仍留着防重放。作业进行中不能重置。

### 台账（`m20_ledger.py`）

- `--reset-sequence --confirm-reloaded`：导航停不掉 ROS 时的兜底。
- 只有成功的 place 才推进 cursor。失败/取消不消耗下一抓。

### 运行时（`server.py` / `backend.py` / `m20_bridge.py`）

- 启动后台预热 `RobotCommander` / `MoveGroupCommander`，第一次 place 复用，避免堵心跳。
- 夹爪、关节观测新鲜度跟 5 秒窗口走；单次夹爪查询失败不清历史。
- 空载仍是 `|current_force| < 50`，开爪约 `actpos≈714` / 50 mm。

## 4. 导航侧会调用的接口

导航 `start_nav_arm.sh` / `stop_nav_arm.sh` 启停时向 `/m20_cooperation/arm/request` 发 `operation=reset_sequence`。臂进程必须是带上述协议的 `--m20` 实例，否则只能本机跑：

```bash
python3 src/usr/fixed_grasp/scripts/m20_ledger.py --reset-sequence --confirm-reloaded
```

`next_grasp=1` 表示下一趟抓第一块。

## 5. 现场仍须注意

- 本仓不能推远端。下次换机器要把 `fixed_grasp` 这些源文件和示教哈希一起拷走。
- 夹爪有受力或没张开时不要降阈值，先开爪再 `--confirm-empty`。
- J6 故障、掉使能要在控制器侧处理好，否则 place 会在规划前被拒。
- 33026 是底盘码，与臂无关，导航侧临时忽略。
- 第二次 Job Goal 会抓 2；停导航再开会回到抓 1，方块要按示教位置补好。

## 6. 单点演示接口（2026-11-05）

已在本机 `RML63` 安装协作仓 `integration/fixed_grasp_demo` 补丁。基线仍是 `fixed_grasp_standalone_20261103`，现场 `rml_base_link` / 5 秒新鲜度等改动保留。补丁备份后缀 `.before_m20_demo_20261105_*`。

启动命令不变：

```bash
bash /home/lw/RML63/start_m20.sh
```

该入口内部改为 `--m20-demo`（话题 `/m20_demo/arm/*`，每个 Job 都执行动作 1，收臂完成后回 `done`）。需要旧心跳协议时显式：`bash /home/lw/RML63/start.sh --confirm-empty --m20 --udp-ip 192.168.1.10`。导航侧需 `demo_mode:=true`。
