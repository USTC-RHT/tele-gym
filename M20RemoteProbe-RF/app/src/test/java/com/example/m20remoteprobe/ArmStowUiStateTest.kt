package com.example.m20remoteprobe

import org.junit.Assert.*
import org.junit.Test

class ArmStowUiStateTest {
    private val target=listOf(1.0,22.0,-33.0,44.0,-55.0,6.0)
    private fun state(available: Any?=true, active: Any?=false, phase: Any?="IDLE",
                      progress: Any?=0.0, values: List<Any?>?=target): ArmStowUiState =
        ArmStowUiState.fromRaw(available,active,phase,"服务端原因",progress,values)

    @Test fun missingOrMalformedCapabilitiesCannotEnableStow() {
        assertFalse(ArmStowUiState().permits("ARM",null,false,true))
        assertFalse(state(available="true").available)
        assertFalse(state(active=null).available)
        assertFalse(state(phase="NEW_UNKNOWN_PHASE").available)
        for(values in listOf(null,emptyList(),listOf(1,2,3,4,5),listOf(1,2,3,4,5,"6"),listOf(1,2,3,4,5,Double.NaN))) {
            assertFalse(state(values=values).available)
        }
    }

    @Test fun stowRequiresArmModeServerPermissionAndNoOtherHandoff() {
        val idle=state()
        assertTrue(idle.permits("ARM",null,false,true))
        assertFalse(idle.permits("DOG",null,false,true))
        assertFalse(idle.permits(null,null,false,true))
        assertFalse(idle.permits("ARM","DOG",false,true))
        assertFalse(idle.permits("ARM",null,true,true))
        assertFalse(idle.permits("ARM",null,false,false))
        assertFalse(state(active=true,phase="MOVING").permits("ARM",null,false,true))
    }

    @Test fun targetAndProgressComeFromFeedbackAndInvalidProgressIsNeverInvented() {
        val moving=state(active=true,phase="MOVING",progress=.42)
        assertEquals(target,moving.targetDeg)
        assertEquals(.42,moving.progress!!,0.0)
        assertTrue(moving.text.contains("42%"))
        assertTrue(moving.text.contains("服务端原因"))
        for(value in listOf(null,"0.5",Double.NaN,Double.POSITIVE_INFINITY,-.1,1.1)) {
            assertNull(state(progress=value).progress)
        }
    }

    @Test fun reportedActiveStillBlocksActionsEvenIfOtherFieldsAreMalformed() {
        val unknown=state(active=true,phase=null,values=null)
        assertTrue(unknown.active)
        assertFalse(unknown.available)
        assertFalse(unknown.permits("ARM",null,false,true))
        assertTrue(unknown.text.startsWith("收纳中"))
    }

    @Test fun acceptanceIsNotCompletionAndTerminalStateNeverTriggersAnotherRequest() {
        val action=ArmStowUiState.ACTION
        assertTrue(TouchModePolicy.finishesRequest(41,41,action,"STABLE"))
        assertTrue(state(active=true,phase="PLANNING").active)
        assertFalse(state(active=true,phase="PLANNING").text.contains("完成"))
        for(phase in listOf("COMPLETED","CANCELLED","FAILED")) {
            val ended=state(phase=phase,progress=if(phase=="COMPLETED") 1.0 else .3)
            assertFalse(ended.active)
            assertFalse(ended.permits("ARM",null,false,false))
        }
        assertTrue(TouchModePolicy.requiresNeutral(action))
        assertTrue(TouchModePolicy.validRequestPayload(action,null))
        assertFalse(TouchModePolicy.validRequestPayload(action,true))
        assertFalse(TouchModePolicy.sameContext(action,"ARM",5,"ARM",6))
        assertFalse(TouchModePolicy.sameContext(action,"ARM",5,"DOG",5))
        assertTrue(TouchModePolicy.sameContext("teleop-stop","ARM",5,"DOG",6))
    }
}
