package com.example.m20remoteprobe

import java.io.BufferedInputStream
import java.io.ByteArrayInputStream
import java.io.IOException
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
import kotlin.concurrent.thread
import org.junit.Assert.*
import org.junit.Test

class PreviewHttpTest {
    private fun read(raw: String): ByteArray = PreviewHttp.readResponse(BufferedInputStream(ByteArrayInputStream(raw.toByteArray())))
    private fun rejected(raw: String) {
        try { read(raw);fail("Unsafe response accepted") } catch (_: IOException) { }
    }
    private fun response(body: String = "abc", extra: String = "", code: String = "200 OK") =
        "HTTP/1.0 $code\r\nContent-Type: image/jpeg\r\nContent-Length: ${body.length}\r\n$extra\r\n$body"

    @Test fun knownLengthResponseIsReadExactly() { assertArrayEquals("abc".toByteArray(), read(response())) }
    @Test fun truncationAndOversizeAreRejectedBeforeDecoding() {
        rejected(response().dropLast(1))
        rejected("HTTP/1.0 200 OK\r\nContent-Type: image/jpeg\r\nContent-Length: 65537\r\n\r\n")
        rejected("HTTP/1.0 200 OK\r\nContent-Type: image/jpeg\r\n\r\nabc")
        rejected("HTTP/1.0 200 OK\r\nContent-Length: -1\r\n\r\n")
    }
    @Test fun ambiguousOrUnsupportedFramingIsRejected() {
        rejected(response(extra="Content-Length: 3\r\n"))
        rejected(response(extra="content-length: 4\r\n"))
        rejected(response(extra="Transfer-Encoding: chunked\r\n"))
        rejected(response(extra="Content-Encoding: gzip\r\n"))
        rejected(response().replace("\r\n", "\n"))
        rejected(response(extra="X-Large: ${"a".repeat(8200)}\r\n"))
    }
    @Test fun redirectsErrorsAndWrongMediaAreNotImages() {
        rejected(response(code="302 Found",extra="Location: http://127.0.0.1:1234/preview/head\r\n"))
        rejected(response(code="429 Too Many Requests",extra="Retry-After: 0\r\n"))
        rejected(response(code="503 Unavailable",extra="Retry-After: 0\r\n"))
        rejected(response().replace("image/jpeg", "text/html"))
    }

    private fun consumeRequest(socket: Socket): String {
        val input=socket.getInputStream()
        val bytes=StringBuilder()
        while(!bytes.endsWith("\r\n\r\n")) {
            val b=input.read();if(b<0) throw IOException("Missing GET")
            bytes.append(b.toChar());check(bytes.length<4096)
        }
        return bytes.toString()
    }

    @Test fun totalDeadlineClosesASlowBodyWithoutRetry() {
        ServerSocket(0,1,InetAddress.getByName("127.0.0.1")).use { server ->
            val entered=CountDownLatch(1)
            val done=CountDownLatch(1)
            val sockets=AtomicInteger()
            thread(isDaemon=true) {
                try {
                    server.accept().use { socket ->
                        consumeRequest(socket);entered.countDown()
                        socket.getOutputStream().write("HTTP/1.0 200 OK\r\nContent-Type: image/jpeg\r\nContent-Length: 3\r\n\r\na".toByteArray())
                        socket.getOutputStream().flush()
                        Thread.sleep(1300)
                    }
                } finally { done.countDown() }
            }
            val start=System.nanoTime()
            try {
                PreviewHttp.get("127.0.0.1","a".repeat(64),"/preview/head",{ sockets.incrementAndGet();Socket() },port=server.localPort)
                fail("Slow response escaped the total deadline")
            } catch (_: IOException) { }
            val elapsed=TimeUnit.NANOSECONDS.toMillis(System.nanoTime()-start)
            assertTrue(entered.await(1,TimeUnit.SECONDS))
            assertTrue("Total deadline did not bound the GET: $elapsed ms",elapsed in 400L..1150L)
            assertEquals(1,sockets.get())
            assertTrue(done.await(2,TimeUnit.SECONDS))
        }
    }

