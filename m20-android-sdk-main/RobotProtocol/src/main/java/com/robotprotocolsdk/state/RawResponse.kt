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
 * 机器人原始响应数据载体。
 *
 * SDK 收到机器人每一条响应时，都会通过 OnRawResponseListener 回调
 * 将完整的原始数据暴露出去，业务层可据此自行解析和实现状态维护，
 * 无需依赖 SDK 内置的解析逻辑。
 *
 * ## 使用场景
 * - 新增协议后，在 SDK 尚未更新解析逻辑时，业务层可直接观察原始数据自行处理
 * - 接入方完全绕过 SDK 状态管理，基于回调自行维护机器人状态
 * - 调试/日志场景，需要查看机器人所有上报数据的原始内容
 *
 * ## 使用示例
 * ```kotlin
 * RobotSdkManager.onRawResponseListener = object : OnRawResponseListener {
 *     override fun onRawResponse(response: RawResponse) {
 *         when ("${response.type}-${response.command}") {
 *             "2-21" -> { /* 自行解析轴指令响应 */ }
 *             "2000-1" -> { /* 自定义协议响应 */ }
 *         }
 *         // 或直接用原始 JSON 解析
 *         val json = JSONObject(response.bodyString)
 *     }
 * }
 * ```
 *
 * @param type       消息类型（大类），从响应 JSON 的 PatrolDevice.Type 中提取
 * @param command    消息命令码（小类），从响应 JSON 的 PatrolDevice.Command 中提取
 * @param bodyString 响应的完整 JSON 字符串，业务层可自行反序列化
 */
data class RawResponse(
    val type: Int,
    val command: Int,
    val bodyString: String
)
