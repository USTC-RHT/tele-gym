/*
 * Copyright 2026 Hangzhou Yunshenchu Technology Co., Ltd.
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 */

package com.robotprotocolsdk.message

import com.robotprotocolsdk.util.LogUtils
import java.util.concurrent.atomic.AtomicInteger

/**
 * 通信消息帧头，固定 16 字节长度。
 *
 * 帧头结构（按字节顺序）：
 * ```
 * [0-3]   HEAD_TAG      帧头标识 0xEB 0x91 0xEB 0x90
 * [4-5]   dataSize      数据体长度（小端序，低位在前）
 * [6-7]   messageID     消息 ID（小端序）
 * [8]     protocolType  协议类型字节（0x00=XML, 0x01=JSON）
 * [9-15]  RESERVE       预留字节，固定为 0x00
 * ```
 *
 * @param messageID 消息唯一标识，自增生成
 */
class Head(val messageID: Int) {
    companion object {
        /** 帧头固定长度：16 字节 */
        const val HEAD_LENGTH = 16

        /** 帧头标识字节数组，固定为 0xEB 0x91 0xEB 0x90 */
        val HEAD_TAG: ByteArray = byteArrayOf(
            0xeb.toByte(), 0x91.toByte(), 0xeb.toByte(), 0x90.toByte()
        )

        /** 预留字节数组，固定为 7 个 0x00 */
        val RESERVE_BYTES: ByteArray = ByteArray(7) { 0x00 }

        /** 线程安全的消息 ID 生成器 */
        private val idGenerator = AtomicInteger(0)

        /**
         * 创建一个新的帧头实例，消息 ID 自动递增（线程安全）。
         * @return 包含自增 messageID 的 [Head] 实例
         */
        fun newHead(): Head {
            val id = idGenerator.incrementAndGet()
            LogUtils.v("Head", "newHead() 生成新帧头, messageID=$id")
            return Head(messageID = id)
        }

        /**
         * 从帧头字节数组中解析数据体长度。
         *
         * 读取帧头第 4、5 字节（小端序），计算得到数据体长度。
         *
         * @param head 帧头字节数组，长度至少为 [HEAD_LENGTH]
         * @return 数据体长度，若帧头长度不足返回 -1
         */
        fun getFrameDataLengthByHeadFrame(head: ByteArray): Int {
            if (head.size < HEAD_LENGTH) {
                LogUtils.w("Head", "getFrameDataLengthByHeadFrame() 帧头长度不足: ${head.size} < $HEAD_LENGTH")
                return -1
            }
            val length = (head[5].toInt() and 0xFF shl 8) or (head[4].toInt() and 0xFF)
            LogUtils.v("Head", "getFrameDataLengthByHeadFrame() 解析帧体长度=$length")
            return length
        }
    }

    /**
     * 将帧头信息序列化为 16 字节的字节数组。
     *
     * @param dataSize 数据体长度，用于填充帧头中的长度字段
     * @param protocolTypeByte 协议类型字节（如 0x00=XML, 0x01=JSON）
     * @return 完整的帧头字节数组，长度固定为 [HEAD_LENGTH]
     */
    fun toByteArray(dataSize: Int, protocolTypeByte: Byte): ByteArray {
        LogUtils.v("Head", "toByteArray() 序列化帧头: messageID=$messageID, dataSize=$dataSize, protocolType=0x${protocolTypeByte.toInt().and(0xFF).toString(16).uppercase()}")
        return HEAD_TAG +
                intToLittleEndian2Bytes(dataSize) +
                intToLittleEndian2Bytes(messageID) +
                protocolTypeByte +
                RESERVE_BYTES
    }
}

/** 将 Int 低 16 位转换为小端序 2 字节数组 */
private fun intToLittleEndian2Bytes(value: Int): ByteArray =
    byteArrayOf((value and 0xFF).toByte(), ((value ushr 8) and 0xFF).toByte())
