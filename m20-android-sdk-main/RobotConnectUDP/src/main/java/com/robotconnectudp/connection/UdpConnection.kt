/*
 * Copyright 2026 Hangzhou Yunshenchu Technology Co., Ltd.
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 */

package com.robotconnectudp.connection

import com.robotprotocolsdk.connection.ConnectionConfig
import com.robotprotocolsdk.connection.IRobotConnection
import com.robotprotocolsdk.message.CommandId
import com.robotprotocolsdk.message.Message
import com.robotprotocolsdk.message.ProtocolType
import com.robotprotocolsdk.protocol.ProtocolConverter
import com.robotconnectudp.util.LogUtils
import com.robotconnectudp.util.SdkLogger
import com.robotconnectudp.util.SocketDaemon
import com.robotconnectudp.util.isStartWith
import com.robotconnectudp.util.toBytes
import kotlinx.coroutines.*
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.nio.charset.Charset

/**
 * UDP 连接实现类，实现 [IRobotConnection] 统一接口。
 *
 * 核心特性：
 * 1. 收到心跳消息才判定连接成功
 * 2. SocketDaemon 超时只标记连接状态为断开，不关闭 Socket，消息继续正常发送
 * 3. 异常恢复后（收到心跳），自动恢复连接状态
 * 4. Socket 异常时才重建 DatagramSocket
 *
 * 使用 [IRobotConnection] 接口时，协议转换器通过构造函数注入：
 * ```kotlin
 * val conn = UdpConnection(jsonProtocolConverter)
 * conn.connect(ConnectionConfig(ip, port))
 * ```
 *
 * 也可沿用旧接口直接传入 [UdpConnectionConfig]（含内嵌 protocolConverter）：
 * ```kotlin
 * val conn = UdpConnection()
 * conn.connect(UdpConnectionConfig(ip, port, jsonProtocolConverter))
 * ```
 *
 * @param defaultConverter 构造时注入的默认协议转换器，调用 [connect(ConnectionConfig)] 时使用；
 *                         调用 [connect(UdpConnectionConfig)] 时以传入的 config.protocolConverter 为准。
 */
class UdpConnection(private val defaultConverter: ProtocolConverter? = null) : IRobotConnection {

    private val tag: String = UdpConnection::class.java.simpleName

    /** 本模块固定使用 JSON 协议 */
    override val protocolType: ProtocolType = ProtocolType.JSON

    /** 外部注入的日志实现，为 null 时使用本模块 LogUtils */
    var logger: SdkLogger? = null

    /** 获取当前日志实现：优先使用外部注入的 logger，否则使用本模块 LogUtils */
    private val log: SdkLogger
        get() = logger ?: defaultLogger

    private val defaultLogger = object : SdkLogger {
        override fun v(tag: String, msg: String) = LogUtils.v(tag, msg)
        override fun d(tag: String, msg: String) = LogUtils.d(tag, msg)
        override fun i(tag: String, msg: String) = LogUtils.i(tag, msg)
        override fun w(tag: String, msg: String) = LogUtils.w(tag, msg)
        override fun e(tag: String, msg: String) = LogUtils.e(tag, msg)
        override fun e(tag: String, msg: String, e: Throwable) = LogUtils.e(tag, msg, e)
    }

    /**
     * 连接状态变化回调。
     *
     * @param connected true=已连接，false=已断开
     */
    override var onStateChanged: ((Boolean) -> Unit)? = null

    private lateinit var config: UdpConnectionConfig
    private var socket: DatagramSocket? = null

    @Volatile
    private var _connected: Boolean = false
    @Volatile
    private var isReleasing = false

    private var onResponseCallback: ((ProtocolType, ByteArray?, String?) -> Unit)? = null
    private var onConnectedCallback: (() -> Unit)? = null

    private val scope: CoroutineScope by lazy {
        CoroutineScope(Dispatchers.IO + SupervisorJob())
    }

    /**
     * 连接超时守护，在 [config.connectSuccessTimeOut] 内未收到心跳则判定断连。
     *
     * 超时触发时只标记连接状态为断开，不关闭 Socket，消息继续正常发送。
     * 收到心跳后自动恢复连接状态并重置计时器。
     */
    private val daemon: SocketDaemon by lazy {
        SocketDaemon(config.connectSuccessTimeOut) {
            markDisconnected()
        }
    }

    /**
     * 判断当前是否处于连接状态。
     */
    override fun isConnected(): Boolean = _connected

    /**
     * 建立 UDP 连接（统一接口，使用 [ConnectionConfig]）。
     * 协议转换器使用构造时传入的 [defaultConverter]。
     */
    override fun connect(config: ConnectionConfig, onConnected: (() -> Unit)?) {
        val converter = requireNotNull(defaultConverter) {
            "UdpConnection.connect(ConnectionConfig) 要求构造时传入 defaultConverter"
        }
        connect(
            UdpConnectionConfig(
                targetIp = config.targetIp,
                targetPort = config.targetPort,
                protocolConverter = converter,
                connectSuccessTimeOut = config.connectSuccessTimeOut,
                reconnectDelay = config.reconnectDelay
            ), onConnected
        )
    }

