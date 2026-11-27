/*
 * Copyright 2026 Hangzhou Yunshenchu Technology Co., Ltd.
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 */

package com.robotstate.state

import androidx.lifecycle.MediatorLiveData
import com.robotprotocolsdk.state.BatteryStatusInfo
import com.robotstate.error.hasError
import com.robotprotocolsdk.state.DeviceEnableStatusInfo
import com.robotprotocolsdk.state.DeviceTemperatureInfo
import com.robotprotocolsdk.state.MotorStatusInfo
import com.robotprotocolsdk.state.MotionStatusInfo
import com.robotstate.util.LogUtils
import com.google.gson.Gson
import org.json.JSONArray
import org.json.JSONObject
import kotlin.math.absoluteValue


/**
 * 是否已连接机器人。
 *
 * 基于 [RobotStatesManager.robotConnectStatus] 判断，值为 true 时表示已连接。
 */
fun RobotStatesManager.isConnect() = robotConnectStatus.value == true

/**
 * 运动状态相关扩展。
 *
 * [RobotStatesManager.motionStateLive] 取值含义：
 * -1: 运动未启动状态
 * 0: WaitingForStand（空闲状态）
 * 1: StandingUp（站立状态）
 * 2: JointDamping（关节阻尼状态/软急停）
 * 3: StartDamping（开机阻尼状态）
 * 4: LieDown（趴下状态）
 * 5: SetZero（标零状态）
 * 17: RLControlMode（RL 控制模式）
 */
/** 当前运动是否可用（非 -1 且非 null） */
fun RobotStatesManager.isMotionEnable(): Boolean =
    motionStateLive.value != null && motionStateLive.value != -1

/**
 * 当前是否允许控制机器人。
 *
 * 综合判断以下限制条件：
 * - 断连时不可用
 * - 存在错误级异常时不可用
 * - 运动未启动（motion=-1）时不可用
 * - 充电过程中不可用
 * - 手动/辅助模式处于移动状态时不可用
 *
 * @return true=允许控制，false=控制受限
 */
fun RobotStatesManager.controlEnable(): Boolean {
    val controlEnable = when {
        com.robotstate.error.RobotErrorManager.hasDisConnectError() -> false
        com.robotstate.error.RobotErrorManager.errorList.hasError() -> false
        !isMotionEnable() -> false
        isAutoChargingStart() -> false
        isRegularyUseMode() && isMoving() -> false
        isAssistUseMode() && isMoving() -> false
        else -> true
    }
    if (!controlEnable) {
        LogUtils.v(TAG, buildControlDisableReason())
    }
    return controlEnable
}

/**
 * 构建控制受限原因说明字符串，用于调试日志。
 */
private fun RobotStatesManager.buildControlDisableReason(): String {
    val reasons = mutableListOf<String>()
    if (com.robotstate.error.RobotErrorManager.hasDisConnectError()) reasons.add("断连")
    if (com.robotstate.error.RobotErrorManager.errorList.hasError()) reasons.add("异常")
    if (!isMotionEnable()) reasons.add("运动未启动")
    if (isAutoChargingStart()) reasons.add("充电中")
    if (isRegularyUseMode() && isMoving()) reasons.add("手动移动中")
    if (isAssistUseMode() && isMoving()) reasons.add("辅助移动中")
    return "controlEnable()->控制受限: ${reasons.joinToString(",")}"
}

/**
 * 当前是否允许控制机器人的 LiveData 版本。
 *
 * 聚合了异常列表、连接状态、运动状态、充电状态、
 * 使用模式和运动信息等多个数据源，任一源变化时自动重新计算 [controlEnable]。
 *
 * 适用于 UI 层绑定按钮使能状态。
 */
