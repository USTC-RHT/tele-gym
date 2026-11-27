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

import com.robotprotocolsdk.protocol.ProtocolConverter


/**
 * UDP 连接配置类，创建 [UdpConnection] 时必须传入的完整参数。
 *
 * @param targetIp 目标 IP 地址
 * @param targetPort 目标端口
 * @param protocolConverter 协议转换器，负责消息体序列化/反序列化
 * @param connectSuccessTimeOut 通信超时时间（毫秒），超时未收到数据则触发断连，默认 2000ms
 * @param reconnectDelay 重连间隔（毫秒），默认 500ms
 */
data class UdpConnectionConfig(
    val targetIp: String,
    val targetPort: Int,
    val protocolConverter: ProtocolConverter,
    val connectSuccessTimeOut: Long = 2000L,
    val reconnectDelay: Long = 500L
)
