package com.example.m20remoteprobe

import org.junit.Assert.assertEquals
import org.junit.Test

class ProbeDestinationTest {
    @Test fun acceptsLanDestination() {
        assertEquals(ProbeDestination("10.243.97.116", 5005),
            ProbeDestination.parse(" 10.243.97.116 ", "5005"))
    }
    @Test fun rejectsInvalidDestinations() {
        for (ip in listOf("", "localhost", "127.0.0.1", "224.1.1.1",
                "255.255.255.255", "192.168.1.999", "192.168.1.0", "01.2.3.4")) {
            try {
                ProbeDestination.parse(ip, "5005")
                throw AssertionError("Accepted $ip")
            } catch (_: IllegalArgumentException) {}
        }
    }
    @Test(expected = IllegalArgumentException::class)
    fun rejectsBadPort() { ProbeDestination.parse("192.168.50.1", "70000") }
}
