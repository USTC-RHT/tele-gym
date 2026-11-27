/*
 * Copyright 2026 Hangzhou Yunshenchu Technology Co., Ltd.
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 */

package com.robotcontroller.data

/**
 * 摇杆数据
 *
 * @param leftX 左摇杆 X 轴原始值
 * @param leftY 左摇杆 Y 轴原始值
 * @param rightX 右摇杆 X 轴原始值
 * @param rightY 右摇杆 Y 轴原始值
 * @param leftXNorm 左摇杆 X 轴归一化值 (-1.0 ~ 1.0)
 * @param leftYNorm 左摇杆 Y 轴归一化值 (-1.0 ~ 1.0)
 * @param rightXNorm 右摇杆 X 轴归一化值 (-1.0 ~ 1.0)
 * @param rightYNorm 右摇杆 Y 轴归一化值 (-1.0 ~ 1.0)
 */
data class JoystickData(
    val leftX: Int = 0,
    val leftY: Int = 0,
    val rightX: Int = 0,
    val rightY: Int = 0,
    val leftXNorm: Float = 0f,
    val leftYNorm: Float = 0f,
    val rightXNorm: Float = 0f,
    val rightYNorm: Float = 0f
){
    override fun toString(): String {
        return "JoystickData(leftX=$leftX, leftY=$leftY, rightX=$rightX, rightY=$rightY, leftXNorm=$leftXNorm, leftYNorm=$leftYNorm, rightXNorm=$rightXNorm, rightYNorm=$rightYNorm)"
    }
}
