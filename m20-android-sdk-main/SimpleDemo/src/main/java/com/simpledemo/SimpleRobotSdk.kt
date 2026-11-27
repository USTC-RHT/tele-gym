/*
 * Copyright 2026 Hangzhou Yunshenchu Technology Co., Ltd.
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 */

package com.simpledemo

import android.content.Context
import androidx.lifecycle.LifecycleCoroutineScope
import com.google.gson.Gson
import com.google.gson.reflect.TypeToken
import com.robotconnectudp.connection.UdpConnection
import com.robotprotocolsdk.protocol.JsonProtocolConverter
import com.robotstate.AxisData
import com.robotstate.RobotSdkManager
import com.simpledemo.SimpleRobotSdk.setAxisDataProvider
import com.simpledemo.util.LogUtils

/**
 * SimpleDemo 的 SDK 入口，负责初始化 RobotSdkManager。
 *
 * ## 职责说明
 * - 初始化 [RobotSdkManager]（机器人通信 + 状态管理）
 * - 提供轴指令数据提供函数的设置接口，供 ControlActivity 通过虚拟摇杆设置
 * - 实现六轴轴指令归零去重机制（所有轴为0时只发送一次）
 *
 * ## 使用方式
 * ```kotlin
 * // MainActivity.onCreate —— 整个 App 只初始化一次
 * SimpleRobotSdk.init(this, lifecycleScope)
 *
 * // 每个 Activity.onResume
 * SimpleRobotSdk.checkConnectStates()
 *
 * // MainActivity.onDestroy —— 整个 App 只释放一次
 * SimpleRobotSdk.release()
 * ```
 *
 * ## 配置 IP 地址
 * 默认 IP 从 [IpConfig] 读取，如需修改请编辑 IpConfig.kt。
 *
 * ## 摇杆到六轴的映射
 * - 移动模式：左Y→X(前)，左X→Y(左)，右Y→Z(上)，右X→Yaw(偏航)
 * - 站立模式：右Y→Z(上)，右X→Yaw(偏航)，左X→Roll(横滚)，左Y→Pitch(俯仰)
 */
object SimpleRobotSdk {

    private const val TAG = "SimpleRobotSdk"
    private val gson = Gson()

    /** 上一次轴指令是否已归零，用于归零去重：所有轴为0时只在首次归零时发送一次 */
    private var lastAxisWasZero = false

    /** SDK 是否已初始化 */
    private var isInitialized = false

    /**
     * 初始化 SDK。
     *
     * 内部依次完成：
     * 1. 创建 UDP 连接实例（JsonProtocolConverter）
     * 2. 初始化机器人连接（RobotSdkManager），启动心跳(200ms)和轴指令(80ms)定时发送
     *
     * **注意事项：**
     * - 该方法内部已捕获所有异常，不会向上抛出
     * - 连接失败会通过 LiveData 通知，建议监听 [RobotStatesManager.robotConnectStatus]
     * - 轴指令数据提供函数(axisDataProvider)默认未设置，需要由 ControlActivity 通过
     *   [setAxisDataProvider] 方法设置，通常由虚拟摇杆回调提供数据。
     * - SDK 使用单例模式，多次调用 init() 只会初始化一次，避免重复创建连接。
     *
     * **可能的失败场景：**
     * - 网络不可达（机器人 IP 错误或设备未开机）
     * - UDP 端口被占用或防火墙拦截
     * - JSON 序列化/反序列化失败（会在日志中记录）
     *
     * @param context        Android Context
     * @param lifecycleScope Activity 的生命周期协程域
     */
    fun init(context: Context, lifecycleScope: LifecycleCoroutineScope) {
        // 单例模式：如果已初始化，直接返回
        if (isInitialized) {
            LogUtils.i(TAG, "init() SDK已初始化，跳过重复初始化")
            return
        }
        
        val targetIp = IpConfig.getHostPathDogAos()
        LogUtils.i(TAG, "init() 开始初始化, 机器人IP=$targetIp")

        // 1. 创建 UDP 连接
        //    如需切换到 TCP，只需：
        //      1) 注释下方 UdpConnection，取消注释 TcpConnection
        //      2) 将 JsonProtocolConverter 换成 XmlProtocolConverter（import 均在文件顶部）
        //      3) build.gradle 中改为依赖 :RobotConnectTCP，删除 :RobotConnectUDP
        val udpConnection = UdpConnection(
            JsonProtocolConverter(
                serializer = { data -> gson.toJson(data) },
                deserializer = { json ->
                    try {
                        val type = object : TypeToken<Map<String, Any?>>() {}.type
                        gson.fromJson<Map<String, Any?>>(json, type)
                    } catch (e: Exception) {
                        LogUtils.w(TAG, "init() JSON反序列化失败: ${e.message}")
                        null
                    }
                }
            )
        )

        // 2. 初始化机器人连接
        RobotSdkManager.init(
            context = context,
            lifecycleScope = lifecycleScope,
            connection = udpConnection,
            robotIp = targetIp,
            robotPort = 30000,
            heartbeatRate = 200L,
            joystickRate = 80L,
            connectTimeOut = 3000L
        )
        
        isInitialized = true
        LogUtils.i(TAG, "init() SDK初始化完成")
    }

