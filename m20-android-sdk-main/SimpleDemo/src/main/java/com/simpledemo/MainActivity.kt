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

import android.content.Intent
import android.os.Bundle
import android.widget.Toast
import androidx.activity.viewModels
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import androidx.lifecycle.lifecycleScope
import com.robotstate.error.RobotErrorCode
import com.robotstate.error.filterErrorList
import com.robotstate.error.filterWarnList
import com.robotstate.error.isBatteryError
import com.robotstate.error.isJointError
import com.simpledemo.databinding.ActivityMainBinding
import com.simpledemo.fragment.ErrorListDialogFragment
import com.simpledemo.util.LocaleHelper
import com.simpledemo.util.LogUtils
import com.robotstate.state.RobotStatesManager
import com.robotstate.state.canSendDampingMode
import com.robotstate.state.controlEnable
import com.robotstate.state.isSingleBatteryMode
import com.robotstate.state.isSitDownState
import com.robotstate.state.isStandUpState


class MainActivity : AppCompatActivity() {

    private val TAG = "MainActivity"
    private lateinit var binding: ActivityMainBinding
    private val viewModel: MainViewModel by viewModels()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        LogUtils.i(TAG, "onCreate() MainActivity创建")
        // 应用语言配置，确保切换语言后新Activity加载正确的locale
        LocaleHelper.applyLocale(this)
        binding = ActivityMainBinding.inflate(layoutInflater)
        setContentView(binding.root)

