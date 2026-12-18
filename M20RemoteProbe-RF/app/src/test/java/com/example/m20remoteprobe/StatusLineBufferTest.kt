package com.example.m20remoteprobe

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test

class StatusLineBufferTest {
    @Test fun everySplitIncludingInsideUtf8KeepsAckAndTerminalStatusInOrder() {
        val frames = listOf("""{"ack":7,"phase":"已收到"}""", """{"ack":7,"phase":"已完成"}""")
        val encoded = frames.joinToString(separator = "\n", postfix = "\n").toByteArray()
        for (split in 0..encoded.size) {
            val buffer = StatusLineBuffer()
            val lines = mutableListOf<String>()
            buffer.accept(encoded, split, lines::add)
            val rest = encoded.copyOfRange(split, encoded.size)
            buffer.accept(rest, rest.size, lines::add)
            assertEquals("split=$split", frames, lines)
        }
    }

    @Test fun unfinishedFrameWaitsForNewlineAndCopiesReusableInput() {
        val buffer = StatusLineBuffer()
        val lines = mutableListOf<String>()
        val work = "abcignored".toByteArray()
        buffer.accept(work, 3, lines::add)
        assertTrue(lines.isEmpty())
        "\nd\n".toByteArray().copyInto(work)
        buffer.accept(work, 3, lines::add)
        assertEquals(listOf("abc", "d"), lines)
    }

    @Test fun byteLimitAppliesToEachFrameEvenWhenManyShareOneRead() {
        val frame = "甲".repeat(2730) + "ab"
        val bytes = frame.toByteArray()
        assertEquals(8192, bytes.size)
        val buffer = StatusLineBuffer()
        val lines = mutableListOf<String>()
        buffer.accept(bytes, bytes.size, lines::add)
        val next = "\n$frame\n$frame\n".toByteArray()
        buffer.accept(next, next.size, lines::add)
        assertEquals(listOf(frame, frame, frame), lines)
    }

    @Test fun rejectsOverlongLineAcrossReadsAfterDeliveringEarlierCompleteFrame() {
        val buffer = StatusLineBuffer()
        val lines = mutableListOf<String>()
        val start = "ack\n".toByteArray() + ByteArray(8191) { 65 }
        buffer.accept(start, start.size, lines::add)
        try {
            buffer.accept("bb\n".toByteArray(), 3, lines::add)
            fail("8193-byte frame accepted")
        } catch (error: IllegalStateException) {
            assertEquals("反馈报文超长", error.message)
        }
        assertEquals(listOf("ack"), lines)
    }
}
