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

import android.content.Context
import androidx.lifecycle.LifecycleCoroutineScope
import com.robotcontroller.util.LogUtils
import com.robotcontroller.PhysicalKeyBase
import com.robotcontroller.RemoteControlBase
import com.robotcontroller.data.JoystickData
import com.skydroid.rcsdk.KeyManager
import com.skydroid.rcsdk.RCSDKManager
import com.skydroid.rcsdk.common.DeviceType
import com.skydroid.rcsdk.common.callback.CompletionCallbackWith
import com.skydroid.rcsdk.common.callback.KeyListener
import com.skydroid.rcsdk.common.error.SkyException
import com.skydroid.rcsdk.key.AirLinkKey
import com.skydroid.rcsdk.key.RemoteControllerKey
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

/**
 * 云卓G20手柄连接工具类
 */
class YzG20ConnectUtils : RemoteControlBase() {

    enum class PhysicalKey : PhysicalKeyBase {
        G20_KEY_L1, G20_KEY_L2, G20_KEY_R1, G20_KEY_R2,
        G20_KEY_HOME, G20_KEY_STOP, G20_KEY_CAMERA, G20_KEY_PUMP
    }

    private val TAG: String = YzG20ConnectUtils::class.java.simpleName
    private var working: Boolean = false

    override fun needSendSoftEmergencyStopMessage(): Boolean = lastStop != 0 && stop != 0

    private var lastStop: Int = 0

    private val keySignalQualityListener = KeyListener<Int> { _, newValue ->
        LogUtils.v(TAG, "信号强度=$newValue%, 连接状态=${newValue > 0}")
        d2dConnectStateLive.postValue(newValue > 0)
        d2dSignalLive.postValue(newValue)
    }

    override fun connect(
        context: Context,
        scope: LifecycleCoroutineScope,
        onException: ((Exception) -> Unit)?
    ) {
        LogUtils.i(TAG, "connect() 开始连接云卓G20手柄")
        RCSDKManager.connectToRC()
        if (RCSDKManager.getDeviceType() != DeviceType.G20) {
            LogUtils.e(TAG, "connect() 当前设备不是云卓G20，型号=${RCSDKManager.getDeviceType()}")
            throw RuntimeException("当前应用仅支持RC G20手柄！！")
        }
        LogUtils.i(TAG, "connect() 设备型号校验通过，开始下发默认配置")
        KeyManager.cancelListen(keySignalQualityListener)
        KeyManager.listen(AirLinkKey.KeySignalQuality, keySignalQualityListener)
        setRcSDKButtonLockModeSettings()
        working = true
        try {
            scope.launch {
                LogUtils.d(TAG, "connect() 启动G20摇杆数据轮询循环")
                while (working) {
                    KeyManager.get(RemoteControllerKey.KeyChannels, object :
                        CompletionCallbackWith<IntArray> {
                        override fun onSuccess(value: IntArray?) {
                            if (value != null && value.size >= 16) {
                                bindData(value)
                            } else {
                                LogUtils.w(
                                    TAG,
                                    "获取通道数据异常: value为空或长度不足, size=${value?.size}"
                                )
                            }
                        }

                        override fun onFailure(e: SkyException) {
                            LogUtils.w(TAG, "获取摇杆数据失败: ${e.message}")
                        }
                    })
                    delay(50)
                }
                LogUtils.d(TAG, "connect() G20摇杆数据轮询循环结束")
            }
        } catch (e: Exception) {
            LogUtils.e(TAG, "connect() 云卓G20连接异常: ${e.message}", e)
            onException?.invoke(e)
        }
    }

    private fun setRcSDKButtonLockModeSettings() {
        try {
            KeyManager.set(
                RemoteControllerKey.KeyButtonLockMode,
                G20DefaultChannelSettings.DEFAULT_BUTTON_LOCK_MODE
            ) {
                if (it != null) LogUtils.w(
                    TAG,
                    "setRcSDKButtonLockModeSettings() 设置默认按键自锁配置失败: ${it.message}"
                )
                else LogUtils.d(TAG, "setRcSDKButtonLockModeSettings() 设置默认按键自锁配置成功")
                setRcSDKKeyControlMode()
            }
        } catch (e: Exception) {
            LogUtils.e(
                TAG,
                "setRcSDKButtonLockModeSettings() 设置默认按键自锁配置出错: ${e.message}",
                e
            )
        }
    }

