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
import com.simpledemo.R
import com.simpledemo.ValueFormat
import com.simpledemo.databinding.FragmentTemperatureBinding
import com.simpledemo.databinding.ItemInfoRowBinding
import com.robotstate.state.RobotStatesManager

/**
 * 关节温度页面。
 *
 * 显示各电机和驱动器的实时温度。
 * 直接观察 [RobotStatesManager.temperatureStateLive]，使用 [ValueFormat] 格式化显示。
 */
class TemperatureFragment : Fragment() {

    private var _binding: FragmentTemperatureBinding? = null
    private val binding get() = _binding!!

    /** 关节名称列表，与 jyapp 的 joint_list 保持一致 */
    private val jointNames by lazy {
        resources.getStringArray(R.array.joint_list)
    }

    override fun onCreateView(inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?): View {
        _binding = FragmentTemperatureBinding.inflate(inflater, container, false)
        return binding.root
    }

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        val motorPrefix = getString(R.string.motor_prefix)
        val driverPrefix = getString(R.string.driver_prefix)

        // 观察温度数据
        RobotStatesManager.temperatureStateLive.observe(viewLifecycleOwner) { info ->
            // 构建电机温度列表（按关节顺序）
            val motorTemps = listOf(
                info?.LeftFrontHipXMotor, info?.LeftFrontHipYMotor,
                info?.LeftFrontKneeMotor, info?.LeftFrontWheelMotor,
                info?.RightFrontHipXMotor, info?.RightFrontHipYMotor,
                info?.RightFrontKneeMotor, info?.RightFrontWheelMotor,
                info?.LeftBackHipXMotor, info?.LeftBackHipYMotor,
                info?.LeftBackKneeMotor, info?.LeftBackWheelMotor,
                info?.RightBackHipXMotor, info?.RightBackHipYMotor,
                info?.RightBackKneeMotor, info?.RightBackWheelMotor
            )
            
            // 构建驱动器温度列表（按关节顺序）
            val driverTemps = listOf(
                info?.LeftFrontHipXDriver, info?.LeftFrontHipYDriver,
                info?.LeftFrontKneeDriver, info?.LeftFrontWheelDriver,
                info?.RightFrontHipXDriver, info?.RightFrontHipYDriver,
                info?.RightFrontKneeDriver, info?.RightFrontWheelDriver,
                info?.LeftBackHipXDriver, info?.LeftBackHipYDriver,
                info?.LeftBackKneeDriver, info?.LeftBackWheelDriver,
                info?.RightBackHipXDriver, info?.RightBackHipYDriver,
                info?.RightBackKneeDriver, info?.RightBackWheelDriver
            )
            
            // 显示电机温度
            binding.llMotorList.removeAllViews()
            motorTemps.forEachIndexed { i, t ->
                val rowBinding = ItemInfoRowBinding.inflate(layoutInflater, binding.llMotorList, true)
                rowBinding.tvLabel.text = jointNames.getOrElse(i) { "$motorPrefix${i + 1}" }
                rowBinding.tvValue.text = ValueFormat.fmtDecimal(t, "°C")
            }
            
            // 显示驱动器温度
            binding.llDriverList.removeAllViews()
            driverTemps.forEachIndexed { i, t ->
                val rowBinding = ItemInfoRowBinding.inflate(layoutInflater, binding.llDriverList, true)
                rowBinding.tvLabel.text = jointNames.getOrElse(i) { "$driverPrefix${i + 1}" }
                rowBinding.tvValue.text = ValueFormat.fmtDecimal(t, "°C")
            }
        }
    }

    override fun onDestroyView() {
        super.onDestroyView()
        _binding = null
    }
}
