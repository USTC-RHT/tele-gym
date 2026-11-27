/*
 * Copyright 2026 Hangzhou Yunshenchu Technology Co., Ltd.
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 */

package com.simpledemo.fragment

import android.os.Bundle
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import androidx.fragment.app.Fragment
import com.google.android.material.tabs.TabLayout
import com.simpledemo.databinding.FragmentStatusMonitorBinding

/**
 * 状态监控页面。
 *
 * 包含顶部子 Tab 栏（电池/关节温度/CPU/运动），
 * 点击 Tab 切换右侧内容区域对应的子 Fragment。
 *
 * 子 Fragment 列表：
 * - [BatteryFragment]：电池状态
 * - [TemperatureFragment]：关节温度
 * - [CpuFragment]：CPU 状态
 * - [MotionFragment]：运动状态
 */
class StatusMonitorFragment : Fragment() {

    private var _binding: FragmentStatusMonitorBinding? = null
    private val binding get() = _binding!!

    override fun onCreateView(inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?): View {
        _binding = FragmentStatusMonitorBinding.inflate(inflater, container, false)
        return binding.root
    }

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        binding.tabLayout.addOnTabSelectedListener(object : TabLayout.OnTabSelectedListener {
            override fun onTabSelected(tab: TabLayout.Tab) {
                switchTab(tab.position)
            }

            override fun onTabUnselected(tab: TabLayout.Tab) {}
            override fun onTabReselected(tab: TabLayout.Tab) {}
        })

        // 默认选中第一个 Tab
        if (savedInstanceState == null) {
            switchTab(0)
        }
    }

    /**
     * 切换子 Tab，替换子 Fragment。
     *
     * @param index 目标 Tab 索引（0=电池, 1=温度, 2=CPU, 3=运动）
     */
    private fun switchTab(index: Int) {
        val fragment = when (index) {
            0 -> BatteryFragment()
            1 -> TemperatureFragment()
            2 -> CpuFragment()
            3 -> MotionFragment()
            else -> BatteryFragment()
        }
        childFragmentManager.beginTransaction()
            .replace(binding.contentContainer.id, fragment)
            .commit()
    }

    override fun onDestroyView() {
        super.onDestroyView()
        _binding = null
    }
}
