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
 * RobotConnectUDP 内部日志工具，纯 Java 库使用 println 输出。
 * 所有日志自动携带模块前缀 [RobotConnectUDP]，方便跨模块排查问题。
 * 支持通过 [logLevel] 设置日志过滤等级，低于该等级的日志不会输出。
 */
object LogUtils {
    private const val MODULE = "RobotConnectUDP"

    const val VERBOSE = 0
    const val DEBUG = 1
    const val INFO = 2
    const val WARN = 3
    const val ERROR = 4
    const val NONE = 5

    /** 日志过滤等级，默认 VERBOSE 输出所有日志 */
    @JvmStatic
    var logLevel = INFO

    fun v(tag: String, msg: String) { if (logLevel <= VERBOSE) println("V/[$MODULE][$tag]: $msg") }
    fun d(tag: String, msg: String) { if (logLevel <= DEBUG) println("D/[$MODULE][$tag]: $msg") }
    fun i(tag: String, msg: String) { if (logLevel <= INFO) println("I/[$MODULE][$tag]: $msg") }
    fun w(tag: String, msg: String) { if (logLevel <= WARN) println("W/[$MODULE][$tag]: $msg") }
    fun e(tag: String, msg: String) { if (logLevel <= ERROR) println("E/[$MODULE][$tag]: $msg") }
    fun e(tag: String, msg: String, e: Throwable) { if (logLevel <= ERROR) { println("E/[$MODULE][$tag]: $msg"); e.printStackTrace() } }
}
