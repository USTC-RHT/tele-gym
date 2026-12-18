> 这是 2026 年 11 月 27 日的旧版恢复说明。RF 1.14 请使用 [RF 迁移说明](RF-MIGRATION.md)，不要用下面的脚本覆盖 RF 服务。

# 从源码备份恢复 mini PC

本流程恢复目录固定为 `/home/lw/M20_TELEOP_SYSTEM`，使用 mini PC 的 `lw` 用户。不会依赖他人的 `RML63` 或 `omni_ws`。与正在运行的设备并行准备源码可以进行；替换部署及重启服务应安排在结束录制、停止遥控后。

## 1. 准备系统和源码

目标系统需具备 Ubuntu 20.04、Python 3.8、ROS Noetic/MoveIt、catkin、CMake、编译工具以及相机脚本要求的系统依赖。版本参考 `minipc/inventory/`。本仓库不包含操作系统和所有软件包的离线安装镜像。

```bash
git clone https://github.com/USTC-RHT/tele-gym.git
cd tele-gym
python3 scripts/verify_source.py
python3 scripts/stage_minipc.py
```

`stage_minipc.py` 遇到已有目标目录会拒绝覆盖。需要更新已有部署时，先保存其私有配置、录制数据及现有版本，再按部署计划处理；不要用删除他人的工作空间来腾出目录。

## 2. 恢复私有配置

将 `config/control.env.example` 复制为目标目录的 `config/control.env`，核对机械臂物理网卡名、模型和映射路径。默认值反映 2026-11-27 的接线，更换 USB 网卡时需要修改。配置使用 shell 兼容的 `NAME=value` 格式。

从本机私有备份中恢复原 `legacy/dog/posture.token`，权限设为 `0600`。令牌必须与 G20 App 的私有配对文件一致；本仓库不会生成一个新令牌冒充原配对，也不会上传原值。若原令牌丢失，需要重新完成双端配对。

系统热点文件在 `minipc/system/` 中。检查并备份现有同名系统文件后，按其 `etc/`、`usr/local/` 相对路径安装到系统根目录，保持 root 所有。不要整目录覆盖 `/etc`，也不要安装所有历史 NetworkManager 连接；选择与当前网卡匹配的连接模板。

热点密码可以从私有备份恢复，也可以生成新的配置文件：

```bash
python3 scripts/configure_ap_secret.py --output /tmp/m20-hostapd-private.conf
sudo install -d -m 700 /etc/m20-ap
# 先保留已有配置；本条命令会安装生成的新文件
sudo install -m 600 /tmp/m20-hostapd-private.conf /etc/m20-ap/hostapd.conf
```

脚本从隐藏输入读取密码，生成 WPA PSK，不打印密码，也不覆盖已有输出文件。不要将生成文件提交 Git。修改热点密码后需同步更新 G20 的 Wi-Fi 设置。保留 M20-AP `192.168.11.1/24`、G20 `192.168.11.2` 及狗／臂的专用有线路由，具体以启动手册为准。

## 3. 重建独立机械臂和相机环境

在清理继承工作空间环境的 shell 中构建：

```bash
env -u ROS_PACKAGE_PATH -u CMAKE_PREFIX_PATH -u PYTHONPATH -u LD_LIBRARY_PATH \
  bash /home/lw/M20_TELEOP_SYSTEM/arm/RML63/build.sh
bash /home/lw/M20_TELEOP_SYSTEM/control/deploy/recording/install_camera.sh
```

相机脚本在专用目录安装 librealsense 2.50.0／RSUSB、Python 3.8 绑定和 PyAV。首装需联网下载已固定版本且带哈希的安装材料，或将私有备份的 `installers/camera` 材料恢复到专用目录。复制来的旧 CMake 构建缓存会被保留到 `relocated-build-*`，然后在新路径重新构建。缺少 L515 实物不影响源码恢复，但无法验收腕部取流。

`config/record/fk.json` 是当前 RML63III-6FB 法兰模型的快照。更换臂、工具坐标或标定后，应重新核对并生成匹配快照，不能套用本仓库旧设备的标定。

## 4. 安装用户服务并进入待命

完成上述文件和环境后执行：

```bash
python3 scripts/install_user_services.py
sudo systemctl daemon-reload
systemctl --user daemon-reload
sudo systemctl enable m20-ap.service
sudo loginctl enable-linger lw
systemctl --user enable m20-hotspot.service m20-dual-live.service m20-record.service
bash /home/lw/M20_TELEOP_SYSTEM/bin/teleop.sh start
bash /home/lw/M20_TELEOP_SYSTEM/bin/teleop.sh status
```

`install_user_services.py` 只备份并安装这套系统的用户服务链接，不自动启动。若控制或采集服务正在运行，它会拒绝替换；不能用 `sudo` 运行该脚本。

核对 `5006`／`5007` 监听、G20 设备反馈、相机状态和模型校验。启动不会自动选择控制对象或开启运动。无腕部相机时，只能按当前规则使用狗头单相机调试录制。

## 5. 恢复开发机与 G20 App

保持 `M20RemoteProbe` 和 `m20-android-sdk-main` 为同级目录，以便 Gradle 找到厂商 AAR。安装所需 Android SDK/JDK，为开发机创建不入库的 `M20RemoteProbe/local.properties`，然后执行：

```bash
cd M20RemoteProbe
./gradlew assembleDebug
```

覆盖安装 App 会短暂关闭当前 App；应在结束遥控和录制后进行。已有 G20 配对文件留在 App 私有目录，源码仓库不包含它。离线 VLA 导出依赖按项目工具说明在开发机单独安装，不装到机器人控制 Python 环境。
