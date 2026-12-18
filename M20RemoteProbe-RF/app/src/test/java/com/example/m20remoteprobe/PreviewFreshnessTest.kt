package com.example.m20remoteprobe

import org.junit.Assert.*
import org.junit.Test

class PreviewFreshnessTest {
    @Test fun oneHertzPipWithSerializedDownloadJitterDoesNotBlink() {
        // These are successful delivery times, not a higher request rate.
        // Exercise both cameras in the small-window role, with no real sleeps.
        for (primary in listOf("head", "wrist")) {
            val pip = if (primary == "head") "wrist" else "head"
            val deliveries = listOf(1000L, 2150L, 3450L, 4575L, 5950L)
            for ((lastGood, nextGood) in deliveries.zipWithNext()) {
                for (now in lastGood..nextGood step 25L) {
                    assertTrue("$pip blinked at age ${now-lastGood}",
                        PreviewFreshness.isFresh(lastGood, now, pip == primary))
                }
            }
        }
    }

    @Test fun swappingCamerasUsesTheCurrentRoleWithoutRenewingFrameAge() {
        val delivered = mapOf("head" to 1000L, "wrist" to 1000L)
        for (primary in listOf("head", "wrist", "head")) {
            for (stream in delivered.keys) {
                assertEquals("Role changed for $stream but timestamp did not",
                    stream != primary,
                    PreviewFreshness.isFresh(delivered[stream], 2200L, stream == primary))
            }
        }
    }

    @Test fun exactBoundariesRemainConsistentForTimerAndFailureChecks() {
        for ((primary, grace) in listOf(true to 1000L, false to 2500L)) {
            assertTrue(PreviewFreshness.isFresh(500L, 500L + grace, primary))
            assertFalse(PreviewFreshness.isFresh(500L, 501L + grace, primary))
        }
        assertFalse(PreviewFreshness.isFresh(null, 2000L, false))
        assertFalse(PreviewFreshness.isFresh(-1L, 2000L, false))
        assertFalse(PreviewFreshness.isFresh(2001L, 2000L, false))
        assertTrue(PreviewFreshness.isFresh(0L, 0L, false))
    }

    @Test fun aFailedRequestDoesNotRenewTheLastFrameAndRealOutageStillExpires() {
        var lastDelivered = 1000L
        // A failed PiP request after its normal one-second interval is not a
        // reason to flash the placeholder, and is not a successful delivery.
        assertTrue(PreviewFreshness.isFresh(lastDelivered, 2250L, false))
        assertTrue(PreviewFreshness.isFresh(lastDelivered, 3500L, false))
        assertFalse(PreviewFreshness.isFresh(lastDelivered, 3501L, false))
        assertFalse(PreviewFreshness.isFresh(lastDelivered, 9000L, false))
        lastDelivered = 9100L
        assertTrue(PreviewFreshness.isFresh(lastDelivered, 9100L, false))
        assertTrue(PreviewFreshness.isFresh(lastDelivered, 10000L, true))
        assertFalse(PreviewFreshness.isFresh(lastDelivered, 10101L, true))
    }

    @Test fun clearingOrStartingANewGenerationDoesNotBorrowTheGracePeriod() {
        assertTrue(PreviewFreshness.isFresh(1000L, 2000L, false))
        // Global-off/background/session reset clears the retained timestamp.
        assertFalse(PreviewFreshness.isFresh(null, 2000L, false))
        assertFalse(PreviewFreshness.isFresh(null, 2000L, true))
    }
}
