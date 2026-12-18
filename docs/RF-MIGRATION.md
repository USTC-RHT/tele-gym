# RF 1.14 备份与迁移

2026-12-18 核对。操作人员请看 [G20 使用手册](../README.md)。本页供负责装机和维护的同事使用。

**可以恢复 Android 工程和原始 APK。Mini PC 端只完成了部分备份。** 备份时 Mini PC 关机，未读取设备的当前运行目录。不得用开发目录覆盖现役服务。G20 未连接 ADB，版本依据是 RF 发布包、12 月 11 日更新清单和 [12 月 16 日部署记录](../rf/evidence/20261216_joint_limit_guard/README.txt)。

| 位置 | 说明 |
| --- | --- |
| [RF 发布附件](https://github.com/USTC-RHT/tele-gym/releases/tag/rf-1.14-20261218) | 原始安装包 `M20-RF-v114.apk`、SHA-256 校验文件和离线操作手册 |
| [M20RemoteProbe-RF](../M20RemoteProbe-RF) | 独立 Android 项目，使用同级目录中的厂商 SDK。包名 `com.example.m20remoteprobe`，版本 `1.14-rf-touch`，versionCode 15 |
| [rf/snapshot/control](../rf/snapshot/control) | 逐文件比对实机清单，保留完全匹配的 74 个 Python 文件。目录不完整，不能直接启用 |
| [rf/inventory.json](../rf/inventory.json) | APK、签名证书、SDK 摘要及缺失的 6 个程序和 11 个测试 |
| [rf/development](../rf/development) | 开发机的控制、采集、离线处理、模型和配置参考。开发机收纳姿势标为 DEV-ONLY，禁止用于实机 |
| [rf/evidence](../rf/evidence) | 部署前基线、两次变更说明和最终校验结果。原始记录中的相对路径指开发机历史目录 |

旧的 `M20RemoteProbe/`、`minipc/` 及 [旧恢复流程](RESTORE.md) 保留用于查阅 [2026-11-27 的备份](https://github.com/USTC-RHT/tele-gym/tree/d0f2f6110469e488400a9175e3a35de8eab5f4b9)。RF 迁移不要执行旧版热点、控制或服务安装脚本。

## 1　核验文件

在 Linux 上检出发布标签 `rf-1.14-20261218`，保持文件原有换行。在仓库根目录执行以下命令。脚本仅使用 Python 标准库，不加载控制软件、不连接设备。

```bash
python3 scripts/verify_source.py
python3 scripts/verify_rf.py --apk "$HOME/Downloads/M20-RF-v114.apk"
```

若只核验源码，第二条可不带 `--apk`。显示 `74/91` 表示本次归档与清单一致，仍缺文件。若下载单独的 APK 和 SHA256SUMS，可在二者所在目录执行 `sha256sum -c SHA256SUMS`。

## 2　恢复 G20

1. 记录原设备配置、RF 接收电脑地址和配对资料的安全存放位置。只在设备停稳、无控制或采集任务时更换软件。先查 G20 已装版本，注意同包名覆盖、签名不一致与降级风险。不要为解决签名冲突直接卸载或清空数据。
2. 优先使用校验通过的原始 APK。这是内部调试签名包，仅供受控设备。调试签名证书摘要见清单，签名私钥未入库。需重建时，用完整仓库保留 `m20-android-sdk-main/ControllerSDK/libs/rcsdk-v1.9.2.aar` 的相对位置，配置本机 Android SDK 37 和 JDK。新签名不一定可覆盖原包。
3. 安装后按现场配对流程恢复应用私有目录中的 `posture.token`，需与 Mini PC 服务一致。通过设置核对接收电脑 IPv4 地址和 RF 链路。切勿照搬旧默认地址。换网段时同时检查 `app/src/main/res/xml/record_network.xml` 及网络选择逻辑。
4. 在设备不动的情况下先核对控制反馈、双电池、狗头及腕部预览。只在现场条件满足后，由操作员按手册进行试动。

**重新构建**　开发机使用 Android Studio JBR 25，Gradle 版本由项目锁定。干净副本离线构建成功，16 组本地单元测试共 106 项通过。首次构建需要准备依赖。

```bash
cd M20RemoteProbe-RF
./gradlew :app:assembleDebug :app:testDebugUnitTest
```

输出为 `app/build/outputs/apk/debug/app-debug.apk`。附件来自原始发布归档。新构建的文件可能因签名与构建环境而有不同摘要。

## 3　Mini PC 上线后补齐

记录中的最后部署目录为 `/home/lw/M20_TELEOP_SYSTEM/RF_MODE/runtime/arm_margin_05_20261216`。先确认当前服务实际使用的路径。归档以 [基线哈希](../rf/evidence/baseline-hashes.json) 的 88 项为起点，再合入 [12 月 16 日最终更新](../rf/evidence/20261216_arm_margin_05/spec.json) 的 9 项，其中 6 项替换同名文件、3 项新增，得到 91 项。

- 缺少的程序为 `m20_dual_control.py`、`m20_limit_recovery_control.py`、`m20_posture_service.py`、`m20_posture_test.py`、`m20_record_events.py` 和 `realman_shadow_backend.py`。开发版同名文件无法通过部署校验。
- 还缺原机实际使用的收纳配置，需从 RF 服务的 `M20_ARM_STOW_CONFIG` 设置定位。只能采用与 [实机校验记录](../rf/evidence/final-verification.json) 中 `stow_config_sha256` 相符的文件。请勿按单个关节角度手工拼装配置。

将仓库和原机只读副本放在同一台电脑上。将下列两个输入参数替换成存放所缺 Python 文件的目录和原机收纳配置的文件路径。若测试文件在历史部署目录，请先把清单中的相应文件汇到同一个临时目录。

```bash
python3 scripts/verify_rf.py \
  --control /path/to/original/control \
  --stow /path/to/original/user_pose.json \
  --output "$HOME/rf-20261216-checked"
```

脚本拒绝错版、缺失或已存在的输出目录。全部通过后，仅复制清单内的 91 个 Python 文件和 1 个收纳配置，生成新的离线目录及 SHA256SUMS。不会改动服务、连接硬件或上传文件。若实机已有更新，请另存新版本并记录差异，不要按旧清单回滚设备。

## 4　换机前逐项核对

- 单独备份当前 RF 启动脚本、用户服务和覆盖配置、模型、标定、实际方向映射、RF 网卡和路由、ROS 工作空间与依赖版本、Odin 相机服务和运行环境。确认控制、`m20-record` 和 `m20-odin-shared` 各自的实际路径。以上内容不能由 91 个 Python 文件推导。
- 安全迁移配对令牌、密钥和本机环境文件。仓库不包含这些凭据、录制数据或完整系统镜像。原始任务通常在 `/home/lw/M20_TELEOP_SYSTEM/data/raw/<任务ID>/`，以录制服务的 `--root` 为准，另行备份。
- 必须针对实际机械臂、夹爪、关节限位、收纳路径和相机序列号复核配置。12 月 10 日实采方向映射为 [operator-arm-20261127-v2](../rf/development/config/teleop-mapping/operator-arm-20261127-v2.json)。更换硬件或安装朝向后，先重新标定再验收。
- 保留原机可回退副本。先离线校验，再核对静态反馈、停止与断连保护。清场后由现场人员逐轴小幅验证方向和限位，再做短录制，核对三路图像、事件及任务结果。备份校验不能代替实机验收。
