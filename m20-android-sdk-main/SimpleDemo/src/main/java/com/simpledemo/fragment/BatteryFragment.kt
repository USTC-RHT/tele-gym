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

import android.annotation.SuppressLint
import android.os.Bundle
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import androidx.fragment.app.Fragment
import com.simpledemo.ValueFormat
import com.simpledemo.databinding.FragmentBatteryBinding
import com.robotstate.state.RobotStatesManager
import com.simpledemo.R

/**
 * 电池状态页面。
 *
 * 显示前后两块电池的电量、电压和温度。
 * 直接观察 [RobotStatesManager.batteryStatusLive]，使用 [ValueFormat] 格式化显示。
 */
class BatteryFragment : Fragment() {

    private var _binding: FragmentBatteryBinding? = null
    private val binding get() = _binding!!

    override fun onCreateView(inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?): View {
        _binding = FragmentBatteryBinding.inflate(inflater, container, false)
        return binding.root
    }

    @SuppressLint("SetTextI18n")
    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        // 观察电池数据
        RobotStatesManager.batteryStatusLive.observe(viewLifecycleOwner) { list ->
            val b1 = list?.getOrNull(0)
            val b2 = list?.getOrNull(1)
            binding.tvLevel1.text = ValueFormat.fmtInteger(b1?.BatteryLevel, "%")
            binding.tvVoltage1.text = ValueFormat.fmtDecimal(b1?.Voltage, "V")
            binding.tvTemp1.text = ValueFormat.fmtDecimal(b1?.battery_temperature, "°C")
            binding.tvCharge1.text = if (b1?.charge == true) getString(R.string.battery_charging) else getString(R.string.battery_not_charging)
            binding.tvLevel2.text = ValueFormat.fmtInteger(b2?.BatteryLevel, "%")
            binding.tvVoltage2.text = ValueFormat.fmtDecimal(b2?.Voltage, "V")
            binding.tvTemp2.text = ValueFormat.fmtDecimal(b2?.battery_temperature, "°C")
            binding.tvCharge2.text = if (b2?.charge == true) getString(R.string.battery_charging) else getString(R.string.battery_not_charging)
        }
    }

    override fun onDestroyView() {
        super.onDestroyView()
        _binding = null
    }
}