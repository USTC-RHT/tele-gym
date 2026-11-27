/*
 * Copyright 2026 Hangzhou Yunshenchu Technology Co., Ltd.
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 */

package com.robotstate

import android.content.Context
import androidx.lifecycle.LifecycleCoroutineScope
import com.robotprotocolsdk.connection.ConnectionConfig
import com.robotprotocolsdk.connection.IRobotConnection
import com.robotprotocolsdk.RobotProtocol
import com.robotprotocolsdk.message.CommandType
import com.robotprotocolsdk.state.OnRawResponseListener
import com.robotprotocolsdk.state.RawResponse
import com.robotstate.state.RobotStatesManager
import com.robotstate.util.LogUtils
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import org.json.JSONObject

/**
 * 机器人 SDK 核心管理类。
 *
 * 支持 TCP 和 UDP 两种连接方式，连接方式通过外部传入 [IRobotConnection] 实例决定。
 *
 * 负责：
 * - 建立并维护与机器人的连接
 * - 自动发送心跳（默认 200ms 间隔）
 * - 循环发送六轴轴指令（默认 80ms 间隔，支持 X/Y/Z/Yaw/Roll/Pitch）
 * - 将收到的机器人状态数据解析后分发到 [RobotStatesManager] 的各 LiveData
 * - 支持自定义协议扩展（sendCustomMessage + onRawResponseListener）
 * - 支持原始响应数据回调，接入方可完全绕过内置状态解析
 *
 * ## 快速使用（UDP 示例）
 * ```kotlin
 * // 1. 创建连接实例（UDP）
 * val conn = UdpConnection(JsonProtocolConverter(
 *     serializer = { gson.toJson(it) },
 *     deserializer = { gson.fromJson(it, ...) }
 * ))
 *
 * // 2. 初始化（在 Activity.onCreate 中调用）
 * RobotSdkManager.init(
 *     context        = this,
 *     lifecycleScope = lifecycleScope,
 *     connection     = conn,
 *     robotIp        = "10.21.33.103",
 *     robotPort      = 30000,
 *     heartbeatRate  = 200L,   // 心跳间隔
 *     joystickRate   = 80L,    // 轴指令间隔
 *     connectTimeOut = 3000L   // 连接超时
 * )
 *
 * // 3. 恢复时检查连接（在 Activity.onResume 中调用）
 * RobotSdkManager.checkConnectStates()
 *
 * // 4. 销毁时释放资源（在 Activity.onDestroy 中调用）
 * RobotSdkManager.release()
 * ```
 *
 * ## 六轴轴指令数据来源
 * 轴指令数据由外部通过 [axisDataProvider] 函数提供，SDK 每 80ms 调用一次取最新值。
 * 如使用 ControllerSDK 手柄，设置示例：
 * ```kotlin
 * RobotSdkManager.axisDataProvider = {
 *     ControllerManager.joystickDataLive?.value?.let { joy ->
 *         AxisData(x = joy.leftYNorm, y = -joy.leftXNorm, z = -joy.rightYNorm, yaw = -joy.rightXNorm)
 *     }
 * }
 * ```
 */
object RobotSdkManager {

    private const val TAG = "RobotSdkManager"

    // 连接实例，init 后可用（由外部传入，支持 TCP 或 UDP）
    @Volatile
    private var connection: IRobotConnection? = null

    // 内部协程作用域，用于发送控制指令
    private val scope = CoroutineScope(Dispatchers.IO + SupervisorJob())

    /**
     * 六轴轴指令数据提供函数，外部注入。
     *
     * 返回值中各轴为 -1.0f ~ 1.0f 的归一化值，不传默认为 0。
     * 未设置时不发送轴指令。
     *
     * 如使用 ControllerSDK 手柄，映射示例（移动模式）：
     * ```kotlin
     * RobotSdkManager.axisDataProvider = {
     *     ControllerManager.joystickDataLive?.value?.let { joy ->
     *         AxisData(x = joy.leftYNorm, y = -joy.leftXNorm, z = -joy.rightYNorm, yaw = -joy.rightXNorm)
     *     }
     * }
     * ```
     */
    @Volatile
    var axisDataProvider: (() -> AxisData?)? = null