val RobotStatesManager.controlEnableLive: MediatorLiveData<Boolean> by lazy {
    MediatorLiveData<Boolean>().apply {
        addSource(com.robotstate.error.RobotErrorManager.errorListLive) {
            postValue(RobotStatesManager.controlEnable())
        }
        addSource(RobotStatesManager.robotConnectStatus) {
            postValue(RobotStatesManager.controlEnable())
        }
        addSource(RobotStatesManager.motionStateLive) {
            postValue(RobotStatesManager.controlEnable())
        }
        addSource(RobotStatesManager.autoChargeStateLive) {
            postValue(RobotStatesManager.controlEnable())
        }
        addSource(RobotStatesManager.robotModeStateLive) {
            postValue(RobotStatesManager.controlEnable())
        }
        addSource(RobotStatesManager.motionStatusInfoLive) {
            postValue(RobotStatesManager.controlEnable())
        }
    }
}

/**
 * 当前是否允许切换步态。
 *
 * 限制条件：导航模式、单电池模式、辅助模式下不允许切换步态。
 *
 * @return true=允许切换步态
 */
fun RobotStatesManager.changeGaitEnable(): Boolean {
    return !isPatrolUseMode() && !isSingleBatteryMode() && !isAssistUseMode()
}

/**
 * 当前是否允许切换步态的 LiveData 版本。
 *
 * 监听 [robotModeStateLive] 和 [powerManagementStatusLive] 变化自动重新计算。
 */
val RobotStatesManager.changeGaitEnableLive: MediatorLiveData<Boolean> by lazy {
    MediatorLiveData<Boolean>().apply {
        addSource(RobotStatesManager.robotModeStateLive) {
            postValue(RobotStatesManager.changeGaitEnable())
        }
        addSource(RobotStatesManager.powerManagementStatusLive) {
            postValue(RobotStatesManager.changeGaitEnable())
        }
    }
}

/** 当前是否处于硬急停状态（[hardwareEmergencyStopStateLive] == 1）。 */
fun RobotStatesManager.isHardEmergencyStop(): Boolean = hardwareEmergencyStopStateLive.value == 1


/** 当前是否可以发送软急停命令。 */
fun RobotStatesManager.canSendDampingMode(): Boolean =
    motionStateLive.value != 4 && motionStateLive.value != 2 && motionStateLive.value != 3

/**
 * 当前是否处于趴下状态。
 *
 * 只要运动状态为 null、0（空闲）、2（软急停）、3（开机阻尼）、4（趴下）、5（等待站立）均视为趴下。
 * 用于判断是否需要发送趴下命令。
 */
fun RobotStatesManager.isSitDownState(): Boolean =
    motionStateLive.value == null || motionStateLive.value == 0 || motionStateLive.value == 2 || motionStateLive.value == 3 || motionStateLive.value == 4 || motionStateLive.value == 5

/** 当前是否处于空闲等待模式（motionState == 0）。 */
fun RobotStatesManager.isWaitingForStandMotionState(): Boolean = motionStateLive.value == 0

/** 当前运动姿态是否为站立状态（motionState == 1）。 */
fun RobotStatesManager.isStandUpMotionState(): Boolean = motionStateLive.value == 1

/** 当前是否处于站起状态（站立或可移动的运动状态）。 */
fun RobotStatesManager.isStandUpState(): Boolean = isStandUpMotionState() || isMoveMotionState()

/** 当前是否处于可运动状态（motionState == 17）。 */
fun RobotStatesManager.isMoveMotionState(): Boolean = motionStateLive.value == 17

/** 当前运动姿态是否为趴下状态（motionState == 4）。 */
fun RobotStatesManager.isStandDownMotionState(): Boolean = motionStateLive.value == 4

/** 当前运动姿态是否为 RL 控制模式（motionState == 17）。 */
fun RobotStatesManager.isRLControlModeMotionState(): Boolean = motionStateLive.value == 17

/** 当前是否处于软急停状态（motionState == 2） */
fun RobotStatesManager.isDampingModeState(): Boolean = motionStateLive.value == 2


/**
 * 步态相关。
 *
 * 所有步态判断均基于 [RobotStatesManager.gaitStateLive] 的十六进制状态值。
 * 开源版本仅保留常规模式下使用的基础步态判断。
 */
/** 基础平地步态（0x1001）。 */
fun RobotStatesManager.isGaitTypeBasicFlat(): Boolean = gaitStateLive.value == 0x1001

