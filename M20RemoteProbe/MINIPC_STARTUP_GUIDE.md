# M20 Pro + RML63 · mini PC / G20 启动手册

更新于 2026-11-27。G20 通过内置 Intel 网卡的 **M20-AP（2.4 GHz）** 连接 mini PC，`wlo1` 同时用于维护网络。

## 2026-11-27 专用目录与当前启动入口

本次整理将本系统文件归拢到 **`/home/lw/M20_TELEOP_SYSTEM/`**。今后使用下面的新入口，不再按照历史部署目录启动。原 `/home/lw/RML63` 属于其他使用者，保持原位；本系统采用专用目录中的独立副本，运行不依赖他人的 `RML63`、`omni_ws` 或 `omni-ws`。如保留旧路径兼容链接，仅用于查找旧文件，不是新服务的运行依赖。

在 mini PC 的 **lw 用户终端**执行：

```bash
# 启动热点及遥控相关服务；启动后只进入待命
bash /home/lw/M20_TELEOP_SYSTEM/bin/teleop.sh start
# 查看服务、网络与监听状态
bash /home/lw/M20_TELEOP_SYSTEM/bin/teleop.sh status
# 采集服务单独查看；需要时显式启动
systemctl --user start m20-record.service
systemctl --user status m20-record.service --no-pager
```

停止时先在 G20 结束录制并停止遥控，再执行：

```bash
systemctl --user stop m20-record.service
bash /home/lw/M20_TELEOP_SYSTEM/bin/teleop.sh stop
```

| 内容 | 当前实体位置 |
| --- | --- |
| 控制、采集程序与模型 | `/home/lw/M20_TELEOP_SYSTEM/control/` |
| 机械臂独立工作空间 | `/home/lw/M20_TELEOP_SYSTEM/arm/RML63/` |
| 狗侧依赖及原配对文件 | `/home/lw/M20_TELEOP_SYSTEM/legacy/dog/` |
| 相机 SDK 与 Python 环境 | `/home/lw/M20_TELEOP_SYSTEM/runtime/camera/` |
| 相机安装材料 | `/home/lw/M20_TELEOP_SYSTEM/installers/camera/` |
| 当前共享控制配置 | `/home/lw/M20_TELEOP_SYSTEM/config/control.env` |
| 采集标定与 FK 配置 | `/home/lw/M20_TELEOP_SYSTEM/config/record/` |
| 用户服务与覆盖配置 | `/home/lw/M20_TELEOP_SYSTEM/services/user/` |
| 原始采集数据 | `/home/lw/M20_TELEOP_SYSTEM/data/raw/<任务UUID>/` |
| 来源、复制／迁移关系与验证记录 | `/home/lw/M20_TELEOP_SYSTEM/inventory/` |
| 系统配置私有快照 | `/home/lw/M20_TELEOP_SYSTEM/system-files.tar.gz` |
| 开发机独立备份 | `/home/jiangyi/Downloads/M20_TELEOP_BACKUP_20261127/` |

系统依赖仍使用 `/opt/ros/noetic`、系统 Python 3.8 及 `/usr` 下已安装的软件。用户工作空间的独立副本不等于操作系统镜像；开发机不能直接用 Python 3.12 运行复制来的 mini PC 环境。系统 AP 服务仍安装在 `/etc/systemd/system/`，参数仍在 `/etc/m20-ap/`，root 启动脚本仍在 `/usr/local/sbin/`；这些文件保持系统权限，另有私有快照，不能把运行中的系统文件随意搬走。

G20 继续使用 M20-AP、`192.168.11.2` 和原配对信息，连接 mini PC `192.168.11.1:5006`；采集接口仍为 `5007`。启动、恢复文件和查看状态不会自动起立、行走、开启机械臂或开合夹爪。**本节描述本次目录整理与新入口，不代表已完成新的硬件重启验证；实际验证结果以 `inventory/` 记录为准。**

下列更新记录保留用于追溯，其中旧目录、旧网卡名和旧安装命令不作为当前启动依据；日常步骤使用本节及第 1、3、4 节的新路径。

## 历史更新记录

**11 月 27 日连接恢复（本次目录整理之前）：** `/home/lw/m20_dual_preview_20261107` 在 19:34 被移入回收站，导致控制与采集服务报 `200/CHDIR`，TCP 5006/5007 均未监听。当时已从回收站还原，核心程序哈希与 11 月 25 日修复版一致。此故障是本次归拢到专用目录的原因；今后应保护上表中的专用实体目录。

本次实际机械臂网口为 `enx6c1ff7d4558c`，连接名 `RML63-Direct`；已将 `~/.config/m20-ap-control.env` 中的 `M20_ARM_IFACE` 修正为此接口。`192.168.1.18` 的专用有线路由及源地址 `192.168.1.10` 已核对，以下 11 月 25 日记载的网口名称属于当日接线。本次配置修改前备份位于 `/home/lw/m20-connection-recovery-20261127-8v3k7xc_/`。已验证控制/采集服务运行、两个端口监听、G20 TCP 会话及机械臂六关节零错误反馈；未自动开启遥控，也未进行新的整机重启验证。

**11 月 25 日换臂后的启动方式。** 现机控制器自报 `RML63III-6FB`、固件 `V1.7.5`。机械臂地址仍为 `192.168.1.18`，通过拓展坞有线口 `enxec1ac31807c0` 连接。NetworkManager 连接名为 `RML63-Direct-1807c0`，`ip route get 192.168.1.18` 应显示该网口及源地址 `192.168.1.10`。此前配置里的 `enx6c1ff7d4558c` 属于另一块网卡。

**新臂控制配置（2026-11-25）：** `m20-dual-live` 的 `80-rml63iii-flange.conf` 选择新臂实控，优先于此前的 `70-new-arm-feedback.conf` 反馈模式；启动后只进入待命，仍由 G20 选择模式、确认并开启。模型目录为 `/home/lw/m20_dual_preview_20261107/models/rml63iii_6fb_flange`，通过 `~/.config/m20-ap-control.env` 的 `M20_ARM_MODEL_PROFILE` 选择。官方 III-6FB 模型与当前控制器法兰反馈已完成无动作核对；旧臂拟合角度偏移、旧 EG2 夹爪和腕部相机模型不再用于新臂。

本次以 **法兰中心** 作为遥控参考点（控制器 `Arm_Tip` 零变换），平移沿机械臂基坐标系，旋转绕法兰，**不是新夹爪抓取中心**。组合键与摇杆分配不变。保留当前 device 档：平移指令上限 0.25 m/s、旋转 0.6 rad/s、关节目标 1 rad/s；实际速度仍取决于姿态和可行逆解。新臂首次实测请小幅推杆核对方向及回中停止，不自动执行示例、归位或调零。

**夹爪恢复（2026-11-25）：** 铭牌确认新夹爪仍为因时 **EG2-4C2 / 24V / RS485**。新 profile 已明确选择睿尔曼原生夹爪接口，`80-rml63iii-flange.conf` 的启动命令不再带 `--gripper-disabled`。在 ARM 模式、摇杆回中并完成停稳确认后，可使用打开／闭合按钮；若夹爪反馈为初始全零状态，先显示“初始化并打开夹爪（空载）”，点击并确认后才发送一次约 50 mm 的打开目标。然后等待“夹爪已打开”，再测试闭合。打开目标仍为协议位置 714，闭合仍为单次力控抓取（speed=100、force=200，均为协议量），不自动初始化、反复重发或切换末端供电／Modbus 模式。

新夹爪的型号已知，但安装变换仍未测量。当前碰撞模型覆盖官方机械臂本体，**不覆盖新夹爪开合范围、狗背安装和周围环境**。开合前只做臂本体当前位置、停止应答和反馈检查，日志明确标记 `arm_only`；操作员负责确认手指活动空间。没有套用旧夹爪的安装坐标，也不把旧 CAD 的开度上限当作新装配的硬件限位。后续测量安装变换后再补齐夹爪碰撞包络和抓取中心 TCP。启动和重连会只读核对臂型号、工具／工作坐标、关节限位及 FK，发现不符会给出原因，不改写控制器参数。

若初始化后仍显示夹爪离线、控制器拒绝或结果未知，先查看服务日志和末端接线／通信配置；不要反复点初始化。服务断开不会自动松爪，已接收的有限开合动作可能继续完成。

本次现场验收已完成：操作员确认打开、闭合正常；日志中两次动作均为 `SUCCEEDED`，打开实际位置 712、空载闭合位置 1（均为协议量 0…1000），故障码均为 0。配置已保存在开机服务中，重启后不会自动开合；若再次显示待初始化，按上面的空载流程操作。此次更新前备份为 `/home/lw/m20-before-eg2-5PKYuW9T/`，开发机副本为 `validation/20261125/gripper-restore/minipc-before-eg2.tar.gz`。

