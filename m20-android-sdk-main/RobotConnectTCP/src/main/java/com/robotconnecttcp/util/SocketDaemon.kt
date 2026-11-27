/*
 * Copyright 2026 Hangzhou Yunshenchu Technology Co., Ltd.
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 */

package com.robotconnecttcp.util

import kotlinx.coroutines.*

/**
 * 协程版通信守护线程，用于检测通信超时并触发断连回调。
 */
class SocketDaemon(
    private val timeout: Long,
    private val onTimeout: () -> Unit
) {
    private val TAG = "SocketDaemon"
    private var job: Job? = null
    private var working = false

    fun start() {
        LogUtils.d(TAG, "start() 超时守护启动, timeout=$timeout ms")
        working = true
        resetTime()
    }

    fun resetTime() {
        if (!working) {
            LogUtils.w(TAG, "resetTime() 守护未启动，忽略重置")
            return
        }
        job?.cancel()
        job = CoroutineScope(Dispatchers.Default).launch {
            delay(timeout)
            if (working) {
                LogUtils.w(TAG, "resetTime() 通信超时触发(超过${timeout}ms未收到数据)")
                onTimeout()
            }
        }
    }

    fun stop() {
        LogUtils.d(TAG, "stop() 超时守护停止")
        working = false
        job?.cancel()
        job = null
    }

    fun release() {
        LogUtils.d(TAG, "release() 释放超时守护资源")
        stop()
    }
}
