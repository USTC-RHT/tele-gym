package com.example.m20remoteprobe

/** Display availability only: never changes control freshness or preview request rates. */
object PreviewFreshness {
    private const val MAIN_GRACE_MS = 1000L
    // PiP intentionally drops to 1 Hz under pressure. Allow its normal interval,
    // serialized GETs (each bounded at 600 ms), and delivery jitter before dimming.
    private const val PIP_GRACE_MS = 2500L

    fun isFresh(lastGoodAtMs: Long?, nowMs: Long, isPrimary: Boolean): Boolean {
        if (lastGoodAtMs == null || lastGoodAtMs < 0L || nowMs < lastGoodAtMs) return false
        val age = nowMs - lastGoodAtMs
        return age <= if (isPrimary) MAIN_GRACE_MS else PIP_GRACE_MS
    }
}
