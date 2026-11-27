/*
 * Copyright 2026 Hangzhou Yunshenchu Technology Co., Ltd.
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 */

package com.robotconnecttcp.protocol

import com.robotprotocolsdk.protocol.ProtocolConverter

/**
 * XML 协议转换器实现，供 RobotConnectTCP 模块内部使用。
 *
 * 实现 [com.robotprotocolsdk.protocol.ProtocolConverter] 统一接口。
 * 上层建议直接使用 [com.robotprotocolsdk.protocol.XmlProtocolConverter]。
 */
class XmlProtocolConverter(
    private val serializer: (Map<String, Any?>) -> String,
    private val deserializer: (String) -> Map<String, Any?>?
) : ProtocolConverter {

    override val protocolTypeByte: Byte = 0x00

    override fun serialize(data: Map<String, Any?>): ByteArray {
        return serializer(data).toByteArray(Charsets.UTF_8)
    }

    override fun deserialize(bytes: ByteArray): Map<String, Any?>? {
        return deserializer(bytes.toString(Charsets.UTF_8))
    }
}
