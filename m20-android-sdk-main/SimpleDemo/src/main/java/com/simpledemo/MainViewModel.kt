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

import androidx.lifecycle.LiveData
import androidx.lifecycle.MediatorLiveData
import androidx.lifecycle.ViewModel
import com.robotstate.error.RobotErrorManager
import com.robotstate.state.RobotStatesManager
import com.robotstate.state.isDampingModeState

/**
 * 主页面 ViewModel。
 *
 * 提供通讯状态、电池信息、使用模式、步态、充电状态等 LiveData，
 * 供 [MainActivity] 观察并更新 UI。
 *
 * 注意：所有字符串格式化由 Activity 层处理，避免 Application context locale 不同步问题。
 */
class MainViewModel : ViewModel() {

    val commStateText: LiveData<Boolean?> = RobotStatesManager.robotConnectStatus
    
    val battery1Text = RobotStatesManager.batteryStatusLive
    
    val battery2Text = RobotStatesManager.batteryStatusLive

    val useModeState: LiveData<Int?> = RobotStatesManager.robotModeStateLive

    val gaitState: LiveData<Int?> = RobotStatesManager.gaitStateLive

    val chargeStateText: LiveData<Int?> = RobotStatesManager.autoChargeStateLive

    val errorListLive = RobotErrorManager.errorListLive

    val isEmergencyStop: MediatorLiveData<Boolean> = MediatorLiveData<Boolean>().apply {
        addSource(RobotStatesManager.motionStateLive) {
            postValue(RobotStatesManager.isDampingModeState())
        }
    }

    fun standUp() = SimpleRobotSdk.sendStandUpMsg()

    fun lieDown() = SimpleRobotSdk.sendSitDownMsg()

    fun emergencyStop() {
        if (RobotStatesManager.isDampingModeState()) {
            SimpleRobotSdk.sendExitDampingMode()
        } else {
            SimpleRobotSdk.sendEnterDampingMode()
        }
    }

    fun changeUseMode(mode: Int) = SimpleRobotSdk.sendChangeRobotUseModeMsg(mode)

    fun changeGait(gait: Int) = SimpleRobotSdk.sendGaitMsg(gait)

    fun toggleCharge() {
        //充电状态（0=空闲, 1=前往电桩, 2=充电中, 3=退出电桩, 4=异常, 5=在桩未充电）
        val state = RobotStatesManager.autoChargeStateLive.value
        when (state) {
            0x0000 -> {
                // 空闲状态：开始充电
                SimpleRobotSdk.sendStartChargeMsg()
            }
            0x0001 -> {
                // 前往电桩过程中：取消充电
                SimpleRobotSdk.sendCancelChargeMsg()
            }
            0x0002, 0x0005 -> {
                // 充电中或在桩未充电：退出充电
                SimpleRobotSdk.sendStopChargeMsg()
            }
            0x0003 -> {
                // 退出电桩过程中：停止退桩
                SimpleRobotSdk.sendStopExitChargeMsg()
            }
            0x0004, 0x1000 -> {
                // 异常状态：充电重置
                SimpleRobotSdk.sendResetChargeMsg()
            }
            else -> {
                // 未知状态：尝试重置
                SimpleRobotSdk.sendResetChargeMsg()
            }
        }
    }
}
