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

import com.robotprotocolsdk.message.CommandId
import com.robotprotocolsdk.message.CommandType
import com.robotprotocolsdk.state.BatteryStatusInfo
import com.robotprotocolsdk.state.CpuStatusInfo
import com.robotprotocolsdk.state.DeviceEnableStatusInfo
import com.robotprotocolsdk.state.DeviceTemperatureInfo
import com.robotprotocolsdk.state.LedStatusInfo
import com.robotprotocolsdk.state.MotionStatusInfo
import com.robotprotocolsdk.state.MotorStatusInfo
import com.robotstate.livedata.AutoResetMutableLiveData
import com.robotstate.livedata.FilterMutableLiveData
import com.robotstate.livedata.map
import com.robotstate.util.LogUtils
import com.google.gson.Gson
import org.json.JSONObject

/**
 * 机器人状态集中管理器。
 *
 * 保存机器人所有上报状态（电池、运动姿态、步态、温度、设备使能等），
 * 每个状态都以 LiveData 形式对外暴露，Activity/Fragment 直接 observe 即可实时更新 UI。
 *
 * ## 使用示例
 * ```kotlin
 * // 观察连接状态
 * RobotStatesManager.robotConnectStatus.observe(this) { connected -> ... }
 *
 * // 观察运动姿态（0=空闲, 1=站立, 4=趴下, 17=RL控制）
 * RobotStatesManager.motionStateLive.observe(this) { state -> ... }
 *
 * // 业务判断（详见 RobotStatesExpansion.kt）
 * val canControl = RobotStatesManager.controlEnable()
 * val isStanding = RobotStatesManager.isStandUpState()
 * ```
 *
 * 状态数据由 [RobotSdkManager] 通过 [parseResponse] 自动解析填充，无需手动调用。
 */
object RobotStatesManager {
     val TAG: String = RobotStatesManager::class.java.simpleName

    /** 机器人网络连接状态（true=已连接） */
    val robotConnectStatus = FilterMutableLiveData<Boolean>(false)

    /**
     * 运动姿态切换
     * @param RobotMotionState
     * -1:运动未启动状态
     * 0:WaitingForStand(空闲状态)
     * 1:StandingUp(站立状态)
     * 2:JointDamping(关节阻尼状态(软急停))
     * 3:StartDamping(开机阻尼状态)
     * 4:LieDown(趴下状态)
     * 5:SetZero(标零状态)
     * 17:RLControlMode(RL控制模式)
     */
    val motionStateLive = FilterMutableLiveData<Int?>(null)

    //硬急停状态（1=急停中，0=正常）
    val hardwareEmergencyStopStateLive = FilterMutableLiveData<Int?>(null)


    // 软急停状态：motionState == 2（由 motionStateLive 自动派生）
    val jointDampingMotionStateLive = motionStateLive.map { it == 2 }

    /**
     * 步态切换
     * @param RobotGait
     *  0x1001：BasicFlat——基础模式---平地
     *  0x1003：BasicStair——基础模式---楼梯
     */
    val gaitStateLive = FilterMutableLiveData<Int?>(null)

    // 机器人异常状态消息（JSON 字符串格式）
    val errorStatusInfoLive = FilterMutableLiveData<String?>()

    // 电池电量信息列表（多电池场景，每个元素为一块电池的状态）
    val batteryStatusLive = FilterMutableLiveData<List<BatteryStatusInfo?>?>(null)

    // 运动详情状态（姿态角、速度、高度等，详见 MotionStatusInfo）
    val motionStatusInfoLive = FilterMutableLiveData<MotionStatusInfo?>(null)

    // 电机/关节状态（各关节位置及轮子实时转速，详见 MotorStatusInfo）
    val motorStatusInfoLive = FilterMutableLiveData<MotorStatusInfo?>(null)

    // 温度信息（各电机、各驱动器温度，CPU 最高温度）
    val temperatureStateLive = FilterMutableLiveData<DeviceTemperatureInfo?>(null)

    // 补光灯状态（前/后补光灯的开关状态）
    val fillLightStatusLive = FilterMutableLiveData<LedStatusInfo.FillBean?>(null)

    // 电源管理模式（0=常规模式，1=单电池模式）
    val powerManagementStatusLive = FilterMutableLiveData<Int?>(null)

    // 各主机 CPU 状态
    val cpuStatusLive = FilterMutableLiveData<CpuStatusInfo?>(null)

    // 充电状态（0=空闲, 1=前往电桩, 2=充电中, 3=退出电桩, 4=异常, 5=在桩未充电）
    val autoChargeStateLive = FilterMutableLiveData<Int?>(null)

    // 当前机器人使用模式（0=手动模式，1=导航模式，2=辅助模式）
    val robotModeStateLive = FilterMutableLiveData<Int?>(null)

    // 设备使能开关状态（雷达、摄像头等）
    val deviceEnableStatusLive = FilterMutableLiveData<DeviceEnableStatusInfo?>(null)

