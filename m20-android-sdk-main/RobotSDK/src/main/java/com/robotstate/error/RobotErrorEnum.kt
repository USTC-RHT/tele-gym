/*
 * Copyright 2026 Hangzhou Yunshenchu Technology Co., Ltd.
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 */

package com.robotstate.error

import androidx.annotation.StringRes
import com.robotstate.R



/**
 * 机器人异常列表
 * @param part 运行域
 * @param partDetail 异常对象
 * @param level 异常等级
 * @param code 故障码
 * @param titleRes 故障显示标题文字资源id
 * @param contentResSingle 故障显示描述文字资源id(单一部件故障)
 * @param contentResMult 故障显示描述文字资源id(多部件故障)
 * @param component 故障部件(按bit，bit下标对应部件顺序 1有故障 0正常)
 * @param show 故是否需显示异常弹窗(同种异常消失之前只显示一次)
 */
enum class RobotErrorCode(
    val part: RobotErrorPart,
    val partDetail: RobotErrorPartDetail,
    val level: RobotErrorLevel,
    val code: Int,
    @StringRes var titleRes: Int? = null,
    @StringRes var contentResSingle: Int? = null,
    @StringRes var contentResMult: Int? = null,
    var component: Int = 0,
    var show: Boolean = true,
    var showDetail: Boolean = false,
    val description: String = ""
) {
    /**
     * 关节监控域
     */
    MotorTempWarning(
        RobotErrorPart.JointMonitor,
        RobotErrorPartDetail.MotorTemperature,
        RobotErrorLevel.MinorWarning,
        0x8001,
        R.string.error_code_title_8001,
        R.string.error_code_content_single_8001,
        R.string.error_code_content_multiole_8001,
        description = "电机温度预警"
    ),
    MotorTempOverheatProtection(
        RobotErrorPart.JointMonitor,
        RobotErrorPartDetail.MotorTemperature,
        RobotErrorLevel.CriticalWarning,
        0x8002,
        R.string.error_code_title_8002,
        R.string.error_code_content_single_8002,
        R.string.error_code_content_multiole_8002,
        description = "电机温度过高保护"
    ),
    MotorTempFatalCutoff(
        RobotErrorPart.JointMonitor,
        RobotErrorPartDetail.MotorTemperature,
        RobotErrorLevel.FatalWarning,
        0x8003,
        R.string.error_code_title_8003,
        R.string.error_code_content_single_8003,
        R.string.error_code_content_multiole_8003,
        description = "电机温度致命截止"
    ),
    MotorTempRecovery(
        RobotErrorPart.JointMonitor,
        RobotErrorPartDetail.MotorTemperature,
        RobotErrorLevel.Recovery,
        0x8004,
        description = "电机温度恢复"
    ),

    //    MotorInitialTempDeviation(RobotErrorPart.JointMonitor, RobotErrorPartDetail.MotorTemperature, RobotErrorLevel.FatalWarning),
    JointSpeedSustainedHigh(
        RobotErrorPart.JointMonitor,
        RobotErrorPartDetail.JointSpeed,
        RobotErrorLevel.CriticalWarning,
        0x8005,
        description = "关节速度持续高速"
    ),
    JointDriverProtection(
        RobotErrorPart.JointMonitor,
        RobotErrorPartDetail.JointDriver,
        RobotErrorLevel.CriticalWarning,
        0x8006,
        description = "关节驱动器保护"
    ),
    JointDriverOverheat(
        RobotErrorPart.JointMonitor,
        RobotErrorPartDetail.JointDriver,
        RobotErrorLevel.CriticalWarning,
        0x8007,
        R.string.error_code_title_8007,
        R.string.error_code_content_single_8007,
        R.string.error_code_content_multiole_8007,
        description = "关节驱动器过温"
    ),
    DriverUnderVoltageProtection(
        RobotErrorPart.JointMonitor,
        RobotErrorPartDetail.JointDriver,
        RobotErrorLevel.CriticalWarning,
        0x8008,
        R.string.error_code_title_8008,
        R.string.error_code_content_single_joint_base,
        R.string.error_code_content_multiple_joint_base,
        description = "驱动器欠压保护"
    ),
    DriverOverVoltageProtection(
        RobotErrorPart.JointMonitor,
        RobotErrorPartDetail.JointDriver,
        RobotErrorLevel.CriticalWarning,
        0x8009,
        R.string.error_code_title_8009,
        R.string.error_code_content_single_joint_base,
        R.string.error_code_content_multiple_joint_base,
        description = "驱动器过压保护"
    ),
    JointDriverDisabled(
        RobotErrorPart.JointMonitor,
        RobotErrorPartDetail.JointDriver,
        RobotErrorLevel.CriticalWarning,
        0x8010,
        description = "关节驱动器失能"
    ),
    JointDriverCommDisconnected(
        RobotErrorPart.JointMonitor,
        RobotErrorPartDetail.JointDriverComm,
        RobotErrorLevel.FatalWarning,
        0x8011,
        description = "与关节驱动器通讯断开"
    ),
    JointDriverCommTimeout(
        RobotErrorPart.JointMonitor,
        RobotErrorPartDetail.JointDriverComm,
        RobotErrorLevel.CriticalWarning,
        0x8012,
        R.string.error_code_title_8012,
        R.string.error_code_content_single_joint_base,
        R.string.error_code_content_multiple_joint_base,
        description = "与关节驱动器通讯超时"
    ),
    JointDriverCommUnstable(
        RobotErrorPart.JointMonitor,
        RobotErrorPartDetail.JointDriverComm,
        RobotErrorLevel.MinorWarning,
        0x8013,
        description = "与关节驱动器通讯不稳定"
    ),
    EncoderVerificationError(
        RobotErrorPart.JointMonitor,
        RobotErrorPartDetail.JointEncoder,
        RobotErrorLevel.CriticalWarning,
        0x8014,
        description = "编码器校验出错"
    ),
    EncoderMultiTurnLost(
        RobotErrorPart.JointMonitor,
        RobotErrorPartDetail.JointEncoder,
        RobotErrorLevel.CriticalWarning,
        0x8015,
        description = "编码器多圈丢失"
    ),
    EncoderNoValue(
        RobotErrorPart.JointMonitor,
        RobotErrorPartDetail.JointEncoder,
        RobotErrorLevel.CriticalWarning,
        0x8016,
        R.string.error_code_title_8016,
        R.string.error_code_content_single_joint_base,
        R.string.error_code_content_multiple_joint_base,
        description = "编码器无值"
    ),
    IMUDataTimeout(
        RobotErrorPart.JointMonitor,
        RobotErrorPartDetail.IMUData,
        RobotErrorLevel.MinorWarning,
        0x8017,
        R.string.error_code_title_8017,
        R.string.error_code_content_single_8017,
        R.string.error_code_content_multiole_8017,
        description = "IMU数据超时"
    ),
    BootHardwareEStop(
        RobotErrorPart.JointMonitor,
        RobotErrorPartDetail.HardwareEStop,
        RobotErrorLevel.CriticalWarning,
        0x8018,
        description = "开机硬急停"
    ),
    MotionHardwareEStop(
        RobotErrorPart.JointMonitor,
        RobotErrorPartDetail.HardwareEStop,
        RobotErrorLevel.CriticalWarning,
        0x8019,
        description = "运动中硬急停"
    ),
    DriverOverCurrentProtection(
        RobotErrorPart.JointMonitor,
        RobotErrorPartDetail.JointDriver,
        RobotErrorLevel.CriticalWarning,
        0x8020,
        R.string.error_code_title_8020,
        R.string.error_code_content_single_joint_base,
        R.string.error_code_content_multiple_joint_base,
        description = "驱动器过流保护"
    ),
    TempSensorWireDisconnected(
        RobotErrorPart.JointMonitor,
        RobotErrorPartDetail.JointDriverComm,
        RobotErrorLevel.CriticalWarning,
        0x8021,
        R.string.error_code_title_8021,
        R.string.error_code_content_single_joint_base,
        R.string.error_code_content_multiple_joint_base,
        description = "温感线断联"
    ),
    JointAngleOverLimit(
        RobotErrorPart.JointMonitor,
        RobotErrorPartDetail.JointSpeed,
        RobotErrorLevel.CriticalWarning,
        0x8022,
        R.string.error_code_title_8022,
        R.string.error_code_content_single_8022,
        R.string.error_code_content_multiple_8022,
        description = "关节角超限"
    ),
    JointSpeedOverLimit(
        RobotErrorPart.JointMonitor,
        RobotErrorPartDetail.JointSpeed,
        RobotErrorLevel.CriticalWarning,
        0x8023,
        description = "关节速度超限"
    ),
    JointDataNaN(
        RobotErrorPart.JointMonitor,
        RobotErrorPartDetail.JointSpeed,
        RobotErrorLevel.CriticalWarning,
        0x8024,
        R.string.error_code_title_8024,
        R.string.error_code_content_single_joint_base,
        R.string.error_code_content_multiple_joint_base,
        description = "关节数据为nan"
    ),
    JointDataUpdateError(
        RobotErrorPart.JointMonitor,
        RobotErrorPartDetail.JointSpeed,
        RobotErrorLevel.CriticalWarning,
        0x8025,
        R.string.error_code_title_8025,
        R.string.error_code_content_single_joint_base,
        R.string.error_code_content_multiple_joint_base,
        description = "关节数据更新错误"
    ),
    HipJointPositionOverLimit(
        RobotErrorPart.JointMonitor,
        RobotErrorPartDetail.JointSpeed,
        RobotErrorLevel.CriticalWarning,
        0x8026,
        description = "髋关节位置超限"
    ),
    BodyPostureError(
        RobotErrorPart.JointMonitor,
        RobotErrorPartDetail.JointSpeed,
        RobotErrorLevel.CriticalWarning,
        0x8027,
        R.string.error_code_title_8027,
        R.string.error_code_content_single_8027,
        R.string.error_code_content_multiple_8027,
        description = "机身姿态错误"
    ),
    DriverStateError(
        RobotErrorPart.JointMonitor,
        RobotErrorPartDetail.JointSpeed,
        RobotErrorLevel.MinorWarning,
        0x8028,
        description = "驱动器状态错误"
    ),
    MotionPostureError(
        RobotErrorPart.JointMonitor,
        RobotErrorPartDetail.JointSpeed,
        RobotErrorLevel.CriticalWarning,
        0x8029,
        R.string.error_code_title_8029,
        R.string.error_code_content_single_8029,
        R.string.error_code_content_multiple_8029,
        description = "运动姿态错误"
    ),

    JointDriverOverheatWarning(
        RobotErrorPart.JointMonitor,
        RobotErrorPartDetail.JointDriver,
        RobotErrorLevel.MinorWarning,
        0x8030,
        R.string.error_code_title_8030,
        R.string.error_code_content_single_8030,
        R.string.error_code_content_multiple_8030,
        description = "关节驱动器过温预警"
    ),
    IMUDataNaN(
        RobotErrorPart.JointMonitor,
        RobotErrorPartDetail.IMUData,
        RobotErrorLevel.MinorWarning,
        0x8031,
        description = "IMU数据为nan"
    ),
    AirborneAnomaly(
        RobotErrorPart.JointMonitor,
        RobotErrorPartDetail.IMUData,
        RobotErrorLevel.FatalWarning,
        0x8032, R.string.error_code_title_8032,
        R.string.error_code_content_single_8032,
        R.string.error_code_content_multiple_8032,
        description = "悬空异常"
    ),

    /**
     * 电池监控域
     */
    BatteryLevelDropToZero(
        RobotErrorPart.BatteryMonitor,
        RobotErrorPartDetail.BatteryLevel,
        RobotErrorLevel.FatalWarning,
        0x8101,
        description = "电池电量突变为0"
    ),
    LowBatteryWarning(
        RobotErrorPart.BatteryMonitor,
        RobotErrorPartDetail.BatteryLevel,
        RobotErrorLevel.MinorWarning,
        0x8102,
        R.string.error_code_title_8102,
        R.string.error_code_content_single_8102,
        R.string.error_code_content_multiple_8102,
        description = "低电量预警"
    ),
    BatteryProtectionLevel(
        RobotErrorPart.BatteryMonitor,
        RobotErrorPartDetail.BatteryLevel,
        RobotErrorLevel.CriticalWarning,
        0x8103,
        R.string.error_code_title_8103,
        R.string.error_code_content_single_8103,
        R.string.error_code_content_multiple_8103,
        description = "保护电量"
    ),
    BatteryLevelRecovery(
        RobotErrorPart.BatteryMonitor,
        RobotErrorPartDetail.BatteryLevel,
        RobotErrorLevel.Recovery,
        0x8104,
        description = "电量恢复"
    ),
    BatteryOutputCurrentZero(
        RobotErrorPart.BatteryMonitor,
        RobotErrorPartDetail.BatteryRunProtection,
        RobotErrorLevel.CriticalWarning,
        0x8105,
        description = "电池输出电流为0A"
    ),
    BatteryMinVoltageProtection(
        RobotErrorPart.BatteryMonitor,
        RobotErrorPartDetail.BatteryRunProtection,
        RobotErrorLevel.FatalWarning,
        0x8106,
        R.string.error_code_title_8106,
        R.string.error_code_content_single_8106,
        R.string.error_code_content_multiple_8106,
        description = "电池输出最低电压保护"
    ),
    BatteryOverTempProtection(
        RobotErrorPart.BatteryMonitor,
        RobotErrorPartDetail.BatteryTemperature,
        RobotErrorLevel.CriticalWarning,
        0x8107,
        R.string.error_code_title_8107,
        R.string.error_code_content_single_8107,
        R.string.error_code_content_multiple_8107,
        description = "电池过温保护"
    ),
    BatterySelfProtection_CellUnderVoltage(
        RobotErrorPart.BatteryMonitor,
        RobotErrorPartDetail.BatterySelfProtection,
        RobotErrorLevel.CriticalWarning,
        0x8108,
        R.string.error_code_title_8108,
        R.string.error_code_content_single_8108,
        R.string.error_code_content_multiple_8108,
        description = "电池自身保护_单体欠压等"
    ),
    BatteryRemainingCapacity(
        RobotErrorPart.BatteryMonitor,
        RobotErrorPartDetail.BatterySelfProtection,
        RobotErrorLevel.MinorWarning,
        0x8109,
        description = "电池剩余容量"
    ),
    Control5V(
        RobotErrorPart.BatteryMonitor,
        RobotErrorPartDetail.ChargingAction,
        RobotErrorLevel.MajorWarning,
        0x8110,
        description = "_5V控制"
    ),
    ManualChargingNoStand(
        RobotErrorPart.BatteryMonitor,
        RobotErrorPartDetail.ChargingAction,
        RobotErrorLevel.FatalWarning,
        0x8111,
        description = "手充时禁止站立"
    ),

    BatteryLowTempProtection(
        RobotErrorPart.BatteryMonitor,
        RobotErrorPartDetail.BatteryTemperature,
        RobotErrorLevel.CriticalWarning,
        0x8112,
        R.string.error_code_title_8112,
        R.string.error_code_content_single_8112,
        R.string.error_code_content_multiple_8112,
        description = "电池低温保护"
    ),
    BMSDataVerificationFailed(
        RobotErrorPart.BatteryMonitor,
        RobotErrorPartDetail.BatteryConnection,
        RobotErrorLevel.MinorWarning,
        0x8113,
        description = "BMS数据持续校验不通过"
    ),
    BMSDataTimeout(
        RobotErrorPart.BatteryMonitor,
        RobotErrorPartDetail.BatteryConnection,
        RobotErrorLevel.CriticalWarning,
        0x8114,
        description = "BMS数据获取超时"
    ),
    BatteryChargeOverTempProtection(
        RobotErrorPart.BatteryMonitor,
        RobotErrorPartDetail.BatteryTemperature,
        RobotErrorLevel.MinorWarning,
        0x8115,
        R.string.error_code_title_8115,
        R.string.error_code_content_single_8115,
        R.string.error_code_content_multiple_8115,
        description = "电池充电过温保护"
    ),
    BatteryChargeLowTempProtection(
        RobotErrorPart.BatteryMonitor,
        RobotErrorPartDetail.BatteryTemperature,
        RobotErrorLevel.MinorWarning,
        0x8116,
        R.string.error_code_title_8116,
        R.string.error_code_content_single_8116,
        R.string.error_code_content_multiple_8116,
        description = "电池充电低温保护"
    ),
    BatteryCellOverVoltageProtection(
        RobotErrorPart.BatteryMonitor,
        RobotErrorPartDetail.BatterySelfProtection,
        RobotErrorLevel.CriticalWarning,
        0x8117,
        R.string.error_code_title_battery_base,
        R.string.error_code_content_single_battery_base,
        R.string.error_code_content_multiple_battery_base,
        description = "电池单体过压保护"
    ),
    BatteryPackOverVoltageProtection(
        RobotErrorPart.BatteryMonitor,
        RobotErrorPartDetail.BatterySelfProtection,
        RobotErrorLevel.CriticalWarning,
        0x8118,
        R.string.error_code_title_battery_base,
        R.string.error_code_content_single_battery_base,
        R.string.error_code_content_multiple_battery_base,
        description = "电池整组过压保护"
    ),
    BatteryPackUnderVoltageProtection(
        RobotErrorPart.BatteryMonitor,
        RobotErrorPartDetail.BatterySelfProtection,
        RobotErrorLevel.CriticalWarning,
        0x8119,
        R.string.error_code_title_battery_base,
        R.string.error_code_content_single_battery_base,
        R.string.error_code_content_multiple_battery_base,
        description = "电池整组欠压保护"
    ),
    BatteryChargeOverCurrentProtection(
        RobotErrorPart.BatteryMonitor,
        RobotErrorPartDetail.BatterySelfProtection,
        RobotErrorLevel.MinorWarning,
        0x8120,
        R.string.error_code_title_battery_base,
        R.string.error_code_content_single_battery_base,
        R.string.error_code_content_multiple_battery_base,
        description = "电池充电过流保护"
    ),
    BatteryDischargeOverCurrentProtection(
        RobotErrorPart.BatteryMonitor,
        RobotErrorPartDetail.BatterySelfProtection,
        RobotErrorLevel.CriticalWarning,
        0x8121,
        R.string.error_code_title_battery_base,
        R.string.error_code_content_single_battery_base,
        R.string.error_code_content_multiple_battery_base,
        description = "电池放电过流保护"
    ),
    ShortCircuitProtection(
        RobotErrorPart.BatteryMonitor,
        RobotErrorPartDetail.BatterySelfProtection,
        RobotErrorLevel.CriticalWarning,
        0x8122,
        R.string.error_code_title_battery_base,
        R.string.error_code_content_single_battery_base,
        R.string.error_code_content_multiple_battery_base,
        description = "短路保护"
    ),
    BatteryFrontEndICError(
        RobotErrorPart.BatteryMonitor,
        RobotErrorPartDetail.BatterySelfProtection,
        RobotErrorLevel.CriticalWarning,
        0x8123,
        R.string.error_code_title_battery_base,
        R.string.error_code_content_single_battery_base,
        R.string.error_code_content_multiple_battery_base,
        description = "电池前端检测IC错误"
    ),
    BatterySoftwareMOSLock(
        RobotErrorPart.BatteryMonitor,
        RobotErrorPartDetail.BatterySelfProtection,
        RobotErrorLevel.CriticalWarning,
        0x8124,
        R.string.error_code_title_battery_base,
        R.string.error_code_content_single_battery_base,
        R.string.error_code_content_multiple_battery_base,
        description = "电池软件锁定MOS"
    ),
    BatteryDischargeOverTempWarning(
        RobotErrorPart.BatteryMonitor,
        RobotErrorPartDetail.BatteryTemperature,
        RobotErrorLevel.MinorWarning,
        0x8125,
        R.string.error_code_title_8125,
        R.string.error_code_content_single_8125,
        R.string.error_code_content_multiple_8125,
        description = "电池放电过温预警"
    ),
    BatteryDischargeLowTempWarning(
        RobotErrorPart.BatteryMonitor,
        RobotErrorPartDetail.BatteryTemperature,
        RobotErrorLevel.MinorWarning,
        0x8126,
        R.string.error_code_title_8126,
        R.string.error_code_content_single_8126,
        R.string.error_code_content_multiple_8126,
        description = "电池放电低温预警"
    ),
    BatteryChargeOverTempWarning(
        RobotErrorPart.BatteryMonitor,
        RobotErrorPartDetail.BatteryTemperature,
        RobotErrorLevel.MinorWarning,
        0x8127,
        R.string.error_code_title_8127,
        R.string.error_code_content_single_8127,
        R.string.error_code_content_multiple_8127,
        description = "电池充电过温预警"
    ),
    BatteryChargeLowTempWarning(
        RobotErrorPart.BatteryMonitor,
        RobotErrorPartDetail.BatteryTemperature,
        RobotErrorLevel.MinorWarning,
        0x8128,
        R.string.error_code_title_8128,
        R.string.error_code_content_single_8128,
        R.string.error_code_content_multiple_8128,
        description = "电池充电低温预警"
    ),
    BatteryMinVoltageWarning(
        RobotErrorPart.BatteryMonitor,
        RobotErrorPartDetail.BatteryTemperature,
        RobotErrorLevel.MinorWarning,
        0x8129,
        R.string.error_code_title_8129,
        R.string.error_code_content_single_8129,
        R.string.error_code_content_multiple_8129,
        description = "电池输出最低电压预警"
    ),

    /**
     * 主板监控域
     */
    CPUUsageHigh(
        RobotErrorPart.MainboardMonitor,
        RobotErrorPartDetail.CPUUsage,
        RobotErrorLevel.MinorWarning,
        0x8201,
        R.string.error_code_title_8201,
        R.string.error_code_content_single_8201,
        R.string.error_code_content_multiple_8201,
        description = "CPU占用率过高"
    ),
    CPUTempHigh(
        RobotErrorPart.MainboardMonitor,
        RobotErrorPartDetail.CPUTemperature,
        RobotErrorLevel.MinorWarning,
        0x8202,
        R.string.error_code_title_8202,
        R.string.error_code_content_single_8202,
        R.string.error_code_content_multiple_8202,
        description = "CPU温度过高"
    ),
    CPUFrequencyLow(
        RobotErrorPart.MainboardMonitor,
        RobotErrorPartDetail.CPUFrequency,
        RobotErrorLevel.MajorWarning,
        0x8203,
        description = "CPU主频过低"
    ),
    MemoryUsageHigh(
        RobotErrorPart.MainboardMonitor,
        RobotErrorPartDetail.MemoryUsage,
        RobotErrorLevel.MinorWarning,
        0x8204,
        description = "内存占用率过高"
    ),
    MemoryTempHigh(
        RobotErrorPart.MainboardMonitor,
        RobotErrorPartDetail.MemoryTemperature,
        RobotErrorLevel.MinorWarning,
        0x8205,
        description = "内存温度过高"
    ),
    DiskUsageHigh(
        RobotErrorPart.MainboardMonitor,
        RobotErrorPartDetail.DiskUsage,
        RobotErrorLevel.MinorWarning,
        0x8206,
        description = "硬盘占用率过高"
    ),
    DiskTempHigh(
        RobotErrorPart.MainboardMonitor,
        RobotErrorPartDetail.DiskTemperature,
        RobotErrorLevel.MinorWarning,
        0x8207,
        description = "硬盘温度过高"
    ),
    NetworkUploadLoadHigh(
        RobotErrorPart.MainboardMonitor,
        RobotErrorPartDetail.NetworkLoad,
        RobotErrorLevel.MinorWarning,
        0x8208,
        description = "网络上传负载率过高"
    ),
    NetworkDownloadLoadHigh(
        RobotErrorPart.MainboardMonitor,
        RobotErrorPartDetail.NetworkLoad,
        RobotErrorLevel.MinorWarning,
        0x8209,
        description = "网络下载负载率过高"
    ),
    SystemTimeJump(
        RobotErrorPart.MainboardMonitor,
        RobotErrorPartDetail.SystemTime,
        RobotErrorLevel.MinorWarning,
        0x8210,
        description = "系统时间跳变"
    ),
    CPUUsageHighProtection(
        RobotErrorPart.MainboardMonitor,
        RobotErrorPartDetail.CPUUsage,
        RobotErrorLevel.CriticalWarning,
        0x8211,
        R.string.error_code_title_8211,
        R.string.error_code_content_single_8211,
        R.string.error_code_content_multiple_8211,
        description = "CPU占用率过高保护"
    ),
    CPUTempHighProtection(
        RobotErrorPart.MainboardMonitor,
        RobotErrorPartDetail.CPUTemperature,
        RobotErrorLevel.CriticalWarning,
        0x8212,
        R.string.error_code_title_8212,
        R.string.error_code_content_single_8212,
        R.string.error_code_content_multiple_8212,
        description = "CPU温度过高保护"
    ),

    /**
     * 手动操控域
     */
    DampingModeReceived(
        RobotErrorPart.ManualControl,
        RobotErrorPartDetail.MotionState,
        RobotErrorLevel.CriticalWarning,
        0x8301,
        description = "接收到软急停"
    ),
    GaitSwitchFailed(
        RobotErrorPart.ManualControl,
        RobotErrorPartDetail.MotionState,
        RobotErrorLevel.MinorWarning,
        0x8302,
        description = "步态切换失败"
    ),
    FallDetected(
        RobotErrorPart.ManualControl,
        RobotErrorPartDetail.MotionState,
        RobotErrorLevel.MinorWarning,
        0x8303,
        description = "摔倒"
    ),
    ActionExecutionFailed(
        RobotErrorPart.ManualControl,
        RobotErrorPartDetail.MotionState,
        RobotErrorLevel.MinorWarning,
        0x8304,
        description = "动作执行失败"
    ),
    ProlongedIdleStepping(
        RobotErrorPart.ManualControl,
        RobotErrorPartDetail.MotionState,
        RobotErrorLevel.MinorWarning,
        0x8305,
        description = "长时间原地踏步"
    ),
    ProlongedStanding(
        RobotErrorPart.ManualControl,
        RobotErrorPartDetail.MotionState,
        RobotErrorLevel.MinorWarning,
        0x8306,
        description = "长时间站立"
    ),
    TerrainMapDataTimeout(
        RobotErrorPart.ManualControl,
        RobotErrorPartDetail.TerrainMapData,
        RobotErrorLevel.CriticalWarning,
        0x8307,
        description = "地形图数据超时"
    ),
    TerrainMapDataIllegal(
        RobotErrorPart.ManualControl,
        RobotErrorPartDetail.TerrainMapData,
        RobotErrorLevel.MinorWarning,
        0x8308,
        description = "地形图数据持续非法"
    ),
    HandheldTerminalHeartbeatTimeout(
        RobotErrorPart.ManualControl,
        RobotErrorPartDetail.Heartbeat,
        RobotErrorLevel.MinorWarning,
        0x8309,
        description = "手持操控终端心跳超时"
    ),
    DampingModeButtonDuringMotion(
        RobotErrorPart.ManualControl,
        RobotErrorPartDetail.DampingModeFunction,
        RobotErrorLevel.MinorWarning,
        0x8310,
        description = "运动中软急停按钮"
    ),


    /**
     * 外设监控域
     */
    LidarDataCollectionTimeout(
        RobotErrorPart.PeripheralMonitor,
        RobotErrorPartDetail.PointCloudData,
        RobotErrorLevel.CriticalWarning,
        0x8401,
        description = "雷达数据采集超时"
    ),
    LidarDataCollectionLostSource(
        RobotErrorPart.PeripheralMonitor,
        RobotErrorPartDetail.PointCloudData,
        RobotErrorLevel.MinorWarning,
        0x8402,
        description = "雷达数据采集丢失数据源"
    ),
    RTKPositioningInaccurate(
        RobotErrorPart.PeripheralMonitor,
        RobotErrorPartDetail.RTKData,
        RobotErrorLevel.MajorWarning,
        0x8403,
        description = "RTK定位不准确"
    ),
    CameraStatusAnomaly(
        RobotErrorPart.PeripheralMonitor,
        RobotErrorPartDetail.CameraData,
        RobotErrorLevel.MinorWarning,
        0x8404,
        description = "相机运行状态异常"
    ),
    StreamPushAnomaly(
        RobotErrorPart.PeripheralMonitor,
        RobotErrorPartDetail.CameraData,
        RobotErrorLevel.MinorWarning,
        0x8405,
        description = "推流异常"
    ),
    EnergySavingSwitchAnomaly(
        RobotErrorPart.PeripheralMonitor,
        RobotErrorPartDetail.EnergySavingSwitch,
        RobotErrorLevel.MinorWarning,
        0x8406,
        description = "节能开关异常"
    ),
    DampingModeButtonAnomaly(
        RobotErrorPart.PeripheralMonitor,
        RobotErrorPartDetail.DampingModeButton,
        RobotErrorLevel.MinorWarning,
        0x8407,
        description = "软急停按钮异常"
    ),


    /**
     * 自主充电域
     */
    AutoChargeLocalizationTimeout(
        RobotErrorPart.AutoCharging,
        RobotErrorPartDetail.ReflectorPositioning,
        RobotErrorLevel.MajorWarning,
        0x8501,
        R.string.error_code_title_auto_charge_base,
        R.string.error_code_content_8501,
        description = "自主充电获取定位数据超时"
    ),
    AutoChargeLocalizationAlgoFailed(
        RobotErrorPart.AutoCharging,
        RobotErrorPartDetail.ReflectorPositioning,
        RobotErrorLevel.MajorWarning,
        0x8502,
        R.string.error_code_title_auto_charge_base,
        R.string.error_code_content_8502,
        description = "自主充电定位算法开启失败"
    ),
    AutoChargeNoLocalization(
        RobotErrorPart.AutoCharging,
        RobotErrorPartDetail.ReflectorPositioning,
        RobotErrorLevel.MajorWarning,
        0x8503,
        R.string.error_code_title_auto_charge_base,
        R.string.error_code_content_8503,
        description = "自主充电没有定位信息"
    ),
    AutoChargeLocalizationJump(
        RobotErrorPart.AutoCharging,
        RobotErrorPartDetail.ReflectorPositioning,
        RobotErrorLevel.MajorWarning,
        0x8504,
        description = "自主充电定位信息跳变"
    ),
    AutoChargeStationPowerOff(
        RobotErrorPart.AutoCharging,
        RobotErrorPartDetail.ChargingStation,
        RobotErrorLevel.MajorWarning,
        0x8505,
        description = "自主充电时充电桩断电"
    ),
    AutoChargeNoChargingCurrent(
        RobotErrorPart.AutoCharging,
        RobotErrorPartDetail.ChargingStation,
        RobotErrorLevel.MajorWarning,
        0x8506,
        R.string.error_code_title_auto_charge_base,
        R.string.error_code_content_8506,
        description = "自主充电时无法检测到充电电流"
    ),
    DockingObstacleDetected(
        RobotErrorPart.AutoCharging,
        RobotErrorPartDetail.Obstacle,
        RobotErrorLevel.MajorWarning,
        0x8507,
        description = "进桩时遇到障碍物"
    ),
    UndockingObstacleDetected(
        RobotErrorPart.AutoCharging,
        RobotErrorPartDetail.Obstacle,
        RobotErrorLevel.MajorWarning,
        0x8508,
        description = "退桩时遇到障碍物"
    ),
    AutoChargeReachStationTimeout(
        RobotErrorPart.AutoCharging,
        RobotErrorPartDetail.Unknown,
        RobotErrorLevel.MajorWarning,
        0x8509,
        R.string.error_code_title_auto_charge_base,
        R.string.error_code_content_8509,
        description = "自主充电到达充电站点超时"
    ),
    AutoChargeExitStationTimeout(
        RobotErrorPart.AutoCharging,
        RobotErrorPartDetail.Unknown,
        RobotErrorLevel.MajorWarning,
        0x8510,
        R.string.error_code_title_auto_charge_base,
        R.string.error_code_content_8510,
        description = "自主充电退出充电站点超时"
    ),


    /**
     * 自主操控域
     */
    MotorTempHigh(
        RobotErrorPart.AutonomousControl,
        RobotErrorPartDetail.MotorTemperature,
        RobotErrorLevel.MajorWarning,
        0xA303,
        description = "电机温度过高"
    ),
    BatteryLevelLow(
        RobotErrorPart.AutonomousControl,
        RobotErrorPartDetail.BatteryLevel,
        RobotErrorLevel.MajorWarning,
        0xA302,
        description = "电量过低"
    ),
    ChargingInProgress(
        RobotErrorPart.AutonomousControl,
        RobotErrorPartDetail.ChargingAction,
        RobotErrorLevel.MajorWarning,
        0xA304,
        description = "正在使用充电器充电"
    ),
    ScheduleExitAutoChargeFailed(
        RobotErrorPart.AutonomousControl,
        RobotErrorPartDetail.ChargingStation,
        RobotErrorLevel.MajorWarning,
        0xA342,
        description = "调度退出自主充电失败"
    ),
    AutoChargeExitFailed(
        RobotErrorPart.AutonomousControl,
        RobotErrorPartDetail.ChargingStation,
        RobotErrorLevel.MajorWarning,
        0xA343,
        description = "自主充电退出失败"
    ),
    ScheduleEnterAutoChargeFailed(
        RobotErrorPart.AutonomousControl,
        RobotErrorPartDetail.ChargingStation,
        RobotErrorLevel.MajorWarning,
        0xA344,
        description = "调度进入自主充电失败"
    ),
    AutoChargeExecutionFailed(
        RobotErrorPart.AutonomousControl,
        RobotErrorPartDetail.ChargingStation,
        RobotErrorLevel.MajorWarning,
        0xA345,
        description = "自主充电执行失败"
    ),
    PersistentObstacleAnomaly(
        RobotErrorPart.AutonomousControl,
        RobotErrorPartDetail.Obstacle,
        RobotErrorLevel.MajorWarning,
        0xA34B,
        description = "持续停障异常"
    ),
    ManualRestartStopTask(
        RobotErrorPart.AutonomousControl,
        RobotErrorPartDetail.Unknown,
        RobotErrorLevel.MajorWarning,
        0xA3FF,
        description = "进程手动重启中停止任务"
    ),
    HostComputerDisconnected(
        RobotErrorPart.AutonomousControl,
        RobotErrorPartDetail.NetworkLoad,
        RobotErrorLevel.MajorWarning,
        0xA33A,
        description = "上位机连接断开"
    ),
    IdleSteppingTimeout(
        RobotErrorPart.AutonomousControl,
        RobotErrorPartDetail.MotionState,
        RobotErrorLevel.MajorWarning,
        0x8603,
        description = "原地踏步超时"
    ),
    SwitchStandCrawlFailed(
        RobotErrorPart.AutonomousControl,
        RobotErrorPartDetail.MotionState,
        RobotErrorLevel.MajorWarning,
        0xA32A,
        description = "切换直立_匍匐失败"
    ),
    MotionFallDampingMode(
        RobotErrorPart.AutonomousControl,
        RobotErrorPartDetail.MotionState,
        RobotErrorLevel.MajorWarning,
        0xA301,
        description = "运动状态跌倒_软急停"
    ),
    LieToStandFailed(
        RobotErrorPart.AutonomousControl,
        RobotErrorPartDetail.MotionState,
        RobotErrorLevel.MajorWarning,
        0xA321,
        description = "机器人趴下切起立失败"
    ),
    StepToStopFailed(
        RobotErrorPart.AutonomousControl,
        RobotErrorPartDetail.MotionState,
        RobotErrorLevel.MajorWarning,
        0xA322,
        description = "机器人踏步切停住失败"
    ),
    StandToForceControlFailed(
        RobotErrorPart.AutonomousControl,
        RobotErrorPartDetail.MotionState,
        RobotErrorLevel.MajorWarning,
        0xA323,
        description = "机器人站立切力控失败"
    ),
    ForceControlToStepFailed(
        RobotErrorPart.AutonomousControl,
        RobotErrorPartDetail.MotionState,
        RobotErrorLevel.MajorWarning,
        0xA324,
        description = "机器人力控切踏步失败"
    ),
    GaitSwitchFailed2(
        RobotErrorPart.AutonomousControl,
        RobotErrorPartDetail.MotionState,
        RobotErrorLevel.MajorWarning,
        0xA327,
        description = "步态切换失败2"
    ),
    SwitchNavModeFailed(
        RobotErrorPart.AutonomousControl,
        RobotErrorPartDetail.MotionState,
        RobotErrorLevel.MajorWarning,
        0xA328,
        description = "切换导航模式失败"
    ),
    NavTaskCancelled(
        RobotErrorPart.AutonomousControl,
        RobotErrorPartDetail.NavigationState,
        RobotErrorLevel.MajorWarning,
        0x2302,
        description = "导航任务被取消"
    ),
    RoutePlanningFailed(
        RobotErrorPart.AutonomousControl,
        RobotErrorPartDetail.NavigationState,
        RobotErrorLevel.MajorWarning,
        0x8604,
        description = "路线规划失败"
    ),
    ReachTargetTimeout(
        RobotErrorPart.AutonomousControl,
        RobotErrorPartDetail.NavigationState,
        RobotErrorLevel.MajorWarning,
        0x8605,
        description = "到目标点超时"
    ),
    NavPlanningFailed(
        RobotErrorPart.AutonomousControl,
        RobotErrorPartDetail.NavigationState,
        RobotErrorLevel.MajorWarning,
        0xA34C,
        description = "导航规划失败"
    ),
    NavSpeedNotRefreshed(
        RobotErrorPart.AutonomousControl,
        RobotErrorPartDetail.NavigationState,
        RobotErrorLevel.MajorWarning,
        0xA34D,
        description = "持续导航速度未刷新"
    ),
    NavProcessNotStarted(
        RobotErrorPart.AutonomousControl,
        RobotErrorPartDetail.NavigationState,
        RobotErrorLevel.MajorWarning,
        0xA311,
        description = "导航进程未启动"
    ),
    NavModuleStatusAnomaly(
        RobotErrorPart.AutonomousControl,
        RobotErrorPartDetail.NavigationState,
        RobotErrorLevel.MajorWarning,
        0xA312,
        description = "导航模块状态异常"
    ),
    NavTaskInProgressNewFailed(
        RobotErrorPart.AutonomousControl,
        RobotErrorPartDetail.NavigationState,
        RobotErrorLevel.MajorWarning,
        0xA341,
        description = "正在执行导航任务中_下达任务失败"
    ),
    InitialLocalizationFailed(
        RobotErrorPart.AutonomousControl,
        RobotErrorPartDetail.LocalizationState,
        RobotErrorLevel.MajorWarning,
        0x8607,
        description = "初始定位失败"
    ),
    RelocalizationFailed(
        RobotErrorPart.AutonomousControl,
        RobotErrorPartDetail.LocalizationState,
        RobotErrorLevel.MajorWarning,
        0x8608,
        description = "重定位失败"
    ),
    EnvironmentLocalizationFailed(
        RobotErrorPart.AutonomousControl,
        RobotErrorPartDetail.LocalizationState,
        RobotErrorLevel.MajorWarning,
        0xA313,
        description = "环境定位失败"
    ),
    PostDockRelocalizationFailed(
        RobotErrorPart.AutonomousControl,
        RobotErrorPartDetail.LocalizationState,
        RobotErrorLevel.MajorWarning,
        0xA346,
        description = "退桩后重定位失败"
    ),
    RelocalizationFailed2(
        RobotErrorPart.AutonomousControl,
        RobotErrorPartDetail.LocalizationState,
        RobotErrorLevel.MajorWarning,
        0xA399,
        description = "重定位失败2"
    ),
    PointCloudDataInsufficient(
        RobotErrorPart.AutonomousControl,
        RobotErrorPartDetail.PointCloudData,
        RobotErrorLevel.MinorWarning,
        0x8609,
        description = "点云数据量不足"
    ),
    PointCloudDataLowFrequency(
        RobotErrorPart.AutonomousControl,
        RobotErrorPartDetail.PointCloudData,
        RobotErrorLevel.MinorWarning,
        0x8610,
        description = "点云数据更新频率低"
    ),
    PointCloudDataNotUpdating(
        RobotErrorPart.AutonomousControl,
        RobotErrorPartDetail.PointCloudData,
        RobotErrorLevel.MajorWarning,
        0x8611,
        description = "点云数据不更新"
    ),
    FootOdometryNotUpdating(
        RobotErrorPart.AutonomousControl,
        RobotErrorPartDetail.FootOdometry,
        RobotErrorLevel.MajorWarning,
        0x8612,
        description = "足部里程计数据不更新"
    ),
    FootOdometryLowFrequency(
        RobotErrorPart.AutonomousControl,
        RobotErrorPartDetail.FootOdometry,
        RobotErrorLevel.MinorWarning,
        0x8613,
        description = "足部里程计数据更新频率低"
    ),
    MapLoadFailed(
        RobotErrorPart.AutonomousControl,
        RobotErrorPartDetail.MapData,
        RobotErrorLevel.MajorWarning,
        0x8614,
        description = "地图加载失败"
    ),
    MapSwitchFailed(
        RobotErrorPart.AutonomousControl,
        RobotErrorPartDetail.MapData,
        RobotErrorLevel.MajorWarning,
        0xA349,
        description = "切换地图失败"
    ),
    MapSelfUpdateFailed(
        RobotErrorPart.AutonomousControl,
        RobotErrorPartDetail.MappingState,
        RobotErrorLevel.MajorWarning,
        0x8615,
        description = "地图自更新失败"
    ),
    TerrainMapModuleAnomaly(
        RobotErrorPart.AutonomousControl,
        RobotErrorPartDetail.TerrainMapData,
        RobotErrorLevel.MajorWarning,
        0xA314,
        description = "地形图模块状态异常"
    ),
    TerrainMapParamSetFailed(
        RobotErrorPart.AutonomousControl,
        RobotErrorPartDetail.TerrainMapData,
        RobotErrorLevel.MajorWarning,
        0xA332,
        description = "设置地形图参数失败"
    ),
    EnterAccumFrameLaserOdomFailed(
        RobotErrorPart.AutonomousControl,
        RobotErrorPartDetail.LaserOdometry,
        RobotErrorLevel.MajorWarning,
        0xA347,
        description = "进入累积帧_开启激光里程计失败"
    ),
    ExitAccumFrameLaserOdomFailed(
        RobotErrorPart.AutonomousControl,
        RobotErrorPartDetail.LaserOdometry,
        RobotErrorLevel.MajorWarning,
        0xA348,
        description = "退出累积帧_关闭激光里程计失败"
    ),


    /**
     * 综合监控域
     */
    MasterSystemTimeDiffLarge(
        RobotErrorPart.SystemMonitor,
        RobotErrorPartDetail.SystemTime,
        RobotErrorLevel.MinorWarning,
        0x8701,
        description = "主控间系统时间差过大"
    ),
    MotionProcessUnresponsive(
        RobotErrorPart.SystemMonitor,
        RobotErrorPartDetail.Heartbeat,
        RobotErrorLevel.MinorWarning,
        0x8702,
        description = "运动程序不响应"
    ),
    LidarDriverUnresponsive(
        RobotErrorPart.SystemMonitor,
        RobotErrorPartDetail.Heartbeat,
        RobotErrorLevel.MinorWarning,
        0x8703,
        description = "雷达驱动不响应"
    ),
    IMUDriverUnresponsive(
        RobotErrorPart.SystemMonitor,
        RobotErrorPartDetail.Heartbeat,
        RobotErrorLevel.MinorWarning,
        0x8704,
        description = "IMU驱动不响应"
    ),
    LocalizationProcessUnresponsive(
        RobotErrorPart.SystemMonitor,
        RobotErrorPartDetail.Heartbeat,
        RobotErrorLevel.MinorWarning,
        0x8705,
        description = "定位程序不响应"
    ),
    NavigationProcessUnresponsive(
        RobotErrorPart.SystemMonitor,
        RobotErrorPartDetail.Heartbeat,
        RobotErrorLevel.MinorWarning,
        0x8706,
        description = "导航程序不响应"
    ),
    AutoChargeProcessUnresponsive(
        RobotErrorPart.SystemMonitor,
        RobotErrorPartDetail.Heartbeat,
        RobotErrorLevel.MinorWarning,
        0x8707,
        description = "自主充电程序不响应"
    ),
    RobotServerModuleUnresponsive(
        RobotErrorPart.SystemMonitor,
        RobotErrorPartDetail.Heartbeat,
        RobotErrorLevel.MinorWarning,
        0x8708,
        description = "RobotServer模块不响应"
    ),
    VMapModuleUnresponsive(
        RobotErrorPart.SystemMonitor,
        RobotErrorPartDetail.Heartbeat,
        RobotErrorLevel.MinorWarning,
        0x8709,
        description = "vMap模块不响应"
    ),
    HMapModuleUnresponsive(
        RobotErrorPart.SystemMonitor,
        RobotErrorPartDetail.Heartbeat,
        RobotErrorLevel.MinorWarning,
        0x8710,
        description = "hMap模块不响应"
    ),
    MotionMasterUnresponsive(
        RobotErrorPart.SystemMonitor,
        RobotErrorPartDetail.Heartbeat,
        RobotErrorLevel.MinorWarning,
        0x8711,
        description = "运动主控不响应"
    ),
    PerceptionMasterUnresponsive(
        RobotErrorPart.SystemMonitor,
        RobotErrorPartDetail.Heartbeat,
        RobotErrorLevel.MinorWarning,
        0x8712,
        description = "感知主控不响应"
    ),
    VisionMasterUnresponsive(
        RobotErrorPart.SystemMonitor,
        RobotErrorPartDetail.Heartbeat,
        RobotErrorLevel.MinorWarning,
        0x8713,
        description = "视觉主控不响应"
    ),
    GatewayUnresponsive(
        RobotErrorPart.SystemMonitor,
        RobotErrorPartDetail.Heartbeat,
        RobotErrorLevel.MinorWarning,
        0x8714,
        description = "网关不响应"
    ),
    ChargingStationUnresponsive(
        RobotErrorPart.SystemMonitor,
        RobotErrorPartDetail.Heartbeat,
        RobotErrorLevel.MinorWarning,
        0x8715,
        description = "充电桩不响应"
    ),

    /**
     * 数据采集域
     */
    ImageStreamAnomaly(
        RobotErrorPart.DataCollection,
        RobotErrorPartDetail.CameraData,
        RobotErrorLevel.MinorWarning,
        0xF801,
        description = "图像流异常"
    ),
    LaserOdometryAnomaly(
        RobotErrorPart.DataCollection,
        RobotErrorPartDetail.LaserOdometry,
        RobotErrorLevel.MinorWarning,
        0xF802,
        description = "激光里程计异常"
    ),
    StorageCapacityLow(
        RobotErrorPart.DataCollection,
        RobotErrorPartDetail.DiskUsage,
        RobotErrorLevel.MinorWarning,
        0xF803,
        description = "存储容量过低"
    ),
    FibocomModuleAnomaly(
        RobotErrorPart.DataCollection,
        RobotErrorPartDetail.NavigationState,
        RobotErrorLevel.MinorWarning,
        0xF804,
        description = "广和通异常"
    );

    fun toFormatString(): String {
        return "$description($name)[0x${code.toString(16)},0b${component.toString(2)}]"
    }

    companion object {
        /**
         * 根据错误码和部件信息查找对应的异常枚举。
         *
         * 若找到匹配项，会自动设置 [component] 部件信息，
         * 并重置 [show] 为初始状态。
         *
         * @param errorCode 错误码（十六进制，如 0x8001）
         * @param component 异常部件位掩码，bit0~bit15 对应 16 个关节
         * @return 匹配的 [RobotErrorCode]，若无匹配则返回 null
         */
        fun getError(errorCode: Int, component: Int): RobotErrorCode? {
            return RobotErrorCode.values().firstOrNull { errorCode == it.code }
                ?.apply {
                    this.component = component
                    this.show = true
                }
        }
    }
}