    /**
     * 原始响应数据监听器。
     *
     * SDK 收到机器人每一条响应时，都会提取 type、command 和完整 JSON 字符串，
     * 构造 [RawResponse] 后回调此监听器。
     * 回调发生在 IO 线程，如有 UI 操作请自行切换到主线程。
     *
     * 监听器回调优先于 SDK 内置的 [RobotStatesManager.parseResponse] 执行，
     * 接入方可完全绕过 [RobotStatesManager]，仅通过回调自行解析和维护机器人状态。
     *
     * 设置为 null 可移除监听。
     */
    @Volatile
    var onRawResponseListener: OnRawResponseListener? = null

    /**
     * 初始化 SDK，建立连接并启动心跳/摇杆指令循环。
     *
     * **注意事项：**
     * - 该方法内部已捕获所有异常，不会向上抛出
     * - 连接失败时会通过 [RobotStatesManager.robotConnectStatus] LiveData 通知断连状态
     * - 建议在 Activity.onCreate 中调用
     *
     * **可能的失败场景：**
     * - 网络不可达（IP 错误或设备未开机）
     * - 端口被占用或防火墙拦截
     * - 参数非法（如 IP 格式错误、端口号超出范围）
     *
     * @param context        Android Context
     * @param lifecycleScope Activity/Fragment 的生命周期协程域
     * @param connection     连接实例，可传入 [UdpConnection] 或 [TcpConnection]
     * @param robotIp        机器人 IP 地址，默认 "10.21.33.103"
     * @param robotPort      机器人通信端口，默认 30000
     * @param heartbeatRate  心跳发送间隔（毫秒），默认 200ms
     * @param joystickRate   摇杆轴指令发送间隔（毫秒），默认 80ms
     * @param connectTimeOut 连接超时时间（毫秒），默认 3000ms，超时后触发断连回调
     */
    fun init(
        context: Context,
        lifecycleScope: LifecycleCoroutineScope,
        connection: IRobotConnection,
        robotIp: String = "10.21.33.103",
        robotPort: Int = 30000,
        heartbeatRate: Long = 200L,
        joystickRate: Long = 80L,
        connectTimeOut: Long = 3000L
    ) {
        LogUtils.i(TAG, "init() SDK初始化开始, 目标IP=$robotIp, 端口=$robotPort, 协议=${connection.protocolType}")

        this.connection = connection.apply {
            onStateChanged = { connected ->
                LogUtils.i(TAG, "onStateChanged() 连接状态变化: connected=$connected")
                RobotStatesManager.robotConnectStatus.postValue(connected)
                if (!connected) {
                    LogUtils.w(TAG, "onStateChanged() 连接断开，重置机器人状态")
                    RobotStatesManager.resetStates()
                }
            }
        }

        val config = ConnectionConfig(
            targetIp = robotIp,
            targetPort = robotPort,
            connectSuccessTimeOut = connectTimeOut
        )

        // 建立连接，连接完成后启动数据接收 + 心跳 + 摇杆循环
        this.connection!!.connect(config) {
            LogUtils.i(TAG, "init() 连接建立，启动数据读取和定时任务")

            // 接收机器人状态数据：先分发给原始响应回调，再传给内置解析
            this.connection!!.readData { _, _, bodyString ->
                if (!bodyString.isNullOrEmpty()) {
                    // 提取 type 和 command，构造 RawResponse 回调监听器
                    dispatchRawResponse(bodyString)
                    // 再交给 SDK 内置状态解析
                    RobotStatesManager.parseResponse(bodyString) {
                        // 收到心跳时通知连接层重置超时计时器
                        // 使用 ?. 防御性编程：在 release() 后可能仍有异步回调到达
                        val conn = this.connection
                        if (conn != null) {
                            conn.onHeartbeatReceive()
                        } else {
                            LogUtils.w(TAG, "onHeartbeatReceive() connection为null, 可能SDK已被释放")
                        }
                    }
                }
            }

            // 心跳循环：每 heartbeatRate ms 发送一次，保持连接活跃
            this.connection!!.sendRepeated(RobotProtocol.heartBeatMsg(), timeRate = heartbeatRate)
            LogUtils.d(TAG, "init() 启动心跳定时发送(${heartbeatRate}ms)")

            // 六轴轴指令循环：每 joystickRate ms 取一次轴数据并下发
            this.connection!!.sendRepeatedDifferent(timeRate = joystickRate) {
                try {
                    val axis = axisDataProvider?.invoke()
                    if (axis!=null)LogUtils.v(TAG, "六轴轴指令数据 x:${axis.x} y:${axis.y} z:${axis.z} yaw:${axis.yaw} roll:${axis.roll} pitch:${axis.pitch}")
                    if (axis != null) {
                        RobotProtocol.axisActionMsg(
                            x = axis.x,
                            y = axis.y,
                            z = axis.z,
                            yaw = axis.yaw,
                            roll = axis.roll,
                            pitch = axis.pitch
                        )
                    } else null
                } catch (e: Exception) {
                    LogUtils.w(TAG, "init() 轴指令发送异常: ${e.message}")
                    null
                }
            }
            LogUtils.d(TAG, "init() 启动摇杆轴指令定时发送(${joystickRate}ms)")
        }
    }

