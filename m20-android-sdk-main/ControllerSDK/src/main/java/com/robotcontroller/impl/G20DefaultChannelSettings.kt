/*
 * Copyright 2026 Hangzhou Yunshenchu Technology Co., Ltd.
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 */

package com.robotcontroller.impl

import com.skydroid.rcsdk.common.remotecontroller.ButtonLockMode
import com.skydroid.rcsdk.common.remotecontroller.ChannelItem
import com.skydroid.rcsdk.common.remotecontroller.ChannelSettings
import com.skydroid.rcsdk.common.remotecontroller.ControlMode

object G20DefaultChannelSettings {
    private fun createChannelItem(
        index: Int,
        mapping: Int,
        max: Int = 1950,
        middle: Int = 1500,
        min: Int = 1050,
        reverse: Boolean = false
    ): ChannelItem {
        val channelItem = ChannelItem()
        channelItem.index = index
        channelItem.mapping = mapping
        channelItem.max = max
        channelItem.middle = middle
        channelItem.min = min
        channelItem.reverse = reverse
        return channelItem
    }

    val DEFAULT_CONTROL_MODE: ControlMode = ControlMode.USA

    val DEFAULT_CHANNEL_SETTINGS: ChannelSettings by lazy {
        ChannelSettings().apply {
            channels[0] = createChannelItem(1, 3)
            channels[1] = createChannelItem(2, 4)
            channels[2] = createChannelItem(3, 2)
            channels[3] = createChannelItem(4, 1)
            channels[4] = createChannelItem(5, 5)
            channels[5] = createChannelItem(6, 12)
            channels[6] = createChannelItem(7, 8)
            channels[7] = createChannelItem(8, 13)
            channels[8] = createChannelItem(9, 15)
            channels[9] = createChannelItem(10, 16)
            channels[10] = createChannelItem(11, 7)
            channels[11] = createChannelItem(12, 14)
            channels[12] = createChannelItem(13, 11)
            channels[13] = createChannelItem(14, 6)
            channels[14] = createChannelItem(15, 9)
            channels[15] = createChannelItem(16, 10)
        }
    }

    val DEFAULT_BUTTON_LOCK_MODE: ButtonLockMode by lazy {
        ButtonLockMode().apply {
            key1 = false
            key2 = false
            key3 = false
            key4 = false
            key5 = false
            key6 = false
            key7 = false
            key8 = false
        }
    }
}
