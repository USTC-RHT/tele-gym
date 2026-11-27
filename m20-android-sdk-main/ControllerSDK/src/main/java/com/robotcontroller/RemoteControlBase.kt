/*
 * Copyright 2026 Hangzhou Yunshenchu Technology Co., Ltd.
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 */

package com.robotcontroller

import android.content.Context
import androidx.lifecycle.LifecycleCoroutineScope
import com.robotcontroller.data.JoystickData
import com.robotcontroller.util.LogUtils
import com.robotcontroller.livedata.FilterMutableLiveData

/**
 * 手柄遥控抽象基类
 *
 * 定义手柄通用的 LiveData 输出和生命周期方法。
 * 手柄类型（G20）继承此类实现具体的连接和数据解析逻辑。
 */
abstract class RemoteControlBase {

    /** 摇杆中心点原始值 */
    protected val CENTER = 1500

    /** 摇杆半量程（center → max 的距离） */
    protected val HALF_RANGE = 450

    /**
     * 摇杆死区归一化值，范围 0~0.5，默认 0（无死区）。
     *
     * 死区以摇杆中心为基准，deadzone 值直接表示归一化死区半径。
     * 例如 deadzone = 0.1 时，死区半径 = 0.1 × 450 = 45，
     * 即原始值在 [1455, 1545] 范围内归一化值均为 0。
     */
    var deadzone: Float = 0f
        set(value) {
            field = value.coerceIn(0f, 0.5f)
            LogUtils.d("RemoteControlBase", "deadzone 设为 $field")
        }

    /** 物理按键按下状态列表 */
    val physicalKeyStatesLive = FilterMutableLiveData<List<PhysicalKeyBase>?>(null)

    /** 对频/接收机连接状态 */
    val d2dConnectStateLive = FilterMutableLiveData<Boolean>(false)

    /** 对频/接收机信号强度（百分比或 RSRP） */
    val d2dSignalLive = FilterMutableLiveData<Int>(-1)

    /** 手柄软急停按钮状态 */
    val softEmergencyStopLive = FilterMutableLiveData<Boolean>(false)

    /** 摇杆实时数据 */
    val joystickDataLive = FilterMutableLiveData<JoystickData>(JoystickData())

    protected var resume: Boolean = false

    /** 软急停按钮触发判断：是否需要发送软急停命令 */
    abstract fun needSendSoftEmergencyStopMessage(): Boolean

    /**
     * 连接手柄
     * @param context Context
     * @param scope 生命周期绑定的协程作用域
     * @param onException 异常回调
     */
    abstract fun connect(
        context: Context,
        scope: LifecycleCoroutineScope,
        onException: ((Exception) -> Unit)? = null
    )

    /** 断开手柄连接 */
    abstract fun disconnect()

    /** Activity onResume 时调用，恢复轴指令发送 */
    fun onResume() {
        resume = true
    }

    /** Activity onPause 时调用，暂停轴指令发送 */
    fun onPause() {
        resume = false
    }

    /**
     * 将摇杆原始值归一化，应用死区逻辑。
     *
     * 原始值范围：[1050, 1950]，中心 1500，半量程 450。
     * 死区半径 = deadzone × 450。
     * - 死区内（|raw - center| ≤ deadRadius）：归一化值 = 0
     * - 死区外负侧：线性映射到 [-1, 0)
     * - 死区外正侧：线性映射到 (0, 1]
     *
     * @param raw 摇杆原始值
     * @return 归一化值 [-1.0, 1.0]
     */
    protected fun normalizeWithDeadzone(raw: Int): Float {
        val deadRadius = deadzone * HALF_RANGE
        val offset = raw - CENTER
        return when {
            deadRadius <= 0f -> offset / HALF_RANGE.toFloat()
            offset > deadRadius -> (offset - deadRadius) / (HALF_RANGE - deadRadius)
            offset < -deadRadius -> (offset + deadRadius) / (HALF_RANGE - deadRadius)
            else -> 0f
        }
    }

    init {
        LogUtils.d("RemoteControlBase", "RemoteControlBase 初始化完成")
    }
}
