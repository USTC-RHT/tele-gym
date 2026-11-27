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
 * 消息命令类型，用于唯一标识一条业务指令。
 *
 * 由 [type]（消息大类）和 [command]（具体命令码）组合而成，
 * 共同构成机器狗通信协议中的指令标识。
 *
 * 使用示例：
 * ```kotlin
 * val heartbeat = CommandType(100, 100)      // 心跳
 * val motionSwitch = CommandType(2, 22)      // 运动姿态切换
 * val gaitSwitch = CommandType(2, 23)        // 步态切换
 * ```
 *
 * @param type 消息类型（大类），如 2 表示运动控制，1002 表示状态查询
 * @param command 消息命令码（小类），如 22 表示姿态切换，23 表示步态切换
 */
data class CommandType(
    val type: Int,
    val command: Int = 1
) {

    /**
     * 比较两个 [CommandType] 是否相等，仅比较 [type] 和 [command] 字段。
     */
    override fun equals(other: Any?): Boolean {
        if (other is CommandType) return other.type == type && other.command == command
        return super.equals(other)
    }

    /**
     * 生成哈希码，基于 [type] 和 [command] 计算。
     */
    override fun hashCode(): Int {
        var result = type
        result = 31 * result + command
        return result
    }

    /**
     * 返回 "type-command" 格式的字符串表示。
     */
    override fun toString(): String {
        return "$type-$command"
    }
}