/**
 * 告警分类
 * ● 5：关键告警（硬件故障）：现场不可恢复
 * ● 4：紧急告警（运动故障、致命告警）：无法自主运动，可现场恢复，按手册或提示处置
 * ● 3：重要告警（自主故障）：可自主运动，但无法自主作业，可现场恢复，按手册或提示处置
 * ● 2：次要告警（功能预警）：基础功能不受影响，部分功能受限或即将故障，按手册或提示处置
 * ● 1：恢复：故障消除，受限功能解除限制
 * ● 0：正常：无异常
 */
enum class RobotErrorLevel(val level: Int, val description: String) {
    Normal(0, "正常"),
    Recovery(1, "恢复"),
    MinorWarning(2, "次要告警"),
    MajorWarning(3, "重要告警"),
    CriticalWarning(4, "紧急告警"),
    FatalWarning(5, "关键告警")
}

/**
 * 机器人异常运行域枚举，按功能模块划分异常所属领域。
 *
 * 每个异常都归属于一个运行域，便于按模块筛选和展示异常信息。
 */
enum class RobotErrorPart(val description: String) {
    /** 关节电机、驱动器、编码器、IMU 等运动硬件相关 */
    JointMonitor("关节监控域"),
    /** 电池电量、温度、保护、BMS 相关 */
    BatteryMonitor("电池监控域"),
    /** CPU、内存、硬盘、网络、系统时间相关 */
    MainboardMonitor("主板监控域"),
    /** 手柄操控、步态切换、运动状态、软急停相关 */
    ManualControl("手动操控域"),
    /** 雷达、相机、RTK、图传、节能开关相关 */
    PeripheralMonitor("外设监控域"),
    /** 自主充电定位、充电桩、障碍物相关 */
    AutoCharging("自主充电域"),
    /** 导航任务、定位、地图、路径规划相关 */
    AutonomousControl("自主操控域"),
    /** 各模块心跳、系统时间同步相关 */
    SystemMonitor("综合监控域"),
    /** 图像流、激光里程计、存储相关 */
    DataCollection("数据采集域")
}


