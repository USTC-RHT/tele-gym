package com.example.m20remoteprobe

import org.junit.Assert.*
import org.junit.Test

class PreviewScheduleTest {
    @Test fun mainAndPipHaveSeparateCapsAndHiddenPipIsNotFetched() {
        val schedule=PreviewSchedule()
        val seen=mutableListOf<String>()
        for(now in 0L until 1000L step 25L) schedule.next(now,PreviewDemand())?.let { seen+=it }
        assertEquals(8,seen.count { it=="head" });assertEquals(2,seen.count { it=="wrist" })
        for(now in 1000L until 2000L step 25L) assertNotEquals("wrist",schedule.next(now,PreviewDemand(pipVisible=false)))
        assertEquals("wrist",schedule.next(2000,PreviewDemand("wrist",false)))
    }
    @Test fun eightFpsIsACapAndDelayedRequestsNeverCatchUpInBursts() {
        val schedule=PreviewSchedule()
        val demand=PreviewDemand("head",false)
        assertEquals("head",schedule.next(0,demand))
        assertNull(schedule.next(124,demand))
        assertEquals("head",schedule.next(125,demand))
        assertEquals("head",schedule.next(1000,demand))
        assertNull(schedule.next(1001,demand))
        assertNull(schedule.next(1124,demand))
        assertEquals("head",schedule.next(1125,demand))
    }
    @Test fun pressureStillCapsMainAtTwoAndPipAtOneFramePerSecond() {
        val schedule=PreviewSchedule()
        val seen=mutableListOf<String>()
        for(now in 0L until 1000L step 25L) schedule.next(now,PreviewDemand(pressure=1))?.let { seen+=it }
        assertEquals(2,seen.count { it=="head" })
        assertEquals(1,seen.count { it=="wrist" })
    }
    @Test fun pressurePausesOnlyPreviewThenRecoversAtReducedRate() {
        val schedule=PreviewSchedule()
        assertNull(schedule.next(0,PreviewDemand(pressure=2)))
        assertNull(schedule.next(100,PreviewDemand()))
        assertEquals("head",schedule.next(250,PreviewDemand()))
        assertEquals("wrist",schedule.next(275,PreviewDemand()))
        assertNull(schedule.next(500,PreviewDemand()))
        assertEquals("head",schedule.next(750,PreviewDemand()))
    }
    @Test fun slowDownloadsAndFailuresBackOffButDoNotOutliveDemandLease() {
        val schedule=PreviewSchedule()
        assertEquals("head",schedule.next(0,PreviewDemand(pipVisible=false)))
        schedule.completed("head",200,200,true)
        assertEquals("head",schedule.next(250,PreviewDemand(pipVisible=false)))
        assertNull(schedule.next(500,PreviewDemand(pipVisible=false)))
        var now=750L
        repeat(6) {
            assertEquals("head",schedule.next(now,PreviewDemand(pipVisible=false)))
            schedule.completed("head",now,1,false)
            assertNull(schedule.next(now+200,PreviewDemand(pipVisible=false)))
            val retry=(1L..60L).map { now+it*25 }.first { schedule.next(it,PreviewDemand(pipVisible=false))!=null }
            assertTrue(retry-now<=1500)
            // The successful selection above reserves the request; fail it before checking the next retry.
            schedule.completed("head",retry,1,false)
            now=retry+1500
        }
    }
    @Test fun healthIsReadOnlyAndNeverClaimsSdkOrLinkLatencyIsFresh() {
        assertEquals(0,PreviewPressure.level(false,null,null,null))
        assertEquals(0,PreviewPressure.level(true,40,50,100.0))
        assertEquals(1,PreviewPressure.level(true,40,50,180.0))
        assertEquals(2,PreviewPressure.level(true,300,30,100.0))
        assertEquals(2,PreviewPressure.level(true,40,170,100.0))
    }
}