/** 基础楼梯步态（0x1003）。 */
fun RobotStatesManager.isGaitTypeBasicStair(): Boolean = gaitStateLive.value == 0x1003

/**
 * 电池相关
 * @see RobotStatesManager.batteryStatusLive
 */
/**
 * 获取后电池电量百分比（索引 0）。
 */
val RobotStatesManager.batteryBackPercent get() = batteryStatusLive.value?.getOrNull(0)?.BatteryLevel?.toIntOrNull()

/**
 * 获取前电池电量百分比（索引 1）。
 */
val RobotStatesManager.batteryFrontPercent get() = batteryStatusLive.value?.getOrNull(1)?.BatteryLevel?.toIntOrNull()

/**
 * 后电池是否有效（电量、电压、温度任一大于 0）。
 */
val RobotStatesManager.batteryBackEnable
    get() = batteryStatusLive.value?.getOrNull(0)?.enable() ?: false

/**
 * 后电池是否正在充电。
 *
 * 需同时满足：电池有效且 [BatteryStatusInfo.charge] 为 true。
 */
fun RobotStatesManager.batteryBackCharging() =
    batteryBackEnable && batteryStatusLive.value?.getOrNull(0)?.charge ?: false

/**
 * 前电池是否有效（电量、电压、温度任一大于 0）。
 */
val RobotStatesManager.batteryFrontEnable
    get() = batteryStatusLive.value?.getOrNull(1)?.enable() ?: false

/**
 * 前电池是否正在充电。
 *
 * 需同时满足：电池有效且 [BatteryStatusInfo.charge] 为 true。
 */
fun RobotStatesManager.batteryFrontCharging() =
    batteryFrontEnable && batteryStatusLive.value?.getOrNull(1)?.charge ?: false

/** 左/后电池是否有效 */
fun RobotStatesManager.leftBatteryEnable(): Boolean =
    batteryStatusLive.value?.getOrNull(0)?.enable() ?: false

/** 右/前电池是否有效 */
fun RobotStatesManager.rightBatteryEnable(): Boolean =
    batteryStatusLive.value?.getOrNull(1)?.enable() ?: false

/**
 * 判断该电池是否有效。
 *
 * 电池电量、电压、温度任一大于 0 时视为有效。
 */
fun BatteryStatusInfo.enable(): Boolean {
    return (BatteryLevel?.toFloatOrNull()?.toInt() ?: 0) > 0 || (Voltage?.toFloatOrNull()?.toInt()
        ?: 0) > 0 || (battery_temperature?.toFloatOrNull()?.toInt() ?: 0) > 0
}

/**
 * 运动状态相关。
 *
 * 基于 [RobotStatesManager.motionStatusInfoLive] 判断机器人是否在运动及运动幅度。
 */
/** 当前机器人是否正在移动。 */
fun RobotStatesManager.isMoving() = motionStatusInfoLive.value?.isMoving() ?: false

/** 获取当前运动幅度的归一化值（0~1）。 */
fun RobotStatesManager.movingValue() = motionStatusInfoLive.value?.movingValue() ?: 0f

/**
 * 补光灯相关。
 *
 * 基于 [RobotStatesManager.fillLightStatusLive] 判断前后补光灯开关状态。
 */
/** 前补光灯是否开启。 */
val RobotStatesManager.fillLightFrontOpen get() = fillLightStatusLive.value?.Front == 1

/** 后补光灯是否开启。 */
val RobotStatesManager.fillLightBackOpen get() = fillLightStatusLive.value?.Back == 1

/**
 * 节能模式 / 单电池模式相关。
 */
/** 当前是否为单电池节能模式。 */
fun RobotStatesManager.isSingleBatteryMode() = powerManagementStatusLive.value == 1

/**
 * 自主充电相关
 * 充电状态码定义：
 * 0x0000：空闲
 * 0x0001:前往电桩过程中
 * 0x0002:充电中
 * 0x0003:退出电桩过程中
 * 0x0004:充电桩异常
 * 0x0005:安全警报（在桩上但未充电）
 * 0x1000:异常
 */
