/*
 * Copyright 2026 Hangzhou Yunshenchu Technology Co., Ltd.
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 */

package com.robotcontroller.util

import android.util.Log

/**
 * ControllerSDK 内部日志工具，直接调用系统 Log。
 * 所有日志自动携带模块前缀 [ControllerSDK]，方便跨模块排查问题。
 * 支持通过 [logLevel] 设置日志过滤等级，低于该等级的日志不会输出。
 */
object LogUtils {
    private const val MODULE = "ControllerSDK"

    const val VERBOSE = 0
    const val DEBUG = 1
    const val INFO = 2
    const val WARN = 3
    const val ERROR = 4
    const val NONE = 5

    /** 日志过滤等级，默认 VERBOSE 输出所有日志 */
    @JvmStatic
    var logLevel = VERBOSE

    fun v(tag: String, msg: String) { if (logLevel <= VERBOSE) Log.v("[$MODULE][$tag]", msg) }
    fun d(tag: String, msg: String) { if (logLevel <= DEBUG) Log.d("[$MODULE][$tag]", msg) }
    fun i(tag: String, msg: String) { if (logLevel <= INFO) Log.i("[$MODULE][$tag]", msg) }
    fun w(tag: String, msg: String) { if (logLevel <= WARN) Log.w("[$MODULE][$tag]", msg) }
    fun e(tag: String, msg: String) { if (logLevel <= ERROR) Log.e("[$MODULE][$tag]", msg) }
    fun e(tag: String, msg: String, e: Throwable) { if (logLevel <= ERROR) Log.e("[$MODULE][$tag]", msg, e) }
}
