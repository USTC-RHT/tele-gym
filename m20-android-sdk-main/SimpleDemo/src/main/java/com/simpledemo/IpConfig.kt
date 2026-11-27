/*
 * Copyright 2026 Hangzhou Yunshenchu Technology Co., Ltd.
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 */

package com.simpledemo

/**
 * IP 配置文件。
 *
 * 包含机器人及相关设备的默认网络配置参数。
 * 如需修改目标 IP 或端口，直接调整以下常量值即可。
 */
object IpConfig {

    /** IP 网段 */
    private const val IP_SEGMENT = "10.21.33."

    /** 机器人主控 IP 后缀 */
    private const val HOST_PATH_DOG_AOS = "103"

    /** 获取机器人主控完整 IP 地址 */
    fun getHostPathDogAos(): String = "$IP_SEGMENT$HOST_PATH_DOG_AOS"
}
