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

import android.os.Bundle
import android.widget.Toast
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import androidx.lifecycle.lifecycleScope
import com.robotstate.state.RobotStatesManager
import com.robotstate.state.canSendDampingMode
import com.robotstate.state.isDampingModeState
import com.robotstate.state.isSitDownState
import com.robotstate.state.isStandUpState
import com.simpledemo.databinding.ActivityControlBinding
import com.simpledemo.util.LocaleHelper
import com.simpledemo.util.LogUtils
import com.simpledemo.widget.JoystickView

/**
 * 机器人控制页面。
 *
 * 提供两个虚拟摇杆（左/右）控制机器人移动：
 * - 左摇杆：控制X(前后)、Y(左右)移动
 * - 右摇杆：控制Z(上下)、Yaw(偏航)旋转
 *
 * 中间区域显示机器人状态并提供快捷操作按钮（起立、趴下、软急停）。
 */
class ControlActivity : AppCompatActivity() {

    private val TAG = "ControlActivity"
    private lateinit var binding: ActivityControlBinding

    // 当前摇杆值
    private var leftJoystickX = 0f
    private var leftJoystickY = 0f
    private var rightJoystickX = 0f
    private var rightJoystickY = 0f

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        LogUtils.i(TAG, "onCreate() 控制页面创建")
        LocaleHelper.applyLocale(this)
        binding = ActivityControlBinding.inflate(layoutInflater)
        setContentView(binding.root)

        hideSystemBars()
        initJoysticks()
        initObservers()
        initListeners()
    }

    private fun hideSystemBars() {
        val controller = WindowInsetsControllerCompat(window, binding.root)
        controller.hide(WindowInsetsCompat.Type.systemBars())
        controller.systemBarsBehavior =
            WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
    }

    private fun initJoysticks() {
        // 设置左摇杆
        binding.joystickLeft.listener = object : JoystickView.OnJoystickMoveListener {
            override fun onMove(x: Float, y: Float) {
                leftJoystickX = x
                leftJoystickY = y
                updateLeftJoystickDisplay()
            }
        }

        // 设置右摇杆
        binding.joystickRight.listener = object : JoystickView.OnJoystickMoveListener {
            override fun onMove(x: Float, y: Float) {
                rightJoystickX = x
                rightJoystickY = y
                updateRightJoystickDisplay()
            }
        }

        // 设置轴数据提供函数
        SimpleRobotSdk.setAxisDataProvider(
            leftJoystick = { Pair(leftJoystickX, leftJoystickY) },
            rightJoystick = { Pair(rightJoystickX, rightJoystickY) }
        )
    }

    private fun initObservers() {
        // 观察连接状态
        RobotStatesManager.robotConnectStatus.observe(this) { connected ->
            val text = if (connected == true) {
                getString(R.string.comm_state_online_full)
            } else {
                getString(R.string.comm_state_offline)
            }
            binding.tvCommState.text = text
            val color = if (connected == true) R.color.green else R.color.red
            binding.tvCommState.setTextColor(ContextCompat.getColor(this, color))
        }

        // 观察运动状态
        RobotStatesManager.motionStateLive.observe(this) { motion ->
            val motionName = when (motion) {
                null -> "未连接"
                -2 -> "失能软急停"
                -1 -> "运动程序未就绪"
                0 -> "空闲"
                1 -> "站立中"
                2 -> "软急停"
                3 -> "开机阻尼"
                4 -> "趴下"
                5 -> "标零"
                17 -> "RL控制"
                else -> "未知($motion)"
            }
            binding.tvMotionState.text = "运动状态: $motionName"
        }

        // 观察步态状态
        RobotStatesManager.gaitStateLive.observe(this) { gait ->
            binding.tvGaitState.text = if (gait == null) {
                "步态: --"
            } else {
                "步态: 0x${gait.toString(16).uppercase()}"
            }
        }

        // 观察软急停状态，同步按钮状态
        RobotStatesManager.motionStateLive.observe(this) { motion ->
            val isDamping = motion == 2
            binding.btnDampingMode.text = if (isDamping) {
                getString(R.string.exit_damping_mode)
            } else {
                getString(R.string.enter_damping_mode)
            }
            binding.btnDampingMode.setBackgroundColor(
                ContextCompat.getColor(this, if (isDamping) R.color.orange else R.color.red)
            )
        }
    }

    private fun initListeners() {
        // 返回按钮
        binding.btnBack.setOnClickListener {
            finish()
        }

        // 起立按钮
        binding.btnStandUp.setOnClickListener {
            if (RobotStatesManager.canSendDampingMode() || RobotStatesManager.isSitDownState()) {
                LogUtils.i(TAG, "用户点击起立按钮")
                SimpleRobotSdk.sendStandUpMsg()
            } else {
                toast(getString(R.string.state_not_allow_control))
            }
        }

        // 趴下按钮
        binding.btnLieDown.setOnClickListener {
            if (RobotStatesManager.isStandUpState()) {
                LogUtils.i(TAG, "用户点击趴下按钮")
                SimpleRobotSdk.sendSitDownMsg()
            } else {
                toast(getString(R.string.state_not_allow_lie_down))
            }
        }

        // 软急停按钮
        binding.btnDampingMode.setOnClickListener {
            if (RobotStatesManager.canSendDampingMode()) {
                LogUtils.i(TAG, "用户点击软急停按钮")
                if (RobotStatesManager.isDampingModeState()) {
                    SimpleRobotSdk.sendExitDampingMode()
                } else {
                    SimpleRobotSdk.sendEnterDampingMode()
                }
            } else {
                toast(getString(R.string.state_not_allow_emergency))
            }
        }
    }

    private fun updateLeftJoystickDisplay() {
        binding.tvLeftJoystickValue.text = String.format("X: %.2f, Y: %.2f", leftJoystickX, leftJoystickY)
    }

    private fun updateRightJoystickDisplay() {
        binding.tvRightJoystickValue.text = String.format("X: %.2f, Y: %.2f", rightJoystickX, rightJoystickY)
    }

    private fun toast(msg: String) {
        Toast.makeText(this, msg, Toast.LENGTH_SHORT).show()
    }

    override fun onResume() {
        super.onResume()
        LogUtils.i(TAG, "onResume() 恢复控制页面, 检查连接状态")
        SimpleRobotSdk.checkConnectStates()
    }

    override fun onPause() {
        super.onPause()
        LogUtils.i(TAG, "onPause() 暂停控制页面")
    }

    override fun onDestroy() {
        super.onDestroy()
        LogUtils.i(TAG, "onDestroy() 销毁控制页面")
    }
}