/** 是否正在充电中（状态码 0x0002）。 */
fun RobotStatesManager.isAutoCharging() = autoChargeStateLive.value == 0x0002

/** 是否处于充电流程中（前往电桩/充电中/退出电桩）。 */
fun RobotStatesManager.isAutoChargingStart() =
    autoChargeStateLive.value == 0x0001 || autoChargeStateLive.value == 0x0002 || autoChargeStateLive.value == 0x0003

/** 是否可以开始自主充电（当前为空闲状态）。 */
fun RobotStatesManager.canStartAutoCharge() = isAutoChargeFree()

/** 当前充电状态是否空闲（0x0000）。 */
fun RobotStatesManager.isAutoChargeFree() = autoChargeStateLive.value == 0x0000

/** 是否可以停止自主充电（充电中0x0002或安全警报0x0005）。 */
fun RobotStatesManager.canStopAutoCharge() =
    autoChargeStateLive.value == 0x0002 || autoChargeStateLive.value == 0x0005

/** 是否可以取消充电（前往电桩过程中0x0001可取消）。 */
fun RobotStatesManager.canCancelAutoCharge() = autoChargeStateLive.value == 0x0001

/** 是否可以停止退桩（退出电桩过程中0x0003可停止）。 */
fun RobotStatesManager.canStopExitCharge() = autoChargeStateLive.value == 0x0003

/** 自主充电是否异常（0x0004充电桩异常或0x1000异常）。 */
fun RobotStatesManager.isAutoChargingError() =
    autoChargeStateLive.value == 0x0004 || autoChargeStateLive.value == 0x1000

/** 是否需要充电重置（异常状态需要重置）。 */
fun RobotStatesManager.needResetCharge() = isAutoChargingError()

/**
 * 使用模式相关。
 */
/** 当前使用模式值 */
val RobotStatesManager.robotMode get() = robotModeStateLive.value

/** 是否为辅助模式（模式值 2） */
fun RobotStatesManager.isAssistUseMode(): Boolean = robotModeStateLive.value == 2

/** 是否为导航/巡逻模式（模式值 1） */
fun RobotStatesManager.isPatrolUseMode(): Boolean = robotModeStateLive.value == 1

/** 是否为手动/常规模式（模式值 0） */
fun RobotStatesManager.isRegularyUseMode(): Boolean = robotModeStateLive.value == 0

/**
 * 运动状态信息扩展。
 *
 * 对 [MotionStatusInfo] 中速度信息的便捷判断和计算。
 */
/** 当前是否在移动（线速度或角速度超过阈值）。 */
fun MotionStatusInfo.isMoving(): Boolean =
    (LinearX?.toFloatOrNull()?.absoluteValue
        ?: 0f) > 0.25f || (LinearY?.toFloatOrNull()?.absoluteValue
        ?: 0f) > 0.25f || (OmegaZ?.toFloatOrNull()?.absoluteValue ?: 0f) > 1

/** 获取当前运动幅度的归一化值（0~1）。 */
fun MotionStatusInfo.movingValue(): Float =
    minOf(
        1f,
        maxOf(
            (LinearX?.toFloatOrNull() ?: 0f).absoluteValue,
            (LinearY?.toFloatOrNull() ?: 0f).absoluteValue,
            (OmegaZ?.toFloatOrNull() ?: 0f).absoluteValue
        )
    )

/**
 * 从 JSON 数组字符串解析电池列表（新协议格式）。
 *
 * JSON 格式为 [BatteryStatusInfo] 的数组。
 *
 * @param json JSON 数组字符串
 * @return 电池状态列表，解析失败返回 null
 */
