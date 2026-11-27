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

import android.app.Application
import android.content.Context
import androidx.lifecycle.LifecycleCoroutineScope
import com.robotcontroller.util.LogUtils
import com.robotcontroller.impl.DeviceInfoUtil
import com.robotcontroller.impl.YzG20ConnectUtils
import com.skydroid.rcsdk.RCSDKManager
import com.skydroid.rcsdk.SDKManagerCallBack
import com.skydroid.rcsdk.common.error.SkyException

/**
 * 手柄控制器管理器
 *
 * 统一入口，负责根据设备类型自动选择对应的手柄实现（支持云卓 G20），
 * 并对外暴露按键状态、摇杆数据、连接状态等 LiveData。
 *
 * 使用步骤：
 * 1. 在 Application.onCreate() 中调用 [init]，完成 RCSDK 全局初始化（只需一次）。
 * 2. 在 Activity.onCreate() 中调用 [connect]，建立手柄连接并开始数据采集。
 */
object ControllerManager {

    private val TAG: String = ControllerManager::class.java.simpleName

    /** 当前使用的手柄实现 */
    private var remoteControlBase: RemoteControlBase? = null

    /** 摇杆实时数据 LiveData */
    val joystickDataLive
        get() = remoteControlBase?.joystickDataLive

    /** 物理按键状态 LiveData（当前按下的按键列表） */
    val physicalKeyStatesLive
        get() = remoteControlBase?.physicalKeyStatesLive

    /** 手柄连接状态 LiveData */
    val d2dConnectStateLive
        get() = remoteControlBase?.d2dConnectStateLive

    /** 手柄信号强度 LiveData */
    val d2dSignalLive
        get() = remoteControlBase?.d2dSignalLive

    /** 软急停状态 LiveData */
    val softEmergencyStopLive
        get() = remoteControlBase?.softEmergencyStopLive

    /**
     * 初始化 RCSDK，必须在 Application.onCreate() 中调用，且只需调用一次。
     *
     * 按照云卓 RCSDK 官方建议，initSDK 应在 Application 级别完成，
     * 以确保后续 [connect] 时 [DeviceInfoUtil.isG20] 能正确识别设备型号。
     *
     * @param application Application 实例
     */
    fun init(application: Application) {
        LogUtils.i(TAG, "init() 初始化 RCSDK")
        try {
            RCSDKManager.initSDK(application, object : SDKManagerCallBack {
                override fun onRcConnected() {
                    LogUtils.i(TAG, "init() onRcConnected()")
                }

                override fun onRcConnectFail(e: SkyException?) {
                    LogUtils.e(TAG, "init() onRcConnectFail: $e")
                }

                override fun onRcDisconnect() {
                    LogUtils.i(TAG, "init() onRcDisconnect()")
                }
            })
        } catch (e: Exception) {
            LogUtils.e(TAG, "init() RCSDK 初始化异常: ${e.message}", e)
        }
    }

    /**
     * 连接手柄，在 Activity.onCreate() 中调用。
     *
     * 调用前须确保已在 Application 中执行过 [init]。
     * 内部会调用 RCSDKManager.connectToRC() 并根据设备型号自动匹配手柄实现。
     */
    fun connect(
        context: Context,
        scope: LifecycleCoroutineScope,
        onException: ((Exception) -> Unit)? = null
    ) {
        LogUtils.i(TAG, "connect() 开始连接手柄, 当前设备型号=${android.os.Build.MODEL}")
        try {
            RCSDKManager.connectToRC()
            remoteControlBase = resolveController()
            if (remoteControlBase == null) {
                LogUtils.w(TAG, "connect() 未找到匹配的手柄实现，请检查设备型号是否支持")
            } else {
                LogUtils.i(TAG, "connect() 已匹配到手柄实现: ${remoteControlBase!!::class.java.simpleName}")
            }
            remoteControlBase?.connect(context, scope, onException)
        } catch (e: Exception) {
            LogUtils.e(TAG, "connect() 手柄连接异常: ${e.message}", e)
            onException?.invoke(e)
        }
    }

    /**
     * 根据设备类型解析对应的手柄实现（仅支持云卓 G20）
     */
    private fun resolveController(): RemoteControlBase? {
        val controller = when {
            DeviceInfoUtil.isG20() -> YzG20ConnectUtils()
            else -> null
        }
        LogUtils.d(TAG, "resolveController() 设备类型解析结果: ${controller?.javaClass?.simpleName ?: "无匹配"}")
        return controller
    }

    /**
     * 断开手柄连接
     */
    fun disconnect() {
        LogUtils.i(TAG, "disconnect() 断开手柄连接")
        try {
            remoteControlBase?.disconnect()
        } catch (e: Exception) {
            LogUtils.e(TAG, "disconnect() 手柄断开异常: ${e.message}", e)
        }
    }

    /** 恢复轴指令发送 */
    fun onResume() {
        LogUtils.d(TAG, "onResume() 恢复轴指令发送")
        remoteControlBase?.onResume()
    }

    /** 暂停轴指令发送 */
    fun onPause() {
        LogUtils.d(TAG, "onPause() 暂停轴指令发送")
        remoteControlBase?.onPause()
    }

    /** 当前是否有手柄实现 */
    fun hasController(): Boolean = (remoteControlBase != null).also {
        LogUtils.d(TAG, "hasController()=$it")
    }

    /**
     * 设置摇杆死区归一化值，范围 0~0.5，默认 0（无死区）。
     *
     * 死区以摇杆中心为基准，deadzone 值直接表示归一化死区半径。
     * 例如设置为 0.1 时，死区半径 = 0.1 × 450 = 45，
     * 即原始值在 [1455, 1545] 范围内归一化值均为 0，
     * 死区外的值线性映射到 [-1, 0) 或 (0, 1]，保证输出连续平滑。
     *
     * 可在 connect() 之前或之后随时调用，即时生效。
     *
     * @param value 死区归一化值，0f~0.5f
     */
    fun setDeadzone(value: Float) {
        LogUtils.i(TAG, "setDeadzone() value=$value")
        remoteControlBase?.deadzone = value
    }

    /** 软急停按钮触发判断 */
    fun needSendSoftEmergencyStopMessage(): Boolean =
        (remoteControlBase?.needSendSoftEmergencyStopMessage() ?: false).also {
            LogUtils.d(TAG, "needSendSoftEmergencyStopMessage()=$it")
        }
}
