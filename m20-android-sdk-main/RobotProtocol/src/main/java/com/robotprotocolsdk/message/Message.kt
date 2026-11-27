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
 * 通信消息载体，封装帧头、帧头参数和消息体数据。
 *
 * [Message] 是协议模块中所有通信数据的基本单位。
 * 发送前需在连接模块中通过扩展函数 [toBytes] 结合协议转换器序列化为字节数组；
 * 接收后从字节数组中反序列化得到。
 *
 * 使用示例：
 * ```kotlin
 * val msg = Message(
 *     head = Head.newHead(),
 *     bodyParms = mapOf("MotionParam" to 1)
 * )
 * ```
 *
 * @param head 消息帧头，包含消息 ID 和协议类型标识
 * @param headParms 帧头扩展参数（预留，当前未使用）
 * @param bodyParms 消息体数据，以 Map 形式承载业务字段
 */
class Message(
    val head: Head? = null,
    val headParms: Map<String, Any>? = null,
    val bodyParms: Map<String, Any>? = null,
    /** 消息对应的命令类型，用于日志分级和消息路由；由工厂方法自动设置 */
    val commandType: CommandType? = null
) {
    /**
     * 返回消息的字符串描述，包含帧头和 bodyParms 摘要。
     */
    override fun toString(): String {
        return (head?.toString() ?: "NO Head") + " headParms:$headParms bodyParms:$bodyParms"
    }
}