internal fun formatBatteryList(json: String?): List<BatteryStatusInfo>? {
    if (json.isNullOrEmpty()) return null
    try {
        val batteryList: MutableList<BatteryStatusInfo> = ArrayList()
        val jsonArray = JSONArray(json)
        for (i in 0 until jsonArray.length()) {
            batteryList.add(Gson().fromJson(jsonArray.optString(i), BatteryStatusInfo::class.java))
        }
        LogUtils.v(
            "RobotStatesExpansion",
            "formatBatteryList() 解析电池列表成功, 共${batteryList.size}块电池"
        )
        return batteryList
    } catch (e: java.lang.Exception) {
        LogUtils.w("RobotStatesExpansion", "formatBatteryList() 电池列表解析失败: ${e.message}")
    }
    return null
}

/**
 * 从 JSON 对象字符串解析电池列表（旧协议格式）。
 *
 * JSON 包含 VoltageLeft、BatteryLevelLeft、battery_temperatureLeft、chargeLeft、serialLeft
 * 等字段，分别对应后电池和前电池。
 *
 * @param json JSON 对象字符串
 * @return 电池状态列表（索引 0=后电池，索引 1=前电池），解析失败返回 null
 */
internal fun formatBatteryJson(json: String?): List<BatteryStatusInfo>? {
    if (json.isNullOrEmpty()) return null
    try {
        val batteryList: MutableList<BatteryStatusInfo> = ArrayList()
        val jsonObject = JSONObject(json)
        batteryList.add(
            BatteryStatusInfo(
                jsonObject.optString("VoltageLeft"),
                jsonObject.optString("BatteryLevelLeft"),
                jsonObject.optString("battery_temperatureLeft"),
                jsonObject.optBoolean("chargeLeft"),
                jsonObject.optString("serialLeft")
            )
        )
        batteryList.add(
            BatteryStatusInfo(
                jsonObject.optString("VoltageRight"),
                jsonObject.optString("BatteryLevelRight"),
                jsonObject.optString("battery_temperatureRight"),
                jsonObject.optBoolean("chargeRight"),
                jsonObject.optString("serialRight")
            )
        )
        LogUtils.v("RobotStatesExpansion", "formatBatteryJson() 旧格式电池解析成功")
        return batteryList
    } catch (e: java.lang.Exception) {
        LogUtils.w("RobotStatesExpansion", "formatBatteryJson() 旧格式电池解析失败: ${e.message}")
    }
    return null
}

/**
 * 从 JSON 字符串解析设备温度信息，兼容新旧两种协议格式。
 *
 * ## 新协议格式
 * JSON 包含 Motor 和 Driver 数组字段，每个数组包含 16 个温度值。
 * 解析时会自动转换为对应的具名字段。
 *
 * ## 旧协议格式
 * JSON 包含 32 个具名字段（如 LeftFrontHipXMotor、LeftFrontHipXDriver 等），
 * 分别对应四条腿的各电机和驱动器温度。
 *
 * 优先级：新协议数据 > 旧协议数据
 *
 * @param json DeviceTemperature JSON 字符串
 * @return 设备温度信息对象，解析失败返回 null
 */
