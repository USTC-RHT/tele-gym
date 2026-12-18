package com.example.m20remoteprobe

import androidx.test.ext.junit.runners.AndroidJUnit4
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith

/** JSON only: no Activity, SDK startup, sockets, or actuator requests. */
@RunWith(AndroidJUnit4::class)
class ArmStowProtocolTest {
    @Test fun optionalStatusParsesOnlyTheServersSavedTarget() {
        val target=listOf(-1.25,2.5,-3.75,4.0,-5.5,6.25)
        val stow=JSONObject().put("available",true).put("active",true).put("phase","MOVING")
            .put("reason","规划执行中").put("progress",.25).put("target_deg",JSONArray(target))
        val state=ArmStowStatusJson.parse(JSONObject().put("stow",stow))
        assertTrue(state.available);assertTrue(state.active)
        assertEquals(target,state.targetDeg)
        assertEquals(.25,state.progress!!,0.0)
        assertEquals("规划执行中",state.reason)
        assertFalse(ArmStowStatusJson.parse(null).available)
        assertFalse(ArmStowStatusJson.parse(JSONObject()).available)
        stow.put("available","true")
        assertFalse(ArmStowStatusJson.parse(JSONObject().put("stow",stow)).available)
    }

    @Test fun stowRequestUsesExistingRequestIdentityAndEpochWithoutSendingTargetAngles() {
        val wire=PostureRequestJson.encode(ArmStowUiState.ACTION,41L,"ARM",7L,null)
        assertEquals(setOf("id","action","mode","mode_epoch"),wire.keys().asSequence().toSet())
        assertEquals(41L,wire.getLong("id"))
        assertEquals("arm-stow",wire.getString("action"))
        assertEquals("ARM",wire.getString("mode"))
        assertEquals(7L,wire.getLong("mode_epoch"))
        assertFalse(wire.has("target_deg"));assertFalse(wire.has("enabled"))
        try { PostureRequestJson.encode(ArmStowUiState.ACTION,42,"ARM",7,true);fail("Unexpected orientation payload") }
        catch(expected: IllegalArgumentException) { }
    }

    @Test fun sharedSerializerPreservesStopNullContextAndExplicitOrientationBoolean() {
        val stop=PostureRequestJson.encode("teleop-stop",42,null,null,null)
        assertTrue(stop.isNull("mode"));assertTrue(stop.isNull("mode_epoch"))
        val orientation=PostureRequestJson.encode(TouchModePolicy.ORIENTATION_ACTION,43,"ARM",8,false)
        assertFalse(orientation.getBoolean("enabled"))
        assertEquals(8L,orientation.getLong("mode_epoch"))
    }
}
