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
 * 各主机 CPU 状态信息实体类。
 *
 * 机器狗内部包含三套计算主机：AOS（运动主机）、NOS（导航主机）、GOS（通用主机）。
 * 每套主机上报各自的温度与 CPU 占用率信息，通过本类统一封装。
 *
 * @param AOS 运动主机（AOS）状态
 * @param NOS 导航主机（NOS）状态
 * @param GOS 通用主机（GOS）状态
 */
data class CpuStatusInfo(
    var AOS: CPUBean? = null,
    var NOS: CPUBean? = null,
    var GOS: CPUBean? = null
) {
    /**
     * 单主机 CPU 状态信息。
     *
     * @param Temperature CPU 最高温度，单位 °C
     * @param FrequencyInt 交互（小核）CPU 占用率，单位 %
     * @param FrequencyApp 应用（大核）CPU 占用率，单位 %
     */
    data class CPUBean(
        var Temperature: Double = 0.0,
        var FrequencyInt: Double = 0.0,
        var FrequencyApp: Double = 0.0
    ) {
        /**
         * 判断该主机是否处于有效运行状态。
         *
         * 温度、小核占用率或大核占用率任一大于 0 时返回 true。
         */
        val isEnable: Boolean get() = Temperature > 0 || FrequencyInt > 0 || FrequencyApp > 0
    }
}