internal fun formatDeviceTemperature(json: String?): DeviceTemperatureInfo? {
    if (json.isNullOrEmpty()) return null
    try {
        val jsonObject = JSONObject(json)
        val temperatureInfo = DeviceTemperatureInfo()

        // 优先尝试解析新协议格式（Motor 和 Driver 数组），并转换为具名字段
        var hasNewProtocol = false
        if (jsonObject.has("Motor")) {
            val motorArray = jsonObject.optJSONArray("Motor")
            if (motorArray != null && motorArray.length() >= 16) {
                // 新协议 Motor 数组索引映射到具名字段（16个电机）
                // [0]LeftFrontHipX, [1]LeftFrontHipY, [2]LeftFrontKnee, [3]LeftFrontWheel,
                // [4]RightFrontHipX, [5]RightFrontHipY, [6]RightFrontKnee, [7]RightFrontWheel,
                // [8]LeftBackHipX, [9]LeftBackHipY, [10]LeftBackKnee, [11]LeftBackWheel,
                // [12]RightBackHipX, [13]RightBackHipY, [14]RightBackKnee, [15]RightBackWheel
                temperatureInfo.LeftFrontHipXMotor = motorArray.optString(0)
                temperatureInfo.LeftFrontHipYMotor = motorArray.optString(1)
                temperatureInfo.LeftFrontKneeMotor = motorArray.optString(2)
                temperatureInfo.LeftFrontWheelMotor = motorArray.optString(3)
                temperatureInfo.RightFrontHipXMotor = motorArray.optString(4)
                temperatureInfo.RightFrontHipYMotor = motorArray.optString(5)
                temperatureInfo.RightFrontKneeMotor = motorArray.optString(6)
                temperatureInfo.RightFrontWheelMotor = motorArray.optString(7)
                temperatureInfo.LeftBackHipXMotor = motorArray.optString(8)
                temperatureInfo.LeftBackHipYMotor = motorArray.optString(9)
                temperatureInfo.LeftBackKneeMotor = motorArray.optString(10)
                temperatureInfo.LeftBackWheelMotor = motorArray.optString(11)
                temperatureInfo.RightBackHipXMotor = motorArray.optString(12)
                temperatureInfo.RightBackHipYMotor = motorArray.optString(13)
                temperatureInfo.RightBackKneeMotor = motorArray.optString(14)
                temperatureInfo.RightBackWheelMotor = motorArray.optString(15)
                hasNewProtocol = true
            }
        }

        if (jsonObject.has("Driver")) {
            val driverArray = jsonObject.optJSONArray("Driver")
            if (driverArray != null && driverArray.length() >= 16) {
                // 新协议 Driver 数组索引映射到具名字段（16个驱动器）
                temperatureInfo.LeftFrontHipXDriver = driverArray.optString(0)
                temperatureInfo.LeftFrontHipYDriver = driverArray.optString(1)
                temperatureInfo.LeftFrontKneeDriver = driverArray.optString(2)
                temperatureInfo.LeftFrontWheelDriver = driverArray.optString(3)
                temperatureInfo.RightFrontHipXDriver = driverArray.optString(4)
                temperatureInfo.RightFrontHipYDriver = driverArray.optString(5)
                temperatureInfo.RightFrontKneeDriver = driverArray.optString(6)
                temperatureInfo.RightFrontWheelDriver = driverArray.optString(7)
                temperatureInfo.LeftBackHipXDriver = driverArray.optString(8)
                temperatureInfo.LeftBackHipYDriver = driverArray.optString(9)
                temperatureInfo.LeftBackKneeDriver = driverArray.optString(10)
                temperatureInfo.LeftBackWheelDriver = driverArray.optString(11)
                temperatureInfo.RightBackHipXDriver = driverArray.optString(12)
                temperatureInfo.RightBackHipYDriver = driverArray.optString(13)
                temperatureInfo.RightBackKneeDriver = driverArray.optString(14)
                temperatureInfo.RightBackWheelDriver = driverArray.optString(15)
                hasNewProtocol = true
            }
        }

        // 如果没有新协议数据，再解析旧协议格式（32个具名字段）
        if (!hasNewProtocol) {
            // 左前腿
            temperatureInfo.LeftFrontHipXMotor = jsonObject.optString("LeftFrontHipXMotor")
            temperatureInfo.LeftFrontHipXDriver = jsonObject.optString("LeftFrontHipXDriver")
            temperatureInfo.LeftFrontHipYMotor = jsonObject.optString("LeftFrontHipYMotor")
            temperatureInfo.LeftFrontHipYDriver = jsonObject.optString("LeftFrontHipYDriver")
            temperatureInfo.LeftFrontKneeMotor = jsonObject.optString("LeftFrontKneeMotor")
            temperatureInfo.LeftFrontKneeDriver = jsonObject.optString("LeftFrontKneeDriver")
            temperatureInfo.LeftFrontWheelMotor = jsonObject.optString("LeftFrontWheelMotor")
            temperatureInfo.LeftFrontWheelDriver = jsonObject.optString("LeftFrontWheelDriver")

            // 右前腿
            temperatureInfo.RightFrontHipXMotor = jsonObject.optString("RightFrontHipXMotor")
            temperatureInfo.RightFrontHipXDriver = jsonObject.optString("RightFrontHipXDriver")
            temperatureInfo.RightFrontHipYMotor = jsonObject.optString("RightFrontHipYMotor")
            temperatureInfo.RightFrontHipYDriver = jsonObject.optString("RightFrontHipYDriver")
            temperatureInfo.RightFrontKneeMotor = jsonObject.optString("RightFrontKneeMotor")
            temperatureInfo.RightFrontKneeDriver = jsonObject.optString("RightFrontKneeDriver")
            temperatureInfo.RightFrontWheelMotor = jsonObject.optString("RightFrontWheelMotor")
            temperatureInfo.RightFrontWheelDriver = jsonObject.optString("RightFrontWheelDriver")

            // 左后腿
            temperatureInfo.LeftBackHipXMotor = jsonObject.optString("LeftBackHipXMotor")
            temperatureInfo.LeftBackHipXDriver = jsonObject.optString("LeftBackHipXDriver")
            temperatureInfo.LeftBackHipYMotor = jsonObject.optString("LeftBackHipYMotor")
            temperatureInfo.LeftBackHipYDriver = jsonObject.optString("LeftBackHipYDriver")
            temperatureInfo.LeftBackKneeMotor = jsonObject.optString("LeftBackKneeMotor")
            temperatureInfo.LeftBackKneeDriver = jsonObject.optString("LeftBackKneeDriver")
            temperatureInfo.LeftBackWheelMotor = jsonObject.optString("LeftBackWheelMotor")
            temperatureInfo.LeftBackWheelDriver = jsonObject.optString("LeftBackWheelDriver")

            // 右后腿
            temperatureInfo.RightBackHipXMotor = jsonObject.optString("RightBackHipXMotor")
            temperatureInfo.RightBackHipXDriver = jsonObject.optString("RightBackHipXDriver")
            temperatureInfo.RightBackHipYMotor = jsonObject.optString("RightBackHipYMotor")
            temperatureInfo.RightBackHipYDriver = jsonObject.optString("RightBackHipYDriver")
            temperatureInfo.RightBackKneeMotor = jsonObject.optString("RightBackKneeMotor")
            temperatureInfo.RightBackKneeDriver = jsonObject.optString("RightBackKneeDriver")
            temperatureInfo.RightBackWheelMotor = jsonObject.optString("RightBackWheelMotor")
            temperatureInfo.RightBackWheelDriver = jsonObject.optString("RightBackWheelDriver")
        }

        LogUtils.v(
            "RobotStatesExpansion",
            "formatDeviceTemperature() 设备温度解析成功, 新协议=$hasNewProtocol"
        )
        return temperatureInfo
    } catch (e: java.lang.Exception) {
        LogUtils.w(
            "RobotStatesExpansion",
            "formatDeviceTemperature() 设备温度解析失败: ${e.message}"
        )
    }
    return null
}

