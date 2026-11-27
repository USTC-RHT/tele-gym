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
 * 补光灯（LED）状态信息实体类。
 *
 * 封装机器狗前后补光灯的开关状态。
 *
 * @param Fill 前后补光灯开关详情
 */
data class LedStatusInfo(
    var Fill: FillBean? = null
) {
    /**
     * 补光灯前后开关状态。
     *
     * @param Front 前补光灯状态，1=开启，0=关闭
     * @param Back 后补光灯状态，1=开启，0=关闭
     */
    data class FillBean(
        var Front: Int = 0,
        var Back: Int = 0
    )
}
