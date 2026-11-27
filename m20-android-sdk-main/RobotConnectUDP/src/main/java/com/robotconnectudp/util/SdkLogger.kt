/*
 * Copyright 2026 Hangzhou Yunshenchu Technology Co., Ltd.
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 */

package com.robotconnectudp.util

/**
 * 日志接口，供上层模块注入自定义日志实现。
 *
 * 默认使用 [LogUtils] 输出；上层模块可通过 [UdpConnection.logger] 注入自己的日志实现，
 * 例如将日志统一桥接到应用层的 LogUtils。
 */
interface SdkLogger {
    fun v(tag: String, msg: String)
    fun d(tag: String, msg: String)
    fun i(tag: String, msg: String)
    fun w(tag: String, msg: String)
    fun e(tag: String, msg: String)
    fun e(tag: String, msg: String, e: Throwable) { e(tag, "$msg, exception=${e.message}") }
}
