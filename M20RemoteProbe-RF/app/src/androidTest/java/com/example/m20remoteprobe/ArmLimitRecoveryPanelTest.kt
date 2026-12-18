package com.example.m20remoteprobe

import android.view.ContextThemeWrapper
import android.view.View
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith

/** Standalone Views and server-like values only; no Activity, networking or SDK. */
@RunWith(AndroidJUnit4::class)
class ArmLimitRecoveryPanelTest {
    private fun state(active: Boolean=false, phase: String="IDLE", recenter: Boolean=false) =
        ArmLimitRecoveryUiState.fromRaw(true,!active&&!recenter,active,phase,"J3小幅超限",
            listOf(0,0,-178.2,0,0,0),listOf(0,0,-177.4,0,0,0),2,.8,if(active) .25 else null,recenter)

    @Test fun armReadyShowsRecoveryAndActiveFeedbackPreservesStopAndRecording() {
        val instrumentation=InstrumentationRegistry.getInstrumentation()
        instrumentation.runOnMainSync {
            val context=ContextThemeWrapper(instrumentation.targetContext,R.style.Theme_M20RemoteProbe)
            val panel=CameraHomePanel(context)
            val actions=panel.armLimitRecovery.parent as View
            panel.updateControl("DOG",true,false,true,"")
            assertEquals(View.GONE,actions.visibility)
            // READY: ARM selected, continuous control remains disabled.
            panel.updateControl("ARM",true,false,false,"J3小幅超限")
            assertEquals(View.VISIBLE,actions.visibility)
            assertFalse(panel.armLimitRecovery.isEnabled)
            panel.updateArmLimitRecovery(state())
            panel.armLimitRecovery.isEnabled=state().permits("ARM",null,false,true)
            assertTrue(panel.armLimitRecovery.isEnabled)
            var clicks=0
            panel.armLimitRecovery.setOnClickListener { clicks++ }
            panel.armLimitRecovery.performClick()
            assertEquals(1,clicks)
            assertFalse("A tap cannot claim server activation",panel.armLimitRecovery.isSelected)
            panel.stop.isEnabled=true;panel.record.isEnabled=true
            panel.updateArmLimitRecovery(state(true,"MOVING"))
            assertEquals("超限恢复",panel.armLimitRecovery.text.toString())
            val details=panel.findViewWithTag<android.widget.TextView>("arm-limit-recovery-details")
            assertTrue(details.text.contains("25%"))
            assertTrue(details.text.contains("J3"))
            assertTrue(panel.armLimitRecovery.isSelected)
            assertFalse(panel.armLimitRecovery.isEnabled)
            assertFalse(panel.armStow.isEnabled);assertFalse(panel.openGripper.isEnabled)
            assertTrue(panel.stop.isEnabled);assertTrue(panel.record.isEnabled)
            assertTrue(panel.previewToggle.isEnabled)
            panel.updateArmLimitRecovery(state(false,"COMPLETED",true))
            assertTrue(details.text.contains("回中"))
            assertFalse(panel.armLimitRecovery.isEnabled)
            assertEquals("Feedback cannot issue another request",1,clicks)
            panel.updateArmLimitRecovery(ArmLimitRecoveryUiState())
            assertEquals(1,clicks)
        }
    }

    @Test fun fiveArmActionsFitAboveFooterAtG20Resolution() {
        val instrumentation=InstrumentationRegistry.getInstrumentation()
        instrumentation.runOnMainSync {
            val panel=CameraHomePanel(ContextThemeWrapper(instrumentation.targetContext,R.style.Theme_M20RemoteProbe))
            panel.updateControl("ARM",true,false,false,"")
            panel.measure(View.MeasureSpec.makeMeasureSpec(1920,View.MeasureSpec.EXACTLY),
                View.MeasureSpec.makeMeasureSpec(1200,View.MeasureSpec.EXACTLY))
            panel.layout(0,0,1920,1200)
            val button=panel.armLimitRecovery
            assertTrue(button.height>0)
            val buttonBounds=android.graphics.Rect()
            button.getDrawingRect(buttonBounds)
            panel.offsetDescendantRectToMyCoords(button,buttonBounds)
            val footer=(56*panel.resources.displayMetrics.density).toInt()
            assertTrue("Recovery button covers footer",buttonBounds.bottom<=1200-footer)
        }
    }
}