    private fun setRcSDKKeyControlMode() {
        try {
            KeyManager.set(
                RemoteControllerKey.KeyControlMode,
                G20DefaultChannelSettings.DEFAULT_CONTROL_MODE
            ) {
                if (it != null) LogUtils.w(
                    TAG,
                    "setRcSDKKeyControlMode() 设置默认摇杆模式失败: ${it.message}"
                )
                else LogUtils.d(TAG, "setRcSDKKeyControlMode() 设置默认摇杆模式成功")
                setRcSDKChannelSettings()
            }
        } catch (e: Exception) {
            LogUtils.e(TAG, "setRcSDKKeyControlMode() 设置默认摇杆模式出错: ${e.message}", e)
        }
    }

    private fun setRcSDKChannelSettings() {
        try {
            KeyManager.set(
                RemoteControllerKey.KeyChannelSettings,
                G20DefaultChannelSettings.DEFAULT_CHANNEL_SETTINGS
            ) {
                if (it != null) LogUtils.w(
                    TAG,
                    "setRcSDKChannelSettings() 设置默认通道配置失败: ${it.message}"
                )
                else LogUtils.d(TAG, "setRcSDKChannelSettings() 设置默认通道配置成功")
            }
        } catch (e: Exception) {
            LogUtils.e(TAG, "setRcSDKChannelSettings() 设置默认通道配置出错: ${e.message}", e)
        }
    }

    override fun disconnect() {
        LogUtils.i(TAG, "disconnect() 断开云卓G20手柄")
        try {
            working = false
            RCSDKManager.disconnectRC()
            KeyManager.cancelListen(keySignalQualityListener)
            LogUtils.i(TAG, "disconnect() 云卓G20手柄已断开")
        } catch (e: Exception) {
            LogUtils.e(TAG, "disconnect() 断开云卓G20手柄异常: ${e.message}", e)
        }
    }

    private var rightX: Int = 1500
    private var rightY: Int = 1500
    private var leftX: Int = 1500
    private var leftY: Int = 1500
    private var stop: Int = 0

    fun bindData(bindDatas: IntArray) {
        if (bindDatas.size < 16) {
            LogUtils.w(TAG, "bindData() 通道数据长度不足, 期望>=16, 实际=${bindDatas.size}")
            return
        }
        leftX = bindDatas[3]
        leftY = bindDatas[2]
        rightX = bindDatas[0]
        rightY = bindDatas[1]
        stop = bindDatas[12]

        if (leftX != 1500 || leftY != 1500 || rightX != 1500 || rightY != 1500 || stop != 1050)
            LogUtils.v(TAG, "摇杆数据 LX=$leftX LY=$leftY RX=$rightX RY=$rightY STOP=$stop")

        if (stop == 1950) {
            LogUtils.d(TAG, "软急停按钮被按下 STOP=$stop")
            softEmergencyStopLive.postValue(true)
        } else {
            softEmergencyStopLive.postValue(false)
            lastStop = stop
        }

        val pressedKeys = mutableListOf<PhysicalKeyBase>().apply {
            if (bindDatas[10] == 1950) add(PhysicalKey.G20_KEY_L1)
            if (bindDatas[6] == 1950) add(PhysicalKey.G20_KEY_L2)
            if (bindDatas[14] == 1950) add(PhysicalKey.G20_KEY_R1)
            if (bindDatas[15] == 1950) add(PhysicalKey.G20_KEY_R2)
            if (bindDatas[5] == 1950) add(PhysicalKey.G20_KEY_HOME)
            if (bindDatas[7] == 1950) add(PhysicalKey.G20_KEY_CAMERA)
            if (bindDatas[11] == 1950) add(PhysicalKey.G20_KEY_PUMP)
            if (bindDatas[12] == 1950) add(PhysicalKey.G20_KEY_STOP)
        }
        if (pressedKeys.isNotEmpty()) {
            LogUtils.d(TAG, "物理按键按下: ${pressedKeys.map { it.name }}")
        }
        physicalKeyStatesLive.postValue(pressedKeys)

        joystickDataLive.postValue(
            JoystickData(
                leftX = leftX, leftY = leftY,
                rightX = rightX, rightY = rightY,
                leftXNorm = normalizeWithDeadzone(leftX),
                leftYNorm = normalizeWithDeadzone(leftY),
                rightXNorm = normalizeWithDeadzone(rightX),
                rightYNorm = normalizeWithDeadzone(rightY)
            )
        )
    }
}