腕部相机已移除。遥控可以独立使用；正式双相机录制暂未就绪。需要看狗头录像时选择“单相机调试 → 狗头”，默认不进入训练集。新数据使用新 profile 的模型／FK 快照，旧任务的标定文件保留。夹爪上线后会记录实际开度、状态和原始力反馈；腕部相机缺失且工具安装未标定，不能将当前调试录像视作完整的双相机抓取训练数据。

当前手动启动入口（已改为专用目录）：

```bash
bash /home/lw/M20_TELEOP_SYSTEM/bin/teleop.sh start
systemctl --user status m20-dual-live --no-pager
journalctl --user -u m20-dual-live -b -n 60 --no-pager
```

正常日志包含 `arm_model_verified`（`RML63III-6FB`、`control_point=flange`）与 `arm_speed_verified`。修改了共享模型配置后需重启服务才生效；不要直接手工调用旧 `--arm-live` 命令绕开启动配置。恢复只读反馈模式：现场停稳后执行 `systemctl --user stop m20-dual-live`，将 `80-rml63iii-flange.conf` 移出 `~/.config/systemd/user/m20-dual-live.service.d/`，再 `systemctl --user daemon-reload` 和 `systemctl --user start m20-dual-live`；保留 `70-new-arm-feedback.conf` 即可关闭两侧输出。

本次替换前的网络／反馈模式备份在 `/home/lw/m20-before-arm-replacement-b1euep8e/`；新臂部署前的程序与标定另存于 `/home/lw/m20-before-iii6fb-GjNmevz7/`。下文旧夹爪和双相机步骤只适用于旧硬件，当前以本节说明为准。

**2026-11-19 开机时机械臂未就绪的恢复：** 本次热点和有线路由均正常，但开机时 RML63 的 `192.168.1.18:8080` 拒绝了首次速度查询连接，旧程序因此退出，导致 G20 连接 TCP 5006 被拒绝。现在首次连接遇到暂时拒绝、超时或网络不可达时，控制服务会保持在线，显示机械臂通信未就绪，并自动重试；机械臂恢复后仍需现场确认并手动开启，不恢复旧动作。实际速度配置不符、协议数据错误、本地绑定或程序配置错误仍会报错，不能靠反复重启绕过。此项只修复机械臂控制端口就绪较晚的情况；网卡/路由启动检查失败仍需按下文恢复。

**2026-11-17 速度与断连恢复更新：** 实操记录显示低跟随目标频繁贴住原 `0.075 rad` 超前窗口，导致缩步。device 档现将窗口调为 `0.12 rad`、跟随偏离阈值调为 `0.16 rad`，末端速度配置仍为 `0.25 m/s`、`0.6 rad/s`，关节目标速度仍为 `1 rad/s`，有效最小步长仍为 20 ms × 1/16。历史 12 个姿态的只读模型回放均通过，并可生成更大步长；实际提速幅度待现场复测，不等同于已达到示教器速度。高跟随模式要求不超过 10 ms 的稳定透传周期，当前发送周期未满足，因此没有直接切换 follow 模式。

**暂停与断开现在分别处理：** ARM 按住 L1 时的短时输入延迟不会再被当成错误组合键；151～200 ms 的 SDK 采样和纯摇杆 TCP 积压进入零输出暂停，等待新鲜输入、停止应答和真实回中后继续。device 档目标跟随 1 秒未推进也改为当前方向暂停，回中并等待停止应答后可重试，不再仅因此锁住全部按钮。持续输入缺失、设备报错、真正连接断开仍停止动作。已有实操内核日志确认机械臂 USB 网口在 20:27～20:31 发生 4 次 Link down/up，不能仅靠放宽软件阈值消除；请检查拓展坞、网线接头和供电连接。服务现在会在命令连接断开后自动尝试重建，失败按 3/6/12/24/30 秒间隔退避；恢复只进行停止握手和只读查询，不重放旧运动。停止握手超时也会重建连接，成功后仍需现场确认和手动开启。G20 无需因这次后端更新重新安装 App。

**实操排查更新：** 操作日志出现机器狗心跳许可过期及机械臂方向规划被拒绝；热点关联与 TCP 会话仍保持，不能把这些停止都当作 Wi-Fi 掉线。已将状态/许可票据回传周期由 100 ms 改为 50 ms、空闲接收等待改为 10 ms，减少额外等待，失联停止时限保持不变。机械臂保留限位附近毫度取整越界误拒绝的修复；按用户要求，最小步长比例已恢复原来的 `0.0625`（1/16），移除了本次新增的 1/32、1/64、1/128 三档。实际关节限位、最高速度及碰撞检查不变；没有可行步长时仍会要求回中换方向。此前“69/80 样本可行”的回放结果属于包含额外小步档位的版本，不代表当前恢复版本。原文件备份在 mini PC `/home/lw/m20_ap_latency_fix_20261112/before/`。

**热点和双设备控制服务已配置开机自启，服务仅进入待命。已核对本次新开机的自动启动日志：首次因 NetworkManager 尚未就绪失败，10 秒后自动重试成功；无 MCC 环境冷启动仍待验证。** G20 连接热点、打开自研 App 后，仍需选择 DOG／ARM、现场确认并手动开启；不会自动起立、行走、清错、使能关节或恢复上次运动。

本文命令默认在 **mini PC 的 `lw` 用户终端**执行，也可以 SSH 登录后执行。不要使用 `sudo systemctl --user`。

**狗侧短暂输入延迟处理（2026-11-17 修订）：** 双设备服务的连续遥控遇到短暂输入许可过期时，立即保持零输出并提示“通信恢复后请回中，再推杆”。通信恢复、狗侧反馈正常、已发送零指令且收到之后的新鲜回中采样，才允许下一次推杆；一直推住不会恢复运动。最后有效输入持续缺失达到 2 秒，或出现 STOP、模式组合键、硬件反馈故障、控制循环异常，仍退出到现场确认流程。2 秒是零输出状态的恢复窗口，不是延长旧推杆命令的执行时间；UDP 零指令发送成功也不代表实物已停稳。单轴试验和旧单狗服务维持原行为。

机械臂 `1/16` 是规划的最小回退比例：先尝试完整目标增量，受关节速度、限位、碰撞等条件限制时再缩小，最小到 `1/16`。提高这个最低比例不等于提高速度，反而可能让本可小步通过的方向无法规划；当前仍保持原 `1/16`，没有再次降低。

**2026-11-17 开机连接修复：** 当前机械臂 USB 网卡识别为 `enx6c1ff7d4558c`，原来的 `enxec1ac31435e4` 已不存在。原启动检查因此失败，导致热点存在但 TCP 5006 没有监听。已建立 NetworkManager 持久连接 `RML63-Direct`：地址 `192.168.1.10/24`，机械臂专用路由 `192.168.1.18/32`，不开默认网关、开机自动连接。启动脚本读取 `/home/lw/.config/m20-ap-control.env` 的 `M20_ARM_IFACE=enx6c1ff7d4558c`，手工启动与开机启动使用同一配置。更换拓展坞/网卡后，应同步修改网卡连接和这个接口配置；不可直接放行经 MCC Wi-Fi 的机械臂路由。保留该文件其他设置，尤其不要在切换速度档时覆盖整个文件。本次已验证服务恢复；未进行再次整机重启验证。

App 顶部“有效回包”表示 **遥控器本机 RCSDK 通道采样正常**，不表示连上 mini PC，也不表示 UDP 测试有网络回包。实机连接应以 TCP 5006 的设备状态为准。若出现 `ECONNREFUSED`，先检查 `ss -ltn 'sport = :5006'` 及 `journalctl --user -u m20-dual-live -b -n 50 --no-pager`；服务启动检查失败后，需要先修复网络再执行 `bash /home/lw/M20_TELEOP_SYSTEM/bin/teleop.sh start`。

**起立后全灰修复（2026-11-17 晚）：** 原程序把一次反馈超时和所有 AOS 告警都直接变成不可恢复的 `UNKNOWN`。本次实机出现 `33794（0x8402，雷达数据采集丢失数据源）`；官方 SDK 将其定义为次要告警。按现场使用要求，仅这条告警在常规手动模式 `ControlUsageMode=0` 中改为显示提示，不阻断狗起趴/行走或臂控制；其他故障、未知代码、模式不符仍按原规则处理。告警没有被清除，不能据此认为雷达或自主导航可用。

起趴发送前检查和完成观察均不再使用速度估计的静止阈值；速度只保留显示/记录及数值有效性检查。现场停稳由操作员确认，程序仍核对新鲜反馈、实际故障、ACK、目标状态、高度/倾角及连续姿态反馈。短暂反馈过期先继续观察，不重发动作；持续 2 秒反馈过期或 20 秒完成判定超时后，反馈恢复且目标姿态吻合时提供“现场已确认停稳”。正常完成起趴后也保留这个确认入口，避免速度估计偏差阻止下一次操作。确认后 15 秒内可单独开启连续遥控或趴下，偏杆/断联取消确认；不会自动行走。真实故障、连接/发送结果不明和不符合目标姿态的情况仍需排查。日志及状态新增当时的具体阻止原因、反馈年龄和 ACK，避免只留下泛化的“结果未知”。新会话先用 L1+R1 选择 DOG；已经站立时不要重复请求起立。