/**
 * 机器人异常对象枚举，描述异常发生的具体部件或数据对象。
 *
 * 配合 [RobotErrorPart] 使用，精确定位异常来源。
 */
enum class RobotErrorPartDetail(val description: String) {
    // 关节监控域
    MotorTemperature("电机温度"),
    JointSpeed("关节速度"),
    JointDriver("关节驱动器"),
    JointDriverComm("关节驱动器通讯"),
    JointEncoder("关节编码器"),
    IMUData("IMU数据"),
    HardwareEStop("硬急停"),
    // 电池监控域
    BatteryLevel("电池电量"),
    BatteryRunProtection("电池运行保护"),
    BatterySelfProtection("电池自身保护"),
    ChargingAction("充电时动作"),
    BatteryTemperature("电池温度"),
    BatteryConnection("电池连接"),
    // 主板监控域
    CPUUsage("CPU占用率"),
    CPUTemperature("CPU温度"),
    CPUFrequency("CPU主频"),
    MemoryUsage("内存占用率"),
    MemoryTemperature("内存温度"),
    DiskUsage("硬盘占用率"),
    DiskTemperature("硬盘温度"),
    NetworkLoad("网络负载"),
    SystemTime("系统时间"),
    // 手动操控域
    MotionState("运动状态"),
    TerrainMapData("地形图数据"),
    Heartbeat("心跳"),
    DampingModeFunction("软急停功能"),
    // 外设监控域
    PointCloudData("点云数据"),
    RTKData("RTK数据"),
    CameraData("相机数据"),
    EnergySavingSwitch("节能开关"),
    DampingModeButton("软急停按钮"),
    // 自主充电域
    ReflectorPositioning("反光柱定位"),
    ChargingStation("充电桩"),
    Obstacle("障碍物"),
    Unknown("不明"),
    // 自主操控域 / 综合监控域 / 数据采集域
    NavigationState("导航状态"),
    LocalizationState("定位状态"),
    FootOdometry("足部里程计"),
    MapData("地图数据"),
    MappingState("建图状态"),
    LaserOdometry("激光里程计"),
}
