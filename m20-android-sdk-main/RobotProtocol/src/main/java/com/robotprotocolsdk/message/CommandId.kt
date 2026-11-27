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
 * 机器人通信协议命令 ID 常量集合。
 *
 * 每个常量对应一条具体的业务指令，由 [CommandType]（type + command）组合而成。
 * 所有命令按功能域分组：心跳、状态上报、运动控制、步态切换、设备使能、传感器管理等。
 *
 * 使用方式：
 * ```kotlin
 * val heartbeat = CommandId.HEAT_MSG_ID
 * val motion = CommandId.MOTION_MSG_ID
 * ```
 */
object CommandId {
    val HEAT_MSG_ID = CommandType(100, 100)//心跳
    val ROBOT_ERROR_STATE_MSG_ID = CommandType(1002, 3)//查询机器狗异常状态
    val ROBOT_MOTION_STATE_MSG_ID = CommandType(1002, 4)//运动状态上报
    val ROBOT_DEVICE_STATE_MSG_ID = CommandType(1002, 5)//设备状态上报
    val ROBOT_BASE_STATE_MSG_ID = CommandType(1002, 6)//查询机器狗状态状态

    val MOTION_MSG_ID = CommandType(2, 22)//运动姿态切换
    val GAIT_MSG_ID = CommandType(2, 23)//步态切换
    val AXIXS_ACTION_MSG_ID = CommandType(2, 21)//轴指令
    val CHARGE_MSG_ID = CommandType(2, 24)//自主充电指令
    val FILL_LIGHT_MSG_ID = CommandType(1101, 2)//补光灯控制指令
    val USE_MODE_MSG_ID = CommandType(1101, 5)//使用模式切换

    /** 高频发送指令集合：心跳(200ms)、轴指令(80ms)、手柄按键(高频触发) */
    private val HIGH_FREQUENCY_COMMANDS = setOf(
        HEAT_MSG_ID,
        AXIXS_ACTION_MSG_ID
    )

    /** 判断指定命令是否为高频发送指令 */
    fun isHighFrequencyCommand(commandType: CommandType): Boolean =
        commandType in HIGH_FREQUENCY_COMMANDS

    /**
     * 从收到的消息体字符串中提取 [CommandType]。
     *
     * 支持两种协议格式：
     * - JSON: `{"PatrolDevice":{"Type":2,"Command":21,...}}` 或直接 `{"Type":2,"Command":21,...}`
     * - XML: `<PatrolDevice><Type>2</Type><Command>21</Command>...</PatrolDevice>` 或直接 `<Type>2</Type><Command>21</Command>`
     *
     * @param body 消息体字符串（JSON 或 XML）
     * @return 提取到的 [CommandType]，提取失败返回 null
     */
    fun extractCommandTypeFromBody(body: String): CommandType? {
        // 尝试 JSON 格式匹配: "Type":数字,"Command":数字
        val jsonTypeRegex = """"Type"\s*:\s*(\d+)""".toRegex()
        val jsonCmdRegex = """"Command"\s*:\s*(\d+)""".toRegex()
        val jsonTypeMatch = jsonTypeRegex.find(body)
        val jsonCmdMatch = jsonCmdRegex.find(body)
        if (jsonTypeMatch != null && jsonCmdMatch != null) {
            val type = jsonTypeMatch.groupValues[1].toIntOrNull() ?: return null
            val command = jsonCmdMatch.groupValues[1].toIntOrNull() ?: return null
            return CommandType(type, command)
        }

        // 尝试 XML 格式匹配: <Type>数字</Type> <Command>数字</Command>
        val xmlTypeRegex = """<Type>(\d+)</Type>""".toRegex(RegexOption.IGNORE_CASE)
        val xmlCmdRegex = """<Command>(\d+)</Command>""".toRegex(RegexOption.IGNORE_CASE)
        val xmlTypeMatch = xmlTypeRegex.find(body)
        val xmlCmdMatch = xmlCmdRegex.find(body)
        if (xmlTypeMatch != null && xmlCmdMatch != null) {
            val type = xmlTypeMatch.groupValues[1].toIntOrNull() ?: return null
            val command = xmlCmdMatch.groupValues[1].toIntOrNull() ?: return null
            return CommandType(type, command)
        }

        return null
    }
}
