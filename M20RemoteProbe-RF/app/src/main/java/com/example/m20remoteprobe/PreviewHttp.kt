package com.example.m20remoteprobe

import java.io.BufferedInputStream
import java.io.ByteArrayOutputStream
import java.io.EOFException
import java.io.IOException
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.Socket
import java.net.SocketTimeoutException
import java.util.Locale
import java.util.concurrent.ScheduledThreadPoolExecutor
import java.util.concurrent.ScheduledFuture
import java.util.concurrent.TimeUnit

/** Cancellation owns only the socket for this preview GET, never a recorder/control socket. */
class PreviewCancellation {
    @Volatile var isCancelled = false
        private set
    private var ownedSocket: Socket? = null

    fun throwIfCancelled() {
        if (isCancelled) throw IOException("Preview request cancelled")
    }

    @Synchronized internal fun attach(socket: Socket) {
        if (isCancelled) {
            runCatching { socket.close() }
            throw IOException("Preview request cancelled")
        }
        check(ownedSocket == null) { "Preview cancellation already owns a socket" }
        ownedSocket = socket
    }

    @Synchronized internal fun detach(socket: Socket) {
        if (ownedSocket === socket) ownedSocket = null
    }

    fun cancel() {
        val socket = synchronized(this) {
            isCancelled = true
            ownedSocket.also { ownedSocket = null }
        }
        runCatching { socket?.close() }
    }
}

/** GET-only HTTP/1.0 snapshots. One new, pinned socket; no retry, redirect or auth reuse. */
object PreviewHttp {
    const val MAX_BYTES = 65_536
    const val DEADLINE_MS = 600L
    private val deadlines = ScheduledThreadPoolExecutor(1) { task ->
        Thread(task, "m20-preview-deadline").apply { isDaemon = true }
    }.apply { removeOnCancelPolicy = true }

    fun get(host: String, token: String, path: String, newSocket: () -> Socket,
            checkSocket: (Socket) -> Unit = {}, port: Int = 5007,
            cancellation: PreviewCancellation = PreviewCancellation()): ByteArray {
        cancellation.throwIfCancelled()
        require(path == "/preview/head" || path == "/preview/wrist")
        require(token.matches(Regex("[a-f0-9]{64}")))
        val octets = host.split('.').map { it.toIntOrNull() }
        require(octets.size == 4 && octets.all { it != null && it in 0..255 })
        val address = InetAddress.getByAddress(octets.map { requireNotNull(it).toByte() }.toByteArray())
        val deadline = System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(DEADLINE_MS)
        val socket = newSocket()
        var expiry: ScheduledFuture<*>? = null
        try {
            cancellation.attach(socket)
            expiry = deadlines.schedule({ runCatching { socket.close() } },
                (deadline-System.nanoTime()).coerceAtLeast(0), TimeUnit.NANOSECONDS)
            fun remaining(): Int {
                cancellation.throwIfCancelled()
                val left = TimeUnit.NANOSECONDS.toMillis(deadline-System.nanoTime())
                if (left <= 0) throw SocketTimeoutException("Preview deadline exceeded")
                return left.coerceAtMost(DEADLINE_MS).toInt()
            }
            socket.connect(InetSocketAddress(address, port), minOf(300, remaining()))
            checkSocket(socket)
            socket.soTimeout = remaining()
            socket.tcpNoDelay = true
            val request = "GET $path HTTP/1.0\r\nHost: $host:$port\r\n" +
                "Connection: close\r\nAccept: image/jpeg\r\nAuthorization: Bearer $token\r\n\r\n"
            socket.getOutputStream().write(request.toByteArray(Charsets.US_ASCII))
            socket.getOutputStream().flush()
            val input = BufferedInputStream(socket.getInputStream(), 8192)
            val bytes = readResponse(input) { remaining(); Unit }
            checkSocket(socket)
            remaining()
            return bytes
        } finally {
            expiry?.cancel(false)
            cancellation.detach(socket)
            runCatching { socket.close() }
        }
    }

    internal fun readResponse(input: BufferedInputStream, beforeRead: () -> Unit = {}): ByteArray {
        var headerBytes = 0
        fun line(): String {
            val out = ByteArrayOutputStream()
            while (true) {
                beforeRead()
                val value = input.read()
                if (value < 0) throw EOFException("Truncated preview headers")
                headerBytes++
                if (headerBytes > 8192 || out.size() > 2048) throw IOException("Preview headers too large")
                if (value == 10) {
                    val bytes = out.toByteArray()
                    if (bytes.isEmpty() || bytes.last() != 13.toByte()) throw IOException("Invalid HTTP line ending")
                    return bytes.copyOf(bytes.size-1).toString(Charsets.US_ASCII)
                }
                if (value !in 32..126 && value != 13 && value != 9) throw IOException("Invalid preview header")
                out.write(value)
            }
        }
        val status = line()
        if (!status.matches(Regex("HTTP/1\\.[01] [0-9]{3}( .*)?"))) throw IOException("Invalid preview status")
        val code = status.substring(9, 12).toInt()
        val headers = mutableMapOf<String, String>()
        while (true) {
            val value = line()
            if (value.isEmpty()) break
            val colon = value.indexOf(':')
            if (colon <= 0 || value[0].isWhitespace()) throw IOException("Invalid preview header")
            val name = value.substring(0, colon).lowercase(Locale.US)
            if (!name.matches(Regex("[a-z0-9-]+")) || headers.put(name, value.substring(colon+1).trim()) != null)
                throw IOException("Duplicate/invalid preview header")
        }
        if (headers.containsKey("transfer-encoding")) throw IOException("Preview chunked transfer is unsupported")
        if (headers["content-encoding"]?.let { it != "identity" } == true) throw IOException("Encoded preview body is unsupported")
        val length = headers["content-length"]?.takeIf { it.matches(Regex("[0-9]+")) }?.toLongOrNull()
            ?: throw IOException("Preview length is required")
        if (length !in 1L..MAX_BYTES.toLong()) throw IOException("Preview body too large or empty")
        if (code != 200) throw IOException("Preview HTTP $code")
        if (headers["content-type"]?.substringBefore(';')?.trim()?.lowercase(Locale.US) != "image/jpeg")
            throw IOException("Expected JPEG preview")
        val bytes = ByteArray(length.toInt())
        var offset = 0
        while (offset < bytes.size) {
            beforeRead()
            val count = input.read(bytes, offset, bytes.size-offset)
            if (count < 0) throw EOFException("Truncated preview image")
            offset += count
        }
        return bytes
    }
}
