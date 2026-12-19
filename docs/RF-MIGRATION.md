# RF 1.14 备份与迁移

2026-12-19 在 G20 和 Mini PC 上核验。操作人员请看 [G20 使用手册](../README.md)。本页供装机和维护人员使用。

**G20 实装包与 GitHub 发布的 APK 完全一致。** 已通过 ADB 核对包名、版本和安装包 SHA-256，开发机 RF 工程的 95 个入库文件也与仓库逐一匹配。Mini PC 的 RF 控制备份已补齐 6 个程序、11 个测试及收纳配置。换机仍需单独准备第 4 节列出的环境和设备资料。

| 位置 | 说明 |
| --- | --- |
| [RF 发布附件](https://github.com/USTC-RHT/tele-gym/releases/tag/rf-1.14-20261218) | 原始安装包 `M20-RF-v114.apk` 及校验文件。附件 PDF 保留发布时的版本，最新操作说明见 [main 分支 README](https://github.com/USTC-RHT/tele-gym/blob/main/README.md) |
| [M20RemoteProbe-RF](../M20RemoteProbe-RF) | 独立 Android 项目，使用同级目录中的厂商 SDK。包名 `com.example.m20remoteprobe`，版本 `1.14-rf-touch`，versionCode 15 |
| [rf/snapshot](../rf/snapshot) | 91 个 Python 文件和实机收纳配置，已逐项比对运行目录与部署记录 |
| [rf/inventory.json](../rf/inventory.json) | 版本、核验日期、APK、签名证书、SDK 和收纳配置摘要 |
| [rf/development](../rf/development) | 开发机的控制、采集、离线处理、模型和配置参考。开发机收纳姿势标为 DEV-ONLY，禁止用于实机 |
| [rf/evidence](../rf/evidence) | 部署前基线、两次变更说明和最终校验结果。原始记录中的相对路径指开发机历史目录 |

旧的 `M20RemoteProbe/`、`minipc/` 及 [旧恢复流程](RESTORE.md) 保留用于查阅 [2026-11-27 的备份](https://github.com/USTC-RHT/tele-gym/tree/d0f2f6110469e488400a9175e3a35de8eab5f4b9)。RF 迁移不要执行旧版热点、控制或服务安装脚本。

## 1　核验文件

请在 Linux 上检出 `main` 分支并保留原始换行。历史标签 `rf-1.14-20261218` 的源码只含 74 个控制目录文件，完整的 91 项及收纳配置随 12 月 19 日的提交补齐。在仓库根目录执行以下命令。脚本仅使用 Python 标准库，不加载控制软件，也不连接设备。

```bash
python3 scripts/verify_source.py
python3 scripts/verify_rf.py --apk "$HOME/Downloads/M20-RF-v114.apk"
```

只核验仓库文件时可省略 `--apk` 和路径。确认输出中有 `91/91 Python files` 和 `Stow configuration SHA-256 verified`。传入 APK 时还应看到 `APK SHA-256 verified: 1.14-rf-touch`。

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

## 3　Mini PC 控制备份

2026-12-19 核对了运行中的服务。下表路径均相对于原机的 `/home/lw/M20_TELEOP_SYSTEM/`。

| 项目 | 实机路径与备份范围 |
| --- | --- |
| `m20-dual-live.service` 工作目录 | `RF_MODE/runtime/arm_margin_05_20261216/control/`，对应 [控制文件](../rf/snapshot/control) |
| `M20_ARM_STOW_CONFIG` | `RF_MODE/runtime/arm_margin_05_20261216/config/arm-stow/user_pose.json`，对应 [实机收纳配置](../rf/snapshot/config/arm-stow/user_pose.json)。系统根目录下的同名配置摘要不同，不可混用 |
| `M20_ARM_MODEL_PROFILE` | `control/models/rml63iii_6fb_flange`，换机需另行核对 |
| `m20-record` | 在 `control/` 工作，入口为 `RF_MODE/runtime/odin_ros_shared_v197/recorder/rf_record_entry.py`，使用 `control/m20_record_service.py` |
| `m20-odin-shared` | 工作目录为 `RF_MODE/runtime/odin_ros_shared_v197/`。相机和录制服务的完整环境需另行备份 |

校验以 [基线哈希](../rf/evidence/baseline-hashes.json) 的 88 项为起点，合入 [12 月 16 日更新](../rf/evidence/20261216_arm_margin_05/spec.json) 的 9 项，其中 6 项替换同名文件、3 项新增。所得 91 项与实机和本次备份逐一匹配。收纳配置的 SHA-256 与[部署记录](../rf/evidence/final-verification.json) 中的 `stow_config_sha256` 一致。

在仓库根目录运行下列命令，将已校验的 91 个 Python 文件、1 份收纳配置及 `SHA256SUMS` 导出到仓库外的新目录。

```bash
python3 scripts/verify_rf.py --output "$HOME/rf-20261219-checked" &&
  (cd "$HOME/rf-20261219-checked" && sha256sum -c SHA256SUMS)
```

导出不会修改服务或设备配置。若文件不匹配或输出目录已存在，脚本将停止。若实机已有更新，请另存新版本并记录差异，不要按旧清单回滚设备。

## 4　换机前逐项核对

- 单独备份当前 RF 启动脚本、用户服务和覆盖配置、模型、标定、实际方向映射、RF 网卡和路由、ROS 工作空间与依赖版本、Odin 相机服务和运行环境。确认控制、`m20-record` 和 `m20-odin-shared` 各自的实际路径。以上内容不能由 91 个 Python 文件推导。
- 安全迁移配对令牌、密钥和本机环境文件。仓库不包含这些凭据、录制数据或完整系统镜像。原始任务通常在 `/home/lw/M20_TELEOP_SYSTEM/data/raw/<任务ID>/`，以录制服务的 `--root` 为准，另行备份。
- 必须针对实际机械臂、夹爪、关节限位、收纳路径和相机序列号复核配置。12 月 10 日实采方向映射为 [operator-arm-20261127-v2](../rf/development/config/teleop-mapping/operator-arm-20261127-v2.json)。更换硬件或安装朝向后，先重新标定再验收。
- 保留原机可回退副本。先离线校验，再核对静态反馈、停止与断连保护。清场后由现场人员逐轴小幅验证方向和限位，再做短录制，核对三路图像、事件及任务结果。备份校验不能代替实机验收。
