package com.example.m20remoteprobe

import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import android.os.SystemClock
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import java.io.ByteArrayOutputStream
import java.io.File
import java.net.InetAddress
import java.net.InetSocketAddress
import org.json.JSONObject
import java.net.SocketTimeoutException

/** Device-only smoke test: reads an SSH banner; sends no application payload. */
@RunWith(AndroidJUnit4::class)
class RfTransportSmokeTest {
    private val context get() = InstrumentationRegistry.getInstrumentation().targetContext

    @Test fun radioSocketUsesObservedSourceAndReadsSshBanner() {
        val endpoint = TeleopNetwork.resolve(context, "10.21.33.103")
        assertTrue(endpoint.isRadio)
        assertNull(endpoint.network)
        assertEquals("ar_net0", endpoint.interfaceName)
        assertTrue(endpoint.sameTransport(TeleopNetwork.resolve(context, "10.21.33.103")))
        endpoint.requireAvailable()
        endpoint.newTcpSocket().use { socket ->
            assertEquals("10.21.33.11", socket.localAddress.hostAddress)
            assertFalse(socket.isConnected)
            val address = InetAddress.getByAddress(byteArrayOf(10, 21, 33, 103))
            socket.connect(InetSocketAddress(address, 22), 3000)
            socket.soTimeout = 3000
            endpoint.requireAvailable()
            val input = socket.getInputStream()
            val banner = ByteArrayOutputStream()
            val deadline = SystemClock.elapsedRealtime() + 3000
            while (banner.size() < 256) {
                val remaining = deadline - SystemClock.elapsedRealtime()
                if (remaining <= 0) throw SocketTimeoutException("Timed out reading SSH banner")
                socket.soTimeout = remaining.toInt().coerceAtLeast(1)
                val next = input.read()
                if (next == -1 || next == '\n'.code) break
                banner.write(next)
            }
            assertTrue("Expected an SSH banner, got ${banner.toString("US-ASCII")}",
                banner.toString("US-ASCII").startsWith("SSH-"))
            assertEquals("10.21.33.11", socket.localAddress.hostAddress)
        }
    }

    @Test fun apStillSelectsItsAndroidNetwork() {
        val ap = TeleopNetwork.resolve(context, "192.168.11.1")
        assertFalse(ap.isRadio)
        assertNotNull(ap.network)
        assertEquals("wlan0", ap.interfaceName)
        assertTrue(ap.sameTransport(TeleopNetwork.resolve(context, "192.168.11.1")))
        assertFalse(ap.sameTransport(TeleopNetwork.resolve(context, "10.21.33.103")))
        ap.requireAvailable()
    }

    @Test fun existingApRecorderStillReturnsReadOnlyStatus() {
        val endpoint = TeleopNetwork.resolve(context, "192.168.11.1")
        val token = File(context.filesDir, "posture.token").readText().trim()
        assertTrue("Existing device token must be present", token.matches(Regex("[0-9a-fA-F]{64}")))
        val bytes = TeleopHttp.request(endpoint, token, "/status")
        assertTrue("Recorder status must be a nonempty JSON object",
            JSONObject(bytes.toString(Charsets.UTF_8)).length() > 0)
        val policy = android.security.NetworkSecurityPolicy.getInstance()
        assertTrue(policy.isCleartextTrafficPermitted("10.21.33.103"))
        assertTrue(policy.isCleartextTrafficPermitted("10.21.33.106"))
        assertFalse(policy.isCleartextTrafficPermitted("example.com"))
    }
}
