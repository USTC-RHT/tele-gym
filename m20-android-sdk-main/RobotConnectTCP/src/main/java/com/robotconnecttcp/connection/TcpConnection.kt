/*
 * Copyright 2026 Hangzhou Yunshenchu Technology Co., Ltd.
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 */

package com.robotconnecttcp.connection

import com.robotprotocolsdk.connection.ConnectionConfig
import com.robotprotocolsdk.connection.IRobotConnection
import com.robotprotocolsdk.message.CommandId
import com.robotprotocolsdk.message.Message
import com.robotprotocolsdk.message.ProtocolType
import com.robotprotocolsdk.protocol.ProtocolConverter
import com.robotconnecttcp.util.LogUtils
import com.robotconnecttcp.util.SdkLogger
import com.robotconnecttcp.util.SocketDaemon
import com.robotconnecttcp.util.toBytes
import kotlinx.coroutines.*
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import java.io.InputStream
import java.io.OutputStream
import java.net.InetSocketAddress
import java.net.Socket
import java.nio.charset.Charset
import java.util.concurrent.atomic.AtomicBoolean

/**
 * 连接成功判定标准枚举。
 *
 * 用于配置 [TcpConnection] 如何判断连接是否成功建立。
 * 当前仅保留 [RECEIVE_HEART]，即收到心跳消息才判定为连接成功。
 */
enum class ConnectSuccessCheckType {
    /** 收到心跳回包才判定为连接成功 */
    RECEIVE_HEART
}

/**
 * TCP 连接配置类。
 *
 * @param targetIp 目标 IP 地址
 * @param targetPort 目标端口
 * @param protocolConverter 协议转换器，负责消息体序列化/反序列化
 * @param connectSuccessTimeOut 通信超时时间（毫秒），超时未收到数据则触发断连，默认 2000ms
 * @param reconnectDelay 重连间隔（毫秒），默认 500ms
 */
data class TcpConnectionConfig(
    val targetIp: String,
    val targetPort: Int,
    val protocolConverter: ProtocolConverter,
    val connectSuccessTimeOut: Long = 2000L,
    val reconnectDelay: Long = 500L
)

/**
 * TCP 连接实现，实现 [IRobotConnection] 统一接口，使用 XML 协议。
 *
 * 核心特性：
 * - 自动重连，连接断开或异常时按配置间隔自动发起重连
 * - 粘包拆包处理，通过 FrameParser 安全读取完整数据帧
 * - 线程安全发送，使用 Mutex 保证多协程并发发送时的输出流安全
 * - 收到心跳消息才判定连接成功
 *
 * 使用 [IRobotConnection] 接口时，协议转换器通过构造函数注入：
 * ```kotlin
 * val conn = TcpConnection(xmlProtocolConverter)
 * conn.connect(ConnectionConfig(ip, port))
 * ```
 *
 * 也可沿用旧接口直接传入 [TcpConnectionConfig]（含内嵌 protocolConverter）：
 * ```kotlin
 * val conn = TcpConnection()
 * conn.connect(TcpConnectionConfig(ip, port, xmlProtocolConverter))
 * ```
 *
 * @param defaultConverter 构造时注入的默认协议转换器，调用 [connect(ConnectionConfig)] 时使用；
 *                         调用 [connect(TcpConnectionConfig)] 时以传入的 config.protocolConverter 为准。
 */
class TcpConnection(private val defaultConverter: ProtocolConverter? = null) : IRobotConnection {

    private val tag: String = TcpConnection::class.java.simpleName

    /** 本模块固定使用 XML 协议 */
    override val protocolType: ProtocolType = ProtocolType.XML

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

    override var onStateChanged: ((Boolean) -> Unit)? = null

    private lateinit var config: TcpConnectionConfig
    private var socket: Socket? = null
    private var outputStream: OutputStream? = null
    private var inputStream: InputStream? = null

    private val isConnecting = AtomicBoolean(false)
    private val sendMutex = Mutex()

    @Volatile
    private var _connected: Boolean = false
    @Volatile
    private var isReleasing = false

    private var onResponseCallback: ((ProtocolType, ByteArray?, String?) -> Unit)? = null
    private var onConnectedCallback: (() -> Unit)? = null

