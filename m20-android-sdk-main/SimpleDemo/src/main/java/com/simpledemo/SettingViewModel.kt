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

import androidx.lifecycle.ViewModel
import com.robotstate.state.RobotStatesManager
import com.robotstate.state.isDampingModeState

/**
 * 设置页面 ViewModel。
 *
 * 仅负责急停相关的操作逻辑。
 * 各 Fragment 直接观察 [RobotStatesManager] 中的 LiveData，
 * 并使用 [ValueFormat] 格式化显示，无需经过 ViewModel 中转。
 */
class SettingViewModel : ViewModel() {

    /** 切换软急停状态 */
    fun toggleEmergencyStop() {
        if (RobotStatesManager.isDampingModeState()) {
            SimpleRobotSdk.sendExitDampingMode()
        } else {
            SimpleRobotSdk.sendEnterDampingMode()
        }
    }
}
