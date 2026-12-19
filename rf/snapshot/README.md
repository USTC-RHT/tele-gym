# Mini PC 的 RF 控制备份

2026-12-19 核对了正在运行的 `m20-dual-live.service`。本目录保留 `RF_MODE/runtime/arm_margin_05_20261216` 下的 [91 个 Python 文件](control)和[实机收纳配置](config/arm-stow/user_pose.json)。全部文件的 SHA-256 均与部署记录一致。

在仓库根目录运行 `python3 scripts/verify_rf.py` 即可离线校验。版本及校验信息见 [inventory.json](../inventory.json)，导出步骤和换机所需的其他文件见 [RF 备份与迁移](../../docs/RF-MIGRATION.md)。

本目录只覆盖 RF 控制文件。换机前需另行核对服务、模型、标定、配对资料及采集环境。请勿用开发目录的同名配置替换实机收纳配置。
