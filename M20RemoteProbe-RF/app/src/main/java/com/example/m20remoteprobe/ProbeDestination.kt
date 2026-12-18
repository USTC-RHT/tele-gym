package com.example.m20remoteprobe

/** Numeric unicast IPv4 only; no DNS, multicast or loopback destinations. */
data class ProbeDestination(val host: String, val port: Int) {
    companion object {
        fun parse(host: String, port: String): ProbeDestination {
            val parts = host.trim().split(".")
            require(parts.size == 4 && parts.all {
                it.isNotEmpty() && it.all { c -> c in '0'..'9' } &&
                    (it == "0" || !it.startsWith("0")) && (it.toIntOrNull() ?: -1) in 0..255
            }) { "请填写数字 IPv4 地址，例如开发机的局域网 IP" }
            val numbers = parts.map { it.toInt() }
            require(numbers[0] in 1..223 && numbers[0] != 127 &&
                numbers[3] in 1..254) { "请填写接收电脑的单播 IPv4 地址" }
            val p = port.trim().toIntOrNull()
            require(p != null && p in 1024..65535) { "端口应为 1024～65535，默认 5005" }
            return ProbeDestination(parts.joinToString("."), p)
        }
    }
}