    /**
     * 检查连接状态，Socket 异常时自动重建。
     *
     * **注意事项：**
     * - 该方法内部已捕获所有异常，不会向上抛出
     * - UDP 模式下检测到 Socket 异常会自动重建，重建失败会记录日志
     * - TCP 模式下检测到断开会自动触发重连
     *
     * **可能的失败场景：**
     * - Socket 重建失败（如网络接口不可用）
     * - 系统资源不足导致无法创建新 Socket
     *
     * 建议在 Activity.onResume 中调用，确保从后台返回时连接正常。
     */
    fun checkConnectStates() {
        LogUtils.d(TAG, "checkConnectStates() 检查连接状态")
        connection?.checkConnectStates()
    }

    /**
     * 主动断开连接。
     *
     * **注意事项：**
     * - 该方法内部已捕获所有异常，不会向上抛出
     * - 断开后仍可通过 [checkConnectStates] 或重新发送消息触发重连
     */
    fun disconnect() {
        LogUtils.i(TAG, "disconnect() 断开连接")
        connection?.disconnect()
    }

    /**
     * 释放所有 SDK 资源。
     *
     * **注意事项：**
     * - 该方法内部已捕获所有异常，不会向上抛出
     * - 调用后连接关闭、协程取消，需重新调用 [init] 才能使用
     * - 建议在 Activity.onDestroy 中调用
     *
     * **警告：**
     * - 释放后若仍有异步回调到达（如网络延迟数据），SDK 会安全忽略
     * - 所有监听器（[onRawResponseListener]）会被清空
     */
    fun release() {
        LogUtils.i(TAG, "release() 释放 SDK资源")
        connection?.release()
        connection = null
        onRawResponseListener = null
    }

    // ==================== 原始响应回调 ====================

    /**
     * 从响应 JSON 中提取 type 和 command，构造 [RawResponse] 回调监听器。
     *
     * 监听器回调异常不影响后续的内置解析。
     */
    private fun dispatchRawResponse(bodyString: String) {
        val listener = onRawResponseListener ?: return
        try {
            val json = JSONObject(bodyString)
            val patrolDevice = json.optJSONObject("PatrolDevice") ?: return
            val type = patrolDevice.optInt("Type")
            val command = patrolDevice.optInt("Command")
            val rawResponse = RawResponse(type, command, bodyString)
            try {
                listener.onRawResponse(rawResponse)
            } catch (e: Exception) {
                LogUtils.e(TAG, "dispatchRawResponse() 监听器回调异常: ${e.message}", e)
            }
        } catch (e: Exception) {
            LogUtils.e(TAG, "dispatchRawResponse() 构造RawResponse异常: ${e.message}", e)
        }
    }

    // ==================== 自定义协议发送 ====================

    /**
     * 发送自定义协议消息。
     *
     * 业务层可通过 [RobotProtocol.getMessage] 构建任意 [CommandType] 的消息，
     * 再调用此方法发送，无需修改 SDK 即可支持新增协议。
     *
     * 使用示例：
     * ```kotlin
     * // 构造自定义命令（type=2000, command=1）
     * val customCommand = CommandType(2000, 1)
     * val msg = RobotProtocol.getMessage(customCommand, hashMapOf("CustomParam" to 42))
     * RobotSdkManager.sendCustomMessage(msg)
     * ```
     *
     * @param message 由 [RobotProtocol.getMessage] 构建的消息实例
     */
    fun sendCustomMessage(message: com.robotprotocolsdk.message.Message) {
        scope.launch { connection?.send(message) }
    }