    /**
     * 建立 UDP 连接（旧接口，内嵌完整配置，向后兼容）。
     *
     * UDP 为无连接协议，此处 "连接" 指创建 DatagramSocket 并准备收发数据。
     * 连接成功的判定标准：收到心跳消息。
     */
    fun connect(config: UdpConnectionConfig, onConnected: (() -> Unit)? = null) {
        if (isReleasing) {
            log.w(tag, "connect() 当前实例正在释放中，拒绝新的连接请求")
            return
        }
        this.config = config
        this.onConnectedCallback = onConnected
        try {
            socket = DatagramSocket().apply { reuseAddress = true }
            daemon.start()
            onConnected?.invoke()
            log.i(tag, "connect() UDP Socket创建成功, 目标=${config.targetIp}:${config.targetPort}, 本地端口=${socket?.localPort}, 超时=${config.connectSuccessTimeOut}ms, 等待心跳确认连接")
        } catch (e: Exception) {
            log.e(tag, "connect() UDP连接失败: ${e.message}, 目标=${config.targetIp}:${config.targetPort}", e)
        }
    }

    override fun disconnect() {
        log.i(tag, "disconnect() 主动断开UDP连接")
        daemon.stop()
        try {
            socket?.close()
            socket = null
            log.i(tag, "disconnect() UDP连接已断开")
        } catch (e: Exception) {
            log.e(tag, "disconnect() 断开UDP异常: ${e.message}", e)
        }
        markDisconnected()
    }

    override fun release() {
        log.i(tag, "release() 释放 UdpConnection资源")
        isReleasing = true
        disconnect()
        daemon.release()
        scope.cancel()
        log.i(tag, "release() UdpConnection资源已释放")
    }

    override fun send(msg: Message, startDelay: Long) {
        scope.launch {
            if (startDelay > 0) delay(startDelay)
            val bodyStr = msg.bodyParms?.toString() ?: "empty"
            val cmd = msg.commandType
            if (cmd != null && CommandId.isHighFrequencyCommand(cmd)) {
                log.v(tag, "send() 发送高频协议, command=$cmd, body=$bodyStr")
            } else {
                log.i(tag, "send() 发送协议, command=$cmd, body=$bodyStr")
            }
            trySendInternal(msg.toBytes(config.protocolConverter))
        }
    }

    override fun sendRepeated(
        msg: Message,
        startDelay: Long,
        timeRate: Long,
        onBreak: (() -> Boolean)?
    ) {
        scope.launch {
            delay(startDelay)
            log.d(tag, "sendRepeated() 启动UDP循环发送, 间隔=$timeRate ms")
            while (!isReleasing) {
                trySendInternal(msg.toBytes(config.protocolConverter))
                if (onBreak != null && onBreak()) {
                    log.d(tag, "sendRepeated() onBreak触发，停止循环发送")
                    break
                }
                delay(timeRate)
            }
            log.d(tag, "sendRepeated() UDP循环发送已结束")
        }
    }

    override fun sendRepeatedDifferent(
        startDelay: Long,
        timeRate: Long,
        getMsg: () -> Message?
    ) {
        scope.launch {
            delay(startDelay)
            log.d(tag, "sendRepeatedDifferent() 启动UDP动态循环发送, 间隔=$timeRate ms")
            while (!isReleasing) {
                val msg = getMsg()
                if (msg == null) {
                    delay(timeRate)
                    continue
                }
                trySendInternal(msg.toBytes(config.protocolConverter))
                delay(timeRate)
            }
            log.d(tag, "sendRepeatedDifferent() UDP动态循环发送已结束")
        }
    }

    /**
     * 收到心跳响应时调用，标记连接成功并重置守护计时器。
     */
    override fun onHeartbeatReceive() {
        markConnected()
        daemon.resetTime()
    }

    override fun readData(onResponse: (ProtocolType, ByteArray?, String?) -> Unit) {
        log.d(tag, "readData() 注册数据接收回调")
        onResponseCallback = onResponse
        startReceiveLoop()
    }

    /**
     * 检查连接状态，Socket 异常时重建。
     */
    override fun checkConnectStates() {
        if (isReleasing) return
        if (socket == null || socket!!.isClosed || !socket!!.isBound) {
            log.w(tag, "checkConnectStates() 检测到Socket异常(socket为空或已关闭)，触发重建")
            try {
                socket?.close()
            } catch (_: Exception) {}
            socket = null
            try {
                socket = DatagramSocket().apply { reuseAddress = true }
                daemon.start()
                onConnectedCallback?.invoke()
                startReceiveLoop()
                log.i(tag, "checkConnectStates() UDP Socket重建成功")
            } catch (e: Exception) {
                log.e(tag, "checkConnectStates() UDP Socket重建失败: ${e.message}", e)
            }
        }
    }

    // ==================== 内部方法 ====================