## 1. 每次开机最短流程

1. 按正常流程给机器狗、mini PC、机械臂供电，保留两个设备的网线；无需接回发生驱动阻塞的 USB 无线网卡。
2. 等待 mini PC 启动，G20 连接 **M20-AP**。若重启期间 G20 自动切回 MCC-5G，需在 Wi-Fi 设置中点 M20-AP 重新连接；mini PC 热点自启不等于 Android 会主动离开当前网络。不需要互联网、MCC-5G 或 WireGuard。
3. G20 热点固定地址设为 `192.168.11.2`；App 目标 IP 填 `192.168.11.1`，点击开始读取和“连接实机姿态服务（TCP 5006）”。
4. 等待反馈正常，回中、按组合键选择对象，现场确认后手动开启。完整操作见第 5 节。

服务已配置自启。如果要手动启动或核查，在 mini PC 执行：

```bash
bash /home/lw/M20_TELEOP_SYSTEM/bin/teleop.sh start
bash /home/lw/M20_TELEOP_SYSTEM/bin/teleop.sh status
```

`start` 会先启动/检查热点和路由，再启动双设备服务；已经运行时不重复创建进程。只启动热点用：

```bash
sudo systemctl start m20-ap.service
```

网络正常不代表硬件已就绪。机械臂故障、未供电、反馈断开等仍可能阻止模式确认或动作。不要同时运行旧单狗、仅臂、Z1、`rm_driver` 或其他控制实例。

## 遥操作数据采集与 VLA 导出

1. 在 G20 连接 M20-AP，打开自研 App，在遥控主界面点 **开始读取** 并连接实机控制服务，再点 **数据采集**。
2. 输入或选择任务描述。手动输入后，点屏幕键盘上的 **完成** 收起键盘。检查狗头、腕部和深度帧率，等状态显示 **可以开始采集**，再点页面里的 **开始采集**。看到 **录制中**、任务名和已录秒数，即表示 mini PC 正在保存这条任务。
3. 点采集面板底部的 **返回遥控**，当前录制会继续。保持自研 App 在前台，按原流程移动机器狗、切换到机械臂并抓取，这些操作归入同一条任务。
4. 完成任务后，再点 **数据采集**，选择 **成功**、**失败** 或 **废弃**，在弹窗点 **结束并保存**。页面显示 **本条结果已保存** 即可开始下一条。三种标记都保留原文件。

如果按 G20 系统主页键或切换到其他 App，遥控程序进入后台后会停止读取摇杆，mini PC 可能因 G20 输入中断而提前结束当前录制。回到自研 App 后，点 **开始读取** 并重新连接实机服务，再打开 **数据采集** 查看当前任务或“上一条”的结果。如果显示 **中断**，可重新开始一条任务。单相机排查时可勾选 **单相机调试**，选择狗头或腕部；这类任务只用于调试与回看。

**2026-11-25 采集按钮状态修正：** 调试模式按所选相机的就绪状态启用“开始采集”。选择“狗头相机”只检查狗头；选择“腕部相机与深度”需要腕部 RGB 与深度都就绪。缺流、相机参数未就绪或磁盘空间不足时，按钮禁用并显示原因。勾选调试不会直接点亮按钮。切换选项会立即刷新显示；服务端在实际开始时仍重新检查，防止相机刚刚断开。未勾选调试时仍执行原有正式双相机要求。

**日常启动**　采集程序安装完成后作为 lw 用户服务开机待命。控制使用 TCP 5006，独立采集服务使用 TCP 5007，均通过 mini PC 热点工作。G20 的 USB 线仅用于装包和开发调试，外场遥控与录制走 M20-AP。需要手动检查时，在 mini PC 的 lw 终端执行：

```bash
bash /home/lw/M20_TELEOP_SYSTEM/bin/teleop.sh start
systemctl --user start m20-record
systemctl --user status m20-record --no-pager
journalctl --user -u m20-record -b -n 60 --no-pager
df -h /home/lw/M20_TELEOP_SYSTEM/data/raw
```

使用 `systemctl --user stop m20-record` 只停止采集服务。先在 App 结束正在录制的任务。采集进程意外退出时，下次启动会将未结束任务标为 incomplete，可保留已落盘数据。当前原始数据目录是 `/home/lw/M20_TELEOP_SYSTEM/data/raw/<任务UUID>/`。在 mini PC 上用 `du -sh /home/lw/M20_TELEOP_SYSTEM/data/raw` 查看占用。正式录制需要狗头 RGB、腕部 RGB/深度、G20 输入和必要的真实反馈，磁盘至少剩余 10 GiB。夹爪在运动期间暂缓查询，导出时按反馈年龄标注。状态页会显示正在等待哪个来源。相机和数据流持续中断 2 秒或事件传输丢失时保存异常记录。

**图像与标定**　狗头视频由狗侧有线网接入；L515 用 USB 3 数据线接 mini PC。G20 的预览为低频缩略图，原始 JPEG 和无损深度 PNG 直接写 mini PC。用 `lsusb -t` 检查 L515 链路是否为 5000M。每条正式数据附带相机参数、模型文件和 FK 快照。更换机械臂、重新调零或更新模型后，先按控制手册核对当前模型，再同步更新专用目录 `config/record/` 的采集标定与 FK 配置；不要直接运行使用旧路径的安装脚本覆盖现有环境。若更换腕部相机，通过 `systemctl --user edit m20-record` 设置 `[Service]` 下的 `Environment=M20_WRIST_SERIAL=新序列号`，随后重启采集服务并将该覆盖配置纳入专用目录备份。未标定的相机安装外参会记录为未知。

本机 10 分钟试录中，狗头 800×600 平均 13.75 fps，L515 的 960×540 彩色图和 640×480 深度各约 30 fps。深度 PNG 为 16 位原值，将本台设备的有效原值乘以标定中的 `depth_scale_m`（本次约 0.00025）可得到米。预览按原始安装方向显示。现存狗头标定对应 1280×720，当前 800×600 视频的内参及其到机身的外参均记为未知。

**备份与离线处理**　在开发机执行，以下命令采用维护网络。无互联网时，开发机也可接入 M20-AP 并将 SSH 地址改为 `lw@192.168.11.1`。先结束需要备份的任务，再同步整个原始目录（包括图像、索引、元数据与标定）。再次同步可续传。

```bash
cd ~/Downloads/M20RemoteProbe
# 在有 Python 3.12 和 venv 的开发机上首次安装，已有 .venv-export 可跳过
bash deploy/recording/setup-export.sh
datasets="$HOME/Downloads/m20_datasets"
mkdir -p "$datasets/raw"
rsync -a --partial --info=progress2 lw@10.253.0.82:/home/lw/M20_TELEOP_SYSTEM/data/raw/ "$datasets/raw/"
# 将这个变量替换为要回看的任务目录名
episode=任务UUID
.venv-export/bin/python tools/m20_dataset.py quality "$datasets/raw/$episode"
.venv-export/bin/python tools/m20_dataset.py replay "$datasets/raw/$episode" "$datasets/raw/$episode/replay.html"
.venv-export/bin/python tools/m20_dataset.py export "$datasets/raw" "$datasets/lerobot-set-001"
.venv-export/bin/python tools/m20_dataset.py verify "$datasets/lerobot-set-001"
```

回看文件用浏览器打开。默认导出 20 Hz，选择人工标记成功、质量通过的正式任务，按停止、模式变化和重连等边界分段。动作依次为三维模式、机器狗的三轴归一化指令、机械臂基坐标系下的六维 TCP 目标增量（米、弧度）以及夹爪事件。夹爪打开为 +1，闭合为 −1，无事件为 0。状态与动作同时保留有效性标记。视频呈现时间与设备反馈采用主机软件时钟关联。两台相机的采集时刻精度应以实际质量报告和画面回看为准。

训练帧中的 `rgb_age_ms` 依次给出狗头和腕部的图像年龄，同一张图可出现在相邻训练帧。任一路最新图像距采样点超过 100 ms 时，该窗口跳过并断开训练分段。上述试录中 12,006 个窗口有 2,842 个遇到狗头图像过期，原始图像仍完整保留。`feedback_age_ms` 依次对应机器狗运动、基础状态、机械臂与夹爪，缺测为 −1。质量文件 `quality.json` 的 `dispatch_cadence` 提供本次开机的待命与录制期间实际运动指令发送间隔分位数；缺少对应动作时基线为 null。

