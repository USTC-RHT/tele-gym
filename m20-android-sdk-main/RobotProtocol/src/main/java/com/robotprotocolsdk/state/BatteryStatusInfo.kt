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
 * 机器人电池状态信息实体类。
 *
 * 用于封装单块电池的电压、电量、温度、充电状态及序列号信息。
 * 机器人通常包含前后两块电池，通过 [batteryStatusLive] 列表承载。
 *
 * Gson 会自动将 JSON 中的 Double/Int 值转为 String 存储，便于 UI 直接展示。
 *
 * @param Voltage 电池电压，单位 V（如 "48.0"）
 * @param BatteryLevel 电池电量百分比（如 "85"）
 * @param battery_temperature 电池温度，单位 °C
 * @param charge 是否正在充电
 * @param serial 电池序列号
 */
data class BatteryStatusInfo(
    var Voltage: String? = null,
    var BatteryLevel: String? = null,
    var battery_temperature: String? = null,
    var charge: Boolean = false,
    var serial: String? = null
)
