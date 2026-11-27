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
import com.simpledemo.databinding.FragmentCpuBinding
import com.robotprotocolsdk.state.CpuStatusInfo
import com.robotstate.state.RobotStatesManager

/**
 * CPU 状态页面。
 *
 * 显示 AOS/NOS/GOS 三套主机的温度与 CPU 占用率信息。
 * 直接观察 [RobotStatesManager.cpuStatusLive]，使用 [ValueFormat] 格式化显示。
 */
class CpuFragment : Fragment() {

    private var _binding: FragmentCpuBinding? = null
    private val binding get() = _binding!!

    override fun onCreateView(inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?): View {
        _binding = FragmentCpuBinding.inflate(inflater, container, false)
        return binding.root
    }

    @SuppressLint("SetTextI18n")
    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        // 观察 CPU 数据
        RobotStatesManager.cpuStatusLive.observe(viewLifecycleOwner) { info ->
            bindHost(binding.tvAosTemp, binding.tvAosInt, binding.tvAosApp, info?.AOS)
            bindHost(binding.tvNosTemp, binding.tvNosInt, binding.tvNosApp, info?.NOS)
            bindHost(binding.tvGosTemp, binding.tvGosInt, binding.tvGosApp, info?.GOS)
        }
    }

    /** 绑定单主机 CPU 数据到对应的 TextView */
    private fun bindHost(tvTemp: android.widget.TextView, tvInt: android.widget.TextView, tvApp: android.widget.TextView, bean: CpuStatusInfo.CPUBean?) {
        tvTemp.text = if (bean?.Temperature != null && bean.Temperature > 0) "${"%.1f".format(bean.Temperature)}°C" else "--"
        tvInt.text = if (bean?.FrequencyInt != null && bean.FrequencyInt > 0) "${"%.1f".format(bean.FrequencyInt)}%" else "--"
        tvApp.text = if (bean?.FrequencyApp != null && bean.FrequencyApp > 0) "${"%.1f".format(bean.FrequencyApp)}%" else "--"
    }

    override fun onDestroyView() {
        super.onDestroyView()
        _binding = null
    }
}
