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

import com.robotprotocolsdk.message.Head
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.isActive
import kotlinx.coroutines.withContext
import java.io.InputStream

/**
 * TCP 数据帧解析工具，负责处理粘包/拆包并提取完整数据帧。
 */
object FrameParser {
    private const val TAG = "FrameParser"

    suspend fun readLoop(
        stream: InputStream,
        headTag: ByteArray = Head.HEAD_TAG,
        headLength: Int = Head.HEAD_LENGTH,
        extractBodyLength: (ByteArray) -> Int = { Head.getFrameDataLengthByHeadFrame(it) },
        maxFrameSize: Long = 1024L * 1024L * 2L,
        isActive: () -> Boolean,
        onFrame: (ByteArray) -> Unit,
        onError: ((Exception) -> Unit)? = null
    ) {
        withContext(Dispatchers.IO) {
            val readBuffer = ByteArray(1024 * 1024)
            var dataBuffer = byteArrayOf()
            var frameCount = 0

            LogUtils.d(TAG, "readLoop() 启动帧解析循环, headLength=$headLength, maxFrameSize=$maxFrameSize")
            try {
                while (coroutineContext.isActive && isActive()) {
                    if (dataBuffer.size >= headLength) {
                        if (dataBuffer.isStartWith(headTag)) {
                            val bodyLength = extractBodyLength(
                                dataBuffer.copyOfRange(0, headLength)
                            )
                            if (bodyLength < 0 || bodyLength > maxFrameSize) {
                                LogUtils.e(TAG, "readLoop() 帧体长度非法: bodyLength=$bodyLength, 超过最大值=$maxFrameSize")
                                onError?.invoke(
                                    Exception("Invalid frame body length: $bodyLength")
                                )
                                return@withContext
                            }
                            val totalLength = headLength + bodyLength
                            if (dataBuffer.size >= totalLength) {
                                frameCount++
                                if (frameCount % 100 == 1) {
                                    LogUtils.v(TAG, "readLoop() 已解析 $frameCount 帧, 当前帧长度=$totalLength")
                                }
                                onFrame(dataBuffer.copyOfRange(0, totalLength))
                                dataBuffer = dataBuffer.copyOfRange(
                                    totalLength, dataBuffer.size
                                )
                                continue
                            }
                        } else {
                            // 未找到帧头，丢弃首字节继续查找
                            dataBuffer = dataBuffer.copyOfRange(1, dataBuffer.size)
                            continue
                        }
                    }

                    val readLen = stream.read(readBuffer)
                    if (readLen == -1) {
                        LogUtils.w(TAG, "readLoop() 读取到-1，Socket已关闭")
                        onError?.invoke(Exception("Socket closed (read -1)"))
                        return@withContext
                    } else if (readLen > 0) {
                        dataBuffer += readBuffer.copyOfRange(0, readLen)
                    }
                }
            } catch (e: Exception) {
                LogUtils.e(TAG, "readLoop() 帧解析异常: ${e.message}", e)
                onError?.invoke(e)
            }
            LogUtils.d(TAG, "readLoop() 帧解析循环结束, 共解析 $frameCount 帧")
        }
    }
}

fun ByteArray.isStartWith(bytes: ByteArray): Boolean {
    if (this.size < bytes.size) return false
    bytes.forEachIndexed { index, byte ->
        if (byte != get(index)) return false
    }
    return true
}