**恢复安装**　当前采用专用目录完整备份恢复，详细步骤见开发机 `/home/jiangyi/Downloads/M20_TELEOP_BACKUP_20261127/RESTORE.md`。先校验 `SHA256SUMS`，将 `minipc-system.tar.gz` 解包到未被占用的 `/home/lw/M20_TELEOP_SYSTEM/`，再按 `inventory/` 恢复用户服务入口及必要的系统配置。相机环境位于 `runtime/camera/`，安装材料位于 `installers/camera/`，无需借用他人的机械臂目录。

旧版 `install-recording.sh`、相机安装脚本和历史部署包可能仍写入旧绝对路径，不能直接用于当前目录恢复。恢复时保留原配对信息及当前网卡设置；`system-files.tar.gz` 含系统配置和秘密信息，按恢复说明核对路径、所有者及权限后单独处理。日常开机不需要重新安装 App 或相机依赖。服务监听只证明程序已启动；相机帧率和录制就绪状态以 G20 数据采集面板为准。

## 2. 固定网络与 G20 设置

```text
G20 192.168.11.2 ── Wi-Fi M20-AP ── mini PC 192.168.11.1
                                      ├─ enp2s0 ── M20 AOS
                                      └─ USB Ethernet ── RML63
mini PC 内置 wlo1 ── MCC-5G（可选，只供互联网/远程维护）
```

| 设备 / 接口 | 地址 | 用途 |
| --- | --- | --- |
| mini PC 内置 AP `m20ap0` | `192.168.11.1/24` | SSID `M20-AP`；由 hostapd 管理，NetworkManager 不托管此接口 |
| G20 在 M20-AP 上 | `192.168.11.2/24` | 静态 IP，控制服务只接受这个客户端地址及原配对令牌 |
| mini PC 狗侧 `enp2s0` | `10.21.31.100/24` | 连接狗侧交换机 |
| M20 AOS | `10.21.31.103` | 机器狗控制主机 |
| mini PC USB 网卡 `enx6c1ff7d4558c` | `192.168.1.10/24` | 直连机械臂 |
| RML63 | `192.168.1.18` | 机械臂控制器 |
| mini PC 内置 Wi-Fi `wlo1` | MCC-5G 下当前 `192.168.1.115` | 可选维护；可能随 DHCP 改变 |
| mini PC WireGuard | `10.253.0.82` | 可选远程维护，依赖隧道网络 |

**G20：设置 → Wi-Fi → M20-AP → 高级选项 → IP 设置 → 静态**，填写：

| 字段 | 填写值 |
| --- | --- |
| IP 地址 | `192.168.11.2` |
| 网关 | `192.168.11.1` |
| 网络前缀长度 | `24` |
| DNS 1 | `192.168.11.1` |
| DNS 2 | 留空 |
| 代理 | 无 |

输入原热点密码并保存。若提示“无法访问互联网”，选择保持连接；控制 App 用的是本地 IP，不需要外网。本方案提供本地控制网络，没有配置 G20 经 MCC-5G 上网的 NAT。密码不写入代码或备份说明；原密码仍保存在已禁用自动连接的 `M20-Hotspot` 配置中，确需查看时，在 mini PC 本地运行 `sudo nmcli --show-secrets connection show M20-Hotspot`，不要公开其输出。运行中的 hostapd 使用 `/etc/m20-ap/hostapd.conf` 内的派生密钥，该文件也属于秘密配置。

热点 DHCP 池当前为 `.10`～`.254`，G20 固定 `.2` 在池外。不要给第二台设备也配置 `.2`。App 配对令牌保持原值，不必重装 App。

当前 M20-AP 使用 **2.4 GHz、信道 6、20 MHz**。内置网卡驱动报告支持一个 managed 接口与一个 AP 接口、最多两个信道；已实测 `wlo1` 连接 MCC-5G（5 GHz 信道 149）时，`m20ap0` 同时发射热点并与 G20 通信。单网卡共享无线资源，不能承诺延迟完全不受 MCC 流量影响。SSID、密码、G20 静态 IP 和 App 地址保持原值。

热点启动脚本不依赖 MCC、互联网或 WireGuard，也不会切换 `wlo1` 连接；无 MCC 环境的冷启动仍需现场验证。不要使用普通“开启 Wi-Fi 热点”按钮或旧 `G20-Test / G20-MiniPC` 配置，它们可能直接占用 `wlo1`、断开 MCC。不要启动旧 `m20-ap-watch.sh` 或 `m20-hotspot-watch.sh`。旧 USB RTL8851BU 在扫描/AP 切换中出现内核阻塞，已退出本方案。

网络核查命令：

```bash
ip -br addr
nmcli -f NAME,TYPE,DEVICE connection show --active
ip route get 192.168.11.2
ip route get 10.21.31.103
ip route get 192.168.1.18
```

预期分别为 AP `src 192.168.11.1`、狗侧 `enp2s0 src 10.21.31.100`、臂侧 `enx6c1ff7d4558c src 192.168.1.10`。

机械臂 `.18/32` 专用路由仍需保留，避免内置 MCC-5G 的同网段路由抢走机械臂流量。当前连接配置名为 `RML63-Direct`，保存 `.10/24`、`.18/32` 主机路由、自动连接和禁止默认路由。更换拓展坞后需按实际网卡重新核对；启动脚本会拒绝与当前接线不符的路由。

## 3. 自启配置、手动启动与维护

### 3.1 已安装的持久化配置

| 项目 | 路径 / 状态 |
| --- | --- |
| 用户服务实体 | `/home/lw/M20_TELEOP_SYSTEM/services/user/`；systemd 仍从 `/home/lw/.config/systemd/user/` 读取安装入口 |
| 系统热点服务 | `/etc/systemd/system/m20-ap.service`，已 enable；无人登录也能配置网络 |
| 热点启动脚本 | `/usr/local/sbin/m20-internal-ap.sh`（root 所有），创建 `m20ap0` 并运行 hostapd、dnsmasq |
| 热点参数与密钥 | `/etc/m20-ap/hostapd.conf`、`/etc/m20-ap/dnsmasq.conf`（root 所有） |
| 用户热点就绪依赖 | `/home/lw/.config/systemd/user/m20-hotspot.service`；等待热点地址后才完成启动 |
| 就绪检查脚本 | 专用目录内的安装副本，具体 `ExecStart` 以 `systemctl --user cat m20-hotspot` 为准 |
| 网卡分工配置 | `/etc/NetworkManager/conf.d/91-m20-internal-ap.conf`；仅 `m20ap0` 不托管，`wlo1` 仍由 NetworkManager 管理 |
| 主程序目录 | `/home/lw/M20_TELEOP_SYSTEM/control/` |
| 一键管理脚本 | `/home/lw/M20_TELEOP_SYSTEM/bin/teleop.sh` |
| 当前控制配置 | `/home/lw/M20_TELEOP_SYSTEM/config/control.env` |
| 配对文件 | `/home/lw/M20_TELEOP_SYSTEM/legacy/dog/posture.token`，保持私有权限 |
| ROS / 独立机械臂工作空间 | `/opt/ros/noetic` / `/home/lw/M20_TELEOP_SYSTEM/arm/RML63/` |
| 用户后台服务 | `loginctl show-user lw -p Linger` 应为 `Linger=yes` |

**已替换旧的临时 `systemd-run` 服务。重启后定义仍存在，不再复制旧的 MCC-5G 启动长命令。**

系统服务 `m20-ap` 在 hostapd 确认 AP 已启用、dnsmasq 已启动后才报告 ready；热点守护进程异常退出时有限重试（5 分钟内最多 3 次启动）。用户服务 `m20-hotspot` 只检查就绪，控制服务排在热点之后启动并核对三条路由。不依赖互联网或 VPN。`Linger=yes` 允许用户服务在无人登录时启动。控制进程 `Restart=no`，运行时异常退出不自动重启并掩盖故障，先查看原因再手动启动。

`m20-hotspot` 显示 activating 表示等待热点就绪；先查看 `journalctl -u m20-ap`。热点就绪后如果有线路由或程序依赖仍缺失，控制启动会报错。恢复接线后执行 `bash /home/lw/M20_TELEOP_SYSTEM/bin/teleop.sh start` 重试。网络检查通过后，机械臂 TCP 端口暂时未就绪会由后端等待和重连，不再仅因此退出整个服务。设备刚上电尚未返回反馈时，等待其就绪，不能只看 systemd 的 active 状态。

### 3.2 常用命令

```bash
sudo systemctl start m20-ap.service                        # 只启动热点
bash /home/lw/M20_TELEOP_SYSTEM/bin/teleop.sh start          # 启动相关服务
bash /home/lw/M20_TELEOP_SYSTEM/bin/teleop.sh status         # 查看运行状态
bash /home/lw/M20_TELEOP_SYSTEM/bin/teleop.sh stop           # 停止遥控相关服务
```

