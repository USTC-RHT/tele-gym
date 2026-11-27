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
import com.robotstate.state.RobotStatesManager
import com.robotstate.state.canSendDampingMode
import com.robotstate.state.isDampingModeState
import com.simpledemo.databinding.ActivitySettingBinding
import com.simpledemo.fragment.SensorFragment
import com.simpledemo.fragment.StatusMonitorFragment
import com.simpledemo.util.LocaleHelper

/**
 * 设置页面。
 *
 * 采用左侧菜单 + 右侧 Fragment 的结构：
 * - "状态监控"：显示 [StatusMonitorFragment]，内含电池/温度/CPU/运动子 Tab
 * - "传感器控制"：显示 [SensorFragment]，包含补光灯/摄像头/雷达开关
 *
 * 顶部栏包含返回按钮和急停按钮。
 */
class SettingActivity : AppCompatActivity() {

    private lateinit var binding: ActivitySettingBinding

    /** 左侧菜单项 */
    private val menuItems by lazy { listOf(binding.menuStatus, binding.menuSensor) }

    /** 当前选中的菜单索引 */
    private var currentIndex = 0

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        binding = ActivitySettingBinding.inflate(layoutInflater)
        setContentView(binding.root)

        hideSystemBars()
        initMenuListeners()
        initTopBarListeners()

        // 观察急停状态
        RobotStatesManager.motionStateLive.observe(this) {
            val isEmergencyStop = RobotStatesManager.isDampingModeState()
            binding.btnEmergencyStop.text = if (isEmergencyStop) getString(R.string.release_emergency_stop) else getString(R.string.emergency_stop)
            binding.btnEmergencyStop.setBackgroundColor(
                ContextCompat.getColor(this, if (isEmergencyStop) R.color.orange else R.color.red)
            )
        }

        // 默认选中"状态监控"
        if (savedInstanceState == null) {
            switchMenu(0)
        }
    }

    private fun hideSystemBars() {
        val controller = WindowInsetsControllerCompat(window, binding.root)
        controller.hide(WindowInsetsCompat.Type.systemBars())
        controller.systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
    }

    private fun initMenuListeners() {
        menuItems.forEachIndexed { index, textView ->
            textView.setOnClickListener { switchMenu(index) }
        }
    }

    private fun initTopBarListeners() {
        binding.tvBack.setOnClickListener { finish() }
        binding.btnEmergencyStop.setOnClickListener {
            if (RobotStatesManager.canSendDampingMode()) {
                toggleEmergencyStop()
            } else {
                toast(getString(R.string.state_not_allow_emergency))
            }
        }
    }

    private fun toggleEmergencyStop() {
        if (RobotStatesManager.isDampingModeState()) {
            SimpleRobotSdk.sendExitDampingMode()
        } else {
            SimpleRobotSdk.sendEnterDampingMode()
        }
    }

    /**
     * 切换左侧菜单，更新选中样式并替换 Fragment。
     *
     * @param index 0=状态监控, 1=传感器控制
     */
    private fun switchMenu(index: Int) {
        currentIndex = index
        updateMenuStyle(index)

        // 每次创建新实例，避免复用已从 FragmentManager 移除的 Fragment
        val fragment = when (index) {
            0 -> StatusMonitorFragment()
            1 -> SensorFragment()
            else -> StatusMonitorFragment()
        }
        supportFragmentManager.beginTransaction()
            .replace(R.id.fragmentContainer, fragment)
            .commit()
    }

    /** 更新菜单项选中样式 */
    private fun updateMenuStyle(selectedIndex: Int) {
        menuItems.forEachIndexed { i, textView ->
            if (i == selectedIndex) {
                textView.setBackgroundResource(R.drawable.bg_tab_selected)
                textView.setTextColor(ContextCompat.getColor(this, R.color.blue_primary))
            } else {
                textView.background = null
                textView.setTextColor(ContextCompat.getColor(this, R.color.text_primary))
            }
        }
    }

    private fun toast(msg: String) {
        Toast.makeText(this, msg, Toast.LENGTH_SHORT).show()
    }
}