    /**
     * 断连后重置所有机器人状态。
     *
     * 将各 LiveData 值重置为 null 或初始值，建议在机器人连接断开后调用，
     * 避免旧状态残留导致 UI 显示错误。
     *
     * 注意：硬急停状态（[hardwareEmergencyStopStateLive]）断连后不清除，
     * 用于显示应急恢复中直到重连成功。
     */
    fun resetStates() {
        LogUtils.i(TAG, "resetStates() 断连后重置所有机器人状态")
        motionStateLive.postValue(null)
        gaitStateLive.postValue(null)
        autoChargeStateLive.postValue(null)
        motionStatusInfoLive.postValue(null)
        motorStatusInfoLive.postValue(null)
        temperatureStateLive.postValue(null)
        batteryStatusLive.postValue(null)
        fillLightStatusLive.postValue(null)
        powerManagementStatusLive.postValue(null)
        errorStatusInfoLive.postValue(null)
        robotModeStateLive.postValue(null)
//        hardwareEmergencyStopStateLive.postValue(null)//断连后不清除硬急停状态 需要显示应急恢复中 直到重连成功
        deviceEnableStatusLive.postValue(null)
        cpuStatusLive.postValue(null)
        // 断连时重置异常管理器
        com.robotstate.error.RobotErrorManager.resetStates()
    }

    /**
     * 解析机器人返回的状态消息 JSON 字符串。
     *
     * 根据消息类型（Type + Command）分发到对应的 LiveData 更新逻辑。
     * 支持的类型包括：运控状态上报、设备状态上报、基础状态上报、异常状态上报、心跳等。
     *
     * @param responseJsonString 机器人返回的 JSON 格式字符串
     * @param onHeartbeatReceive 解析到心跳包时的回调，可用于触发心跳响应
     */
    fun parseResponse(responseJsonString: String, onHeartbeatReceive: (() -> Unit)? = null) {
        try {
            val responseJson = JSONObject(responseJsonString)
            val patrolDevice = responseJson.optJSONObject("PatrolDevice") ?: return
            val type = patrolDevice.optInt("Type")
            val command = patrolDevice.optInt("Command")
            val commandType = CommandType(type, command)

            when (commandType) {
                CommandId.ROBOT_MOTION_STATE_MSG_ID,
                CommandId.ROBOT_DEVICE_STATE_MSG_ID,
                CommandId.ROBOT_BASE_STATE_MSG_ID -> {
                    parseRobotState(patrolDevice.optJSONObject("Items"))
                }
                CommandId.ROBOT_ERROR_STATE_MSG_ID -> {
                    safePost("ErrorStatus") {
                        errorStatusInfoLive.postValue(patrolDevice.optString("Items"))
                    }
                }
                CommandId.HEAT_MSG_ID -> {
                    onHeartbeatReceive?.invoke()
                }
                else -> {
                    parseRobotState(patrolDevice.optJSONObject("Items"))
                    LogUtils.v(TAG, "parseResponse() 收到未识别的消息类型: type=$type, command=$command $responseJson")
                }
            }
        } catch (e: Exception) {
            LogUtils.e(TAG, "parseResponse() 状态解析异常: ${e.message}", e)
        }
    }

    // region 状态解析私有方法（将原 parseResponse 中的重复逻辑提取出来）

    /**
     * 解析机器人综合状态消息中的各个子状态。
     *
     * 依次解析：BasicStatus（基础状态）、MotionStatus（运动详情）、
     * DeviceTemperature（温度）、BatteryList/BatteryStatus（电池）、Led（补光灯）、
     * DevEnable（设备使能）、CPU（主机状态）。
     *
     * @param items 状态消息中的 Items JSON 对象
     */
    private fun parseRobotState(items: JSONObject?) {
        LogUtils.v(TAG, "parseRobotState() 处理消息：$items")

        if (items == null) return
        parseBasicStatus(items.optJSONObject("BasicStatus"))
        parseMotionStatus(items.optString("MotionStatus"))
        parseMotorStatus(items.optString("MotorStatus"))
        parseDeviceTemperature(items.optString("DeviceTemperature"))
        parseBatteryStatus(items)
        parseLedStatus(items.optString("Led"))
        parseDevEnable(items.optString("DevEnable"))
        parseCpuStatus(items.optString("CPU"))
    }

    /**
     * 解析基础状态（BasicStatus），包含运动姿态、步态、充电、急停等核心状态。
     *
     * @param basicStatus BasicStatus JSON 对象
     */
    private fun parseBasicStatus(basicStatus: JSONObject?) {
        if (basicStatus == null) return
        safePost("BasicStatus") {
            motionStateLive.postValue(basicStatus.optInt("MotionState"))
            gaitStateLive.postValue(basicStatus.optInt("Gait"))
            autoChargeStateLive.postValue(basicStatus.optInt("Charge"))
            hardwareEmergencyStopStateLive.postValue(basicStatus.optInt("HES"))
            robotModeStateLive.postValue(basicStatus.optInt("ControlUsageMode"))
            powerManagementStatusLive.postValue(basicStatus.optInt("PowerManagement"))
        }
    }

