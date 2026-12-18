package com.example.m20remoteprobe

import java.net.DatagramSocket
import java.net.Inet4Address
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.Proxy
import java.net.Socket
import javax.net.SocketFactory

/**
 * Pins the local IPv4 address, not a physical interface or an OS routing table.
 * The caller must validate the RF interface in requireAvailable and retain the
 * same factory for the session. No failure creates an unbound replacement.
 */
internal class SourceBoundSocketFactory(
    private val sourceAddress: Inet4Address,
    private val targetAddress: Inet4Address,
    private val requireAvailable: () -> Unit,
    private val connectTimeoutMillis: Int = 1600,
) : SocketFactory() {
    init {
        requireConcreteAddress(sourceAddress)
        requireConcreteAddress(targetAddress)
        require(connectTimeoutMillis > 0) { "A finite positive connect timeout is required" }
    }

    /** OkHttp uses this overload and applies its own connect timeout afterward. */
    override fun createSocket(): Socket = newBoundSocket(0)

    override fun createSocket(host: String?, port: Int): Socket {
        requireTarget(host)
        return connect(port, 0)
    }

    override fun createSocket(host: InetAddress?, port: Int): Socket {
        requireTarget(host)
        return connect(port, 0)
    }

    override fun createSocket(
        host: String?, port: Int, localHost: InetAddress?, localPort: Int,
    ): Socket {
        requireTarget(host)
        requireSource(localHost)
        return connect(port, localPort)
    }

    override fun createSocket(
        address: InetAddress?, port: Int, localAddress: InetAddress?, localPort: Int,
    ): Socket {
        requireTarget(address)
        requireSource(localAddress)
        return connect(port, localPort)
    }

    private fun requireTarget(host: String?) {
        // Equality with the canonical literal rejects DNS names and alternate IP spellings.
        require(host == targetAddress.hostAddress) { "The destination must be the pinned numeric IPv4 address" }
    }

    private fun requireTarget(address: InetAddress?) {
        require(address == targetAddress) { "The destination must be the pinned IPv4 address" }
    }

    private fun requireSource(address: InetAddress?) {
        require(address == null || address == sourceAddress) { "The local address must remain pinned" }
    }

    private fun newBoundSocket(localPort: Int): Socket {
        require(localPort in 0..65535) { "Invalid local port" }
        requireAvailable()
        val socket = Socket(Proxy.NO_PROXY)
        try {
            socket.bind(InetSocketAddress(sourceAddress, localPort))
            return socket
        } catch (failure: Throwable) {
            try { socket.close() } catch (_: Throwable) { /* Preserve the original failure. */ }
            throw failure
        }
    }

    private fun connect(port: Int, localPort: Int): Socket {
        require(port in 1..65535) { "Invalid destination port" }
        val socket = newBoundSocket(localPort)
        try {
            socket.connect(InetSocketAddress(targetAddress, port), connectTimeoutMillis)
            return socket
        } catch (failure: Throwable) {
            try { socket.close() } catch (_: Throwable) { /* Preserve the original failure. */ }
            throw failure
        }
    }

    companion object {
        private fun requireConcreteAddress(address: Inet4Address) {
            require(!address.isAnyLocalAddress && !address.isMulticastAddress) {
                "A concrete unicast IPv4 address is required"
            }
        }

        /** The null constructor leaves UDP unbound until the explicit source bind. */
        fun newDatagramSocket(
            sourceAddress: Inet4Address,
            requireAvailable: () -> Unit,
        ): DatagramSocket {
            requireConcreteAddress(sourceAddress)
            requireAvailable()
            val socket = DatagramSocket(null)
            try {
                socket.bind(InetSocketAddress(sourceAddress, 0))
                return socket
            } catch (failure: Throwable) {
                try { socket.close() } catch (_: Throwable) { /* Preserve the original failure. */ }
                throw failure
            }
        }
    }
}
