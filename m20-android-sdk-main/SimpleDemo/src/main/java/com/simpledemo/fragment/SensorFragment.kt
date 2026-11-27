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
import com.simpledemo.SimpleRobotSdk
import com.simpledemo.databinding.FragmentSensorBinding
import com.robotstate.state.RobotStatesManager

/**
 * 传感器控制页面。
 *
 * 提供补光灯的开关控制。
 * 点击开关时通过 [SimpleRobotSdk] 发送控制指令。
 */
class SensorFragment : Fragment() {

    private var _binding: FragmentSensorBinding? = null
    private val binding get() = _binding!!

    override fun onCreateView(
        inflater: LayoutInflater,
        container: ViewGroup?,
        savedInstanceState: Bundle?
    ): View {
        _binding = FragmentSensorBinding.inflate(inflater, container, false)
        return binding.root
    }

    @SuppressLint("UseSwitchCompatOrMaterialCode")
    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        // 观察补光灯状态，同步补光灯Switch显示状态
        RobotStatesManager.fillLightStatusLive.observe(viewLifecycleOwner) { fill ->
            binding.swFrontLight.isChecked = fill?.Front == 1
            binding.swBackLight.isChecked = fill?.Back == 1
        }


        // 补光灯 - 点击Switch获取当前设备状态，仅在状态不一致时发送指令
        binding.swFrontLight.setOnCheckedChangeListener { button, isChecked ->
            val ledFrontOpen = RobotStatesManager.fillLightStatusLive.value?.Front == 1
            if (isChecked && !ledFrontOpen) SimpleRobotSdk.sendFillLightControlMsg(front = true)
            else if (!isChecked && ledFrontOpen) SimpleRobotSdk.sendFillLightControlMsg(front = false)
        }
        binding.swBackLight.setOnCheckedChangeListener { button, isChecked ->
            val ledBackOpen = RobotStatesManager.fillLightStatusLive.value?.Back == 1
            if (isChecked && !ledBackOpen) SimpleRobotSdk.sendFillLightControlMsg(back = true)
            else if (!isChecked && ledBackOpen) SimpleRobotSdk.sendFillLightControlMsg(back = false)
        }

        // 点击整行切换Switch状态
        binding.llFrontLight.setOnClickListener {
            binding.swFrontLight.isChecked = !binding.swFrontLight.isChecked
        }
        binding.llBackLight.setOnClickListener {
            binding.swBackLight.isChecked = !binding.swBackLight.isChecked
        }
    }

    override fun onDestroyView() {
        super.onDestroyView()
        _binding = null
    }
}
