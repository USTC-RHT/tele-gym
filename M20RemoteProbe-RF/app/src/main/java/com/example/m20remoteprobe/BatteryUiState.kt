package com.example.m20remoteprobe

import kotlin.math.roundToInt

/** Read-only battery display values. Missing/stale reports are never rendered as zero. */
data class BatteryUiState(val leftPercent: Int? = null, val rightPercent: Int? = null) {
    companion object {
        const val MAX_AGE_SECONDS = 3.0
        const val LOW_PERCENT = 20

        fun fromRaw(
            leftPercent: Any?, leftStatus: String?, rightPercent: Any?, rightStatus: String?,
            reportAgeSeconds: Any?, fresh: Boolean, receivedAtMs: Long?, nowMs: Long,
            online: Boolean, foreground: Boolean,
        ): BatteryUiState {
            val age = (reportAgeSeconds as? Number)?.toDouble()
            if (!online || !foreground || !fresh || receivedAtMs == null || nowMs < receivedAtMs ||
                age == null || !age.isFinite() || age < 0.0 ||
                age + (nowMs - receivedAtMs) / 1000.0 > MAX_AGE_SECONDS) return BatteryUiState()
            return BatteryUiState(validPercent(leftPercent, leftStatus), validPercent(rightPercent, rightStatus))
        }

        private fun validPercent(raw: Any?, status: String?): Int? {
            if (status != "ok") return null
            val value = (raw as? Number)?.toDouble() ?: return null
            return if (value.isFinite() && value in 0.0..100.0) value.roundToInt() else null
        }
    }
}
