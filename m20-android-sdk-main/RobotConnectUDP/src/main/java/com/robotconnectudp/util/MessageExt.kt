/*
 * Copyright 2026 Hangzhou Yunshenchu Technology Co., Ltd.
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 */

package com.robotconnectudp.util

import com.robotprotocolsdk.message.Head
import com.robotprotocolsdk.message.Message
import com.robotprotocolsdk.protocol.ProtocolConverter

/**
 * 将 [Message] 序列化为字节数组的扩展函数。
 */
fun Message.toBytes(protocolConverter: ProtocolConverter, withHead: Boolean = true): ByteArray {
    val bodyArray = protocolConverter.serialize(bodyParms ?: emptyMap())
    val h = head
    return if (withHead && h != null) {
        h.toByteArray(bodyArray.size, protocolConverter.protocolTypeByte) + bodyArray
    } else {
        bodyArray
    }
}
