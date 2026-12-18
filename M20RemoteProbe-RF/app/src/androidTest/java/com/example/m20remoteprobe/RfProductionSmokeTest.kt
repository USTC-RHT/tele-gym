package com.example.m20remoteprobe

import android.os.Bundle
import android.security.NetworkSecurityPolicy
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import java.io.File
import java.net.InetAddress
import java.net.InetSocketAddress

/** RF-only production check: TCP connect/close and authenticated read-only status. */
@RunWith(AndroidJUnit4::class)
class RfProductionSmokeTest {
    @Test fun radioReachesControlAndRecorderWithoutWifi() {
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        val context = instrumentation.targetContext
        val endpoint = TeleopNetwork.resolve(context, "10.21.33.106")
        assertTrue("Production endpoint must use RF", endpoint.isRadio)
        assertNull(endpoint.network)
        assertEquals("ar_net0", endpoint.interfaceName)
        assertTrue("NOS recorder cleartext HTTP must be allowed",
            NetworkSecurityPolicy.getInstance().isCleartextTrafficPermitted("10.21.33.106"))
        endpoint.requireAvailable()

        // No control authentication, application payload or movement command.
        endpoint.newTcpSocket().use { socket ->
            assertEquals("10.21.33.11", socket.localAddress.hostAddress)
            assertFalse(socket.isConnected)
            val address = InetAddress.getByAddress(byteArrayOf(10, 21, 33, 106))
            socket.connect(InetSocketAddress(address, 5006), 3000)
            assertTrue(socket.isConnected)
            assertEquals("10.21.33.11", socket.localAddress.hostAddress)
            endpoint.requireAvailable()
        }

        val token = File(context.filesDir, "posture.token").readText().trim()
        assertTrue("Existing device token must be present",
            token.matches(Regex("[0-9a-fA-F]{64}")))
        val bytes = TeleopHttp.request(endpoint, token, "/status")
        val status = JSONObject(bytes.toString(Charsets.UTF_8))
        assertTrue("Recorder status must be a nonempty JSON object", status.length() > 0)
        endpoint.requireAvailable()

        val report = JSONObject()
        for (key in arrayOf("active", "head", "wrist")) {
            if (status.has(key)) report.put(key, status.get(key))
        }
        instrumentation.sendStatus(0, Bundle().apply {
            putString("rf_production_status", report.toString().replace(token, "[redacted]"))
        })
    }
}
