package com.example.m20remoteprobe

import org.junit.Assert.assertEquals
import org.junit.Test

class BatteryUiStateTest {
    private fun state(
        left: Any? = 89, leftStatus: String? = "ok", right: Any? = 54, rightStatus: String? = "ok",
        age: Any? = 0.2, fresh: Boolean = true, received: Long? = 1000L, now: Long = 1500L,
        online: Boolean = true, foreground: Boolean = true,
    ) = BatteryUiState.fromRaw(left, leftStatus, right, rightStatus, age, fresh, received, now, online, foreground)

    @Test fun independentValidSidesAndGenuineZeroAreDisplayed() {
        assertEquals(BatteryUiState(89, 54), state())
        assertEquals(BatteryUiState(0, 100), state(left = 0, right = 100))
        assertEquals(BatteryUiState(null, 54), state(left = null))
        assertEquals(BatteryUiState(89, null), state(rightStatus = "unpowered", right = 0))
    }

    @Test fun invalidPercentagesNeverBecomePlausibleNumbers() {
        for (invalid in listOf(null, "89", true, -1, 101, Double.NaN, Double.POSITIVE_INFINITY))
            assertEquals(BatteryUiState(null, 54), state(left = invalid))
        for (invalidStatus in listOf(null, "unknown", "invalid", "unpowered", "stale", "future-status"))
            assertEquals(BatteryUiState(null, 54), state(leftStatus = invalidStatus))
    }

    @Test fun localTimeAndServerReportAgeBothContributeToExpiry() {
        assertEquals(BatteryUiState(89, 54), state(age = 0.5, now = 3500))
        assertEquals(BatteryUiState(), state(age = 0.5, now = 3501))
        assertEquals(BatteryUiState(), state(age = 3.01, now = 1000))
        assertEquals(BatteryUiState(), state(fresh = false))
    }

    @Test fun missingOrUntrustworthyAgeIsUnknown() {
        for (invalidAge in listOf(null, "0", -0.1, Double.NaN, Double.POSITIVE_INFINITY))
            assertEquals(BatteryUiState(), state(age = invalidAge))
        assertEquals(BatteryUiState(), state(received = null))
        assertEquals(BatteryUiState(), state(now = 999))
    }

    @Test fun offlineAndBackgroundImmediatelyInvalidateCachedValues() {
        assertEquals(BatteryUiState(), state(online = false))
        assertEquals(BatteryUiState(), state(foreground = false))
    }
}