    private val scope: CoroutineScope by lazy {
        CoroutineScope(Dispatchers.IO + SupervisorJob())
    }

    private val daemon: SocketDaemon by lazy {
        SocketDaemon(config.connectSuccessTimeOut) {
            handleTimeout()
        }
    }

    override fun isConnected(): Boolean = _connected

    /**
     * 建立 TCP 连接（统一接口，测使用 [ConnectionConfig]）。
     * 协议转换器使用构造时传入的 [defaultConverter]。
     */
    override fun connect(config: ConnectionConfig, onConnected: (() -> Unit)?) {
        val converter = requireNotNull(defaultConverter) {
            "TcpConnection.connect(ConnectionConfig) 要求构造时传入 defaultConverter"
        }
        connect(
            TcpConnectionConfig(
                targetIp = config.targetIp,
                targetPort = config.targetPort,
                protocolConverter = converter,
                connectSuccessTimeOut = config.connectSuccessTimeOut,
                reconnectDelay = config.reconnectDelay
            ), onConnected
        )
    }

    /**
     * 建立 TCP 连接（旧接口，内嵌完整配置，向后兼容）。
     */
    fun connect(config: TcpConnectionConfig, onConnected: (() -> Unit)? = null) {
        if (isReleasing) {
            log.w(tag, "connect() 当前实例正在释放中，拒绝新的连接请求")
            return
        }
        this.config = config
        this.onConnectedCallback = onConnected
        log.i(tag, "connect() 开始连接 TCP 目标=${config.targetIp}:${config.targetPort}, 超时=${config.connectSuccessTimeOut}ms")
        doConnect()
    }

    override fun disconnect() {
        log.i(tag, "disconnect() 主动断开 TCP 连接")
        daemon.stop()
        closeSocket()
        markDisconnected()
    }

