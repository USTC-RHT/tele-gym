package com.example.m20remoteprobe

/** Reassembles newline-delimited status frames for one connection. The limit is in wire bytes. */
internal class StatusLineBuffer {
    private val partial = ByteArray(8192)
    private var used = 0

    fun accept(bytes: ByteArray, count: Int, onLine: (String) -> Unit) {
        require(count in 0..bytes.size)
        var start = 0
        while (start < count) {
            var end = start
            while (end < count && bytes[end] != '\n'.code.toByte()) end++
            val length = end - start
            if (length > partial.size - used) throw IllegalStateException("反馈报文超长")

            if (used == 0 && end < count) {
                onLine(String(bytes, start, length, Charsets.UTF_8))
            } else {
                bytes.copyInto(partial, used, start, end)
                used += length
                if (end == count) return
                val frame = String(partial, 0, used, Charsets.UTF_8)
                partial.fill(0, 0, used)
                used = 0
                onLine(frame)
            }
            start = end + 1
        }
    }
}