也可以直接用 systemd：

```bash
sudo systemctl start m20-ap.service
systemctl --user start --no-block m20-hotspot.service
systemctl --user start m20-dual-live.service
systemctl --user status m20-dual-live.service --no-pager -l
journalctl --user -u m20-dual-live.service -f
```

`Ctrl+C` 退出日志查看不会停止服务。正常停止后，不需要 `reset-failed` 即可重新 start；如遇启动限流，查明原因后再执行 `systemctl --user reset-failed m20-dual-live.service`。

如需取消控制服务下次开机自启：

```bash
systemctl --user disable m20-dual-live.service
```

这不会停止当前进程。现场停稳并结束录制后再执行 `bash /home/lw/M20_TELEOP_SYSTEM/bin/teleop.sh stop`。恢复自启：

```bash
systemctl --user enable m20-hotspot.service m20-dual-live.service
```

### 3.3 可选远程维护

本地遥控不需要开发机。开发机若也连接 M20-AP、使用 DHCP 获取自己的独立地址，可 `ssh lw@192.168.11.1`。这不代表给第二个 App 开放遥控权限。

如果内置 `wlo1` 已连接 MCC-5G 且有互联网，可以在 mini PC 执行：

```bash
nmcli connection up robot-dog-01
```

开发机再 `ssh lw@10.253.0.82`。没有互联网时 WireGuard 远程维护可能不可用，G20 本地遥控不受影响。不要为恢复 SSH 切断正在用于遥控的 AP。

## 4. 确认启动成功与恢复安装

### 4.1 状态检查

```bash
systemctl is-enabled m20-ap.service
systemctl status m20-ap.service --no-pager -l
systemctl --user is-enabled m20-hotspot.service m20-dual-live.service
loginctl show-user lw -p Linger
systemctl --user status m20-dual-live.service --no-pager -l
ss -ltnp 'sport = :5006'
journalctl --user -u m20-dual-live.service -n 40 --no-pager
```

预期系统热点与两个用户服务均 `enabled`、热点为 `active (running)`、就绪依赖为 `active (exited)`、`Linger=yes`、控制服务 `active (running)`，监听 **`192.168.11.1:5006`**。日志中有 `arm_speed_verified`，当前 device 档为 `0.25 / 0.6 / 1.0`。初始 `mode=null`、机械臂 `READY`、运动计数 0，等待 G20 选择和手动开启。

当前正常行走使用 `--allow-continuous-teleop`，没有单次一秒限制。启动仍使用已核对模型的 `--arm-model-reviewed`；再次维修、调零或更换机械臂后需重新核对模型与归位点。

### 4.2 仅在恢复文件后重新安装服务

日常开机不用重新安装。本次完整备份在开发机 `/home/jiangyi/Downloads/M20_TELEOP_BACKUP_20261127/`，先阅读其中的 `README.md` 和 `RESTORE.md`。它包括专用目录实体树、整目录归档、开发源码和校验清单，不是操作系统镜像。

恢复顺序如下：

1. 校验 `SHA256SUMS`，保留已有文件；目标目录已有内容时先比较并另行备份，不覆盖。
2. 将 `minipc-system.tar.gz` 解包到 `/home/lw/M20_TELEOP_SYSTEM/`。归档内部从 `./` 开始，没有额外顶级目录。
3. 参照 `inventory/path-map.json` 区分复制与迁移项。原 `/home/lw/RML63` 属于他人，不修改、不删除、不把新运行环境指回它。旧路径兼容链接不应成为启动前提。
4. 核对 Ubuntu 20.04、Python 3.8、ROS Noetic/MoveIt 及系统库。检查机械臂运行环境、相机环境、用户服务的路径都指向专用目录或系统路径。
5. 从 `services/user/` 恢复用户服务安装入口及其覆盖配置，保留配对文件。系统 AP、网络和硬件权限文件先从 `system-files.tar.gz` 解到临时审阅目录，再按原路径和正确 root 权限逐项恢复；不要直接把整个包解到 `/` 覆盖当前系统。
6. 核对实际网卡名及专用路由，在 `config/control.env` 中保留当前设置。然后重新加载服务定义并启动待命。

文件与配置核对完成后的命令：

```bash
sudo systemctl daemon-reload
systemctl --user daemon-reload
# 按恢复后的服务定义恢复开机自启
sudo systemctl enable m20-ap.service
systemctl --user enable m20-hotspot.service m20-dual-live.service m20-record.service
# 仅当 Linger 尚未开启：
sudo loginctl enable-linger lw
bash /home/lw/M20_TELEOP_SYSTEM/bin/teleop.sh start
bash /home/lw/M20_TELEOP_SYSTEM/bin/teleop.sh status
```

只运行本系统的 `m20-ap.service`，不要额外启动系统默认 `hostapd.service`、`dnsmasq.service` 或旧 USB 热点守护进程。初步恢复检查只看日志、端口与设备反馈，无需自行发送实机动作。换硬件或换网卡后仍需按实际设备核对，不可只照搬旧 IP 配置。

2026-11-12：旧 USB 方案在重启后出现内核驱动阻塞，不能视为验证通过。现已改为内置网卡 + hostapd；G20 在 `192.168.11.2` 实际连通 `192.168.11.1`，初轮 20 包零丢失，平均 RTT 约 21 ms；MCC-5G 与 SSH 同时保持连接。之后的新开机日志已确认内置热点自动重试后启动、G20 自动关联；无 MCC 环境冷启动仍未验证，实操发现的停止问题及修复见文首。不要将短时 ping 或 systemd active 等同于全部场景验证完成。

若仅更换 Wi-Fi 地址或 G20 IP，需同步修改服务参数、启动脚本路由检查和 G20 设置，不能只改 App。

## 5. G20 连接与操作

### 5.1 连接

1. G20 连接 M20-AP（静态 IP `192.168.11.2`），退出原厂控制 App 和网页示教器的控制操作。
2. 打开自研 App，点击“开始读取”，确认有效回包持续更新。
3. 目标 IP 填 `192.168.11.1`。
4. 点击“连接实机姿态服务（TCP 5006）”。
5. 摇杆回中、松开按键，等待狗和臂反馈正常。

**UDP 端口输入框只用于诊断测试，实机服务固定使用 TCP 5006。无需点击“开始 UDP 测试”，也无需启动 `udp_probe_receiver.py`。**

### 5.2 组合键切换

| 组合键 | 操作 |
| --- | --- |
| L1 + R1 | 选择机器狗 DOG |
| L2 + R2 | 选择机械臂 ARM |

全部摇杆回中，按住组合键约 1 秒（识别门槛 0.6 秒）后松开。出现“待切换”后，现场确认两个设备已停稳并点击确认按钮。切到 DOG 前还需确认机械臂已收纳到适合起趴和行走的位置。

切换只选择对象，**不会自动开启遥控**。之后单独点击对应的开启按钮。

2026-11-11 AP 联调修正：已识别的“待切换”选择可跨越最多 0.75 秒的短暂输入间断。期间停止输出、禁用过期输入的确认；恢复新鲜回中输入后可直接确认，不必重按组合键。超过此间隔、主动 STOP、断开连接、监督异常或输入积压仍取消选择。保留选择不延长任何运动指令有效期。

2026-11-10 修正：冷启动后现场趴稳的机器狗可能报告 `Sleep=1、MotionState=0`，
而非此前的趴下状态 `4`。这种情况下，服务结合新鲜的低机身高度
（0.04～0.15 m）与横滚/俯仰（各小于 0.20 rad）反馈允许显示停稳确认选项。
这是本机现场观测的兼容处理，不代表所有状态 `0` 都是趴下；仍需现场确认。
选 ARM 不需要先唤醒狗；选 DOG 后如需运动，仍须单独唤醒、起立和开启遥控。
若确认按钮仍不可用，查看界面的具体阻止原因，并检查反馈、摇杆回中及故障状态。

### 5.3 DOG 模式

1. 如提示休眠，点击“唤醒机器狗”。唤醒成功后仍保持趴下，不改变自动休眠设置。
2. 需要起立时单独点击“起立”，观察并等待站稳；如开启按钮仍不可用，点击“现场已确认停稳”，不重复请求起立。
3. 现场确认后 15 秒内点击开启连续遥控，等待界面显示开启，再推杆。
4. 结束时回中并点击停止；确认狗停稳后点击现场停稳确认。如需趴下，再单独点击“趴下”。

**方向约定。** 操作者站在机器狗后方，与狗头同朝向。预期左杆前推时狗向前，左杆右推时狗向右侧移，右杆右推时狗向右转。2026-11-27 根据操作员逐轴实测，当前配置为 `dog-rear-arm-operator-20261127`。DOG 保持此前方向；ARM 仅保留“按住 L1＋左杆前后”的俯仰方向，其余已分配方向相对上一版反转。

