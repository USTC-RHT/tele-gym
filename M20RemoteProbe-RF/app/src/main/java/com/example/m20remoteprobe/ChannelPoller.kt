package com.example.m20remoteprobe

import java.util.concurrent.Executors
import java.util.concurrent.ScheduledFuture
import java.util.concurrent.TimeUnit

/** One outstanding SDK read, independent of rendering. Age includes the SDK request latency. */
class ChannelPoller(
    private val clock: () -> Long,
    private val connected: () -> Boolean,
    private val read: ((IntArray?, String?) -> Unit) -> Unit,
    private val publish: (State) -> Unit,
    private val fatal: (String) -> Unit,
    private val periodMs: Long = 50
) : AutoCloseable {
    data class State(val channels: IntArray?, val at: Long?, val count: Long, val detail: String)
    private val lock = Any()
    private val executor = Executors.newSingleThreadScheduledExecutor { task ->
        Thread(task, "g20-sdk-sampling").apply { isDaemon = true }
    }
    private var future: ScheduledFuture<*>? = null
    private var generation = 0L
    private var serial = 0L
    private var pending: Long? = null
    private var requestedAt = 0L
    @Volatile var running = false
        private set
    @Volatile var state = State(null, null, 0, "等待开始读取")
        private set

    fun start() = synchronized(lock) {
        check(!running)
        future?.cancel(false)
        generation++
        val session = generation
        pending = null
        state = State(null, null, 0, "等待 SDK 数据")
        publish(state)
        running = true
        future = executor.scheduleWithFixedDelay({ poll(session) }, 0, periodMs, TimeUnit.MILLISECONDS)
    }

    private fun poll(session: Long) {
        val request = synchronized(lock) {
            if (!running || session != generation) return
            if (pending != null) {
                if (clock()-requestedAt >= 1500) {
                    running = false
                    pending = null
                    state = State(null, null, state.count, "读取请求超时，已停止")
                    publish(state)
                    fatal(state.detail)
                }
                return
            }
            if (!connected()) {
                if (state.channels != null) {
                    state = State(null, null, state.count, "本机手柄接口未连接")
                    publish(state)
                }
                return
            }
            requestedAt = clock()
            (++serial).also { pending = it }
        }
        try {
            read { value, error ->
                val arrivedAt = clock()
                val copy = value?.copyOf()
                synchronized(lock) {
                    if (!running || generation != session || pending != request) return@read
                    pending = null
                    val good = error == null && copy != null && copy.size >= 16 && connected()
                    // Use request time conservatively: a delayed SDK callback
                    // must not make an older joystick read look newly sampled.
                    state = if (good && arrivedAt >= requestedAt) State(copy, requestedAt, state.count+1, "已收到通道数据")
                        else State(null, null, state.count, error ?: "无效通道数据或本机接口已断开")
                    publish(state)
                }
            }
        } catch (e: Exception) {
            failed(session, request, "SDK 读取异常：${e.message}")
        } catch (e: LinkageError) {
            failed(session, request, "SDK 库异常：${e.message}")
        }
    }

    private fun failed(session: Long, request: Long, message: String) = synchronized(lock) {
        if (!running || generation != session || pending != request) return
        running = false
        pending = null
        state = State(null, null, state.count, message)
        publish(state)
        fatal(message)
    }

    fun stop() = synchronized(lock) {
        running = false
        generation++
        future?.cancel(false)
        future = null
        pending = null
        state = State(null, null, state.count, "读取已停止")
        publish(state)
    }

    override fun close() {
        stop()
        executor.shutdownNow()
    }
}
