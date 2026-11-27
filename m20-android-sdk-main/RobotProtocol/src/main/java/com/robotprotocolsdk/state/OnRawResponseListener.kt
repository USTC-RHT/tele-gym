/*
 * Copyright 2026 Hangzhou Yunshenchu Technology Co., Ltd.
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 */

package com.robotprotocolsdk.state

/**
 * 机器人原始响应数据监听回调接口。
 *
 * 业务层通过 [com.robotstate.RobotSdkManager.onRawResponseListener] 设置实现类，
 * SDK 收到机器人每一条响应时都会回调 [onRawResponse]，业务层可据此自行解析和实现状态维护，
 * 无需依赖 SDK 内置的 LiveData 解析逻辑。
 *
 * ## 使用示例
 * ```kotlin
 * // 设置监听
 * RobotSdkManager.onRawResponseListener = object : OnRawResponseListener {
 *     override fun onRawResponse(response: RawResponse) {
 *         when ("${response.type}-${response.command}") {
 *             "2-21" -> { /* 自行解析轴指令响应 */ }
 *             "2000-1" -> { /* 自定义协议响应 */ }
 *         }
 *         val json = JSONObject(response.bodyString)
 *     }
 * }
 *
 * // 移除监听
 * RobotSdkManager.onRawResponseListener = null
 * ```
 *
 * ## 设计说明
 * - 采用回调接口而非 LiveData，无需关心生命周期，接入方更灵活
 * - 仅支持设置单个监听器，后设置的会覆盖先设置的，设为 null 可移除
 * - 回调在 IO 线程执行，如有 UI 操作请自行切换到主线程
 * - 回调中抛出异常不会影响其他监听器和 SDK 内部解析逻辑
 */
interface OnRawResponseListener {

    /**
     * 收到机器人原始响应数据时回调。
     *
     * @param response 原始响应数据，包含 type、command 和完整 JSON 字符串
     */
    fun onRawResponse(response: RawResponse)
}
