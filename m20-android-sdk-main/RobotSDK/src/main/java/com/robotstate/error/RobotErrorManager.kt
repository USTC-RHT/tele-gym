/*
 * Copyright 2026 Hangzhou Yunshenchu Technology Co., Ltd.
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 */

package com.robotstate.error

import android.content.Context
import android.os.Handler
import android.os.Looper
import androidx.lifecycle.LiveData
import androidx.lifecycle.MutableLiveData
import com.robotstate.state.RobotStatesManager
import com.robotstate.state.isConnect
import com.robotstate.util.LogUtils
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import org.json.JSONArray
import org.json.JSONObject


object RobotErrorManager {
    private val TAG = RobotErrorManager::class.java.simpleName
    private val scope: CoroutineScope = CoroutineScope(Dispatchers.IO + SupervisorJob())

    private val _errorList: MutableList<RobotErrorCode> = mutableListOf()
    val errorList: List<RobotErrorCode> get() = _errorList

    private val _errorListLive: MutableLiveData<MutableList<RobotErrorCode>> = MutableLiveData()
    val errorListLive: LiveData<MutableList<RobotErrorCode>> get() = _errorListLive

    /**
     * 是否存在断连异常。
     *
     * 基于 [RobotStatesManager.isConnect] 判断，未连接时视为断连异常。
     */
    fun hasDisConnectError(): Boolean = !RobotStatesManager.isConnect()

    init {
        // 通过观察 errorStatusInfoLive 的变化触发异常解析
        // errorStatusInfoLive 为 FilterMutableLiveData，自带去重，相同值不会重复触发
        Handler(Looper.getMainLooper()).post {
            RobotStatesManager.errorStatusInfoLive.observeForever { errorJson ->
                parseErrorStates(errorJson)
            }
        }
    }

    /**
     * 解析异常状态 JSON 字符串。
     *
     * 在 IO 协程中异步解析，解析完成后通过 [errorListLive] 发布更新。
     * 解析逻辑：提取 JSON 中的 "ErrorList" 数组，逐个匹配 [RobotErrorCode]，合并相同异常的部件信息。
     *
     * @param errorsJsonString 异常状态 JSON 字符串，格式由机器人状态上报协议定义
     */
    fun parseErrorStates(errorsJsonString: String?) {
        scope.launch {
            LogUtils.i(TAG, "parseErrorStates() 开始解析异常状态")
            if (errorsJsonString.isNullOrEmpty()) {
                // 空值或空字符串表示无异常，清空列表
                _errorList.clear()
                _errorListLive.postValue(_errorList)
                LogUtils.i(TAG, "parseErrorStates() 异常数据为空，清空异常列表")
                return@launch
            }
            try {
                JSONObject(errorsJsonString).let {
                    //解析来自上层软件 运动系统的异常
                    parseErrorList(it.optString("ErrorList"))
                    //更新异常列表
                    _errorListLive.postValue(_errorList)
                    LogUtils.i(TAG, "parseErrorStates() 异常状态解析完成, 当前异常数量=${_errorList.size}")
                }
            } catch (e: Exception) {
                LogUtils.e(TAG, "parseErrorStates() 异常状态解析失败: ${e.message}", e)
            }
        }
    }

    private suspend fun parseErrorList(errorListJson: String) {
        try {
            val tempList: MutableList<RobotErrorCode> = mutableListOf()
            val errorListArray = JSONArray(errorListJson)
            LogUtils.d(TAG, "parseErrorList() 异常列表JSON长度=${errorListArray.length()}")
            for (i in 0 until errorListArray.length()) {
                val errorJson = errorListArray.optJSONObject(i)
                val errorCode = errorJson.optInt("errorCode")
                val component = errorJson.optInt("component")

                val tempError = tempList.firstOrNull { errorCode == it.code }
                if (tempError != null) {//本次上报有俩个相同异常 合并关节部件
                    tempError.component = tempError.component or component
                    LogUtils.d(TAG, "parseErrorList() 合并相同异常部件: code=0x${errorCode.toString(16).uppercase()}, component=$component")
                } else {
                    var error = _errorList.firstOrNull { errorCode == it.code }
                    if (error != null) {//本次上报和上次上报异常相同
                        error.component = component
                        LogUtils.d(TAG, "parseErrorList() 更新已有异常部件: code=0x${errorCode.toString(16).uppercase()}, component=$component")
                    } else {//本次全新异常
                        error = RobotErrorCode.getError(errorCode, component)
                        LogUtils.i(TAG, "parseErrorList() 发现新异常: code=0x${errorCode.toString(16).uppercase()}, component=$component, desc=${error?.description}")
                    }
                    if (error != null) tempList.add(error)
                }
            }
            _errorList.clear()
            _errorList.addAll(tempList)
        } catch (e: Exception) {
            LogUtils.e(TAG, "parseErrorList() 异常列表解析失败: ${e.message}", e)
        }
    }


