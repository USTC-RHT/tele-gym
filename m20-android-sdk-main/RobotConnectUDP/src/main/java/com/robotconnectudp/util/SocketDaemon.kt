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

import kotlinx.coroutines.*

/**
 * 协程版通信守护线程，用于检测通信超时并触发断连回调。
 */
class SocketDaemon(
    private val timeout: Long,
    private val onTimeout: () -> Unit
) {
    private val tag = "SocketDaemon"
    private var job: Job? = null
    private var working = false

    fun start() {
        LogUtils.i(tag, "start() 守护线程启动, 超时时间=${timeout}ms")
        working = true
        resetTime()
    }

    fun resetTime() {
        if (!working) {
            LogUtils.d(tag, "resetTime() 守护线程已停止，忽略本次重置")
            return
        }
        LogUtils.v(tag, "resetTime() 重置超时计时器")
        job?.cancel()
        job = CoroutineScope(Dispatchers.Default).launch {
            delay(timeout)
            if (working) {
                LogUtils.w(tag, "resetTime() 通信超时触发(${timeout}ms未收到数据)，执行超时回调")
                onTimeout()
            }
        }
    }

    fun stop() {
        LogUtils.i(tag, "stop() 守护线程停止")
        working = false
        job?.cancel()
        job = null
    }

    fun release() {
        LogUtils.i(tag, "release() 释放守护线程资源")
        stop()
    }
}
