package com.example.m20remoteprobe

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class G20ChannelsTest {
    @Test fun defaultAxisOrderAndEndpoints() {
        val channels = IntArray(16) { 1050 }
        channels[0] = 1500
        channels[1] = 1950
        channels[2] = 1275
        val axes = G20Channels.axes(channels)
        assertEquals(listOf(4, 3, 1, 2), axes.map { it.channel })
        assertEquals(listOf(-1f, -0.5f, 0f, 1f), axes.map { it.normalized })
    }

    @Test fun pressAndRelease() {
        val channels = IntArray(16) { 1050 }
        channels[10] = 1950
        channels[12] = 1950
        assertEquals(listOf("L1", "STOP"), G20Channels.pressed(channels))
        channels[10] = 1050
        channels[12] = 1050
        assertTrue(G20Channels.pressed(channels).isEmpty())
    }

    @Test fun normalizationIsClamped() {
        assertEquals(-1f, G20Channels.Axis("test", 1, 0).normalized, 0f)
        assertEquals(1f, G20Channels.Axis("test", 1, 3000).normalized, 0f)
    }

    @Test(expected = IllegalArgumentException::class)
    fun incompletePacketIsNotReleasedControls() {
        G20Channels.pressed(IntArray(15))
    }
}
