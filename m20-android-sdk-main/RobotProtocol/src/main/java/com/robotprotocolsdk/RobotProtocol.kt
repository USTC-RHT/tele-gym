/*
 * Copyright 2026 Hangzhou Yunshenchu Technology Co., Ltd.
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 */

package com.robotprotocolsdk

import com.robotprotocolsdk.message.CommandId
import com.robotprotocolsdk.message.CommandType
import com.robotprotocolsdk.message.Head
import com.robotprotocolsdk.message.Message
import com.robotprotocolsdk.util.LogUtils
import java.math.BigDecimal
import java.math.RoundingMode
import java.time.LocalDateTime
import java.time.format.DateTimeFormatter

/**
 * 机器人通信协议消息工厂，统一封装所有通信协议的消息构建方法。
 *
 * 调用方只需传入业务参数，即可返回可直接发送的 [Message] 实例。
 * 本类不依赖任何连接层或业务层类型，可在协议模块中独立使用。
 *
 * 与业务层 [MessageUtils] 的关系：
 * [RobotProtocol] 提供所有通用协议消息的构建方法；
 * [MessageUtils] 在业务层扩展了少数依赖业务类（如 PatrolTask、PhysicalKeyBase）的工厂方法。
 */
object RobotProtocol {

    /** 日期时间格式化器，用于消息中的 Time 字段，格式为 yyyy-MM-dd HH:mm:ss */
    private val dateTimeFormatter: DateTimeFormatter by lazy {
        DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss")
    }

    /** 心跳消息 */
    fun heartBeatMsg(): Message = getMessage(CommandId.HEAT_MSG_ID)

    /** 查询机器狗异常状态 */
    fun queryRobotErrorState(): Message = getMessage(CommandId.ROBOT_ERROR_STATE_MSG_ID)

    /**
     * 运动姿态切换
     * @param motion 运动姿态参数
     * -2: 失能软急停
     * -1: 运动未启动状态
     *  0: WaitingForStand(空闲状态)
     *  1: StandingUp(站立状态)
     *  2: JointDamping(关节阻尼状态/软急停)
     *  3: StartDamping(开机阻尼状态)
     *  4: LieDown(趴下状态)
     *  5: SetZero(标零状态)
     * 17: RL控制模式
     */
    fun motionMsg(motion: Int): Message =
        getMessage(CommandId.MOTION_MSG_ID, hashMapOf("MotionParam" to motion))

    /** 发送软急停指令（关节阻尼） */
    fun motionJointsDumpingMsg(): Message =
        getMessage(CommandId.MOTION_MSG_ID, hashMapOf("MotionParam" to 2))

    /** 起立指令 */
    fun standUpMsg(): Message =
        getMessage(CommandId.MOTION_MSG_ID, hashMapOf("MotionParam" to 1))

    /** 趴下指令 */
    fun sitDownMsg(): Message =
        getMessage(CommandId.MOTION_MSG_ID, hashMapOf("MotionParam" to 4))

    /**
     * 步态切换
     * @param gait 步态参数，常见值：
     * 0x1001: BasicFlat——基础模式-平地
     * 0x1002: BasicPlat——基础模式-高台
     * 0x1003: BasicStair——基础模式-楼梯
     * 0x3002: NaviFlat——导航模式-平地
     * 0x3003: NaviStair——导航模式-楼梯
     */
    fun gaitMsg(gait: Int): Message =
        getMessage(CommandId.GAIT_MSG_ID, hashMapOf("GaitParam" to gait))

    /**
     * 预设步态快捷方法集合。
     *
     * 每个方法对应一种固定步态值，内部均委托 [gaitMsg] 实现。
     * 开源版本仅保留常规模式下使用的基础步态。
     */
    // region 预设步态快捷方法
    /** 基础模式-平地步态 */
    fun gaitTypeBasicFlatMsg(): Message = gaitMsg(0x1001)

    /** 基础模式-楼梯步态 */
    fun gaitTypeBasicStairMsg(): Message = gaitMsg(0x1003)
    // endregion

    /**
     * 充电指令集合。
     *
     * Charge 参数含义：
     * - 1：请求开始充电
     * - 0：请求结束充电（退出充电）
     * - 2：清除充电状态，恢复到空闲状态（重置）
     * - 3：取消充电（取消前往电桩）
     * - 4：停止退桩（停止退出电桩）
     */
    // region 充电指令
    /** 开始充电（Charge = 1） */
    fun startChargeMsg(): Message = getMessage(CommandId.CHARGE_MSG_ID, hashMapOf("Charge" to 1))

    /** 结束充电/退出充电（Charge = 0） */
    fun stopChargeMsg(): Message = getMessage(CommandId.CHARGE_MSG_ID, hashMapOf("Charge" to 0))

    /** 清除充电状态，恢复到空闲状态/充电重置（Charge = 2） */
    fun resetChargeMsg(): Message = getMessage(CommandId.CHARGE_MSG_ID, hashMapOf("Charge" to 2))

