package com.example.m20remoteprobe

/** Display demand and pressure affect only preview GETs, never the controller. */
data class PreviewDemand(val primary: String = "head", val pipVisible: Boolean = true, val pressure: Int = 0)

class PreviewSchedule {
    private val due = mutableMapOf("head" to 0L, "wrist" to 0L)
    private val failures = mutableMapOf("head" to 0, "wrist" to 0)
    private var slowUntil = 0L
    private var quietUntil = 0L
    private var primary: String? = null

    fun next(now: Long, demand: PreviewDemand): String? {
        if (demand.pressure > 0) slowUntil = maxOf(slowUntil, now + 2000L)
        if (demand.pressure >= 2) { quietUntil = now + 250L; return null }
        if (now < quietUntil) return null
        val main = if (demand.primary == "wrist") "wrist" else "head"
        if (main != primary) {
            primary = main
            due[main] = minOf(due.getValue(main), now)
        }
        val other = if (main == "head") "wrist" else "head"
        val visible = if (demand.pipVisible) listOf(main, other) else listOf(main)
        val stream = visible.filter { now >= due.getValue(it) }.minByOrNull { due.getValue(it) } ?: return null
        val limited = demand.pressure > 0 || now < slowUntil
        val period = if (stream == main) (if (limited) 500L else 125L) else (if (limited) 1000L else 500L)
        due[stream] = now + period
        return stream
    }

    fun completed(stream: String, now: Long, durationMs: Long, success: Boolean) {
        if (success) {
            failures[stream] = 0
            if (durationMs >= 180L) slowUntil = maxOf(slowUntil, now + 2000L)
        } else {
            val count = (failures.getValue(stream) + 1).coerceAtMost(3)
            failures[stream] = count
            // Stay below the server's 2s preview-demand lease, including cold-start 503s.
            due[stream] = now + (500L * (1L shl (count - 1))).coerceAtMost(1500L)
            quietUntil = now + 250L
            slowUntil = maxOf(slowUntil, now + 2000L)
        }
    }
}

/** Read-only pressure signal; the control client's acceptance gates are unchanged. */
object PreviewPressure {
    fun level(running: Boolean, feedbackAgeMs: Long?, sampleAgeMs: Long?, ticketAgeMs: Double?): Int {
        if (!running) return 0
        if (feedbackAgeMs == null || feedbackAgeMs !in 0L..250L ||
            sampleAgeMs == null || sampleAgeMs !in 0L..150L) return 2
        return if (feedbackAgeMs > 120L || sampleAgeMs > 100L ||
            ticketAgeMs?.let { it.isFinite() && it > 150.0 } == true) 1 else 0
    }
}