    /** 检查连接状态，建议在 Activity.onResume 中调用
     *
     * **注意事项：**
     * - 该方法内部已捕获所有异常，不会向上抛出
     * - Socket 异常时会自动重建，重建失败会记录日志
     */
    fun checkConnectStates() = RobotSdkManager.checkConnectStates()

    /** 断开连接
     *
     * **注意事项：**
     * - 该方法内部已捕获所有异常，不会向上抛出
     */
    fun disconnect() = RobotSdkManager.disconnect()

    /** 释放所有资源，建议在 Activity.onDestroy 中调用
     *
     * **注意事项：**
     * - 该方法内部已捕获所有异常，不会向上抛出
     * - 释放后需重新调用 [init] 才能使用
     */
    fun release() {
        LogUtils.i(TAG, "release() 释放SDK资源")
        RobotSdkManager.release()
        lastAxisWasZero = false
        isInitialized = false  // 重置初始化状态
    }

    /**
     * 设置轴指令数据提供函数。
     *
     * 由 ControlActivity 调用，将虚拟摇杆的回调数据映射为 [AxisData]。
     * 内部已包含归零去重逻辑：所有轴为0时只在首次归零时发送一次。
     *
     * @param leftJoystick 左摇杆回调 (x, y)，x向上为正，y向右为正
     * @param rightJoystick 右摇杆回调 (x, y)，x向上为正，y向右为正
     */
    fun setAxisDataProvider(
        leftJoystick: () -> Pair<Float, Float>,
        rightJoystick: () -> Pair<Float, Float>
    ) {
        RobotSdkManager.axisDataProvider = {
            val (leftX, leftY) = leftJoystick()
            val (rightX, rightY) = rightJoystick()

            val axisData = AxisData(
                x = leftY,      // X 向前为正（左摇杆Y轴）
                y = -leftX,     // Y 向左为正（左摇杆X轴）
                z = -rightY,    // Z 向上为正（右摇杆Y轴）
                yaw = -rightX   // Yaw 俯视图逆时针为正（右摇杆X轴）
            )

            // 归零去重：所有轴为0时，只在首次归零时发送一次，后续连续归零返回null
            val isAllZero = axisData.x == 0f && axisData.y == 0f && axisData.z == 0f
                    && axisData.yaw == 0f && axisData.roll == 0f && axisData.pitch == 0f
            if (isAllZero) {
                if (lastAxisWasZero) null else {
                    lastAxisWasZero = true
                    axisData
                }
            } else {
                lastAxisWasZero = false
                axisData
            }
        }
    }

    // ==================== 指令转发 ====================
    // 以下方法直接转发给 RobotSdkManager，保持调用方代码不变

    fun sendStandUpMsg() = RobotSdkManager.sendStandUpMsg()
    fun sendSitDownMsg() = RobotSdkManager.sendSitDownMsg()
    fun sendMotionJointsDumpingMsg() = RobotSdkManager.sendMotionJointsDumpingMsg()
    fun sendEnterDampingMode() = RobotSdkManager.sendEnterDampingMode()
    fun sendExitDampingMode() = RobotSdkManager.sendExitDampingMode()
    fun sendGaitMsg(gait: Int) = RobotSdkManager.sendGaitMsg(gait)
    fun sendChangeRobotUseModeMsg(mode: Int) = RobotSdkManager.sendChangeRobotUseModeMsg(mode)
    fun sendStartChargeMsg() = RobotSdkManager.sendStartChargeMsg()
    fun sendStopChargeMsg() = RobotSdkManager.sendStopChargeMsg()
    fun sendCancelChargeMsg() = RobotSdkManager.sendCancelChargeMsg()
    fun sendStopExitChargeMsg() = RobotSdkManager.sendStopExitChargeMsg()
    fun sendResetChargeMsg() = RobotSdkManager.sendResetChargeMsg()
    fun sendFillLightControlMsg(front: Boolean? = null, back: Boolean? = null) =
        RobotSdkManager.sendFillLightControlMsg(front, back)
}

