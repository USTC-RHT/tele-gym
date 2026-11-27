/*
 * Copyright 2026 Hangzhou Yunshenchu Technology Co., Ltd.
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 */

package com.robotcontroller.impl

import com.robotcontroller.util.LogUtils
import com.skydroid.rcsdk.RCSDKManager
import com.skydroid.rcsdk.common.DeviceType

/**
 * 设备信息工具类
 * 用于判断当前设备支持的手柄类型（仅支持云卓 G20）
 */
object DeviceInfoUtil {
    private const val TAG = "DeviceInfoUtil"

    fun isG20(): Boolean = (RCSDKManager.getDeviceType() == DeviceType.G20).also {
        if (it) LogUtils.d(TAG, "当前设备为云卓G20手柄")
    }
}
