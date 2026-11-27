# tele-gym · M20 + RML63 遥操作与数据采集

G20 自研 Android App 通过 mini PC 的 M20-AP 热点控制 M20 Pro 机器狗、RML63III-6FB 机械臂及 EG2-4C2 夹爪，并支持面向 VLA 的任务数据采集。此仓库保存 2026-11-27 整理后的源码、依赖源码、模型、服务模板和恢复工具。

## 目录

| 目录 | 内容 |
| --- | --- |
| `M20RemoteProbe/` | G20 App、Python 控制和采集程序、测试、模型与操作手册 |
| `m20-android-sdk-main/` | G20 厂商 SDK 源码、文档和 App 所需 `rcsdk-v1.9.2.aar` |
| `minipc/arm/RML63/` | 独立机械臂工作空间源码，包含 IK 与 MoveIt 包、模型和网格 |
| `minipc/legacy/dog/` | 当前控制程序所需狗侧代码；不含配对令牌 |
| `minipc/config/` | 配置模板与当前模型的 FK 快照 |
| `minipc/services/`、`minipc/bin/` | systemd 用户服务及启动入口 |
| `minipc/system/` | 系统热点服务、网络规则及脱敏配置模板 |
| `minipc/inventory/` | mini PC 系统软件与 Python 依赖版本记录 |
| `scripts/` | 源码恢复、用户服务安装、热点私密配置与校验工具 |

机械臂工作空间以实际源码入库，不使用指向其他用户目录的外链，也不要求保留原 `/home/lw/RML63` 或 `omni_ws`。标准 ROS Noetic 依赖仍安装在 `/opt/ros/noetic`。

## 日常使用

已部署 mini PC 的标准目录为 `/home/lw/M20_TELEOP_SYSTEM/`：

```bash
bash /home/lw/M20_TELEOP_SYSTEM/bin/teleop.sh start
bash /home/lw/M20_TELEOP_SYSTEM/bin/teleop.sh status
bash /home/lw/M20_TELEOP_SYSTEM/bin/teleop.sh stop
```

启动只进入待命；G20 仍需选择 DOG／ARM、现场确认并手动开启。本文不改变当前设备的控制映射、速度设置或自启配置。

- [当前启动手册](M20RemoteProbe/MINIPC_STARTUP_GUIDE.md)
- [从本仓库恢复 mini PC](docs/RESTORE.md)
- [备份范围](BACKUP_SCOPE.json)

## 备份范围

这是源码恢复备份，不是整机镜像。密码、配对令牌、私有网络配置、GitHub 凭据、任务录像、审计日志、虚拟环境、编译缓存和完整私有归档均未提交。配置模板中的 `<REQUIRED_PRIVATE_VALUE>` 必须由现场私密信息替换。

完整私有备份仍保存在开发机的 `M20_TELEOP_BACKUP_20261127/`；保留它，尤其是配对文件和系统配置归档。腕部相机当前未安装，正式双相机录制不会就绪；狗头单相机调试录制仍按现有规则使用。

## 构建与校验

mini PC 版本为 Ubuntu 20.04、Python 3.8、ROS Noetic/MoveIt；App 构建使用 `M20RemoteProbe` 的 Gradle Wrapper 和本地 Android SDK。LeRobot 离线导出环境与机器人运行环境分开。

```bash
python3 scripts/verify_source.py
python3 scripts/stage_minipc.py --destination /tmp/M20_TELEOP_SOURCE_CHECK
```

第二条命令只复制源码，不连接机器人、不安装或启动服务；目标目录必须不存在。该临时目录用于检查，真实恢复使用上述标准目录。

第三方代码保留原版权信息与许可，见机械臂工作空间中的 `LICENSE.rm_robot` 和各组件自带文件；本仓库不为厂商组件重新指定许可。
