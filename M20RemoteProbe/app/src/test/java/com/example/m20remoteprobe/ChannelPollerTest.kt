package com.example.m20remoteprobe

import org.junit.Assert.*
import org.junit.Test
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicLong

class ChannelPollerTest {
    @Test fun backgroundArrivalDoesNotWaitForUiAndKeepsTimestamp() {
        val reads = LinkedBlockingQueue<(IntArray?, String?) -> Unit>()
        val updates = LinkedBlockingQueue<ChannelPoller.State>()
        val clock = AtomicLong(100)
        ChannelPoller(clock::get, { true }, { reads.put(it) }, { updates.put(it) }, {}, 5).use { p ->
            p.start()
            updates.poll(1, TimeUnit.SECONDS) // Start invalidation.
            val callback = reads.poll(1, TimeUnit.SECONDS)!!
            val data = IntArray(16) { 1500 }
            clock.set(123)
            Thread { callback(data, null) }.start()
            val state = updates.poll(1, TimeUnit.SECONDS)!!
            assertEquals(100L, state.at)
            data[0] = 1950
            assertEquals(1500, state.channels!![0])
            clock.set(200)
            assertEquals(100L, p.state.at) // SDK/UI time cannot make the sample fresh again.
        }
    }

    @Test fun noOverlappingReadsAndOldCallbacksCannotEnterNewSession() {
        val reads = LinkedBlockingQueue<(IntArray?, String?) -> Unit>()
        ChannelPoller({ 100L }, { true }, { reads.put(it) }, {}, {}, 5).use { p ->
            p.start()
            val old = reads.poll(1, TimeUnit.SECONDS)!!
            assertNull(reads.poll(60, TimeUnit.MILLISECONDS))
            p.stop()
            p.start()
            val current = reads.poll(1, TimeUnit.SECONDS)!!
            old(IntArray(16) { 1950 }, null)
            assertNull(p.state.channels)
            current(IntArray(16) { 1500 }, null)
            assertEquals(1500, p.state.channels!![0])
        }
    }

    @Test fun stalledReadInvalidatesAndLateCompletionCannotRecover() {
        val reads = LinkedBlockingQueue<(IntArray?, String?) -> Unit>()
        val failures = LinkedBlockingQueue<String>()
        val clock = AtomicLong(100)
        ChannelPoller(clock::get, { true }, { reads.put(it) }, {}, { failures.put(it) }, 5).use { p ->
            p.start()
            val callback = reads.poll(1, TimeUnit.SECONDS)!!
            clock.set(1700)
            assertNotNull(failures.poll(1, TimeUnit.SECONDS))
            assertFalse(p.running)
            callback(IntArray(16) { 1500 }, null)
            assertNull(p.state.channels)
        }
    }

    @Test fun sdkFailureReplacesPreviouslyValidSample() {
        val reads = LinkedBlockingQueue<(IntArray?, String?) -> Unit>()
        ChannelPoller({ 100L }, { true }, { reads.put(it) }, {}, {}, 5).use { p ->
            p.start()
            reads.poll(1, TimeUnit.SECONDS)!!(IntArray(16) { 1500 }, null)
            assertNotNull(p.state.channels)
            reads.poll(1, TimeUnit.SECONDS)!!(null, "SDK failure")
            assertNull(p.state.channels)
            assertNull(p.state.at)
        }
    }
}
