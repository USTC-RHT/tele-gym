```bash
# 机械臂（先启动；空载、开 M20 正式接口，发布 /m20_cooperation/arm/*）
# 先在旧终端 Ctrl+C 停掉当前未开 --m20 的服务
bash /home/lw/RML63/start_m20.sh
```

```bash
# 导航（另开终端；SCAN + 任务选点 + 要机械臂收臂确认）
bash /home/lw/omni_ws/start_nav_arm.sh
```

```bash
# 终端一：空载启动（ROS、MoveIt、夹爪、抓取服务，不开机械狗联动）
bash /home/lw/RML63/src/usr/start_fixed_grasp.sh --confirm-empty --udp-ip 192.168.1.10
```

```bash
# 不连接机械狗，手动place测试真机械臂；先回Home、停旧服务，准备好承托面
bash /home/lw/RML63/src/usr/start_fixed_grasp.sh --confirm-empty --m20-test --udp-ip 192.168.1.10
```

```bash
# 每执行一次实际搬一块；完成后再运行同一条搬第二块
/usr/bin/python3 src/usr/fixed_grasp/scripts/m20_manual_test.py place --execute
```
c
```bash
# 机械狗联动：与 start_m20.sh 相同，先回Home并停止旧服务
bash /home/lw/RML63/start_m20.sh
```

```bash
rostopic echo /m20_cooperation/arm/status
```

```bash
rostopic echo /m20_cooperation/arm/feedback
```

```bash
# 终端二：加载环境
source /opt/ros/noetic/setup.bash
source /home/lw/RML63/devel/setup.bash
export ROS_MASTER_URI=http://127.0.0.1:11311
export ROS_IP=127.0.0.1
cd /home/lw/RML63
```

```bash
# Home 预览
/usr/bin/python3 src/usr/fixed_grasp/scripts/client.py --home
```

```bash
# Home 执行
/usr/bin/python3 src/usr/fixed_grasp/scripts/client.py --home --execute
```

```bash
# 第一方块：预览
/usr/bin/python3 src/usr/fixed_grasp/scripts/client.py --grasp 1 --full-transfer
```

```bash
# 第一方块：执行
/usr/bin/python3 src/usr/fixed_grasp/scripts/client.py --grasp 1 --execute --full-transfer
```

```bash
# 第二方块：预览
/usr/bin/python3 src/usr/fixed_grasp/scripts/client.py --grasp 2 --full-transfer
```

```bash
# 第二方块：执行
/usr/bin/python3 src/usr/fixed_grasp/scripts/client.py --grasp 2 --execute --full-transfer
```

```bash
# 人工确认空载且机械臂停止后：恢复 Home
/usr/bin/python3 src/usr/fixed_grasp/scripts/client.py --home --confirm-empty
/usr/bin/python3 src/usr/fixed_grasp/scripts/client.py --home --confirm-empty --execute
```

```bash
# 停止旧抓取服务、手动到位后：示教第一方块
/usr/bin/python3 src/usr/fixed_grasp/scripts/teach.py Grasp --grasp 1 --interactive
```

```bash
# 实测确认 Place 能稳定支撑并松爪后：更新放置确认
/usr/bin/python3 src/usr/fixed_grasp/scripts/confirm_place.py \
  --confirm-supported \
  --source '操作者实测确认：当前物体在已示教 Place 能稳定支撑并松爪'
```

```bash
# 手动到位并停止后：示教第二方块
/usr/bin/python3 src/usr/fixed_grasp/scripts/teach.py Grasp --grasp 2 --replace --interactive
```

```bash
# 重新启动抓取服务
roslaunch fixed_grasp fixed_grasp.launch allow_execution:=true
```

```bash
# 离线IK性能对比，不连接机械臂
/usr/bin/python3 src/usr/fixed_grasp/scripts/benchmark_ik.py
```

```bash
# 独立ROS完整规划对比，不启动驱动、不执行运动
/usr/bin/python3 src/usr/fixed_grasp/scripts/benchmark_planning.py
```


bash /home/lw/RML63/client.sh --home --confirm-empty --execute