/*
 * Copyright 2026 Hangzhou Yunshenchu Technology Co., Ltd.
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 */

package com.simpledemo

import kotlin.math.PI

/**
 * 数值格式化工具。
 *
 * 提供通用的数值格式化方法，用于将机器人上报的原始字符串值
 * 转换为带单位、保留指定小数位的 UI 显示字符串。
 *
 * 使用示例：
 * ```kotlin
 * ValueFormat.fmtDecimal("48.5", "V")      // → "48.50V"
 * ValueFormat.fmtRadToDeg("1.5708")        // → "90.00°"
 * ```
 */
object ValueFormat {

    /** 弧度转角度的乘数因子：180 / π */
    private const val RAD_TO_DEG = 180.0 / PI

    /**
     * 格式化数值字符串，保疙1位小数并附加单位。
     *
     * @param value 原始字符串值（如 "48.5"）
     * @param unit 单位后缀（如 "V"、"°C"、"MHz"、"rad/s"）
     * @return 格式化后的字符串（如 "48.5V"）；无效值返回 "--"
     */
    fun fmtDecimal(value: String?, unit: String): String {
        if (value.isNullOrEmpty()) return "--"
        val d = value.toDoubleOrNull() ?: return "--"
        return "${"%.1f".format(d)}$unit"
    }

    /**
     * 格式化数值字符串为整数并附加单位（用于电量显示）。
     *
     * @param value 原始字符串值（如 "85.5"）
     * @param unit 单位后缀（如 "%"）
     * @return 格式化后的字符串（如 "86%"）；无效值返回 "--"
     */
    fun fmtInteger(value: String?, unit: String): String {
        if (value.isNullOrEmpty()) return "--"
        val d = value.toDoubleOrNull() ?: return "--"
        return "${"%.0f".format(d)}$unit"
    }

    /**
     * 将弧度值转换为角度值，保留2位小数并附加 "°" 单位。
     *
     * @param value 弧度值字符串
     * @return 格式化后的角度字符串（如 "90.00°"）；无效值返回 "--"
     */
    fun fmtRadToDeg(value: String?): String {
        if (value.isNullOrEmpty()) return "--"
        val d = value.toDoubleOrNull() ?: return "--"
        return "${"%.2f".format(d * RAD_TO_DEG)}°"
    }
}