    // ==================== 内置指令发送方法 ====================
    // 所有指令均在 IO 协程中异步发送，不阻塞主线程

    /** 发送起立指令 */
    fun sendStandUpMsg() {
        scope.launch { connection?.send(RobotProtocol.standUpMsg()) }
    }

    /** 发送趴下指令 */
    fun sendSitDownMsg() {
        scope.launch { connection?.send(RobotProtocol.sitDownMsg()) }
    }

    /** 发送关节阻尼（软急停）指令 */
    fun sendMotionJointsDumpingMsg() {
        scope.launch { connection?.send(RobotProtocol.motionJointsDumpingMsg()) }
    }

    /**
     * 发送进入软急停指令。
     * 进入软急停后机器人所有运动停止，需调用 [sendExitDampingMode] 解除。
     */
    fun sendEnterDampingMode() {
        scope.launch { connection?.send(RobotProtocol.motionMsg(2)) }
    }

    /** 发送退出软急停指令 */
    fun sendExitDampingMode() {
        scope.launch { connection?.send(RobotProtocol.motionMsg(-2)) }
    }

    /**
     * 发送步态切换指令。
     *
     * @param gait 步态值，常用值：0x1001（平地）/ 0x1003（楼梯）
     */
    fun sendGaitMsg(gait: Int) {
        scope.launch { connection?.send(RobotProtocol.gaitMsg(gait)) }
    }

    /**
     * 发送使用模式切换指令。
     *
     * @param mode 模式值：0=手动模式，1=导航模式，2=辅助模式
     */
    fun sendChangeRobotUseModeMsg(mode: Int) {
        scope.launch { connection?.send(RobotProtocol.changeRobotUseModeMsg(mode)) }
    }

    /** 发送开始充电指令 */
    fun sendStartChargeMsg() {
        scope.launch { connection?.send(RobotProtocol.startChargeMsg()) }
    }

    /** 发送停止充电指令（退出充电） */
    fun sendStopChargeMsg() {
        scope.launch { connection?.send(RobotProtocol.stopChargeMsg()) }
    }

    /** 发送取消充电指令（取消前往电桩） */
    fun sendCancelChargeMsg() {
        scope.launch { connection?.send(RobotProtocol.cancelChargeMsg()) }
    }

    /** 发送停止退桩指令 */
    fun sendStopExitChargeMsg() {
        scope.launch { connection?.send(RobotProtocol.stopExitChargeMsg()) }
    }

    /** 发送充电重置指令（异常状态恢复） */
    fun sendResetChargeMsg() {
        scope.launch { connection?.send(RobotProtocol.resetChargeMsg()) }
    }

    /**
     * 发送补光灯控制指令。
     *
     * @param front true=开前灯，false=关前灯，null=不控制前灯
     * @param back  true=开后灯，false=关后灯，null=不控制后灯
     */
    fun sendFillLightControlMsg(front: Boolean? = null, back: Boolean? = null) {
        scope.launch { connection?.send(RobotProtocol.fillLightControlMsg(front, back)) }
    }
}

/**
 * 六轴轴指令数据模型，由 [RobotSdkManager.axisDataProvider] 返回。
 *
 * 所有值均为归一化值，范围 -1.0f ~ 1.0f，不传默认为 0：
 * - x：前后方向，向前为正
 * - y：左右方向，向左为正
 * - z：上下方向，向上为正
 * - yaw：偏航角，俯视图逆时针为正
 * - roll：横滚角，前视图逆时针为正
 * - pitch：俯仰角，左侧视图逆时针为正
 *
 * 如需从手柄摇杆数据映射，可参考 [SimpleRobotSdk] 中的桥接代码。
 */
data class AxisData(
    val x: Float = 0f,
    val y: Float = 0f,
    val z: Float = 0f,
    val yaw: Float = 0f,
    val roll: Float = 0f,
    val pitch: Float = 0f
)