    /**
     * 获取下一个需要显示弹窗的异常。
     *
     * 从当前错误级异常中筛选 [RobotErrorCode.show] 为 true 的第一项。
     * 业务层通常在收到异常更新后调用此方法，依次展示异常弹窗。
     *
     * @return 下一个待显示的异常，若无则返回 null
     */
    fun getNextShowError(): RobotErrorCode? =
        errorList.filterErrorList().firstOrNull { it.isShow() }

    /**
     * 重置异常状态。
     *
     * 清空内部异常列表并通过 [errorListLive] 发布空列表。
     * 建议在机器人断连后调用，避免旧异常残留。
     */
    fun resetStates() {
        _errorList.clear()
        _errorListLive.postValue(_errorList)
    }

}


/**
 * 筛选出次要告警级别的异常。
 */
@Synchronized
fun List<RobotErrorCode>.filterWarnList(): List<RobotErrorCode> = filter { it.isWarn() }

/**
 * 是否存在次要告警级别的异常。
 */
@Synchronized
fun List<RobotErrorCode>.hasWarn(): Boolean = filterWarnList().isNotEmpty()

/**
 * 筛选出重要告警、紧急告警、关键告警级别的异常。
 */
@Synchronized
fun List<RobotErrorCode>.filterErrorList(): List<RobotErrorCode> = filter { it.isError() }

/**
 * 是否存在错误级异常（重要/紧急/关键告警）。
 */
@Synchronized
fun List<RobotErrorCode>.hasError(): Boolean = filterErrorList().isNotEmpty()

/**
 * 筛选出关键告警级别的异常（硬件故障，现场不可恢复）。
 */
@Synchronized
fun List<RobotErrorCode>.filterProtectList(): List<RobotErrorCode> = filter { it.isProtect() }

/**
 * 筛选出电池监控域的异常。
 */
@Synchronized
fun List<RobotErrorCode>.batteryErrorList(): List<RobotErrorCode> = filter { it.isBatteryError() }

/**
 * 筛选出自主充电域的异常。
 */
@Synchronized
fun List<RobotErrorCode>.autoChargeErrorList(): List<RobotErrorCode> =
    filter { it.isAutoChargeError() }

/**
 * 筛选出关节监控域的异常（不含 IMU 数据异常）。
 */
@Synchronized
fun List<RobotErrorCode>.jointErrorList(): List<RobotErrorCode> = filter { it.isJointError() }

/**
 * 筛选出关节温度相关异常。
 *
 * 包含：MotorTempWarning、MotorTempOverheatProtection、MotorTempFatalCutoff、JointDriverProtection、JointDriverOverheat、TempSensorWireDisconnected。
 */
@Synchronized
fun List<RobotErrorCode>.jointTemperatureErrorList(): List<RobotErrorCode> =
    filter { it.isJointError() }.filterError(
        RobotErrorCode.MotorTempWarning,
        RobotErrorCode.MotorTempOverheatProtection,
        RobotErrorCode.MotorTempFatalCutoff,
        RobotErrorCode.JointDriverProtection,
        RobotErrorCode.JointDriverOverheat,
        RobotErrorCode.TempSensorWireDisconnected
    )

/**
 * 按指定异常码筛选列表。
 */
@Synchronized
fun List<RobotErrorCode>.filterError(vararg error: RobotErrorCode): List<RobotErrorCode> =
    filter { error.contains(it) }

/**
 * 判断列表中是否存在包含指定部件索引的异常。
 *
 * @param componentIndexs 部件索引数组
 * @return 若任一项异常包含指定部件则返回 true
 */
@Synchronized
fun List<RobotErrorCode>.hasComponents(vararg componentIndexs: Int): Boolean {
    forEach { if (it.hasComponents(*componentIndexs)) return true }
    return false
}

/**
 * 是否为次要告警级别。
 */
fun RobotErrorCode.isWarn(): Boolean = level == RobotErrorLevel.MinorWarning

/**
 * 是否为错误级异常（重要告警、紧急告警、关键告警）。
 */
fun RobotErrorCode.isError(): Boolean =
    level == RobotErrorLevel.MajorWarning || level == RobotErrorLevel.CriticalWarning || level == RobotErrorLevel.FatalWarning

/**
 * 是否为关键告警级别（硬件故障，现场不可恢复）。
 */
fun RobotErrorCode.isProtect(): Boolean = level == RobotErrorLevel.FatalWarning

/**
 * 标记该异常为已处理，不再显示弹窗。
 *
 * 调用后将 [RobotErrorCode.show] 置为 false。
 */
fun RobotErrorCode.dismiss() {
    show = false
}

/**
 * 兼容旧版拼写，请使用 [dismiss]。
 */
@Deprecated("Typo in function name, use dismiss() instead", ReplaceWith("dismiss()"))
fun RobotErrorCode.dissmiss() {
    dismiss()
}

/**
 * 是否为电池监控域异常。
 */