    override fun release() {
        log.i(tag, "release() 释放 TcpConnection 资源")
        isReleasing = true
        disconnect()
        daemon.release()
        scope.cancel()
        log.i(tag, "release() TcpConnection 资源已释放")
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
            log.d(tag, "sendRepeated() 启动循环发送, 间隔=$timeRate ms")
            while (!isReleasing) {
                if (!trySendInternal(msg.toBytes(config.protocolConverter))) break
                if (onBreak != null && onBreak()) {
                    log.d(tag, "sendRepeated() onBreak触发，停止循环发送")
                    break
                }
                delay(timeRate)
            }
            log.d(tag, "sendRepeated() 循环发送已结束")
        }
    }

    override fun sendRepeatedDifferent(
        startDelay: Long,
        timeRate: Long,
        getMsg: () -> Message?
    ) {
        scope.launch {
            delay(startDelay)
            log.d(tag, "sendRepeatedDifferent() 启动动态循环发送, 间隔=$timeRate ms")
            while (!isReleasing) {
                val msg = getMsg()
                if (msg == null) {
                    delay(timeRate)
                    continue
                }
                if (!trySendInternal(msg.toBytes(config.protocolConverter))) break
                delay(timeRate)
            }
            log.d(tag, "sendRepeatedDifferent() 动态循环发送已结束")
        }
    }

    override fun onHeartbeatReceive() {
        log.v(tag, "onHeartbeatReceive() 收到心跳响应")
        markConnected()
        daemon.resetTime()
    }

    override fun readData(onResponse: (ProtocolType, ByteArray?, String?) -> Unit) {
        log.d(tag, "readData() 注册数据接收回调")
        onResponseCallback = onResponse
    }

    override fun checkConnectStates() {
        if (!_connected && !isReleasing && !isConnecting.get()) {
            log.w(tag, "checkConnectStates() 检测到连接断开，触发自动重连")
            reconnect()
        }
    }

    // ==================== 内部方法 ====================

    private fun doConnect() {
        scope.launch {
            if (isConnecting.getAndSet(true)) {
                log.w(tag, "doConnect() 已有连接任务在进行中，跳过本次请求")
                return@launch
            }
            try {
                log.d(tag, "doConnect() 正在连接 ${config.targetIp}:${config.targetPort} ...")
                val newSocket = Socket().apply {
                    setTcpNoDelay(true)
                    connect(InetSocketAddress(config.targetIp, config.targetPort), config.connectSuccessTimeOut.toInt())
                }
                socket = newSocket
                outputStream = newSocket.getOutputStream()
                inputStream = newSocket.getInputStream()

                // TCP Socket 建立成功后启动守护线程，等收到心跳才标记已连接
                daemon.start()
                isConnecting.set(false)
                log.i(tag, "doConnect() TCP Socket建立成功 ${config.targetIp}:${config.targetPort}, 等待心跳确认连接")
                onConnectedCallback?.invoke()
                startReceiveLoop()
            } catch (e: Exception) {
                log.e(tag, "doConnect() TCP连接失败: ${e.message}, 目标=${config.targetIp}:${config.targetPort}", e)
                isConnecting.set(false)
                // 连接失败，自动重连
                reconnect()
            }
        }
    }

    private fun closeSocket() {
        synchronized(this) {
            try { inputStream?.close() } catch (_: Exception) {}
            inputStream = null
            try { outputStream?.close() } catch (_: Exception) {}
            outputStream = null
            try { socket?.close() } catch (_: Exception) {}
            socket = null
        }
    }

    private suspend fun doSend(bytes: ByteArray): Boolean {
        sendMutex.withLock {
            outputStream?.write(bytes)
            outputStream?.flush()
        }
        log.v(tag, "doSend() 发送成功, 长度=${bytes.size} bytes")
        return true
    }

    private fun startReceiveLoop() {
        val stream = inputStream ?: run {
            log.e(tag, "startReceiveLoop() inputStream为空，无法启动接收循环")
            return
        }
        scope.launch {
            log.d(tag, "startReceiveLoop() 启动数据接收循环")
            com.robotconnecttcp.util.FrameParser.readLoop(
                stream = stream,
                isActive = { !isReleasing },
                onFrame = { frameData ->
                    val head = frameData.copyOfRange(0, com.robotprotocolsdk.message.Head.HEAD_LENGTH)
                    val body = frameData.copyOfRange(com.robotprotocolsdk.message.Head.HEAD_LENGTH, frameData.size)
                        .toString(Charset.forName("UTF-8"))
                    val cmdType = CommandId.extractCommandTypeFromBody(body)
                    if (cmdType != null && CommandId.isHighFrequencyCommand(cmdType)) {
                        log.v(tag, "收到高频协议, command=$cmdType, body=$body")
                    } else {
                        log.i(tag, "收到协议, command=$cmdType, body=$body")
                    }
                    onResponseCallback?.invoke(ProtocolType.XML, head, body)
                    // 收到任意数据重置守护计时器
                    daemon.resetTime()
                },
                onError = { e ->
                    log.e(tag, "startReceiveLoop() 数据接收异常: ${e.message}", e)
                    markDisconnected()
                    reconnect()
                }
            )
            log.d(tag, "startReceiveLoop() 数据接收循环已结束")
        }
    }

    private fun handleTimeout() {
        log.w(tag, "handleTimeout() 通信超时(${config.connectSuccessTimeOut}ms未收到数据)，判定为断连")
        markDisconnected()
        closeSocket()
        reconnect()
    }

    private fun reconnect() {
        scope.launch {
            if (isReleasing || isConnecting.get()) {
                log.w(tag, "reconnect() 当前不满足重连条件(isReleasing=$isReleasing, isConnecting=${isConnecting.get()})，放弃重连")
                return@launch
            }
            log.w(tag, "reconnect() ${config.reconnectDelay}ms后尝试自动重连...")
            closeSocket()
            daemon.stop()
            delay(config.reconnectDelay)
            doConnect()
        }
    }

    private fun markConnected() {
        if (!_connected) {
            _connected = true
            onStateChanged?.invoke(true)
            log.i(tag, "markConnected() 连接状态变更为已连接")
        }
    }

    private fun markDisconnected() {
        if (_connected) {
            _connected = false
            onStateChanged?.invoke(false)
            log.i(tag, "markDisconnected() 连接状态变更为已断开")
        }
    }

    private suspend fun trySendInternal(bytes: ByteArray): Boolean {
        return try {
            doSend(bytes)
            true
        } catch (e: Exception) {
            log.e(tag, "trySendInternal() 发送异常: ${e.message}", e)
            markDisconnected()
            reconnect()
            false
        }
    }
}
