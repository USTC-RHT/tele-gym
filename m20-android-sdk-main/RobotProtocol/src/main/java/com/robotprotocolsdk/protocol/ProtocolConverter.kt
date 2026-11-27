/*
 * Copyright 2026 Hangzhou Yunshenchu Technology Co., Ltd.
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 */

package com.robotprotocolsdk.protocol

/**
 * 通信协议转换接口，定义消息体序列化与反序列化的标准契约。
 *
 * 由 RobotConnectTCP（XML 协议）和 RobotConnectUDP（JSON 协议）各自的实现类实现。
 * 上层模块（如 RobotSDK/SimpleDemo）统一通过此包路径引用，切换连接方式时无需修改 import。
 */
interface ProtocolConverter {

    /** 协议类型标识字节，写入帧头的第 8 字节 */
    val protocolTypeByte: Byte

    /** 将数据 Map 序列化为字节数组 */
    fun serialize(data: Map<String, Any?>): ByteArray

    /** 将字节数组反序列化为数据 Map */
    fun deserialize(bytes: ByteArray): Map<String, Any?>?
}
