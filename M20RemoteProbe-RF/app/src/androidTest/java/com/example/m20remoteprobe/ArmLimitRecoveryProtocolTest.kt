package com.example.m20remoteprobe

import androidx.test.ext.junit.runners.AndroidJUnit4
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith

/** JSON only: never starts an Activity, SDK connection or robot request. */
@RunWith(AndroidJUnit4::class)
class ArmLimitRecoveryProtocolTest {
    @Test fun serverCapabilityIsOptionalAndRequiresExplicitTypedPermission() {
        val current=listOf(0.0,1.0,-178.20,3.0,4.0,5.0)
        val target=listOf(0.0,1.0,-177.40,3.0,4.0,5.0)
        val value=JSONObject().put("available",true).put("can_start",true).put("active",false)
            .put("phase","IDLE").put("reason","J3小幅超限").put("joint_index",2)
            .put("excess_deg",.8).put("current_deg",JSONArray(current)).put("target_deg",JSONArray(target))
            .put("progress",JSONObject.NULL).put("requires_recenter",false)
        val dual=JSONObject().put("limit_recovery",value)
        val state=ArmLimitRecoveryStatusJson.parse(dual)
        assertTrue(state.permits("ARM",null,false,true))
        assertEquals(current,state.currentDeg);assertEquals(target,state.targetDeg)
        assertEquals(2,state.jointIndex);assertNull(state.progress)
        assertFalse(ArmLimitRecoveryStatusJson.parse(null).available)
        assertFalse(ArmLimitRecoveryStatusJson.parse(JSONObject()).available)
        value.put("can_start","true")
        assertFalse(ArmLimitRecoveryStatusJson.parse(dual).permits("ARM",null,false,true))
    }

    @Test fun recoveryRequestContainsIdentityAndContextButNoClientChosenTarget() {
        val wire=PostureRequestJson.encode(ArmLimitRecoveryUiState.ACTION,52,"ARM",9,null)
        assertEquals(setOf("id","action","mode","mode_epoch"),wire.keys().asSequence().toSet())
        assertEquals("arm-limit-recover",wire.getString("action"))
        assertEquals(52L,wire.getLong("id"));assertEquals(9L,wire.getLong("mode_epoch"))
        assertEquals("ARM",wire.getString("mode"))
        assertFalse(wire.has("target_deg"));assertFalse(wire.has("speed"));assertFalse(wire.has("enabled"))
        try { PostureRequestJson.encode(ArmLimitRecoveryUiState.ACTION,53,"ARM",9,true);fail("Unexpected payload") }
        catch(expected: IllegalArgumentException) { }
    }
}