    /**
     * 解析运动详情状态（MotionStatus），包含姿态角、速度、高度等信息。
     *
     * @param motionStatus MotionStatus JSON 字符串
     */
    private fun parseMotionStatus(motionStatus: String) {
        if (motionStatus.isEmpty()) return
        safePost("MotionStatus") {
            motionStatusInfoLive.postValue(
                Gson().fromJson(motionStatus, MotionStatusInfo::class.java)
            )
        }
    }

    /**
     * 解析电机/关节状态（MotorStatus），包含各关节位置及轮子实时转速数据。
     *
     * 兼容新旧两种协议格式：
     * - 新协议：Joint 数组格式
     * - 旧协议：具名字段格式（如 LeftFrontHipX 等）
     *
     * @param motorStatus MotorStatus JSON 字符串
     */
    private fun parseMotorStatus(motorStatus: String) {
        if (motorStatus.isEmpty()) return
        safePost("MotorStatus") {
            motorStatusInfoLive.postValue(formatMotorStatus(motorStatus))
        }
    }

    /**
     * 解析设备温度状态（DeviceTemperature），包含电机和驱动器温度。
     *
     * 兼容新旧两种协议格式：
     * - 新协议：Motor 和 Driver 数组格式
     * - 旧协议：具名字段格式（如 LeftFrontHipXMotor 等）
     *
     * @param deviceTemperature DeviceTemperature JSON 字符串
     */
    private fun parseDeviceTemperature(deviceTemperature: String) {
        if (deviceTemperature.isEmpty()) return
        safePost("DeviceTemperature") {
            temperatureStateLive.postValue(formatDeviceTemperature(deviceTemperature))
        }
    }

    /**
     * 解析电池状态，兼容新旧两种协议格式。
     *
     * - 新协议：BatteryList 字段，JSON 数组格式
     * - 旧协议：BatteryStatus 字段，JSON 对象格式
     *
     * @param items 包含 BatteryList 或 BatteryStatus 的 JSON 对象
     */
    private fun parseBatteryStatus(items: JSONObject) {
        safePost("BatteryStatus") {
            when {
                items.has("BatteryList") -> {
                    batteryStatusLive.postValue(formatBatteryList(items.optString("BatteryList")))
                }
                items.has("BatteryStatus") -> {
                    batteryStatusLive.postValue(formatBatteryJson(items.optString("BatteryStatus")))
                }
            }
        }
    }

    /**
     * 解析补光灯状态（Led）。
     *
     * @param led Led JSON 字符串
     */
    private fun parseLedStatus(led: String) {
        if (led.isEmpty()) return
        safePost("LedStatus") {
            fillLightStatusLive.postValue(
                Gson().fromJson(led, LedStatusInfo::class.java).Fill
            )
        }
    }

    /**
     * 解析设备使能状态（DevEnable），包含雷达、摄像头、GPS 等开关状态。
     *
     * @param deviceEnable DevEnable JSON 字符串
     */
    private fun parseDevEnable(deviceEnable: String) {
        if (deviceEnable.isEmpty()) return
        safePost("DevEnable") {
            deviceEnableStatusLive.postValue(
                Gson().fromJson(deviceEnable, DeviceEnableStatusInfo::class.java)
            )
        }
    }

    /**
     * 解析各主机 CPU 状态。
     *
     * @param cpuJson CPU JSON 字符串
     */
    private fun parseCpuStatus(cpuJson: String) {
        if (cpuJson.isEmpty()) return
        safePost("CPU") {
            cpuStatusLive.postValue(
                Gson().fromJson(cpuJson, CpuStatusInfo::class.java)
            )
        }
    }

    /**
     * 安全的 LiveData postValue 包装，自动捕获异常并记录日志。
     *
     * 所有解析方法均通过此函数发布数据，避免每个解析点重复写 try-catch。
     *
     * @param fieldName 字段名称，用于日志标识
     * @param action 要执行的数据发布操作
     */
    private inline fun safePost(fieldName: String, action: () -> Unit) {
        try {
            action()
        } catch (e: Exception) {
            LogUtils.w(TAG, "safePost() 解析[$fieldName]时发生异常: ${e.message}")
        }
    }

    // endregion
}

/**
 * 大端序(高位在前低位在后)ByteArray转Int
 */
fun ByteArray.toInt(offset: Int = 0): Int {
    var value = 0
    if (size >= offset + 4)
        for (i in 0 until minOf(size, 4)) {
            value = value shl 8
            value = value or ((this[offset + i].toInt()) and 0xFF)
        }
    return value
}

/**
 * Int转大端序(高位在前低位在后)ByteArray
 */
fun Int.toByteArrayBigEndian(): ByteArray {
    val byteValue = ByteArray(4)
    byteValue[0] = (this ushr 24 and 0xFF).toByte()
    byteValue[1] = (this ushr 16 and 0xFF).toByte()
    byteValue[2] = (this ushr 8 and 0xFF).toByte()
    byteValue[3] = (this and 0xFF).toByte()
    return byteValue
}
