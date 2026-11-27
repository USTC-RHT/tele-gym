/*
 * Copyright 2026 Hangzhou Yunshenchu Technology Co., Ltd.
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 */

package com.robotprotocolsdk.connection

import com.robotprotocolsdk.message.Message
import com.robotprotocolsdk.message.ProtocolType

/**
 * 机器人连接统一接口。
 *
 * TcpConnection 和 UdpConnection 均实现此接口，上层（如 RobotSdkManager）
 * 只需持有 IRobotConnection 引用，无需感知底层是 TCP 还是 UDP。
 *
 * 连接配置通过 [ConnectionConfig] 统一传入，两种协议所需的公共参数一致：
 * - [ConnectionConfig.targetIp] / [ConnectionConfig.targetPort]
 * - [ConnectionConfig.connectSuccessTimeOut]
 * - [ConnectionConfig.reconnectDelay]
 * 协议转换器通过泛型参数在各自实现类中处理（见 TcpConnection / UdpConnection）。
 */
interface IRobotConnection {

    /** 当前连接使用的协议类型（XML / JSON） */
    val protocolType: ProtocolType

    /**
     * 连接状态变化回调。
     * true = 已连接（收到心跳），false = 已断开（超时或异常）。
     */
    var onStateChanged: ((Boolean) -> Unit)?

    /** 当前是否处于连接状态（以收到心跳为判定标准） */
    fun isConnected(): Boolean

    /**
     * 建立连接并开始监听。
     *
     * @param config    连接配置（IP / Port / 超时等公共参数）
     * @param onConnected Socket/DatagramSocket 建立完成后的回调（尚未收到心跳）
     */
    fun connect(config: ConnectionConfig, onConnected: (() -> Unit)? = null)

    /** 主动断开连接 */
    fun disconnect()

    /**
     * 释放所有资源（断开连接 + 取消协程）。
     * 调用后不可复用，需重新创建实例。
     */
    fun release()

    /**
     * 异步发送单条消息。
     *
     * @param msg        要发送的消息
     * @param startDelay 延迟发送的毫秒数，0 表示立即发送
     */
    fun send(msg: Message, startDelay: Long = 0)

    /**
     * 循环发送同一条消息，直到 release 或 onBreak 返回 true。
     *
     * @param msg        要发送的消息
     * @param startDelay 首次发送前的延迟（毫秒）
     * @param timeRate   每次发送间隔（毫秒）
     * @param onBreak    每次发送后回调，返回 true 则终止循环
     */
    fun sendRepeated(
        msg: Message,
        startDelay: Long = 0,
        timeRate: Long = 1000,
        onBreak: (() -> Boolean)? = null
    )

    /**
     * 循环发送动态消息，每次调用 getMsg 获取最新消息内容。
     * getMsg 返回 null 时跳过本次发送。
     *
     * @param startDelay 首次发送前的延迟（毫秒）
     * @param timeRate   每次发送间隔（毫秒）
     * @param getMsg     每次发送前调用，返回要发送的消息；返回 null 跳过
     */
    fun sendRepeatedDifferent(
        startDelay: Long = 0,
        timeRate: Long = 1000,
        getMsg: () -> Message?
    )

    /**
     * 收到心跳响应时调用，标记连接成功并重置守护计时器。
     */
    fun onHeartbeatReceive()

    /**
     * 注册数据接收回调，开始监听收到的数据帧。
     *
     * @param onResponse (protocolType, headBytes, bodyString) 三元组回调
     */
    fun readData(onResponse: (ProtocolType, ByteArray?, String?) -> Unit)

    /**
     * 检查连接状态：
     * - TCP：检测到断开后触发自动重连
     * - UDP：检测到 Socket 异常时重建 Socket
     *
     * 建议在 Activity.onResume 中调用。
     */
    fun checkConnectStates()
}
