package com.example.m20remoteprobe

import android.net.Network
import android.os.SystemClock
import android.util.Log
import org.json.JSONArray
import org.json.JSONObject
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.util.UUID
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

/** Diagnostic telemetry only. This is NOT a robot command protocol. */
class UdpProbe(private val network: Network, val destination: ProbeDestination) {
    private data class Sample(val channels: IntArray?, val sampledAt: Long?)
    @Volatile private var sample = Sample(null, null)
    @Volatile private var running = false
    @Volatile private var socket: DatagramSocket? = null
    @Volatile var status = "未启动"
        private set
    private val executor = Executors.newSingleThreadScheduledExecutor()
    private val session = UUID.randomUUID().toString()
    private var sequence = 0L
    private var lastSendAt: Long? = null
    private var previousSendDurationMs = 0L
    private var maxSendGapMs = 0L
    private var maxSendDurationMs = 0L
    private var requestSequence = 0L
    private data class Request(val name: String, val id: Long, val at: Long)
    @Volatile private var request: Request? = null
    val isRunning: Boolean get() = running

    /** Only diagnostic metadata. The receiver MUST NOT execute it. */
    @Synchronized fun requestPosturePreview(name: String): Boolean {
        if (name !in setOf("STAND", "LIE_DOWN")) return false
        val current = sample
        val channels = current.channels ?: return false
        val age = current.sampledAt?.let { SystemClock.elapsedRealtime()-it } ?: return false
        if (!running || age !in 0L..200L || channels.size < 16 ||
            G20Channels.axes(channels).any { kotlin.math.abs(it.normalized) > .12f } ||
            G20Channels.pressed(channels).isNotEmpty()) return false
        request = Request(name, ++requestSequence, SystemClock.elapsedRealtime())
        return true
    }

    fun update(channels: IntArray?, sampledAt: Long?) {
        sample = Sample(channels?.copyOf(), sampledAt)
    }

    fun start() {
        running = true
        status = "正在打开 Wi-Fi UDP 接口"
        // Fixed delay: no backlog/catch-up burst if the worker is delayed.
        executor.scheduleWithFixedDelay({ sendSample() }, 0, 100, TimeUnit.MILLISECONDS)
    }

    private fun sendSample() {
        if (!running) return
        try {
            var transport = socket
            if (transport == null) {
                transport = DatagramSocket()
                socket = transport
                network.bindSocket(transport)
                transport.connect(InetAddress.getByName(destination.host), destination.port)
            }
            val current = sample
            val now = SystemClock.elapsedRealtime()
            val gap = lastSendAt?.let { now-it }
            if (gap != null) maxSendGapMs = maxOf(maxSendGapMs, gap)
            if (gap != null && gap > 250) Log.w("G20Probe", "send gap=${gap}ms seq=${sequence+1}")
            val age = current.sampledAt?.let { now - it }
            val channels = current.channels
            val valid = channels != null && channels.size >= 16 &&
                age != null && age in 0L..499L
            val message = JSONObject()
                .put("type", "g20_probe_v1")
                .put("session", session)
                .put("seq", ++sequence)
                .put("sent_elapsed_ms", now)
                .put("sample_age_ms", age ?: JSONObject.NULL)
                .put("timing", JSONObject()
                    .put("send_gap_ms", gap ?: JSONObject.NULL)
                    .put("previous_send_duration_ms", previousSendDurationMs)
                    .put("max_send_gap_ms", maxSendGapMs)
                    .put("max_send_duration_ms", maxSendDurationMs))
                .put("valid", valid)
            val pending = request
            if (valid && pending != null && now-pending.at in 0L..1000L) {
                message.put("preview_request", JSONObject().put("name", pending.name)
                    .put("id", pending.id).put("created_elapsed_ms", pending.at))
            }
            if (valid && channels != null) {
                val axes = G20Channels.axes(channels)
                val names = listOf("lx", "ly", "rx", "ry")
                val normalized = JSONObject()
                axes.forEachIndexed { index, axis ->
                    normalized.put(names[index], axis.normalized.toDouble())
                }
                message.put("axes", normalized)
                    .put("pressed", JSONArray(G20Channels.pressed(channels)))
                    .put("channels", JSONArray(channels.toList()))
            }
            val bytes = message.toString().toByteArray(Charsets.UTF_8)
            if (!running) return
            transport.send(DatagramPacket(bytes, bytes.size))
            previousSendDurationMs = SystemClock.elapsedRealtime()-now
            maxSendDurationMs = maxOf(maxSendDurationMs, previousSendDurationMs)
            lastSendAt = now
            status = "已提交 $sequence 包 | valid=$valid\n发送间隔 ${gap ?: 0}ms（最大 ${maxSendGapMs}ms）" +
                " | 上次发送耗时 ${previousSendDurationMs}ms\n提交不代表接收或执行，请查看 mini PC"
        } catch (e: Exception) {
            if (running) {
                status = "发送失败：${e.message}；请停止测试，检查 Wi-Fi 后重新开始"
                running = false
                socket?.close()
                executor.shutdown()
            }
        } finally {
            if (!running) socket?.close()
        }
    }

    fun stop() {
        Log.i("G20Probe", "UDP stopped seq=$sequence")
        running = false
        executor.shutdownNow()
        socket?.close()
    }
}
