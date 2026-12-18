package com.example.m20remoteprobe

import java.io.IOException
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.Inet4Address
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.ServerSocket
import java.net.Socket
import java.util.concurrent.atomic.AtomicInteger
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Test

class SourceBoundSocketFactoryTest {
    private val source = InetAddress.getByAddress(byteArrayOf(127, 0, 0, 2)) as Inet4Address
    private val target = InetAddress.getByAddress(byteArrayOf(127, 0, 0, 1)) as Inet4Address
    private val other = InetAddress.getByAddress(byteArrayOf(127, 0, 0, 3)) as Inet4Address

    private inline fun <reified T : Throwable> expectThrows(block: () -> Unit): T {
        try {
            block()
        } catch (failure: Throwable) {
            if (failure is T) return failure
            throw failure
        }
        throw AssertionError("Expected ${T::class.java.name}")
    }

    @Test fun parameterlessSocketIsBoundButNotConnected() {
        val checks = AtomicInteger()
        val factory = SourceBoundSocketFactory(source, target, { checks.incrementAndGet() })
        factory.createSocket().use { socket ->
            assertTrue(socket.isBound)
            assertFalse(socket.isConnected)
            assertEquals(source, socket.localAddress)
            assertTrue(socket.localPort > 0)
        }
        assertEquals(1, checks.get())
    }

    @Test fun everyConnectedOverloadUsesThePinnedSource() {
        val checks = AtomicInteger()
        val factory = SourceBoundSocketFactory(source, target, { checks.incrementAndGet() })
        val openers = listOf<(Int) -> Socket>(
            { port -> factory.createSocket(target.hostAddress, port) },
            { port -> factory.createSocket(target, port) },
            { port -> factory.createSocket(target.hostAddress, port, source, 0) },
            { port -> factory.createSocket(target, port, source, 0) },
            { port -> factory.createSocket(target.hostAddress, port, null, 0) },
            { port -> factory.createSocket(target, port, null, 0) },
        )
        ServerSocket(0, 8, target).use { server ->
            server.soTimeout = 2000
            openers.forEach { open ->
                open(server.localPort).use { client ->
                    server.accept().use { accepted ->
                        assertEquals(source, accepted.inetAddress)
                        assertEquals(client.localPort, accepted.port)
                        assertEquals(target, client.inetAddress)
                    }
                    assertEquals(source, client.localAddress)
                }
            }
        }
        assertEquals(openers.size, checks.get())
    }

    @Test fun differentTargetOrDnsNameIsRejectedBeforeCreatingASocket() {
        val checks = AtomicInteger()
        val factory = SourceBoundSocketFactory(source, target, { checks.incrementAndGet() })
        expectThrows<IllegalArgumentException> { factory.createSocket("localhost", 5007) }
        expectThrows<IllegalArgumentException> { factory.createSocket("127.000.0.1", 5007) }
        expectThrows<IllegalArgumentException> { factory.createSocket(other.hostAddress, 5007) }
        expectThrows<IllegalArgumentException> { factory.createSocket(other, 5007) }
        expectThrows<IllegalArgumentException> { factory.createSocket(null as String?, 5007) }
        expectThrows<IllegalArgumentException> { factory.createSocket(null as InetAddress?, 5007) }
        assertEquals(0, checks.get())
    }

    @Test fun explicitDifferentSourceIsRejectedInsteadOfOverridden() {
        val checks = AtomicInteger()
        val factory = SourceBoundSocketFactory(source, target, { checks.incrementAndGet() })
        expectThrows<IllegalArgumentException> {
            factory.createSocket(target.hostAddress, 5007, other, 0)
        }
        expectThrows<IllegalArgumentException> {
            factory.createSocket(target, 5007, other, 0)
        }
        assertEquals(0, checks.get())
    }

    @Test fun unavailableSourceFailsWithoutRetryOrUnboundFallback() {
        val checks = AtomicInteger()
        val unavailable = IOException("RF interface is unavailable")
        val factory = SourceBoundSocketFactory(source, target, {
            checks.incrementAndGet()
            throw unavailable
        })
        assertSame(unavailable, expectThrows<IOException> { factory.createSocket() })
        assertSame(unavailable, expectThrows<IOException> { factory.createSocket(target, 5007) })
        assertEquals(2, checks.get())
    }

    @Test fun invalidTimeoutOrPortIsRejectedBeforeAvailabilityCheck() {
        val checks = AtomicInteger()
        expectThrows<IllegalArgumentException> {
            SourceBoundSocketFactory(source, target, { checks.incrementAndGet() }, 0)
        }
        val factory = SourceBoundSocketFactory(source, target, { checks.incrementAndGet() })
        expectThrows<IllegalArgumentException> { factory.createSocket(target, 0) }
        expectThrows<IllegalArgumentException> { factory.createSocket(target, 65536) }
        expectThrows<IllegalArgumentException> { factory.createSocket(target, 5007, source, -1) }
        assertEquals(0, checks.get())
    }

    @Test fun datagramActuallyArrivesFromThePinnedSource() {
        val checks = AtomicInteger()
        val payload = byteArrayOf(1, 7, 9)
        DatagramSocket(InetSocketAddress(target, 0)).use { receiver ->
            receiver.soTimeout = 2000
            SourceBoundSocketFactory.newDatagramSocket(source) { checks.incrementAndGet() }.use { sender ->
                assertTrue(sender.isBound)
                assertFalse(sender.isConnected)
                assertEquals(source, sender.localAddress)
                sender.send(DatagramPacket(payload, payload.size, target, receiver.localPort))
                val received = DatagramPacket(ByteArray(32), 32)
                receiver.receive(received)
                assertEquals(source, received.address)
                assertEquals(sender.localPort, received.port)
                assertArrayEquals(payload, received.data.copyOfRange(received.offset, received.offset + received.length))
            }
        }
        assertEquals(1, checks.get())
    }

    @Test fun unavailableDatagramSourceFailsWithoutRetry() {
        val checks = AtomicInteger()
        val unavailable = IOException("RF interface is unavailable")
        assertSame(unavailable, expectThrows<IOException> {
            SourceBoundSocketFactory.newDatagramSocket(source) {
                checks.incrementAndGet()
                throw unavailable
            }
        })
        assertEquals(1, checks.get())
    }
}
