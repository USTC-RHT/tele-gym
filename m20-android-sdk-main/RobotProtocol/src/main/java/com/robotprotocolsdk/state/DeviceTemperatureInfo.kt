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
 * 设备温度信息实体类。
 *
 * 封装机器狗各电机及各驱动器的实时温度数据。
 * 内部使用旧协议具名字段，解析时自动兼容新协议数组格式并转换为对应字段。
 *
 * 温度数据以字符串形式上报（单位 °C），Gson 会自动将 JSON 中的 Double 值转为 String 存储，便于 UI 直接展示。
 *
 * @param LeftFrontHipXMotor 左前髋X电机温度
 * @param LeftFrontHipXDriver 左前髋X驱动器温度
 * @param LeftFrontHipYMotor 左前髋Y电机温度
 * @param LeftFrontHipYDriver 左前髋Y驱动器温度
 * @param LeftFrontKneeMotor 左前膝电机温度
 * @param LeftFrontKneeDriver 左前膝驱动器温度
 * @param LeftFrontWheelMotor 左前轮电机温度
 * @param LeftFrontWheelDriver 左前轮驱动器温度
 * @param RightFrontHipXMotor 右前髋X电机温度
 * @param RightFrontHipXDriver 右前髋X驱动器温度
 * @param RightFrontHipYMotor 右前髋Y电机温度
 * @param RightFrontHipYDriver 右前髋Y驱动器温度
 * @param RightFrontKneeMotor 右前膝电机温度
 * @param RightFrontKneeDriver 右前膝驱动器温度
 * @param RightFrontWheelMotor 右前轮电机温度
 * @param RightFrontWheelDriver 右前轮驱动器温度
 * @param LeftBackHipXMotor 左后髋X电机温度
 * @param LeftBackHipXDriver 左后髋X驱动器温度
 * @param LeftBackHipYMotor 左后髋Y电机温度
 * @param LeftBackHipYDriver 左后髋Y驱动器温度
 * @param LeftBackKneeMotor 左后膝电机温度
 * @param LeftBackKneeDriver 左后膝驱动器温度
 * @param LeftBackWheelMotor 左后轮电机温度
 * @param LeftBackWheelDriver 左后轮驱动器温度
 * @param RightBackHipXMotor 右后髋X电机温度
 * @param RightBackHipXDriver 右后髋X驱动器温度
 * @param RightBackHipYMotor 右后髋Y电机温度
 * @param RightBackHipYDriver 右后髋Y驱动器温度
 * @param RightBackKneeMotor 右后膝电机温度
 * @param RightBackKneeDriver 右后膝驱动器温度
 * @param RightBackWheelMotor 右后轮电机温度
 * @param RightBackWheelDriver 右后轮驱动器温度
 */
data class DeviceTemperatureInfo(
    // 左前腿
    var LeftFrontHipXMotor: String? = null,
    var LeftFrontHipXDriver: String? = null,
    var LeftFrontHipYMotor: String? = null,
    var LeftFrontHipYDriver: String? = null,
    var LeftFrontKneeMotor: String? = null,
    var LeftFrontKneeDriver: String? = null,
    var LeftFrontWheelMotor: String? = null,
    var LeftFrontWheelDriver: String? = null,
    
    // 右前腿
    var RightFrontHipXMotor: String? = null,
    var RightFrontHipXDriver: String? = null,
    var RightFrontHipYMotor: String? = null,
    var RightFrontHipYDriver: String? = null,
    var RightFrontKneeMotor: String? = null,
    var RightFrontKneeDriver: String? = null,
    var RightFrontWheelMotor: String? = null,
    var RightFrontWheelDriver: String? = null,
    
    // 左后腿
    var LeftBackHipXMotor: String? = null,
    var LeftBackHipXDriver: String? = null,
    var LeftBackHipYMotor: String? = null,
    var LeftBackHipYDriver: String? = null,
    var LeftBackKneeMotor: String? = null,
    var LeftBackKneeDriver: String? = null,
    var LeftBackWheelMotor: String? = null,
    var LeftBackWheelDriver: String? = null,
    
    // 右后腿
    var RightBackHipXMotor: String? = null,
    var RightBackHipXDriver: String? = null,
    var RightBackHipYMotor: String? = null,
    var RightBackHipYDriver: String? = null,
    var RightBackKneeMotor: String? = null,
    var RightBackKneeDriver: String? = null,
    var RightBackWheelMotor: String? = null,
    var RightBackWheelDriver: String? = null
)
