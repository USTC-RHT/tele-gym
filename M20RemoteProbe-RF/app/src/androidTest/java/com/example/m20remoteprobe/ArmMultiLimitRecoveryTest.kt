package com.example.m20remoteprobe

import android.view.ContextThemeWrapper
import android.view.View
import android.widget.TextView
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith

/** Synthetic server JSON and standalone Views only; no robot, SDK or Activity. */
@RunWith(AndroidJUnit4::class)
class ArmMultiLimitRecoveryTest {
    private fun wire(): JSONObject {
        val current=listOf(-178.2,121.2,-178.2,178.2,-121.2,178.2)
        val target=listOf(-177.0,120.0,-177.0,177.0,-120.0,177.0)
        val rows=JSONArray()
        for(i in 0..5) rows.put(JSONObject().put("index",i).put("joint","J${i+1}")
            .put("current_deg",current[i]).put("limit_deg",current[i]+if(current[i]<0) .2 else -.2)
            .put("excess_deg",.2).put("direction",if(current[i]<0) 1 else -1).put("target_deg",target[i]))
        return JSONObject().put("available",true).put("can_start",true).put("active",false)
            .put("phase","IDLE").put("reason","全部超限关节").put("current_deg",JSONArray(current))
            .put("target_deg",JSONArray(target)).put("joint_index",0).put("excess_deg",.2)
            .put("joint_indices",JSONArray((0..5).toList())).put("violations",rows).put("requires_recenter",false)
    }
    private fun parse(value: JSONObject) = ArmLimitRecoveryStatusJson.parse(JSONObject().put("limit_recovery",value))

    @Test fun fullJointArrayIsParsedAndMalformedArraysCannotAuthorizePartialRecovery() {
        val value=wire()
        val state=parse(value)
        assertEquals((0..5).toList(),state.jointIndices)
        assertTrue(state.permits("ARM",null,false,true))
        assertTrue(state.jointNoticeText.contains("J6"))
        value.put("joint_indices","0,1,2,3,4,5")
        assertFalse(parse(value).permits("ARM",null,false,true))
        value.put("joint_indices",JSONArray((0..5).toList())).put("violations",JSONArray().put("malformed"))
        assertFalse(parse(value).permits("ARM",null,false,true))
    }

    @Test fun allSixRowsAreVisibleWithoutEllipsisAtG20SizeAndDisappearOutsideArmMode() {
        val instrumentation=InstrumentationRegistry.getInstrumentation()
        instrumentation.runOnMainSync {
            val panel=CameraHomePanel(ContextThemeWrapper(instrumentation.targetContext,R.style.Theme_M20RemoteProbe))
            panel.updateControl("ARM",true,false,false,"")
            panel.updateArmLimitRecovery(parse(wire()))
            panel.measure(View.MeasureSpec.makeMeasureSpec(1920,View.MeasureSpec.EXACTLY),
                View.MeasureSpec.makeMeasureSpec(1200,View.MeasureSpec.EXACTLY))
            panel.layout(0,0,1920,1200)
            val details=panel.findViewWithTag<TextView>("arm-limit-recovery-details")
            assertEquals(View.VISIBLE,details.visibility)
            assertEquals("超限恢复",panel.armLimitRecovery.text.toString())
            assertEquals(7,details.lineCount)
            for(line in 0 until details.lineCount) assertEquals(0,details.layout.getEllipsisCount(line))
            assertTrue(details.text.toString().endsWith("超限 0.20°"))
            assertTrue(details.layout.getLineBottom(details.lineCount-1)<=details.height-details.totalPaddingBottom)
            assertTrue(details.top>=0);assertTrue(details.bottom<=1200)
            panel.updateControl("DOG",true,false,true,"")
            assertEquals(View.GONE,details.visibility)
            panel.updateControl("ARM",true,false,false,"")
            panel.updateArmLimitRecovery(ArmLimitRecoveryUiState())
            assertEquals(View.GONE,details.visibility)
        }
    }

    @Test fun oneButtonClickCreatesOneRequestForEveryJointAndFeedbackCannotRepeatIt() {
        val instrumentation=InstrumentationRegistry.getInstrumentation()
        instrumentation.runOnMainSync {
            val panel=CameraHomePanel(ContextThemeWrapper(instrumentation.targetContext,R.style.Theme_M20RemoteProbe))
            panel.updateControl("ARM",true,false,false,"")
            val value=wire();val state=parse(value)
            panel.updateArmLimitRecovery(state)
            panel.armLimitRecovery.isEnabled=state.permits("ARM",null,false,true)
            var clicks=0
            panel.armLimitRecovery.setOnClickListener { clicks++ }
            panel.armLimitRecovery.performClick()
            value.put("active",true).put("can_start",false).put("phase","MOVING").put("progress",.5)
            panel.updateArmLimitRecovery(parse(value))
            panel.updateArmLimitRecovery(parse(value))
            assertEquals(1,clicks)
            assertFalse(panel.armLimitRecovery.isEnabled)
            val request=PostureRequestJson.encode(ArmLimitRecoveryUiState.ACTION,1,"ARM",2,null)
            assertEquals(setOf("id","action","mode","mode_epoch"),request.keys().asSequence().toSet())
        }
    }
}
