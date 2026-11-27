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
 * 判断当前 [ByteArray] 是否以指定的 [bytes] 字节数组开头。
 */
fun ByteArray.isStartWith(bytes: ByteArray): Boolean {
    if (this.size < bytes.size) return false
    bytes.forEachIndexed { index, byte ->
        if (byte != get(index)) return false
    }
    return true
}