    private fun startReceiveLoop() {
        scope.launch {
            log.d(tag, "startReceiveLoop() 启动UDP数据接收循环")
            while (!isReleasing && socket != null && !socket!!.isClosed) {
                try {
                    val data = receiveDatagram() ?: continue
                    val framePair = parseUdpFrame(data)
                    if (framePair != null) {
                        val bodyStr = framePair.second?.toString(Charset.forName("UTF-8")) ?: ""
                        val cmdType = CommandId.extractCommandTypeFromBody(bodyStr)
                        if (cmdType != null && CommandId.isHighFrequencyCommand(cmdType)) {
                            log.v(tag, "收到高频协议, command=$cmdType, body=$bodyStr")
                        } else {
                            log.i(tag, "收到协议, command=$cmdType, body=$bodyStr")
                        }
                        onResponseCallback?.invoke(
                            ProtocolType.JSON,
                            framePair.first,
                            bodyStr
                        )
                        // 收到任意数据重置守护计时器
                        daemon.resetTime()
                    }
                } catch (e: Exception) {
                    log.e(tag, "startReceiveLoop() UDP接收循环异常: ${e.message}", e)
                }
            }
            log.d(tag, "startReceiveLoop() UDP数据接收循环已结束")
        }
    }

    private fun markConnected() {
        if (!_connected) {
            _connected = true
            onStateChanged?.invoke(true)
            log.i(tag, "markConnected() UDP连接状态变更为已连接")
        }
    }

    private fun markDisconnected() {
        if (_connected) {
            _connected = false
            onStateChanged?.invoke(false)
            log.i(tag, "markDisconnected() UDP连接状态变更为已断开")
        }
    }

    /**
     * UDP 发送消息，无论连接状态如何都尝试发送。
     * 关键设计：即使 SocketDaemon 判定超时断连，消息仍需正常发送，
     * 以保证异常恢复后（如机器人重新开机）UDP 能重连。
     */
    private suspend fun trySendInternal(bytes: ByteArray): Boolean {
        return try {
            doSend(bytes)
            true
        } catch (e: Exception) {
            log.e(tag, "trySendInternal() UDP发送异常: ${e.message}", e)
            false
        }
    }

    private suspend fun doSend(bytes: ByteArray): Boolean {
        return withContext(Dispatchers.IO) {
            try {
                val currentSocket = socket
                if (currentSocket == null || currentSocket.isClosed) {
                    log.w(tag, "doSend() Socket无效，尝试重建后发送")
                    rebuildSocket()
                }
                val packet = DatagramPacket(
                    bytes, bytes.size,
                    InetAddress.getByName(config.targetIp), config.targetPort
                )
                socket?.send(packet)
                log.v(tag, "doSend() UDP发送成功, 目标=${config.targetIp}:${config.targetPort}, 长度=${bytes.size}")
                true
            } catch (e: Exception) {
                log.e(tag, "doSend() UDP发送失败: ${e.message}, 目标=${config.targetIp}:${config.targetPort}", e)
                false
            }
        }
    }

    /**
     * 重建 DatagramSocket，保证发送通道可用。
     */
    private fun rebuildSocket() {
        try {
            socket?.close()
        } catch (_: Exception) {}
        try {
            socket = DatagramSocket().apply { reuseAddress = true }
            daemon.start()
            startReceiveLoop()
            log.i(tag, "rebuildSocket() UDP Socket重建成功")
        } catch (e: Exception) {
            log.e(tag, "rebuildSocket() UDP Socket重建失败: ${e.message}", e)
        }
    }

    private suspend fun receiveDatagram(dataLengthMax: Int = 1024 * 1024): ByteArray? {
        return withContext(Dispatchers.IO) {
            val bytes = ByteArray(dataLengthMax)
            val packet = DatagramPacket(bytes, bytes.size)
            try {
                socket?.receive(packet)
                if (packet.length > 0) packet.data.copyOfRange(0, packet.length) else null
            } catch (e: Exception) {
                if (!isReleasing) {
                    log.w(tag, "receiveDatagram() UDP接收异常: ${e.message}")
                }
                null
            }
        }
    }

    private fun parseUdpFrame(
        frame: ByteArray,
        headTag: ByteArray = com.robotprotocolsdk.message.Head.HEAD_TAG,
        headLength: Int = com.robotprotocolsdk.message.Head.HEAD_LENGTH
    ): Pair<ByteArray?, ByteArray?>? {
        if (!frame.isStartWith(headTag)) {
            log.w(tag, "parseUdpFrame() 帧头不匹配, 首字节=0x${frame.firstOrNull()?.toInt()?.toString(16)?.uppercase()}")
            return null
        }
        val bodyLength = com.robotprotocolsdk.message.Head.getFrameDataLengthByHeadFrame(frame)
        if (bodyLength != -1 && bodyLength + headLength == frame.size) {
            return Pair(
                frame.copyOfRange(0, headLength),
                frame.copyOfRange(headLength, frame.size)
            )
        } else {
            log.w(tag, "parseUdpFrame() 帧长度不匹配, bodyLength=$bodyLength, headLength=$headLength, frameSize=${frame.size}")
        }
        return null
    }
}