        hideSystemBars()
        SimpleRobotSdk.init(this, lifecycleScope)
        initObservers()
        initListeners()
    }

    private fun hideSystemBars() {
        val controller = WindowInsetsControllerCompat(window, binding.root)
        controller.hide(WindowInsetsCompat.Type.systemBars())
        controller.systemBarsBehavior =
            WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
    }

    override fun onResume() {
        super.onResume()
        LogUtils.i(TAG, "onResume() 恢复Activity, 检查连接状态")
        SimpleRobotSdk.checkConnectStates()
    }

    override fun onPause() {
        super.onPause()
        LogUtils.i(TAG, "onPause() 暂停Activity")
    }

    override fun onDestroy() {
        super.onDestroy()
        LogUtils.i(TAG, "onDestroy() 销毁Activity, 断连并释放资源")
        SimpleRobotSdk.release()
    }

    private fun initObservers() {
        LogUtils.d(TAG, "initObservers() 注册UI观察者")
        viewModel.commStateText.observe(this) { isConnected ->
            val text =
                if (isConnected == true) getString(R.string.comm_state_online_full) else getString(R.string.comm_state_offline)
            binding.tvCommState.text = text
            val color = if (isConnected == true) R.color.green else R.color.red
            binding.tvCommState.setTextColor(ContextCompat.getColor(this, color))
        }

        viewModel.battery1Text.observe(this) { list ->
            val label = getString(R.string.battery1_label)
            binding.tvBattery1.text = formatBatteryText(label, list?.getOrNull(0))
        }

        viewModel.battery2Text.observe(this) { list ->
            val label = getString(R.string.battery2_label)
            binding.tvBattery2.text = formatBatteryText(label, list?.getOrNull(1))
        }

        viewModel.useModeState.observe(this) { mode ->
            LogUtils.d(TAG, "initObservers() 使用模式变化: mode=$mode")
            updateUseModeButtons(mode)
        }

        viewModel.gaitState.observe(this) { gait ->
            LogUtils.d(TAG, "initObservers() 步态变化: gait=0x${gait?.toString(16)?.uppercase()}")
            updateGaitButtons(gait)
        }

        viewModel.chargeStateText.observe(this) { state ->
            binding.tvChargeState.text = formatChargeState(state)
            binding.btnCharge.text = formatChargeButtonText(state)
        }

        viewModel.isEmergencyStop.observe(this) {
            binding.btnEmergencyStop.text =
                if (it) getString(R.string.release_emergency_stop) else getString(R.string.emergency_stop)
            binding.btnEmergencyStop.setBackgroundColor(
                ContextCompat.getColor(this, if (it) R.color.orange else R.color.red)
            )
        }

        // 观察异常列表，更新顶部异常状态指示器
        viewModel.errorListLive.observe(this) { errorList ->
            LogUtils.i(TAG, "异常列表变化: ${errorList.joinToString()}")
            updateErrorIndicator(errorList)
        }

        // 观察电池模式，更新单电池模式指示器
        RobotStatesManager.powerManagementStatusLive.observe(this) { mode ->
            LogUtils.d(TAG, "initObservers() 电池模式变化: mode=$mode")
            updateBatteryModeIndicator(mode)
            updateGaitButtonsEnabled(mode)
        }

        // 观察调试状态：硬急停、运动状态、步态
        RobotStatesManager.hardwareEmergencyStopStateLive.observe(this) { hes ->
            updateDebugStatusPanel(
                hes = hes,
                motion = RobotStatesManager.motionStateLive.value,
                gait = RobotStatesManager.gaitStateLive.value
            )
        }

        RobotStatesManager.motionStateLive.observe(this) { motion ->
            updateDebugStatusPanel(
                hes = RobotStatesManager.hardwareEmergencyStopStateLive.value,
                motion = motion,
                gait = RobotStatesManager.gaitStateLive.value
            )
        }

        RobotStatesManager.gaitStateLive.observe(this) { gait ->
            updateDebugStatusPanel(
                hes = RobotStatesManager.hardwareEmergencyStopStateLive.value,
                motion = RobotStatesManager.motionStateLive.value,
                gait = gait
            )
        }
    }

    private fun initListeners() {
        LogUtils.d(TAG, "initListeners() 注册UI点击监听")
        binding.tvLanguage.setOnClickListener {
            LogUtils.i(TAG, "initListeners() 切换语言并重启APP")
            LocaleHelper.switchAndRestart(this)
        }

        binding.tvSetting.setOnClickListener {
            LogUtils.d(TAG, "initListeners() 跳转设置页面")
            startActivity(Intent(this, SettingActivity::class.java))
        }

        binding.btnEmergencyStop.setOnClickListener {
            if (RobotStatesManager.canSendDampingMode()) {
                LogUtils.i(TAG, "initListeners() 用户点击急停按钮")
                viewModel.emergencyStop()
            } else {
                LogUtils.w(TAG, "initListeners() 当前状态不可切换急停")
                toast(getString(R.string.state_not_allow_emergency))
            }
        }

        binding.btnControl.setOnClickListener {
            LogUtils.i(TAG, "initListeners() 用户点击跳转控制页按钮")
            startActivity(Intent(this, ControlActivity::class.java))
        }

        binding.rbGeneral.setOnCheckedChangeListener { _, isChecked ->
            if (isChecked) {
                LogUtils.i(TAG, "initListeners() 用户切换为手动模式")
                viewModel.changeUseMode(0)
            }
        }

        binding.rbAssist.setOnCheckedChangeListener { _, isChecked ->
            if (isChecked) {
                LogUtils.i(TAG, "initListeners() 用户切换为辅助模式")
                viewModel.changeUseMode(2)
            }
        }

        binding.rbNav.setOnCheckedChangeListener { _, isChecked ->
            if (isChecked) {
                LogUtils.i(TAG, "initListeners() 用户切换为导航模式")
                viewModel.changeUseMode(1)
            }
        }

        binding.btnStandUp.setOnClickListener {
            if (RobotStatesManager.controlEnable() || RobotStatesManager.isSitDownState()) {
                LogUtils.i(TAG, "initListeners() 用户点击起立按钮")
                viewModel.standUp()
            } else {
                LogUtils.w(TAG, "initListeners() 当前状态不可控制起立")
                toast(getString(R.string.state_not_allow_control))
            }
        }

        binding.btnLieDown.setOnClickListener {
            if (RobotStatesManager.isStandUpState()) {
                LogUtils.i(TAG, "initListeners() 用户点击趴下按钮")
                viewModel.lieDown()
            } else {
                LogUtils.w(TAG, "initListeners() 当前状态不可趴下")
                toast(getString(R.string.state_not_allow_lie_down))
            }
        }

        binding.rbGaitFlat.setOnCheckedChangeListener { _, isChecked ->
            if (isChecked) {
                // 检查是否为单电池模式
                if (RobotStatesManager.isSingleBatteryMode()) {
                    LogUtils.w(TAG, "initListeners() 单电池模式下不可切换步态")
                    toast(getString(R.string.state_not_allow_change_gait_single_battery))
                    // 清除选中状态
                    binding.rbGaitFlat.isChecked = false
                    return@setOnCheckedChangeListener
                }
                LogUtils.i(TAG, "initListeners() 用户切换为平地步态")
                viewModel.changeGait(0x1001)
            }
        }

        binding.rbGaitStair.setOnCheckedChangeListener { _, isChecked ->
            if (isChecked) {
                // 检查是否为单电池模式
                if (RobotStatesManager.isSingleBatteryMode()) {
                    LogUtils.w(TAG, "initListeners() 单电池模式下不可切换步态")
                    toast(getString(R.string.state_not_allow_change_gait_single_battery))
                    // 清除选中状态
                    binding.rbGaitStair.isChecked = false
                    return@setOnCheckedChangeListener
                }
                LogUtils.i(TAG, "initListeners() 用户切换为楼梯步态")
                viewModel.changeGait(0x1003)
            }
        }

        binding.btnCharge.setOnClickListener {
            LogUtils.i(TAG, "initListeners() 用户点击充电按钮")
            viewModel.toggleCharge()
        }

        binding.tvErrorState.setOnClickListener {
            LogUtils.i(TAG, "initListeners() 点击异常状态指示器，打开异常列表弹窗")
            ErrorListDialogFragment().show(supportFragmentManager, "error_list")
        }

        binding.rgCameraMode.setOnCheckedChangeListener { _, checkedId ->
            when (checkedId) {
                R.id.rbVisible -> toast(getString(R.string.camera_visible_mode))
                R.id.rbThermal -> toast(getString(R.string.camera_thermal_mode))
                R.id.rbDual -> toast(getString(R.string.camera_dual_mode))
            }
        }
    }

    private fun toast(msg: String) {
        Toast.makeText(this, msg, Toast.LENGTH_SHORT).show()
    }

    /** 根据充电状态码返回对应文本 */
    private fun formatChargeState(state: Int?): String {
        return when (state) {
            0x0000 -> getString(R.string.charge_state_idle)
            0x0001 -> getString(R.string.charge_state_going)
            0x0002 -> getString(R.string.charge_state_charging)
            0x0003 -> getString(R.string.charge_state_leaving)
            0x0004 -> getString(R.string.charge_state_error)
            0x0005 -> getString(R.string.charge_state_docked)
            0x1000 -> getString(R.string.charge_state_error)
            else -> getString(R.string.charge_state_idle)
        }
    }

    /** 根据充电状态码返回按钮文字 */
    private fun formatChargeButtonText(state: Int?): String {
        return when (state) {
            0x0000 -> getString(R.string.charge_action_start)        // 空闲：开始充电
            0x0001 -> getString(R.string.charge_action_cancel)       // 前往电桩：取消充电
            0x0002, 0x0005 -> getString(R.string.charge_action_exit) // 充电中/在桩未充：退出充电
            0x0003 -> getString(R.string.charge_action_stop_exit)    // 退出电桩中：停止退桩
            0x0004, 0x1000 -> getString(R.string.charge_action_reset) // 异常：充电重置
            else -> getString(R.string.charge_action_start)
        }
    }

    private fun formatBatteryText(
        label: String,
        info: com.robotprotocolsdk.state.BatteryStatusInfo?
    ): String {
        val level = info?.BatteryLevel
        val levelStr = if (level.isNullOrEmpty()) "--%" else "${"%.0f".format(level.toDoubleOrNull() ?: 0.0)}%"
        val chargeStr = if (info?.charge == true) " [充电]" else ""
        return "$label: $levelStr$chargeStr"
    }

    /**
     * 发送随机测试异常。
     *
     * 随机选取1~3个异常码，构造异常JSON并通过 [RobotStatesManager.errorStatusInfoLive] 触发异常解析流程，
     * 用于验证异常SDK解析和显示功能是否正常。
     *
     * 触发方式：长按顶部异常状态指示器 tvErrorState。
     * 清除方式：断连自动清除，或长按再次发送新异常覆盖旧数据。
     */
    private fun sendTestError() {
        val allErrors = RobotErrorCode.values().filter { it.level.level >= 2 } // 只选次要告警及以上
        if (allErrors.isEmpty()) {
            toast("无可用测试异常码")
            return
        }
        val count = (1..3).random()
        val selectedErrors = allErrors.shuffled().take(count)
    
        val errorListJson = buildString {
            append("[")
            selectedErrors.forEachIndexed { index, error ->
                if (index > 0) append(",")
                // 关节异常：随机设置1~3个关节bit；电池异常：随机电池索引；其他：0
                val component = when {
                    error.isJointError() -> {
                        (0..15).shuffled().take((1..3).random())
                            .fold(0) { acc, bit -> acc or (1 shl bit) }
                    }
                    error.isBatteryError() -> (0..1).random()
                    else -> 0
                }
                append("{\"errorCode\":${error.code},\"component\":$component}")
            }
            append("]")
        }
    
        val json = "{\"ErrorList\":$errorListJson}"
        LogUtils.i(TAG, "sendTestError() 发送测试异常: $json")
        RobotStatesManager.errorStatusInfoLive.postValue(json)
        toast("已发送${count}条测试异常")
    }
    
    /**
     * 更新顶部异常状态指示器。
     *
     * 根据异常列表区分预警和异常：
     * - 无异常：绿色"无异常"
     * - 有预警（次要告警）：橙色"X项预警"
     * - 有异常（重要/紧急/关键告警）：红色"X项异常"
     */
    private fun updateErrorIndicator(errorList: MutableList<RobotErrorCode>?) {
        val list = errorList ?: emptyList()
        val errors = list.filterErrorList()
        val warns = list.filterWarnList()
        when {
            errors.isNotEmpty() -> {
                binding.tvErrorState.text = getString(R.string.error_state_errors, errors.size)
                binding.tvErrorState.setTextColor(ContextCompat.getColor(this, R.color.red))
            }
            warns.isNotEmpty() -> {
                binding.tvErrorState.text = getString(R.string.error_state_warnings, warns.size)
                binding.tvErrorState.setTextColor(ContextCompat.getColor(this, R.color.orange))
            }
            else -> {
                binding.tvErrorState.text = getString(R.string.error_state_normal)
                binding.tvErrorState.setTextColor(ContextCompat.getColor(this, R.color.green))
            }
        }
    }

    /**
     * 更新电池模式指示器。
     *
     * 根据电源管理模式显示：
     * - 单电池模式（1）：橙色"单电池"
     * - 双电池模式（0或其他）：绿色"双电池"
     */
    private fun updateBatteryModeIndicator(mode: Int?) {
        when (mode) {
            1 -> {
                binding.tvBatteryMode.text = getString(R.string.battery_mode_single)
                binding.tvBatteryMode.setTextColor(ContextCompat.getColor(this, R.color.orange))
            }
            else -> {
                binding.tvBatteryMode.text = getString(R.string.battery_mode_dual)
                binding.tvBatteryMode.setTextColor(ContextCompat.getColor(this, R.color.green))
            }
        }
    }

    /**
     * 更新右下角调试状态面板。
     *
     * 显示硬急停状态、运动状态、步态值(16进制)，方便调试时实时查看状态。
     *
     * @param hes 硬急停状态(1=急停中,0=正常,null=未连接)
     * @param motion 运动状态(-1=运动程序未就绪, 0=空闲, 1=站立中, 2=关节阻尼/软急停, 3=开机阻尼, 4=趴下, 5=标零, 17=RL控制模式, null=未连接)
     * @param gait 步态值(0x1001=平地, 0x1003=楼梯, null=未连接)
     */
    private fun updateDebugStatusPanel(hes: Int?, motion: Int?, gait: Int?) {
        // 更新硬急停状态
        binding.tvDebugHES.text = when (hes) {
            null -> "硬急停: --"
            1 -> "硬急停: 急停中".also { binding.tvDebugHES.setTextColor(0xFFFF0000.toInt()) }
            0 -> "硬急停: 正常".also { binding.tvDebugHES.setTextColor(0xFF00FF00.toInt()) }
            else -> "硬急停: $hes".also { binding.tvDebugHES.setTextColor(0xFFFFFF00.toInt()) }
        }

        // 更新运动状态(负数十进制+正数16进制+文字)
        binding.tvDebugMotion.text = if (motion == null) {
            "运动状态: --"
        } else {
            val motionName = when (motion) {
                -2 -> "失能软急停"
                -1 -> "运动程序未就绪"
                0 -> "空闲"
                1 -> "站立中"
                2 -> "软急停"
                3 -> "开机阻尼"
                4 -> "趴下"
                5 -> "标零"
                17 -> "RL控制"
                else -> "未知"
            }
            // 负数用十进制,正数用16进制
            val motionHex = if (motion < 0) "$motion" else "0x${motion.toString(16).uppercase()}"
            "运动状态: $motionHex($motionName)"
        }

        // 更新步态值(仅16进制)
        binding.tvDebugGait.text = if (gait == null) {
            "步态: --"
        } else {
            "步态: 0x${gait.toString(16).uppercase()}"
        }
    }

    /**
     * 更新操作模式按钮的选中状态。
     *
     * @param mode 0=常规模式, 1=导航模式, 2=辅助模式, null=未知
     */
    private fun updateUseModeButtons(mode: Int?) {
        binding.rbGeneral.isChecked = (mode == 0)
        binding.rbNav.isChecked = (mode == 1)
        binding.rbAssist.isChecked = (mode == 2)
    }

    /**
     * 更新步态按钮的选中状态。
     *
     * @param gait 0x1001=基础步态, 0x1003=楼梯步态, null=未知
     */
    private fun updateGaitButtons(gait: Int?) {
        binding.rbGaitFlat.isChecked = (gait == 0x1001)
        binding.rbGaitStair.isChecked = (gait == 0x1003)
    }

    /**
     * 根据电池模式更新步态按钮的选中状态。
     *
     * 单电池模式（mode=1）时清除步态按钮的选中状态。
     *
     * @param mode 0=双电池模式, 1=单电池模式, null=未知
     */
    private fun updateGaitButtonsEnabled(mode: Int?) {
        val isSingleBattery = (mode == 1)

        // 如果是单电池模式，清除步态按钮的选中状态
        if (isSingleBattery) {
            binding.rbGaitFlat.isChecked = false
            binding.rbGaitStair.isChecked = false
        }
    }
}