fun RobotErrorCode.isBatteryError(): Boolean = part == RobotErrorPart.BatteryMonitor

/**
 * 是否为自主充电域异常。
 */
fun RobotErrorCode.isAutoChargeError(): Boolean = part == RobotErrorPart.AutoCharging

/**
 * 是否为关节监控域异常（不含 IMU 数据异常）。
 */
fun RobotErrorCode.isJointError(): Boolean =
    part == RobotErrorPart.JointMonitor && partDetail != RobotErrorPartDetail.IMUData

/**
 * 判断是否包含指定异常部件。
 *
 * [RobotErrorCode.component] 按 bit 位存储部件状态，bit0~bit15 对应 16 个关节。
 *
 * @param componentIndexs 部件索引数组，每个值需在 0~31 范围内
 * @return 若任一部件位为 1 则返回 true
 * @throws RuntimeException 若部件索引超过 31
 */
fun RobotErrorCode.hasComponents(vararg componentIndexs: Int): Boolean {
    componentIndexs.forEach { componentIndex ->
        if (componentIndex >= 32) throw RuntimeException("关节下标不能超过31！！！")
        if (component.shr(componentIndex) and 1 == 1) return true
    }
    return false
}

/**
 * 该异常是否只涉及单个关节。
 */
fun RobotErrorCode.isSingleErrorComponent(): Boolean = errorComponentIndexs().size == 1

/**
 * 获取该异常涉及的所有关节下标列表。
 */
fun RobotErrorCode.errorComponentIndexs(): MutableList<Int> = component.getJointErrorComponents()

/**
 * 从 32bit Int 中提取异常关节下标列表。
 *
 * bit0~bit15 每个位代表一个关节状态（0=正常，1=异常），bit16~bit31 预留。
 */
private fun Int.getJointErrorComponents(): MutableList<Int> {
    val errorComponents = mutableListOf<Int>()
    for (index in 0 until 32) {
        if (this.shr(index) and 1 == 1) errorComponents.add(index)
    }
    return errorComponents
}

/**
 * 该异常是否需要显示弹窗。
 *
 * [RobotErrorCode.show] 为 true 且未被调用过 [dissmiss] 时返回 true。
 */
fun RobotErrorCode.isShow(): Boolean = show

/**
 * 获取异常标签，格式为十六进制错误码字符串。
 */
fun RobotErrorCode.getTag(): String = getErrorCode()

/**
 * 获取异常码的十六进制字符串表示。
 *
 * 格式示例：`0x8001`
 */
fun RobotErrorCode.getErrorCode(): String = "0x${code.toString(16).uppercase()}"

/**
 * 获取异常标题文本。
 *
 * 优先使用 [titleRes] 对应的字符串资源，若未设置则使用枚举名称。
 * 最终格式：`标题 (0xXXXX)`
 *
 * @param context 上下文
 * @return 异常标题文本
 */
fun RobotErrorCode.getErrorTitle(context: Context): String {
    val title = if (titleRes != null) {
        context.resources.getString(titleRes!!)
    } else {
        // 按 error_code_title_XXXX 命名约定查找字符串资源，支持国际化
        val resName = "error_code_title_${Integer.toHexString(code).uppercase()}"
        val resId = context.resources.getIdentifier(resName, "string", context.packageName)
        if (resId != 0) context.resources.getString(resId) else description
    }
    return "$title (${getErrorCode()})"
}

/**
 * 获取异常详细描述文本。
 *
 * 根据异常部件数量选择 [contentResSingle] 或 [contentResMult]。
 * 若字符串包含 `%s` 占位符，会替换为具体关节/电池名称。
 *
 * @param context 上下文
 * @return 异常描述文本
 */
fun RobotErrorCode.getErrorContent(context: Context): String {
    val errorComponents = component.getJointErrorComponents()
    if (contentResMult != null && errorComponents.size > 1)
        return context.resources.getString(contentResMult!!)
    else if (contentResSingle != null) {
        val singleString = context.resources.getString(contentResSingle!!)
        if (singleString.contains("%s") && errorComponents.size == 1) {
            if (isJointError()) {
                return String.format(
                    singleString, context.resources.getStringArray(com.robotstate.R.array.joint_list)
                        .getOrNull(errorComponents.first()) ?: context.getString(com.robotstate.R.string.error_unknown_joint, errorComponents.first())
                )
            } else if (isBatteryError()) {
                return String.format(
                    singleString, context.resources.getStringArray(com.robotstate.R.array.battery_list)
                        .getOrNull(errorComponents.first()) ?: context.getString(com.robotstate.R.string.error_unknown_battery, errorComponents.first())
                )
            }
        } else return singleString
    }
    // 按 error_code_content_XXXX 命名约定查找字符串资源，支持国际化
    val resName = "error_code_content_${Integer.toHexString(code).uppercase()}"
    val resId = context.resources.getIdentifier(resName, "string", context.packageName)
    return if (resId != 0) context.resources.getString(resId) else description
}
