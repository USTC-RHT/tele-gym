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
 * 设备使能开关状态信息实体类。
 *
 * 封装机器狗各外设及功能模块的电源/使能开关状态，
 * 包括雷达、摄像头、GPS、指示灯、负载电源等。
 *
 * 注意：补光灯状态不在本类中，由 [LedStatusInfo] 单独解析，
 * 通过 [com.robotstate.state.RobotStatesManager.fillLightStatusLive] 获取。
 *
 * @param FanSpeed 风扇转速
 * @param LoadPower 外部负载电源开关：1=开启，0=关闭
 * @param LedHost 本机指示灯开关：1=开启，0=关闭（注意：非补光灯，补光灯状态见LedStatusInfo.Fill）
 * @param LedExt 外部指示灯开关：1=开启，0=关闭（注意：非补光灯，补光灯状态见LedStatusInfo.Fill）
 * @param FP 图传/对频模块开关：1=开启，0=关闭
 * @param Lidar 前后雷达电源开关状态
 * @param GPS GPS 模块开关：1=开启，0=关闭
 * @param GPSMode GPS 工作模式位掩码
 * @param Video 前后摄像头电源开关状态
 */
data class DeviceEnableStatusInfo(
    var FanSpeed: Int = 0,
    var LoadPower: Int = 0,
    /** 本机指示灯开关：1=开启，0=关闭（注意：非补光灯，补光灯状态见LedStatusInfo.Fill） */
    var LedHost: Int = 0,
    /** 外部指示灯开关：1=开启，0=关闭（注意：非补光灯，补光灯状态见LedStatusInfo.Fill） */
    var LedExt: Int = 0,
    var FP: Int = 0,
    var Lidar: LidarBean? = null,
    var GPS: Int = 0,
    var GPSMode: Long = 0L,
    var Video: VideoBean? = null
) {
    /**
     * 雷达前后开关状态。
     *
     * @param Front 前雷达：1=开启，0=关闭
     * @param Back 后雷达：1=开启，0=关闭
     */
    data class LidarBean(
        var Front: Int = 0,
        var Back: Int = 0
    )

    /**
     * 摄像头前后开关状态。
     *
     * @param Front 前摄像头：1=开启，0=关闭
     * @param Back 后摄像头：1=开启，0=关闭
     */
    data class VideoBean(
        var Front: Int = 0,
        var Back: Int = 0
    )
}
