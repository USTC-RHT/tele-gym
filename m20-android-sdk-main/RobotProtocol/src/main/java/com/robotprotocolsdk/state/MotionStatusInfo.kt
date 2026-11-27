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
 * 机器人运动状态详细信息实体类。
 *
 * 由机器狗运动控制系统以 10Hz 频率上报，包含姿态角、加速度、角速度、
 * 线速度、机身高度及负载等信息。
 * 通常配合 [com.robotstate.state.RobotStatesManager.motionStatusInfoLive] 使用。
 *
 * Gson 会自动将 JSON 中的 Double 值转为 String 存储，便于 UI 直接展示。
 *
 * @param Roll 横滚角（Roll），单位度；前视图逆时针为正
 * @param Pitch 俯仰角（Pitch），单位度；左侧视图逆时针为正
 * @param Yaw 偏航角（Yaw），单位度；俯视图逆时针为正
 * @param OmegaX X 轴角速度，单位 rad/s
 * @param OmegaY Y 轴角速度，单位 rad/s
 * @param OmegaZ Z 轴角速度，单位 rad/s
 * @param AngularZ Z 轴角速度（与 OmegaZ 含义相同，旧协议兼容字段）
 * @param LinearX X 方向线速度，单位 m/s
 * @param LinearY Y 方向线速度，单位 m/s
 * @param AccX X 轴加速度，单位 m/s²
 * @param AccY Y 轴加速度，单位 m/s²
 * @param AccZ Z 轴加速度，单位 m/s²
 * @param Height 机身离地高度，单位 m
 * @param Payload 当前负载重量，单位 kg
 * @param RemainMile 预估剩余续航里程，单位 km
 * @param Gait 当前步态编码
 * @param MotionState 当前运动状态编码
 */
data class MotionStatusInfo(
    var Roll: String? = null,
    var Pitch: String? = null,
    var Yaw: String? = null,
    var OmegaX: String? = null,
    var OmegaY: String? = null,
    var OmegaZ: String? = null,
    var AngularZ: String? = null,
    var LinearX: String? = null,
    var LinearY: String? = null,
    var AccX: String? = null,
    var AccY: String? = null,
    var AccZ: String? = null,
    var Height: String? = null,
    var Payload: String? = null,
    var RemainMile: String? = null,
    var Gait: String? = null,
    var MotionState: String? = null
)
