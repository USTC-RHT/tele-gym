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

/**
 * 机器人连接统一配置类，供 [IRobotConnection.connect] 使用。
 *
 * TCP 和 UDP 两种连接方式的公共参数完全一致，协议转换器由各实现类在构造时注入。
 *
 * @param targetIp              目标 IP 地址
 * @param targetPort            目标端口
 * @param connectSuccessTimeOut 通信超时时间（毫秒），超时未收到数据则触发断连，默认 2000ms
 * @param reconnectDelay        重连/重建间隔（毫秒），默认 500ms
 */
data class ConnectionConfig(
    val targetIp: String,
    val targetPort: Int,
    val connectSuccessTimeOut: Long = 2000L,
    val reconnectDelay: Long = 500L
)
