package com.example.m20remoteprobe

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.os.Handler
import android.os.Looper
import android.os.Process
import android.os.SystemClock
import android.util.Log
import java.util.concurrent.Executors
import java.util.concurrent.ScheduledFuture
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

/** One bounded preview GET/decode at a time; independent from control and recording. */
class PreviewFrameClient(
    private val fetch: (String, PreviewCancellation) -> ByteArray,
    private val revision: () -> Long,
    private val onFrame: (String, Bitmap) -> Unit,
    private val onUnavailable: (String) -> Unit,
    private val demand: () -> PreviewDemand = { PreviewDemand() },
) {
    data class Metrics(val frames: Long = 0, val bytes: Long = 0, val failures: Long = 0,
                       val lastDownloadMs: Long = 0, val pressure: Int = 0,
                       val headFrames: Long = 0, val headBytes: Long = 0,
                       val wristFrames: Long = 0, val wristBytes: Long = 0)
    @Volatile var metrics = Metrics()
        private set
    private val ui = Handler(Looper.getMainLooper())
    private val worker = Executors.newSingleThreadScheduledExecutor { task ->
        Thread({
            Process.setThreadPriority(Process.THREAD_PRIORITY_BACKGROUND)
            task.run()
        }, "m20-preview").apply { isDaemon = true }
    }
    private var task: ScheduledFuture<*>? = null
    @Volatile private var running = false
    @Volatile private var closed = false
    @Volatile private var generation = 0L
    private var activeRequest: PreviewCancellation? = null
    private var lastMetricsLog = 0L

    private fun accepts(epoch: Long, endpointRevision: Long? = null): Boolean =
        running && generation == epoch && (endpointRevision == null || revision() == endpointRevision)

    @Synchronized private fun reportMetrics(force: Boolean = false) {
        val now = SystemClock.elapsedRealtime()
        if (!force && now - lastMetricsLog < 5000L) return
        lastMetricsLog = now
        val value = metrics
        Log.i("M20Preview", "enabled=$running generation=$generation pressure=${value.pressure} " +
            "downloadedFrames=${value.frames} downloadedBytes=${value.bytes} failures=${value.failures} " +
            "deliveredHead=${value.headFrames} deliveredHeadBytes=${value.headBytes} " +
            "deliveredWrist=${value.wristFrames} deliveredWristBytes=${value.wristBytes}")
    }

    @Synchronized fun start() {
        if (running || closed) return
        running = true
        val epoch = ++generation
        reportMetrics(true)
        val schedule = PreviewSchedule()
        val deliveryPending = AtomicBoolean(false)
        val lastGood = mutableMapOf<String, Long>()
        task = worker.scheduleWithFixedDelay({
            if (!accepts(epoch) || deliveryPending.get()) return@scheduleWithFixedDelay
            reportMetrics()
            val requested = demand()
            synchronized(this) {
                if (!accepts(epoch)) return@scheduleWithFixedDelay
                metrics = metrics.copy(pressure = requested.pressure)
            }
            val started = SystemClock.elapsedRealtime()
            val stream = schedule.next(started, requested) ?: return@scheduleWithFixedDelay
            val endpointRevision = revision()
            // Register the request under the same lock as stop(). A late old task
            // can only retain its cancelled token, never borrow a new run's token.
            val cancellation = synchronized(this) {
                if (!accepts(epoch, endpointRevision)) null
                else PreviewCancellation().also { activeRequest = it }
            } ?: return@scheduleWithFixedDelay
            try {
                cancellation.throwIfCancelled()
                val bytes = fetch(stream, cancellation)
                cancellation.throwIfCancelled()
                require(bytes.size in 1..65_536) { "Invalid preview size" }
                val downloaded = SystemClock.elapsedRealtime()
                // Discard hidden/old-session arrivals before spending CPU on decoding.
                val current = demand()
                if (!accepts(epoch, endpointRevision) ||
                    (stream != current.primary && !current.pipVisible)) return@scheduleWithFixedDelay
                val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
                BitmapFactory.decodeByteArray(bytes, 0, bytes.size, bounds)
                require(bounds.outWidth in 1..2048 && bounds.outHeight in 1..2048) { "Invalid preview dimensions" }
                val options = BitmapFactory.Options().apply {
                    inSampleSize = 1
                    // Also bound allocation when talking to a transitional 960px server.
                    while (bounds.outWidth / inSampleSize > 640 || bounds.outHeight / inSampleSize > 640) inSampleSize *= 2
                }
                val bitmap = requireNotNull(BitmapFactory.decodeByteArray(bytes, 0, bytes.size, options))
                val now = SystemClock.elapsedRealtime()
                synchronized(this) {
                    if (!accepts(epoch, endpointRevision) || cancellation.isCancelled) {
                        bitmap.recycle()
                        return@scheduleWithFixedDelay
                    }
                    schedule.completed(stream, now, downloaded - started, true)
                    lastGood[stream] = now
                    metrics = metrics.copy(frames = metrics.frames + 1, bytes = metrics.bytes + bytes.size,
                        lastDownloadMs = downloaded - started)
                    deliveryPending.set(true)
                    ui.post {
                        try {
                            synchronized(this) {
                                val visible = demand()
                                if (accepts(epoch, endpointRevision) && !cancellation.isCancelled &&
                                    (stream == visible.primary || visible.pipVisible)) {
                                    onFrame(stream, bitmap)
                                    metrics = if (stream == "head") metrics.copy(
                                        headFrames = metrics.headFrames + 1, headBytes = metrics.headBytes + bytes.size)
                                    else metrics.copy(wristFrames = metrics.wristFrames + 1,
                                        wristBytes = metrics.wristBytes + bytes.size)
                                } else bitmap.recycle()
                            }
                        } finally { deliveryPending.set(false) }
                    }
                }
            } catch (_: Exception) {
                val now = SystemClock.elapsedRealtime()
                synchronized(this) {
                    // Closing an old socket is expected. It cannot degrade the next
                    // generation's metrics, pressure/backoff, or availability UI.
                    if (!accepts(epoch, endpointRevision) || cancellation.isCancelled) return@scheduleWithFixedDelay
                    schedule.completed(stream, now, now - started, false)
                    metrics = metrics.copy(failures = metrics.failures + 1, lastDownloadMs = now - started)
                    if (!PreviewFreshness.isFresh(lastGood[stream], now, stream == demand().primary)) {
                        deliveryPending.set(true)
                        ui.post {
                            try {
                                synchronized(this) {
                                    // PiP may have been swapped while this callback
                                    // waited for the UI thread. Use its current role.
                                    if (accepts(epoch, endpointRevision) && !cancellation.isCancelled &&
                                        !PreviewFreshness.isFresh(lastGood[stream], SystemClock.elapsedRealtime(),
                                            stream == demand().primary)) onUnavailable(stream)
                                }
                            } finally { deliveryPending.set(false) }
                        }
                    }
                }
            } finally {
                synchronized(this) { if (activeRequest === cancellation) activeRequest = null }
            }
        }, 0, 25, TimeUnit.MILLISECONDS)
    }

    @Synchronized fun stop() {
        running = false
        generation++
        task?.cancel(false)
        task = null
        activeRequest?.cancel()
        activeRequest = null
        reportMetrics(true)
    }

    @Synchronized fun close() {
        stop()
        closed = true
        worker.shutdownNow()
    }
}
