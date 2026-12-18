M20 原始异步采集恢复说明（2026-12-08）

当前行为
各路图像、腕部深度、机器人状态和控制事件按各自频率独立记录到 data/raw/<录制ID>/。
不强求帧数一致，不在录制结束后自动运行时间对齐或生成 sync_v3 训练索引。
m20-sync-v3.service、它的开机启动链接、worker 和 baseline 已从运行位置移除。
同步专用工具及旧说明保存在本次更新的 before/ 和补充备份中，不再作为当前运行入口。

保留的功能
保留录制中断恢复、逐帧设备原始时间、时钟来源、minipc 可用时间和时钟诊断。
腕部设备时间戳缺失、重复或回退时记录质量标记；有效图像继续保存。
时间戳回退增加每路 source_clock_segment；其范围是当前相机 capture generation。
原生时间戳、发送时间、接收时间与实际采样时间含义不同，未验证的时钟映射仍标记为未验证。
保留相机结构、深度单位、断流、主机时间和磁盘写入保护；队列过载仍会报告丢帧，不能保证硬件端绝不丢帧。
录制质量报告采用 raw_async、temporal_alignment_applied=false、training_readiness=not_assessed。

后处理
maintenance/m20_dataset.py（开发机为 tools/m20_dataset.py）恢复同步改造前的原版。
它是原有的手工离线 20 Hz 采样/导出工具，并非新的 VLA 训练数据规范，也不会自动运行。
本次不创建新的训练数据集。后续计划的 10 Hz 样本与动作定义，应在独立后处理中明确。
旧的 data/aligned/ 是历史派生结果，保留作参考；不会继续自动生成新的结果。

归档与恢复
minipc 的 RF_MODE/updates/20261208_async_raw_restore/ 和 AP_MODE/updates/20261208_async_raw_restore/
分别保存本次变更清单、修改前文件、当前采集源码与 Odin 运行文件、验证报告及本说明。
开发机两个项目的 validation/20261208_async_raw_restore/ 保存对应手工工具的修改前后版本。
before/ 和历史 timing_v2/sync_v3 部署脚本仅供审计，不应直接作为当前启动配置执行。
射频转发、机械臂参数、控制服务与热点关闭配置保持原状。
