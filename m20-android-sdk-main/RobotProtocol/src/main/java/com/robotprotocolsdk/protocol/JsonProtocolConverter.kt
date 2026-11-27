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
 * JSON 协议转换器实现，供 RobotConnectUDP 模块使用。
 *
 * 通过构造函数注入序列化和反序列化函数，解除对具体 JSON 库的硬依赖。
 * 上层模块（如 SimpleDemo）通过此统一包路径创建实例，无论使用 TCP 还是 UDP 均无需修改 import。
 *
 * @param serializer   将 Map 序列化为 JSON 字符串的函数（由调用方提供，如 Gson）
 * @param deserializer 将 JSON 字符串反序列化为 Map 的函数（由调用方提供，如 Gson）
 */
class JsonProtocolConverter(
    private val serializer: (Map<String, Any?>) -> String,
    private val deserializer: (String) -> Map<String, Any?>?
) : ProtocolConverter {

    override val protocolTypeByte: Byte = 0x01

    override fun serialize(data: Map<String, Any?>): ByteArray {
        return serializer(data).toByteArray(Charsets.UTF_8)
    }

    override fun deserialize(bytes: ByteArray): Map<String, Any?>? {
        return deserializer(bytes.toString(Charsets.UTF_8))
    }
}