| 摇杆 | G20 通道 | DOG 连续遥控目标 | ARM 普通模式 | ARM 按住 L1 |
| --- | --- | --- | --- | --- |
| 左杆前后 LY | CH3 | 前后 X = +LY | X 平移 = −LY | 绕 Y 俯仰 = +LY |
| 左杆左右 LX | CH4 | 侧移 Y = −LX | Y 平移 = −LX | 绕 X 滚转 = −LX |
| 右杆前后 RY | CH2 | 空闲 | Z 平移 = −RY | 空闲 |
| 右杆左右 RX | CH1 | 偏航 = −RX | 绕 Z 偏航 = −RX | 绕 Z 偏航 = −RX |

符号以 App 显示的归一化通道值为准。通道中心为 1500，1950 对应 +1，1050 对应 −1。机器狗协议的三个正方向分别为机头前方、机身左侧和从上往下看的逆时针方向。ARM 轴顺序为 `[X,Y,Z,roll,pitch,yaw]`，当前符号为 `[-1,-1,-1,-1,+1,-1]`，以机械臂基坐标系定义。L1＋右杆前后仍未分配；夹爪开合按钮不交换。速度、死区和斜推归一化不变。

**配置生效方式。** 控制服务在启动时读取 `M20_TELEOP_MAPPING`。先将程序和映射文件部署到 mini PC 专用目录，再在 `/home/lw/M20_TELEOP_SYSTEM/config/control.env` 中设置该文件的绝对路径。当前目录结构使用下面一行。

```ini
M20_TELEOP_MAPPING=/home/lw/M20_TELEOP_SYSTEM/control/config/teleop-mapping/operator-arm-20261127.json
```

方向取反由 mini PC 执行一次。G20 App 保持现有通道设置即可，避免在两端重复取反。结束本次录制、双方停稳后，执行 `systemctl --user restart m20-dual-live.service` 读取新设置。保留该环境设置即可供下次开机使用。如需仅回退本次 ARM 方向调整，将该变量改回同目录的 `factory-rear-example.json` 并在停稳、录制结束后重启控制服务；不要删除变量，以免连 DOG 方向也退回默认值。

```bash
journalctl --user -u m20-dual-live -b --no-pager | grep 'teleop_mapping' | tail -1
```

启动事件 `teleop_mapping` 中的同名字段给出本次实际加载的映射快照，实机服务状态的顶层 `teleop_mapping` 字段也可用于核对。路径或内容无效时，用 `journalctl --user -u m20-dual-live -b -n 60 --no-pager` 查看启动错误。

**采集与方向核对。** 新版录制目录的 `events.jsonl` 在 `mode` 事件的 `data.teleop_mapping` 中记录映射名称、轴顺序、符号和配置 SHA-256，供回看时识别本条示范所用的方向。任务 `manifest.json` 同时保存开始录制时收到的新鲜映射快照；未收到有效快照时记录为 `null`（未知）。输入事件中的 `axes` 按 `[LX, LY, RX, RY]` 保存归一化摇杆值。训练动作取自 `dog_sent` 中的实发指令和 `arm_sent` 中的实发关节目标，不再对已发送动作重复取反。历史任务保留采集时的动作含义。初次验证可依次轻推左杆向前、左杆向右、右杆向右，每次回中，分别核对前进、右侧移、右转。

狗侧保留已验证的连续模式：归一化指令上限 100%、平移向量限幅、缓升 50 个百分点/秒。归一化 100% 不是物理速度保证。

### 5.4 ARM 模式

选择 ARM 并确认后，单独点击“开启机械臂连续遥控”。

关节反馈在模型边界外 1° 以内不单独触发退出；输出目标仍保留原关节范围。
当前方向无可行目标时，摇杆回中后换方向。超过 1° 容差会在开启前显示具体关节
及角度；用原厂低速关节点动移回范围并停止网页控制后，再开启自研遥控，不要通过调零消除提示。

| 输入 | ARM 作用 |
| --- | --- |
| 左杆前后 | 末端 X 平移 |
| 左杆左右 | 末端 Y 平移 |
| 右杆前后 | 末端 Z 平移 |
| 右杆左右 | 末端偏航旋转 |
| 按住 L1 + 左杆前后 | 末端俯仰旋转 |
| 按住 L1 + 左杆左右 | 末端滚转旋转 |
| 按住 L1 + 右杆左右 | 末端偏航旋转 |

方向基于机械臂基坐标系。按下或松开 L1 改变映射后，先将两杆回中再操作。小杆量按比例控制，松杆停止；点击停止后需要现场确认，再单独开启。

当前没有自动收纳/归位动作；切回 DOG 前人工确认机械臂位置合适。

### 5.5 夹爪开合

使用新版 G20 App，按 `L2+R2` 选择 ARM 并完成模式确认。夹爪控制已集成在同一个
`m20-dual-live` 服务中，启动命令不变，不需另开原厂驱动或旧 `RML63/start.sh`。

- **首次显示“初始化并打开夹爪（空载）”**：仅在末端24V且夹爪返回完整初始全零状态时提供。
  确认空载、开合区域无遮挡后点击并确认弹窗；会真实打开到约50毫米，等在线和到位反馈。
  初始化失败不会自动重复，也不会自动更改供电、清错或使能。
- **打开夹爪**：摇杆回中，确认夹持物已放稳或得到承托，再点击并确认打开。
- **闭合夹爪（单次力控）**：摇杆回中后点击一次。当前协议速度100、力控阈值200；这些是协议数值，
  不等于100毫米/秒或200牛。界面分别显示排队、执行中、反馈完成及未知结果。
- 开合期间暂停臂的平移/旋转，并等待夹爪完成后再允许模式切换；开启中的ARM遥控保持开启，
  结束后回中再推杆。也可在ARM待命状态直接操作夹爪，无需先开启连续遥控。

STOP、退出或断线取消尚未发送的夹爪请求；**已经发出的单次开合可能继续到位/力控停止**，
不承诺由机械臂STOP撤销，也不自动松开夹持物或重发。实际状态以反馈和现场观察为准。
开爪指令为位置714（沿用现有50毫米标定），闭合为 `set_gripper_pick`，不用持续补夹模式。
碰撞查询加入现有 CAD 全行程的保守包络，发开合前再做当前姿态的开合范围检查。
该 CAD 主动关节范围为0～0.82rad，对应模型开口约66.217毫米；旧工程的协议换算使用70毫米，
两者不能视为同一个实测范围。当前打开目标仍为714（按旧换算约50毫米）。
若反馈开度超过模型可覆盖范围，暂停臂移动及夹爪命令，先用原厂控制界面恢复到模型范围内。

若“离线/未使能”且没有初始化选项，检查原厂网页的夹爪状态和末端接线；若预检不通过，
查看提示，不重复连点。夹爪未就绪本身不取消现有机械臂遥控。夹爪按钮只在ARM模式显示，
当前没有占用新的物理按键组合。

## 6. 机械臂速度档与恢复低速

| 环境变量值 | 满杆平移请求 | 满杆旋转请求 | 关节速度约束 |
| --- | --- | --- | --- |
| `device`：当前档 | 0.25 m/s | 0.6 rad/s | 当前标定模型上限 1 rad/s |
| `slow`：原验收低速档 | 0.03 m/s | 0.12 rad/s | 0.15 rad/s |

2026-11-10 加速更新：device 档使用线性摇杆响应（12%死区）、约0.25秒缓升到目标速度，半杆平移请求约0.108m/s。跟随窗口从0.025调到0.075rad（每关节约4.3°），减少低跟随模式中的等待；若停止指令未送达，尚未跟上的有限目标余量也相应增加。slow 档保留原参数。

`device` 取消首轮调试限速。末端参数来自本机控制器只读查询，启动时重新核验；不修改控制器原厂参数。实际运动可能因姿态、逆解、模型速度或反馈跟随约束而低于满杆请求。保留碰撞检查、关节位置边界、松杆停止和失联保护。

要切换档位：先停止遥控并确认实体停稳，然后在 mini PC 执行：

```bash
bash /home/lw/M20_TELEOP_SYSTEM/bin/teleop.sh stop
sed -i '/^M20_ARM_SPEED_PROFILE=/d' /home/lw/M20_TELEOP_SYSTEM/config/control.env
printf '%s\n' 'M20_ARM_SPEED_PROFILE=slow' >> /home/lw/M20_TELEOP_SYSTEM/config/control.env
bash /home/lw/M20_TELEOP_SYSTEM/bin/teleop.sh start
```

恢复 device 档，将上述文件的 `slow` 改为 `device` 后停止并重新启动服务。该配置重启后仍生效。只在终端执行 `export` 不会修改 systemd 服务。

双向切换、狗侧起趴/连续控制与机械臂控制已经完成现场验证。后续 `device` 档现场操作暴露了短暂跟随滞后被误判为规划失败的问题，现已修正，修正版的连续操作效果仍需现场验证。

