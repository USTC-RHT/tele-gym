/*
 * Copyright 2026 Hangzhou Yunshenchu Technology Co., Ltd.
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 */

package com.robotprotocolsdk.message

/**
 * 通信协议类型枚举，标识连接模块使用的序列化协议。
 *
 * - [JSON]: JSON 协议，协议类型字节 0x01，通常用于 UDP 连接
 * - [XML]: XML 协议，协议类型字节 0x00，通常用于 TCP 连接
 */
enum class ProtocolType(val typeByte: Byte) {
    /** JSON 协议，类型字节 0x01 */
    JSON(0x01),
    /** XML 协议，类型字节 0x00 */
    XML(0x00)
}