/**
 * 从 JSON 字符串解析电机/关节状态信息，兼容新旧两种协议格式。
 *
 * ## 新协议格式
 * JSON 包含 Joint 数组字段，包含 16 个值（关节位置与轮子转速）。
 * 解析时会自动转换为对应的具名字段。
 *
 * ## 旧协议格式
 * JSON 包含 16 个具名字段（如 LeftFrontHipX、LeftFrontHipY 等），
 * 分别对应四条腿的各关节位置（HipX/HipY/Knee）和轮子转速（Wheel）。
 *
 * 优先级：新协议数据 > 旧协议数据
 *
 * @param json MotorStatus JSON 字符串
 * @return 电机/关节状态信息对象，解析失败返回 null
 */
internal fun formatMotorStatus(json: String?): MotorStatusInfo? {
    if (json.isNullOrEmpty()) return null
    try {
        val jsonObject = JSONObject(json)
        val motorStatusInfo = MotorStatusInfo()

        // 优先尝试解析新协议格式（Joint 数组），并转换为具名字段
        var hasNewProtocol = false
        if (jsonObject.has("Joint")) {
            val jointArray = jsonObject.optJSONArray("Joint")
            if (jointArray != null && jointArray.length() >= 16) {
                // 新协议 Joint 数组索引映射到具名字段（16个关节）
                // [0]LeftFrontHipX, [1]LeftFrontHipY, [2]LeftFrontKnee, [3]LeftFrontWheel,
                // [4]RightFrontHipX, [5]RightFrontHipY, [6]RightFrontKnee, [7]RightFrontWheel,
                // [8]LeftBackHipX, [9]LeftBackHipY, [10]LeftBackKnee, [11]LeftBackWheel,
                // [12]RightBackHipX, [13]RightBackHipY, [14]RightBackKnee, [15]RightBackWheel
                motorStatusInfo.LeftFrontHipX = jointArray.optString(0)
                motorStatusInfo.LeftFrontHipY = jointArray.optString(1)
                motorStatusInfo.LeftFrontKnee = jointArray.optString(2)
                motorStatusInfo.LeftFrontWheel = jointArray.optString(3)
                motorStatusInfo.RightFrontHipX = jointArray.optString(4)
                motorStatusInfo.RightFrontHipY = jointArray.optString(5)
                motorStatusInfo.RightFrontKnee = jointArray.optString(6)
                motorStatusInfo.RightFrontWheel = jointArray.optString(7)
                motorStatusInfo.LeftBackHipX = jointArray.optString(8)
                motorStatusInfo.LeftBackHipY = jointArray.optString(9)
                motorStatusInfo.LeftBackKnee = jointArray.optString(10)
                motorStatusInfo.LeftBackWheel = jointArray.optString(11)
                motorStatusInfo.RightBackHipX = jointArray.optString(12)
                motorStatusInfo.RightBackHipY = jointArray.optString(13)
                motorStatusInfo.RightBackKnee = jointArray.optString(14)
                motorStatusInfo.RightBackWheel = jointArray.optString(15)
                hasNewProtocol = true
            }
        }

        // 如果没有新协议数据，再解析旧协议格式（16个具名字段）
        if (!hasNewProtocol) {
            // 左前腿
            motorStatusInfo.LeftFrontHipX = jsonObject.optString("LeftFrontHipX")
            motorStatusInfo.LeftFrontHipY = jsonObject.optString("LeftFrontHipY")
            motorStatusInfo.LeftFrontKnee = jsonObject.optString("LeftFrontKnee")
            motorStatusInfo.LeftFrontWheel = jsonObject.optString("LeftFrontWheel")

            // 右前腿
            motorStatusInfo.RightFrontHipX = jsonObject.optString("RightFrontHipX")
            motorStatusInfo.RightFrontHipY = jsonObject.optString("RightFrontHipY")
            motorStatusInfo.RightFrontKnee = jsonObject.optString("RightFrontKnee")
            motorStatusInfo.RightFrontWheel = jsonObject.optString("RightFrontWheel")

            // 左后腿
            motorStatusInfo.LeftBackHipX = jsonObject.optString("LeftBackHipX")
            motorStatusInfo.LeftBackHipY = jsonObject.optString("LeftBackHipY")
            motorStatusInfo.LeftBackKnee = jsonObject.optString("LeftBackKnee")
            motorStatusInfo.LeftBackWheel = jsonObject.optString("LeftBackWheel")

            // 右后腿
            motorStatusInfo.RightBackHipX = jsonObject.optString("RightBackHipX")
            motorStatusInfo.RightBackHipY = jsonObject.optString("RightBackHipY")
            motorStatusInfo.RightBackKnee = jsonObject.optString("RightBackKnee")
            motorStatusInfo.RightBackWheel = jsonObject.optString("RightBackWheel")
        }

        LogUtils.v(
            "RobotStatesExpansion",
            "formatMotorStatus() 电机状态解析成功, 新协议=$hasNewProtocol"
        )
        return motorStatusInfo
    } catch (e: java.lang.Exception) {
        LogUtils.w("RobotStatesExpansion", "formatMotorStatus() 电机状态解析失败: ${e.message}")
    }
    return null
}


