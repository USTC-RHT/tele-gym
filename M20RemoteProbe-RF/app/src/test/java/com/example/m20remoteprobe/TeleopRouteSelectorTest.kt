package com.example.m20remoteprobe

import org.junit.Assert.assertEquals
import org.junit.Assert.fail
import org.junit.Test

class TeleopRouteSelectorTest {
    private fun candidate(id: Long, iface: String, vararg prefix: Int) =
        TeleopRouteSelector.Candidate(id, iface, prefix.map { TeleopRouteSelector.Match(it) })

    private fun rejects(vararg candidates: TeleopRouteSelector.Candidate) {
        try {
            TeleopRouteSelector.selectId(candidates.toList())
            fail("An ambiguous or unusable destination must not select a network")
        } catch (_: IllegalArgumentException) {
            // Expected fail-closed result; no lower-priority network is selected.
        }
    }

    @Test fun apSubnetWinsOverRadioDefault() {
        assertEquals(1L, TeleopRouteSelector.selectId(listOf(
            candidate(1, "wlan0", 0, 24), candidate(2, "eth0", 0),
        )))
    }

    @Test fun explicitRadioRouteWinsOverWifiDefault() {
        assertEquals(2L, TeleopRouteSelector.selectId(listOf(
            candidate(1, "wlan0", 0), candidate(2, "eth0", 0, 24),
        )))
    }

    @Test fun hostRouteWinsOverSubnetRoute() {
        assertEquals(2L, TeleopRouteSelector.selectId(listOf(
            candidate(1, "wlan0", 16, 24), candidate(2, "rf0", 0, 32),
        )))
    }

    @Test fun soleLocalNetworkCanUseItsDefaultRoute() {
        assertEquals(2L, TeleopRouteSelector.selectId(listOf(candidate(2, "rf0", 0))))
    }

    @Test fun competingDefaultRoutesAreRejected() {
        rejects(candidate(1, "wlan0", 0), candidate(2, "eth0", 0))
    }

    @Test fun equalBestRoutesDoNotFallBackToThirdNetwork() {
        rejects(candidate(1, "wlan0", 24), candidate(2, "eth0", 24), candidate(3, "usb0", 0))
    }

    @Test fun duplicateSameNetworkDoesNotCreateAmbiguity() {
        assertEquals(2L, TeleopRouteSelector.selectId(listOf(
            candidate(1, "wlan0", 0), candidate(2, "eth0", 24, 24), candidate(2, "eth0", 0, 24),
        )))
    }

    @Test fun sameInterfaceWithDifferentNetworkHandlesIsStillAmbiguous() {
        rejects(candidate(1, "eth0", 24), candidate(2, "eth0", 24))
    }

    @Test fun incompleteNetworkWithoutMatchingRoutesDoesNotPreventSelection() {
        assertEquals(2L, TeleopRouteSelector.selectId(listOf(
            candidate(1, "wlan0"), candidate(2, "eth0", 24),
        )))
    }

    @Test fun noMatchingRouteIsRejected() {
        rejects(candidate(1, "wlan0"), candidate(2, "eth0"))
    }

    @Test fun noNetworksIsRejected() {
        rejects()
    }

    @Test fun conflictingSnapshotsForSameNetworkAreRejected() {
        rejects(candidate(1, "wlan0", 24), candidate(1, "eth0", 24))
    }

    @Test fun invalidIpv4PrefixIsRejected() {
        rejects(candidate(1, "eth0", 33))
    }

    @Test fun unreachableSubnetMustNotFallBackToAnyDefaultRoute() {
        rejects(
            TeleopRouteSelector.Candidate(1, "rf0", listOf(
                TeleopRouteSelector.Match(0), TeleopRouteSelector.Match(24, unicast = false),
            )),
            candidate(2, "wlan0", 0),
        )
    }

    @Test fun unreachableBroadRouteDoesNotOverrideMoreSpecificUsableRoute() {
        assertEquals(1L, TeleopRouteSelector.selectId(listOf(
            TeleopRouteSelector.Candidate(1, "rf0", listOf(
                TeleopRouteSelector.Match(16, unicast = false), TeleopRouteSelector.Match(24),
            )),
        )))
    }

    @Test fun contradictoryRoutesAtSameBestPrefixAreRejected() {
        rejects(TeleopRouteSelector.Candidate(1, "rf0", listOf(
            TeleopRouteSelector.Match(24), TeleopRouteSelector.Match(24, unicast = false),
        )))
    }
}
