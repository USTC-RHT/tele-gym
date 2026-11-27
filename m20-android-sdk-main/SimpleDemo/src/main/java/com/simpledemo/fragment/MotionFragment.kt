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
import com.simpledemo.databinding.FragmentMotionBinding
import com.robotstate.state.RobotStatesManager

/**
 * 运动状态页面。
 *
 * 显示线速度、角速度、姿态角和机身高度。
 * 直接观察 [RobotStatesManager.motionStatusInfoLive]，使用 [ValueFormat] 格式化显示。
 *
 * 注意：OmegaZ 为角速度，单位保持 rad/s；Roll/Pitch/Yaw 为角度，单位 °。
 */
class MotionFragment : Fragment() {

    private var _binding: FragmentMotionBinding? = null
    private val binding get() = _binding!!

    override fun onCreateView(inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?): View {
        _binding = FragmentMotionBinding.inflate(inflater, container, false)
        return binding.root
    }

    @SuppressLint("SetTextI18n")
    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        // 观察运动数据
        RobotStatesManager.motionStatusInfoLive.observe(viewLifecycleOwner) { info ->
            binding.tvSx.text = ValueFormat.fmtDecimal(info?.LinearX, "m/s")
            binding.tvSy.text = ValueFormat.fmtDecimal(info?.LinearY, "m/s")
            binding.tvYawSpeed.text = ValueFormat.fmtDecimal(info?.OmegaZ, "rad/s")
            binding.tvPitch.text = ValueFormat.fmtDecimal(info?.Pitch, "°")
            binding.tvYaw.text = ValueFormat.fmtDecimal(info?.Yaw, "°")
            binding.tvRoll.text = ValueFormat.fmtDecimal(info?.Roll, "°")
            binding.tvHeight.text = ValueFormat.fmtDecimal(info?.Height, "m")
        }
    }

    override fun onDestroyView() {
        super.onDestroyView()
        _binding = null
    }
}
