# 打包验证记录

验证日期：2026-11-03。

- 在 `/tmp/fixed_grasp_clean_20261103` 复制独立源码，以清空环境的 shell 仅加载 `/opt/ros/noetic` 全新编译，成功。
- 仅包含 7 个本地 ROS 包：fixed_grasp、rm_driver、rm_control、rm_msgs、rm_description、rml_63_moveit_config、rml63_tools_description。
- 验证环境无法查找到 rml63_handeye、depth_handle_grasp、easy_handeye、apriltag_ros。
- `verify_package.py` 通过：机器人模型、SRDF、既有关节修正、安装参数、TCP、两套点位、放置确认的哈希与引用一致；模型网格资源存在。
- KDL FK 与既有数值 FK 一致，KDL IK 返回有效解，Python 源码语法检查通过。
- `python3 -m unittest discover -s src/usr/fixed_grasp/tests -p 'test_*.py'`：192 项测试，全部通过，无跳过。
- `roslaunch --dump-params rml63_tools_description realrobot.launch allow_execution:=true use_rviz:=false`：解析成功；实际加载的 URDF 和 SRDF 字节哈希与点位记录一致。
- 一键启动及客户端的 `--help` 均可在独立环境运行。
- 打包时的速度比例为 0.9，加速度比例为 0.6。

验证不启动驱动或运动服务，不连接机械臂，不执行运动。尚未做此精简包的实机抓放验证。

编译使用本机已安装的 ROS Noetic 和系统依赖；新电脑仍需安装 README 中的依赖。
源码压缩包不包含 build、devel、日志、相机识别/标定流程或 M20 事务数据库。
