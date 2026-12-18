package com.example.m20remoteprobe

import org.junit.Assert.*
import org.junit.Test

class ArmLimitRecoveryUiStateTest {
    private val current = listOf(0.0,1.0,-178.20,3.0,4.0,5.0)
    private val target = listOf(0.0,1.0,-177.40,3.0,4.0,5.0)
    private fun state(available: Any?=true, canStart: Any?=true, active: Any?=false,
                      phase: Any?="IDLE", index: Any?=2, now: List<Any?>?=current,
                      goal: List<Any?>?=target, excess: Any?=.8, progress: Any?=null,
                      recenter: Any?=false) = ArmLimitRecoveryUiState.fromRaw(
        available,canStart,active,phase,"J3小幅超限，等待恢复",now,goal,index,excess,progress,recenter)

    @Test fun missingAndMalformedCapabilityCannotAuthorizeARecovery() {
        assertFalse(ArmLimitRecoveryUiState().permits("ARM",null,false,true))
        for (bad in listOf(state(available="true"),state(canStart="true"),state(active=null),
            state(recenter=null),state(phase="UNKNOWN"),state(index=-1),state(index=6),
            state(index=2.0),state(index="2"),state(excess=Double.NaN),state(excess=-.1),
            state(now=null),state(goal=listOf(1,2,3,4,5)),state(goal=listOf(1,2,3,4,5,"6")),
            state(goal=listOf(1,2,3,4,5,Double.POSITIVE_INFINITY)))) {
            assertFalse(bad.permits("ARM",null,false,true))
        }
        val malformedActive=state(active=true,phase="UNKNOWN",goal=null)
        assertTrue(malformedActive.blocksArmActions)
        assertFalse(malformedActive.available)
    }

    @Test fun selectedArmMayRecoverWithoutContinuousControlButStillNeedsExplicitPermission() {
        // No ACTIVE/controlEnabled input: ARM READY must remain able to recover.
        val ready=state()
        assertTrue(ready.permits("ARM",null,false,true))
        assertFalse(ready.permits("DOG",null,false,true))
        assertFalse(ready.permits(null,null,false,true))
        assertFalse(ready.permits("ARM","DOG",false,true))
        assertFalse(ready.permits("ARM",null,true,true))
        assertFalse(ready.permits("ARM",null,false,false))
        assertFalse(state(canStart=false).permits("ARM",null,false,true))
        assertFalse(state(active=true,phase="MOVING").permits("ARM",null,false,true))
    }

    @Test fun feedbackUsesZeroBasedJointIndexAndNeverInventsAnglesOrProgress() {
        val moving=state(active=true,phase="MOVING",progress=.42)
        assertEquals(current,moving.currentDeg);assertEquals(target,moving.targetDeg)
        assertEquals("超限恢复",moving.buttonText)
        assertTrue(moving.jointNoticeText.contains("恢复中 42%"))
        assertTrue(moving.jointNoticeText.contains("J3  当前 -178.20°"))
        assertTrue(moving.text.contains("目标 -177.40°"))
        assertTrue(moving.text.contains("超限 0.80°"))
        assertTrue(moving.text.contains("等待恢复"))
        for (value in listOf(null,"0.4",Double.NaN,-.1,1.1)) assertNull(state(progress=value).progress)
        assertFalse(state(index=null,now=null).buttonText.contains("J0"))
    }

    @Test fun acceptedRequestIsNotCompletionAndRecenterRemainsServerOwned() {
        val action=ArmLimitRecoveryUiState.ACTION
        assertTrue(TouchModePolicy.finishesRequest(42,42,action,"STABLE"))
        assertFalse(TouchModePolicy.finishesRequest(42,41,action,"STABLE"))
        assertTrue(state(active=true,phase="WAITING_STOP").blocksArmActions)
        val completed=state(canStart=false,phase="COMPLETED",recenter=true)
        assertTrue(completed.text.contains("摇杆回中"))
        assertTrue(completed.blocksArmActions)
        assertFalse(completed.permits("ARM",null,false,true))
        assertFalse(state(canStart=false,phase="COMPLETED").blocksArmActions)
        for (phase in listOf("COMPLETED","CANCELLED","FAILED"))
            assertFalse(state(canStart=false,phase=phase).permits("ARM",null,false,false))
    }

    @Test fun recoveryReusesOneShotNeutralAndContextRulesWhileStopKeepsPriority() {
        val action=ArmLimitRecoveryUiState.ACTION
        assertTrue(TouchModePolicy.requiresNeutral(action))
        assertTrue(TouchModePolicy.validRequestPayload(action,null))
        assertFalse(TouchModePolicy.validRequestPayload(action,true))
        assertFalse(TouchModePolicy.sameContext(action,"ARM",5,"ARM",6))
        assertFalse(TouchModePolicy.sameContext(action,"ARM",5,"DOG",5))
        assertTrue(TouchModePolicy.sameContext("teleop-stop","ARM",5,"DOG",6))
    }

    @Test fun oldArmRecenterDoesNotDisableNewDogActionsButActiveStopCleanupDoes() {
        for (phase in listOf("COMPLETED","CANCELLED","FAILED")) {
            val oldHandoff=state(canStart=false,phase=phase,recenter=true)
            assertTrue(oldHandoff.blocksArmActions)
            assertTrue(oldHandoff.blocksRequestsIn("ARM"))
            assertFalse(oldHandoff.blocksRequestsIn("DOG"))
            val stopping=oldHandoff.copy(active=true)
            assertTrue(stopping.blocksRequestsIn("ARM"))
            assertTrue(stopping.blocksRequestsIn("DOG"))
        }
    }
}