    @Test fun eachEndpointGetsOnlyItsOwnOneShotRequestAndNoRedirectFollowup() {
        val sockets=AtomicInteger()
        for((index,token) in listOf("a".repeat(64),"b".repeat(64)).withIndex()) {
            ServerSocket(0,1,InetAddress.getByName("127.0.0.1")).use { server ->
                val request=java.util.concurrent.atomic.AtomicReference<String>()
                val done=CountDownLatch(1)
                thread(isDaemon=true) {
                    try { server.accept().use { socket ->
                        request.set(consumeRequest(socket))
                        socket.getOutputStream().write(response(code="302 Found",extra="Location: http://192.0.2.1/preview/head\r\n").toByteArray())
                    } } finally { done.countDown() }
                }
                try { PreviewHttp.get("127.0.0.1",token,"/preview/wrist",{ sockets.incrementAndGet();Socket() },port=server.localPort);fail() }
                catch (_: IOException) { }
                assertTrue(done.await(1,TimeUnit.SECONDS))
                assertTrue(request.get().startsWith("GET /preview/wrist HTTP/1.0\r\n"))
                assertTrue(request.get().contains("Authorization: Bearer $token\r\n"))
                assertEquals(index+1,sockets.get())
            }
        }
    }

    @Test fun cancellationBeforeGetCreatesNoSocket() {
        val cancellation=PreviewCancellation().apply { cancel() }
        val created=AtomicInteger()
        try {
            PreviewHttp.get("127.0.0.1","a".repeat(64),"/preview/head",
                { created.incrementAndGet();Socket() },cancellation=cancellation)
            fail("Cancelled GET was started")
        } catch (_: IOException) { }
        assertEquals(0,created.get())
    }

    @Test fun cancellationBetweenCreationAndRegistrationClosesOnlyTheNewSocket() {
        val cancellation=PreviewCancellation()
        val socket=Socket()
        try {
            PreviewHttp.get("127.0.0.1","a".repeat(64),"/preview/head",
                { cancellation.cancel();socket },cancellation=cancellation)
            fail("Cancelled socket was connected")
        } catch (_: IOException) { }
        assertTrue(socket.isClosed)
        assertFalse(socket.isConnected)
    }

    @Test fun oldCancellationCannotCloseANewPreviewOrARecordingSocket() {
        val old=PreviewCancellation()
        val next=PreviewCancellation()
        Socket().use { oldSocket -> Socket().use { nextSocket -> Socket().use { recording ->
            old.attach(oldSocket)
            next.attach(nextSocket)
            old.cancel()
            old.cancel()
            assertTrue(oldSocket.isClosed)
            assertFalse(nextSocket.isClosed)
            assertFalse(recording.isClosed)
            next.detach(nextSocket)
            next.cancel()
            assertFalse(nextSocket.isClosed)
        } } }
    }

    @Test fun cancelClosesAnInFlightBodyImmediatelyWithoutRetry() {
        ServerSocket(0,1,InetAddress.getByName("127.0.0.1")).use { server ->
            val entered=CountDownLatch(1)
            val finished=CountDownLatch(1)
            val releaseServer=CountDownLatch(1)
            val serverDone=CountDownLatch(1)
            val created=AtomicInteger()
            val cancellation=PreviewCancellation()
            val returned=java.util.concurrent.atomic.AtomicBoolean(false)
            thread(isDaemon=true) {
                try { server.accept().use { socket ->
                    consumeRequest(socket)
                    socket.getOutputStream().write("HTTP/1.0 200 OK\r\nContent-Type: image/jpeg\r\nContent-Length: 3\r\n\r\na".toByteArray())
                    socket.getOutputStream().flush()
                    entered.countDown()
                    releaseServer.await(2,TimeUnit.SECONDS)
                } } finally { serverDone.countDown() }
            }
            thread(isDaemon=true) {
                try {
                    PreviewHttp.get("127.0.0.1","a".repeat(64),"/preview/head",
                        { created.incrementAndGet();Socket() },port=server.localPort,cancellation=cancellation)
                    returned.set(true)
                } catch (_: IOException) { }
                finally { finished.countDown() }
            }
            try {
                assertTrue(entered.await(1,TimeUnit.SECONDS))
                val started=System.nanoTime()
                cancellation.cancel()
                assertTrue("Cancelled body kept waiting for deadline",finished.await(350,TimeUnit.MILLISECONDS))
                assertTrue(TimeUnit.NANOSECONDS.toMillis(System.nanoTime()-started)<350)
                assertFalse(returned.get())
                assertEquals(1,created.get())
            } finally {
                cancellation.cancel()
                releaseServer.countDown()
                assertTrue(serverDone.await(1,TimeUnit.SECONDS))
            }
        }
    }
}