    /** 取消充电/取消前往电桩（Charge = 3） */
    fun cancelChargeMsg(): Message = getMessage(CommandId.CHARGE_MSG_ID, hashMapOf("Charge" to 3))

    /** 停止退桩/停止退出电桩（Charge = 4） */
    fun stopExitChargeMsg(): Message = getMessage(CommandId.CHARGE_MSG_ID, hashMapOf("Charge" to 4))
    // endregion

    /** 补光灯控制指令 */
    fun fillLightControlMsg(
        frontLightEnable: Boolean? = null,
        backLightEnable: Boolean? = null
    ): Message =
        getMessage(CommandId.FILL_LIGHT_MSG_ID, hashMapOf<String, Any>().apply {
            frontLightEnable?.let { enable -> put("Front", if (enable) 1 else 0) }
            backLightEnable?.let { enable -> put("Back", if (enable) 1 else 0) }
        })

    /** 使用模式切换 */
    fun changeRobotUseModeMsg(useMode: Int): Message =
        getMessage(CommandId.USE_MODE_MSG_ID, hashMapOf("Mode" to useMode))


    /**
     * 六轴轴指令核心方法
     *
     * 所有轴值范围 -1.0 ~ 1.0，不传默认为 0。
     * 机器人坐标系：前方 X+，左方 Y+，上方 Z+，
     * Yaw 俯视图逆时针为正，Roll 前视图逆时针为正，Pitch 左侧视图逆时针为正。
     *
     * @param x     前后方向（向前为正）
     * @param y     左右方向（向左为正）
     * @param z     上下方向（向上为正）
     * @param yaw   偏航角（俯视图逆时针为正）
     * @param roll  横滚角（前视图逆时针为正）
     * @param pitch 俯仰角（左侧视图逆时针为正）
     * @return 组装完成的轴指令 Message
     */
    fun axisActionMsg(
        x: Float = 0f,
        y: Float = 0f,
        z: Float = 0f,
        yaw: Float = 0f,
        roll: Float = 0f,
        pitch: Float = 0f
    ): Message {
        val map = HashMap<String, Any>()
        map["X"] = x.toDouble().newScale(2).between(-1f, 1f)
        map["Y"] = y.toDouble().newScale(2).between(-1f, 1f)
        map["Z"] = z.toDouble().newScale(2).between(-1f, 1f)
        map["Yaw"] = yaw.toDouble().newScale(2).between(-1f, 1f)
        map["Roll"] = roll.toDouble().newScale(2).between(-1f, 1f)
        map["Pitch"] = pitch.toDouble().newScale(2).between(-1f, 1f)
        return getMessage(CommandId.AXIXS_ACTION_MSG_ID, map)
    }

    // region 工具方法
    /**
     * 将 Float 值限制在 [minValue, maxValue] 范围内。
     * @param minValue 最小值，默认 -1
     * @param maxValue 最大值，默认 1
     * @return 限制后的值
     */
    private fun Float.between(minValue: Float = -1f, maxValue: Float = 1f): Float {
        return if (this > maxValue) maxValue else if (this < minValue) minValue else this
    }

    /**
     * 对 Double 值按指定精度四舍五入后转为 Float。
     * @param newScale 小数位数，默认 2
     * @return 四舍五入后的 Float 值
     */
    private fun Double.newScale(newScale: Int = 2): Float {
        return BigDecimal(this).setScale(newScale, RoundingMode.HALF_DOWN).toFloat()
    }

    /**
     * 消息构建核心方法，所有公开工厂方法及自定义协议均委托此方法。
     *
     * 组装标准协议格式：
     * ```
     * {
     *   "PatrolDevice": {
     *     "Type": command.type,
     *     "Command": command.command,
     *     "Time": "yyyy-MM-dd HH:mm:ss",
     *     "Items": dataMap
     *   }
     * }
     * ```
     *
     * 业务层可通过此方法构建自定义协议消息，再通过
     * [com.robotstate.RobotSdkManager.sendCustomMessage] 发送，
     * 无需修改 SDK 即可支持新增协议。
     *
     * @param command 命令类型，业务层可通过 CommandType(type, command) 构造
     * @param dataMap 业务数据键值对
     * @return 组装完成的 [Message] 实例
     */
    fun getMessage(
        command: CommandType,
        dataMap: Map<String, Any> = emptyMap()
    ): Message {
        val patrolDeviceMap = hashMapOf(
            "Type" to command.type,
            "Command" to command.command,
            "Time" to LocalDateTime.now().format(dateTimeFormatter),
            "Items" to dataMap
        )
        val bodyParms = hashMapOf("PatrolDevice" to patrolDeviceMap)
        if (CommandId.isHighFrequencyCommand(command)) {
            LogUtils.v("RobotProtocol", "发送高频协议, command=$command, body=$bodyParms")
        } else {
            LogUtils.i("RobotProtocol", "发送协议, command=$command, body=$bodyParms")
        }
        return Message(head = Head.newHead(), bodyParms = bodyParms, commandType = command)
    }
    // endregion
}