本次跟随修正不改变启动命令或 App：当下一点暂时超过当前档目标超前窗口（device 为 0.075 rad，slow 为 0.025 rad）时，暂停推进目标并等待新反馈，保持 ARM 开启；反馈跟上后继续当前有效推杆输入，不积累未发送的位移。回中、STOP、切换、输入过期仍优先停止。若持续等待且 1 秒没有至少 0.0005 rad 的目标误差改善，会停止并要求现场确认；这不是“每次只能运动 1 秒”。规划线程或反馈真正超时仍停止。

后续修正覆盖了发送前复查：新反馈让待发点暂时超出窗口时，丢弃该点并重新等待/规划，不再直接弹出现场确认。device 档已发送目标与反馈暂时偏差在 0.075～0.10 rad 时只等待，不继续推进；超过 0.10 rad 按明显跟随偏离处理。slow 档仍使用 0.025/0.05 rad。这些是应用中的跟随参数，不是厂家额定角度范围。

如果推到某方向没有可行小步（例如 J3 接近关节下限），程序发送停止并提示“当前方向无可行小步：请摇杆回中后换方向”，ARM 保持开启。停止应答和新反馈确认后，将两个摇杆实际回中，再向可行方向推即可；无需点击“现场确认停稳”或重新开启。持续顶杆不会自行恢复；这项处理不允许越过关节边界或碰撞区域。STOP、模式切换以及真正故障仍走原来的确认流程。

规划现在与发送周期重叠，避免每次等完周期才计算下一点。日志每秒输出 `arm_motion_metrics`：`command_hz` 是实际发送频率，`step_scale` 是最近一次逆解缩放，`tracking_wait_count` 是累计等待次数。短暂的 `arm_tracking_wait` 本身不要求现场确认；`arm_plan_failure` 或持续跟随失败需要查看具体原因。满杆请求仍为 0.25 m/s、0.6 rad/s，不能把它们当成所有姿态下的实测速度。

2026-11-10 第二次加速与跳回修正：device 档增加中间步幅，避免稍微受限就直接减半；延迟重算按已经经过的时间积分，上限 50 ms，停止后重新从 20 ms 开始，不补积压运动。原 20 ms 下可行的小步也会保留。`integration_s` 记录该次规划使用的时间间隔，可与 `step_scale` 一起查看。

一次计算超过 60 ms 时，过期结果作废，使用新反馈重新规划，日志为 `arm_plan_expired`，不再立即要求“现场确认停稳”。如果运动期间连续超过 150 ms 没有有效输出/合法跟随等待，或输入、反馈断流，仍停止。重算不会刷新输出监视时间。启动命令和 App 均无需改变；更新服务后需重新连接、选择模式并手动开启。

## 7. 停止、重新开启和重建服务

### App 内停止与恢复

松杆输出归零并保持遥控开启；点击停止、持续输入中断或连接断开会退出遥控。现场确认停稳后点击相应确认按钮，再单独开启，不会恢复断开前的动作。

机器狗短暂输入延迟时立即发零，保留 DOG 遥控开启状态。通信恢复后，将两根摇杆回中；收到发零之后的新鲜回中输入，界面显示恢复后再推杆即可继续。2026-11-19 修正了连续发零不断推后回中判定时间的问题，避免明明已回中却一直等待。持续 2 秒没有有效输入、设备故障、STOP 或模式切换仍会停止并要求现场确认；这 2 秒不是旧运动指令的持续时间。

点击开启机器狗连续遥控后，先保持摇杆回中约 1 秒，等待显示“连续遥控已开启”再推杆。开启检查期间提前推杆会拒绝本次开启，尚未发送运动命令；App 会说明原因。正常推杆不再显示与当前操作无关的“停稳确认暂不可用”；“反馈延迟：连接保持”表示尚未确认 TCP 断开，需等待新鲜反馈。

排查狗侧意外停止时，日志中的 `dog_teleop_state` 分别记录暂停、恢复、停止阶段，包含 `stop_cause`、输入年龄、已校验的摇杆/按键和反馈年龄；`input_rejection` 记录开启检查被拒绝瞬间的输入。只在状态转换时记录，不在 UDP 输出线程中写日志。可查看：

```bash
journalctl --user -u m20-dual-live.service --since '10 minutes ago' --no-pager
```

机械臂短暂网络抖动现单独处理：原运动许可到期或收到过期票据时，立即停止输出并发送停止请求，保留 ARM 开启状态，显示“输入短暂延迟”。通信恢复、机械臂停止应答及新反馈到齐后，将两根摇杆实际回中，再推杆即可继续，不需再次点击现场停稳确认。始终顶着杆不会恢复运动，旧输入和按钮请求不会补发。

若从最后一条有效输入起持续 0.5 秒没有恢复，或出现故障、监督循环超时、主动 STOP、断开连接及模式切换，则仍退出遥控并要求确认。0.5 秒是停止状态下保留操作会话的时间，不是允许旧指令继续运动的时间；原输入/输出指令有效期没有延长。该恢复策略只作用于已开启的 ARM 模式。

狗侧现场停稳确认有效期为 15 秒，偏杆或输入中断会使其失效；超时后重新确认。该确认用于停止流程，不能绕过硬件急停、设备错误、过期反馈或结果未知的动作。

### 服务已存在 / 更换 IP / 更换速度档

先在 App 停止并确认两个设备停稳，再执行：

```bash
systemctl --user stop m20-dual-live.service
systemctl --user is-active m20-dual-live.service
ss -ltnp 'sport = :5006'
```

确认旧实例已停止且不再占用端口后，执行 `bash /home/lw/M20_TELEOP_SYSTEM/bin/teleop.sh start`。若触发启动限流，排查原因后可执行：

```bash
systemctl --user reset-failed m20-dual-live.service
```

找不到 unit 时无需 reset。若仍提示同名服务/端口/锁被占用，查看实际进程，不换名字并行启动，也不删除锁文件。

## 8. 日志与常见问题

```bash
journalctl --user -u m20-dual-live.service -n 60 --no-pager
journalctl --user -u m20-dual-live.service -f
tail -n 20 /home/lw/M20_TELEOP_SYSTEM/control/posture-audit.jsonl
```

`journalctl -f` 中按 Ctrl+C 只退出日志查看，不停止控制服务。审计文件与旧 journal 中会保留历史报错，请结合时间和 App 当前状态判断。

| 现象 | 处理方向 |
| --- | --- |
| 开机后找不到服务 | 按第 4.2 节恢复持久化 unit；不要使用旧 `systemd-run` 长命令 |
| `200/CHDIR` / 工作目录不存在 | 检查 `/home/lw/M20_TELEOP_SYSTEM/control/` 及服务的 WorkingDirectory；按完整备份恢复缺失文件，不依赖旧路径链接。仅反复重启服务无法恢复缺失文件 |
| 找不到 M20-AP | 查看 `journalctl -u m20-ap -n 40`，确认内置 `wlo1` 存在、Wi-Fi 未被禁用，再执行 `sudo systemctl start m20-ap.service`；不需要接回旧 USB 无线网卡，也不要拔机械臂 USB 网卡 |
| 已连 AP 但 App 超时 | 核对 G20 为 `.11.2`、App 目标 `.11.1`、服务监听 `.11.1:5006`，检查是否误自动连接 MCC-5G |
| `Cannot assign requested address` | 核对 AP 地址 `192.168.11.1` 和机械臂 USB 网卡 `192.168.1.10` 是否存在 |
| App 连接后立即断开 | 核对 G20 当前 IP、启动命令第二个 IP、配对文件和 App/服务版本 |
| AOS 离线 | 检查狗侧供电、网线及到 `10.21.31.103` 的有线路由 |
| 机械臂离线 / 8080 连接失败 | 检查臂供电、USB 网卡和到 `.18` 的专用路由；确认无其他控制程序占用 |
| `controller speed limits ... below selected profile` | 控制器速度配置比本档低或返回无效；检查参数来源，可按第 6 节恢复 `slow`，不修改原厂参数来绕过 |
| 模型 identity mismatch / 零位不一致 | 检查标定模型是否被修改，维修调零后重新核对；不强行跳过模型检查 |
| 按钮灰色 | 查看页面原因：未选择模式、未回中、待确认、动作执行中、输入过期或设备异常 |
| 起立按钮反复亮起、变灰 | 先保持回中查看反馈延迟。2026-11-25 已修复状态回包冗余和发送队列积压；同一内置网卡并发连接 MCC 与发射 AP 时仍测到秒级延迟，不能仅凭服务 active 判断链路正常。见下方记录 |
| 已连接，但停稳确认不可用，错误33026 | 33026（0x8102）是低电量预警；component=3表示左右电池均告警。先充电或更换电池，待告警消失且两侧电量均达到现有20%门槛，再组合键选择模式并确认；这不属于网络连接失败 |
| 找不到开启机械臂按钮 | 先完成 ARM 待切换确认；向下滚动查看当前模式按钮 |
| 切换后没有自动动起来 | 正常；必须单独开启遥控 |
| 输入中断 / 心跳过期 | 短暂延迟先零输出并等待新鲜回中输入；持续中断才退出遥控。按页面显示区分“输入暂停”和“现场确认停稳”，详见第 7 节 |
| 日志出现 `input_backlog_dropped` | 丢弃积压旧报文。`zero_output_pause:true` 表示仅暂停输出，恢复后回中再推杆；包含按钮请求或不符合可恢复条件时则停止并明确拒绝旧请求，按页面要求确认。若待切换被取消，重新按组合键选择模式 |
| `UNKNOWN` / 停止结果未知 | 起趴完成超时或报告延迟恢复后，反馈健康且目标姿态相符时使用现场确认；其他故障按具体原因处理。日志含 `posture_diagnostics` |
| 雷达提示 33794 | 常规手动模式0下仅提示，不锁手动狗/臂控制；行走仍要求基础步态4097；若仍不可操作，查看是否有其他告警、模式不符或反馈中断 |
| 机械臂满杆仍比请求速度慢 | 可能受到当前姿态的逆解缩放、关节速度、碰撞或跟随约束；看日志和现场，不删除边界检查 |
| `Address already in use` / 控制锁占用 | 找到并正常停止旧实例；不删除锁或并行启动第二份 |
| `Failed to connect to bus` | 确认直接登录为 `lw`，不要用其他用户的 sudo 环境运行用户服务 |
| SSH 不通但 G20 正常 | 检查可选维护隧道；与本地遥控服务分别排查 |

