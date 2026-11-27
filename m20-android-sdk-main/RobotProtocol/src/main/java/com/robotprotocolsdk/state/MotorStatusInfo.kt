/*
 * Copyright 2026 Hangzhou Yunshenchu Technology Co., Ltd.
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 */

package com.robotprotocolsdk.state

/**
 * 机器人电机/关节状态信息实体类。
 *
 * 由机器狗运动控制系统上报，包含各关节位置及轮子实时转速数据。
 * 内部使用旧协议具名字段，解析时自动兼容新协议数组格式并转换为对应字段。
 * 通常配合 [com.robotstate.state.RobotStatesManager.motorStatusInfoLive] 使用。
 *
 * Gson 会自动将 JSON 中的 Double 值转为 String 存储，便于 UI 直接展示。
 *
 * ## 字段说明
 * - HipX/HipY/Knee：关节位置（角度），单位 rad
 * - Wheel：轮子实时转速，单位 rad/s
 *
 * @param LeftFrontHipX 左前腿髋关节X轴位置，单位 rad
 * @param LeftFrontHipY 左前腿髋关节Y轴位置，单位 rad
 * @param LeftFrontKnee 左前腿膝关节位置，单位 rad
 * @param LeftFrontWheel 左前轮实时转速，单位 rad/s
 * @param RightFrontHipX 右前腿髋关节X轴位置，单位 rad
 * @param RightFrontHipY 右前腿髋关节Y轴位置，单位 rad
 * @param RightFrontKnee 右前腿膝关节位置，单位 rad
 * @param RightFrontWheel 右前轮实时转速，单位 rad/s
 * @param LeftBackHipX 左后腿髋关节X轴位置，单位 rad
 * @param LeftBackHipY 左后腿髋关节Y轴位置，单位 rad
 * @param LeftBackKnee 左后腿膝关节位置，单位 rad
 * @param LeftBackWheel 左后轮实时转速，单位 rad/s
 * @param RightBackHipX 右后腿髋关节X轴位置，单位 rad
 * @param RightBackHipY 右后腿髋关节Y轴位置，单位 rad
 * @param RightBackKnee 右后腿膝关节位置，单位 rad
 * @param RightBackWheel 右后轮实时转速，单位 rad/s
 */
data class MotorStatusInfo(
    var LeftFrontHipX: String? = null,
    var LeftFrontHipY: String? = null,
    var LeftFrontKnee: String? = null,
    var LeftFrontWheel: String? = null,
    var RightFrontHipX: String? = null,
    var RightFrontHipY: String? = null,
    var RightFrontKnee: String? = null,
    var RightFrontWheel: String? = null,
    var LeftBackHipX: String? = null,
    var LeftBackHipY: String? = null,
    var LeftBackKnee: String? = null,
    var LeftBackWheel: String? = null,
    var RightBackHipX: String? = null,
    var RightBackHipY: String? = null,
    var RightBackKnee: String? = null,
    var RightBackWheel: String? = null
)