当前通信端口：G20→mini PC TCP5006；狗侧 AOS TCP30001/UDP30000；机械臂 TCP8080、反馈到 mini PC UDP8089；内部 ROS 使用回环地址端口11321，由脚本管理。

2026-11-25 状态通信修复：映射配置在每次状态回包顶层保留一份，狗侧和臂侧嵌套状态不再重复携带；采集事件仍保留映射版本。G20 按块解析 TCP 数据，保留全部完整反馈和请求结果；服务端限制发送缓存，并更新尚未开始发送的旧状态。连接期间 App 请求低延迟 Wi-Fi 模式，断开或退出 App 后释放。此修改不重复执行方向映射，不改变运动许可或补发过期动作。

当晚无动作对照中，并发连接 MCC 与运行 M20-AP 时仍出现超过 1 秒的往返延迟；临时断开 MCC、仅保留 AP 的 20 秒中，369 次状态均保持输入新鲜且回中，往返延迟最大约 114 ms。这是短时对照，不代表长时间遥控或全部无线环境已验收。MCC 恢复曾卡在扫描阶段，需要短暂重建 AP 接口；不要在遥控或录制期间自行切换网络。原持久网络配置保留，完整统计在 `validation/20261125/button-flicker/measurements.json`。

2026-11-11 更新修复了“一次收到超过 4 条合并输入就断开 G20”的处理。正常 TCP 传输也可能合并报文；新版会停止并清除积压输入，保留连接和状态反馈，同时明确拒绝未执行的请求，避免 App 一直等待结果。启动方法和 App 安装包不变。若仍全灰，请保留当时日志中的 `G20 connection error`（新版带具体 `reason`）及 `dual_state`；不要只看是否存在服务进程。

### 机械臂网线/拓展坞碰松后的恢复

若显示“机械臂 UDP 反馈过期”后又显示“机械臂命令连接断开”，先检查臂侧网线、拓展坞和供电。2026-11-11 实际出现过 USB 网卡链路断开约 3 秒后恢复；这与 G20 热点断连不同。

接好线缆、现场确认两个设备均停稳后：

1. 在自研 App 点击“断开实机连接”，再点击“重新连接实机服务”。若刚从原厂 App/后台返回，先点击顶部“开始读取”，再连接服务。
2. 新会话会让 mini PC 在后台尝试重建已断开的机械臂命令连接，并重新核验速度配置、获取停止应答及反馈。等待通信恢复后，摇杆回中，重新按组合键选择 DOG 或 ARM，再点击现场停稳确认。
3. 确认后仍需手动开启遥控。不会恢复旧摇杆目标、重发夹爪动作、自动起立或行走。机械臂停止状态未知时，狗侧也会暂时不可操作；通信与停止状态恢复后可通过上述确认解除。

若重连失败或提示发送线程退出，在 mini PC 检查后重启服务：

```bash
ip route get 192.168.1.18
ping -c 3 192.168.1.18
systemctl --user restart m20-dual-live.service
```

随后按上面的 G20 操作重新连接和选择模式。不要在持续掉线时反复开启运动；查看 `journalctl -k` 中 `enx6c1ff7d4558c` 的 Link status 记录。此修复恢复的是通信，不会清除控制器硬件故障、使能关节或修改零位。夹爪动作结果未知时需等待新鲜状态查询确认其停止。

## 9. 正常关机

1. 在 App 停止当前遥控并观察两个设备停稳。
2. 先将机械臂收纳到适合狗起趴的位置，再切到 DOG。需要趴下时单独请求，并确认动作完成。
3. G20 断开实机服务、停止读取。
4. 在 mini PC 执行：

```bash
systemctl --user stop m20-record.service
bash /home/lw/M20_TELEOP_SYSTEM/bin/teleop.sh stop
systemctl --user is-active m20-dual-live.service m20-record.service
sudo poweroff
```

等待 mini PC 完成关机，再按机器狗正常流程断电。如果 mini PC 由狗供电，不要先切断狗电源。软件停止、断开 App 或停止进程不能撤销已经下发的起趴动作；需要紧急停止时使用现场硬件急停。

下次开机从第 1 节开始，无需重新编译、安装 App 或生成配对文件。

## 10. 文件、备份与旧版归档

mini PC 上本手册：`/home/lw/M20_TELEOP_SYSTEM/control/MINIPC_STARTUP_GUIDE.md`。
开发机项目：`/home/jiangyi/Downloads/M20RemoteProbe`。

**本次专用完整备份：** `/home/jiangyi/Downloads/M20_TELEOP_BACKUP_20261127/`。`minipc/` 保存专用目录的实体副本，`minipc-system.tar.gz` 保存同一目录的完整归档，`development/` 保存本地 App/服务和 Android SDK 工程。`SHA256SUMS` 用于校验；恢复按该目录的 `RESTORE.md` 执行。系统 AP、网络及权限配置另存于专用树的 `system-files.tar.gz`，仍需匹配的系统环境。

完整备份含配对文件、热点密钥等私有配置，不要公开上传。采集数据位于新树的 `data/raw/`，后续录制后应另做增量同步；本次快照不会自动包含未来任务。路径来源及他人目录复制关系以 `inventory/path-map.json` 为准，不要因看到旧路径就清理原他人工作空间。

下面是早期归档记录，不用于恢复当前独立目录部署：

AP 部署文件在项目 `tools/start_ap_control.sh`、`tools/m20-dual-live.service`；本轮记录见 `validation/20261111/ap-deployment/`。mini PC 原热点配置备份在 `/home/lw/m20_ap_backup_20261111`。旧 MCC-5G 手册已归档为 `docs/archive/MINIPC_STARTUP_GUIDE_before_AP_20261111.md`。

此前开发机备份目录：`validation/20261107/deployment-backup/`（相对项目目录）。

| 版本 | 服务文件归档 | 对应 G20 安装包 |
| --- | --- | --- |
| 2026-11-07 设备速度档 | `minipc-dual-device-speed-20261107.tar.gz` | `M20RemoteProbe-device-speed-20261107.apk` |
| 此前现场验收的低速版 | `minipc-dual-accepted-20261107.tar.gz` | `M20RemoteProbe-dual-accepted-20261107.apk` |

同目录保存 `device-speed-SHA256SUMS` 与 `accepted-SHA256SUMS`。这些归档包含服务脚本及打包当时的文档，**不包含配对令牌、整个 ROS 系统或完整 `/home/lw/RML63` 工作空间**。本次更新的启动手册也单独保存在备份目录，归档内旧文档不会自动改变。

这些早期包不足以恢复当前系统。当前恢复应使用 11 月 27 日专用完整备份与其独立机械臂工作空间，保留系统 ROS Noetic、配对信息和网卡配置。仅恢复低速可直接使用第 6 节的 `slow` 档。

详细实现与验收记录见 [REALMAN_INTEGRATION.md](REALMAN_INTEGRATION.md)。原来混合了单狗版本的启动手册已保存为 [历史归档](docs/archive/MINIPC_STARTUP_GUIDE_before_20261107_rewrite.md)，仅用于追溯，不再作为当前启动步骤。
