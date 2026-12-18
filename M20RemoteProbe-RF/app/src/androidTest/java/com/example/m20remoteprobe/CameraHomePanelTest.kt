package com.example.m20remoteprobe

import android.graphics.Bitmap
import android.graphics.Color
import android.graphics.Rect
import android.view.ContextThemeWrapper
import android.view.View
import android.widget.LinearLayout
import android.widget.ImageView
import android.widget.TextView
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import java.io.ByteArrayOutputStream
import java.util.Collections
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger

/** Pure view/fake-frame tests. No activity launch, SDK connection or robot requests. */
@RunWith(AndroidJUnit4::class)
class CameraHomePanelTest {
    private val instrumentation get()=InstrumentationRegistry.getInstrumentation()

    @Test fun pipSwapDoesNotSelectAControlModeOrTreatMainPictureAsAButton() {
        instrumentation.runOnMainSync {
            val context=ContextThemeWrapper(instrumentation.targetContext,R.style.Theme_M20RemoteProbe)
            val panel=CameraHomePanel(context)
            panel.measure(View.MeasureSpec.makeMeasureSpec(1920,View.MeasureSpec.EXACTLY),
                View.MeasureSpec.makeMeasureSpec(1200,View.MeasureSpec.EXACTLY))
            panel.layout(0,0,1920,1200)
            var commands=0
            panel.modeDog.setOnClickListener { commands++ }
            panel.modeArm.setOnClickListener { commands++ }
            panel.findViewWithTag<View>("camera-tile-head").performClick()
            assertEquals("head",panel.primaryStream)
            panel.findViewWithTag<View>("camera-tile-wrist").performClick()
            assertEquals("wrist",panel.primaryStream)
            assertEquals(0,commands)
            val small=panel.findViewWithTag<View>("camera-tile-head")
            small.findViewWithTag<View>("hide-pip").performClick()
            assertFalse(panel.isPipVisible)
            assertEquals(View.GONE,small.visibility)
            assertEquals("wrist",panel.primaryStream)
            assertEquals(0,commands)
            // A stale view reference cannot swap a hidden PiP or issue a command.
            small.performClick()
            assertEquals("wrist",panel.primaryStream)
            panel.showPip.performClick()
            assertTrue(panel.isPipVisible)
            assertEquals(View.VISIBLE,small.visibility)
            assertEquals(0,commands)
            assertFalse(panel.modeDog.isSelected)
            assertFalse(panel.modeArm.isSelected)
            panel.modeArm.performClick()
            assertEquals(1,commands)
            assertFalse("A click alone must not claim server acceptance",panel.modeArm.isSelected)
            panel.updateControl("DOG",true,true,false,"正在切换")
            assertTrue(panel.modeDog.isSelected)
            assertFalse(panel.modeArm.isSelected)
            panel.updateControl("ARM",true,false,true,"")
            assertTrue(panel.modeArm.isSelected)
            assertFalse(panel.modeDog.isSelected)
        }
    }

    private fun png(color:Int):ByteArray {
        val bitmap=Bitmap.createBitmap(4,4,Bitmap.Config.ARGB_8888)
        bitmap.eraseColor(color)
        return ByteArrayOutputStream().use { out ->
            bitmap.compress(Bitmap.CompressFormat.PNG,100,out);bitmap.recycle();out.toByteArray()
        }
    }

    @Test fun globalPreviewSwitchClearsBothImagesAndPreservesPipChoiceWithoutDisablingControls() {
        instrumentation.runOnMainSync {
            val context=ContextThemeWrapper(instrumentation.targetContext,R.style.Theme_M20RemoteProbe)
            val panel=CameraHomePanel(context)
            val head=panel.findViewWithTag<View>("camera-tile-head")
            val wrist=panel.findViewWithTag<View>("camera-tile-wrist")
            val images=listOf(head,wrist).map { it.findViewWithTag<ImageView>("preview-image") }
            val old=Bitmap.createBitmap(4,4,Bitmap.Config.ARGB_8888)
            old.eraseColor(Color.RED)
            panel.showFrame("head",old);panel.showFrame("wrist",old)
            assertTrue(images.all { it.drawable!=null })
            panel.swapViews();panel.setPipVisible(false)
            var controlClicks=0;var recordClicks=0
            panel.modeArm.setOnClickListener { controlClicks++ }
            panel.record.setOnClickListener { recordClicks++ }
            panel.previewToggle.setOnClickListener { panel.setPreviewEnabled(!panel.previewEnabled) }
            panel.previewToggle.performClick()
            assertFalse(panel.previewEnabled)
            assertEquals("wrist",panel.primaryStream)
            assertFalse(panel.isPipVisible)
            assertEquals(View.GONE,head.visibility)
            assertEquals(View.GONE,panel.showPip.visibility)
            assertTrue(images.all { it.drawable==null })
            // An already queued delivery or unavailable callback cannot repaint a disabled view.
            panel.showFrame("head",old);panel.showFrame("wrist",old)
            panel.showUnavailable("wrist");panel.expireOldFrames();panel.clearFrames()
            assertTrue(images.all { it.drawable==null })
            val placeholder=wrist.findViewWithTag<TextView>("preview-placeholder")
            assertTrue(placeholder.text.toString().contains("画面已关闭"))
            assertEquals(0,controlClicks);assertEquals(0,recordClicks)
            assertTrue(panel.modeArm.isEnabled);assertTrue(panel.record.isEnabled)
            panel.modeArm.performClick();panel.record.performClick()
            assertEquals(1,controlClicks);assertEquals(1,recordClicks)
            panel.updateBattery(BatteryUiState(71,72))
            val batteries=panel.findViewWithTag<LinearLayout>("battery-bar")
            assertEquals("左电池 71%",batteries.getChildAt(0).contentDescription.toString())
            panel.previewToggle.performClick()
            assertTrue(panel.previewEnabled)
            assertEquals("wrist",panel.primaryStream)
            assertFalse(panel.isPipVisible)
            assertEquals(View.VISIBLE,panel.showPip.visibility)
            assertTrue("Reopening must wait for new frames",images.all { it.drawable==null })
            assertTrue(placeholder.text.toString().contains("新画面"))
            panel.showPip.performClick()
            assertEquals(View.VISIBLE,head.visibility)
            panel.showFrame("wrist",old)
            assertNotNull(images[1].drawable)
            panel.setPreviewEnabled(false)
            assertTrue("Remember visible PiP across global off/on",panel.isPipVisible)
            panel.setPreviewEnabled(true)
            assertEquals(View.VISIBLE,head.visibility)
            assertTrue(images.all { it.drawable==null })
            old.recycle()
        }
    }

    @Test fun orientationButtonReflectsFeedbackAndIsOnlyShownForArm() {
        instrumentation.runOnMainSync {
            val context=ContextThemeWrapper(instrumentation.targetContext,R.style.Theme_M20RemoteProbe)
            val panel=CameraHomePanel(context)
            val armActions=panel.armOrientation.parent as View
            assertEquals(View.GONE,armActions.visibility)
            assertFalse(panel.armOrientation.isEnabled)
            panel.updateControl("ARM",true,false,true,"")
            assertEquals(View.VISIBLE,armActions.visibility)
            panel.updateArmOrientation(false)
            panel.armOrientation.isEnabled=true
            var commands=0
            panel.armOrientation.setOnClickListener { commands++ }
            panel.armOrientation.performClick()
            assertEquals(1,commands)
            assertFalse("Clicking must not claim server acceptance",panel.armOrientation.isSelected)
            panel.updateArmOrientation(true)
            assertTrue(panel.armOrientation.isSelected)
            panel.armOrientation.performClick()
            assertTrue("Closing also waits for feedback",panel.armOrientation.isSelected)
            panel.updateArmOrientation(false,true)
            assertFalse(panel.armOrientation.isSelected)
            assertEquals("平移 · 待回中",panel.armOrientation.text.toString())
            panel.updateArmOrientation(null)
            assertFalse(panel.armOrientation.isSelected)
            assertEquals("姿态 · 未确认",panel.armOrientation.text.toString())
            panel.updateControl("DOG",true,false,true,"")
            assertEquals(View.GONE,armActions.visibility)
        }
    }

    @Test fun stowIsArmOnlyReflectsServerStateAndKeepsStopAvailable() {
        instrumentation.runOnMainSync {
            val context=ContextThemeWrapper(instrumentation.targetContext,R.style.Theme_M20RemoteProbe)
            val panel=CameraHomePanel(context)
            val actions=panel.armStow.parent as View
            assertEquals(View.GONE,actions.visibility)
            assertFalse(panel.armStow.isEnabled)
            panel.updateControl("ARM",true,false,true,"")
            assertEquals(View.VISIBLE,actions.visibility)
            panel.updateArmStow(ArmStowUiState(available=true,phase="IDLE"))
            panel.armStow.isEnabled=true
            var commands=0;var stops=0
            panel.armStow.setOnClickListener { commands++ }
            panel.stop.setOnClickListener { stops++ }
            assertTrue(panel.armStow.performClick())
            assertEquals(1,commands)
            assertEquals("收纳",panel.armStow.text.toString())
            assertFalse("A tap must not claim execution has started",panel.armStow.isSelected)
            panel.updateArmStow(ArmStowUiState(available=true,active=true,phase="MOVING",reason="沿规划轨迹执行",progress=.3))
            assertEquals("收纳中",panel.armStow.text.toString())
            assertTrue(panel.armStow.isSelected)
            assertTrue(panel.armStow.contentDescription.toString().contains("沿规划轨迹执行"))
            for(button in listOf(panel.armStow,panel.armOrientation,panel.openGripper,panel.closeGripper)) {
                assertFalse("Concurrent ARM action remained enabled",button.isEnabled)
            }
            assertTrue(panel.stop.isEnabled);panel.stop.performClick();assertEquals(1,stops)
            assertTrue(panel.record.isEnabled);assertTrue(panel.previewToggle.isEnabled)
            for((width,height) in listOf(1920 to 1200,1280 to 720,1920 to 600)) {
                panel.measure(View.MeasureSpec.makeMeasureSpec(width,View.MeasureSpec.EXACTLY),
                    View.MeasureSpec.makeMeasureSpec(height,View.MeasureSpec.EXACTLY))
                panel.layout(0,0,width,height)
                val bounds=Rect(0,0,panel.armStow.width,panel.armStow.height)
                panel.offsetDescendantRectToMyCoords(panel.armStow,bounds)
                val battery=panel.findViewWithTag<View>("battery-bar")
                assertTrue("Stow button covers footer: $bounds",bounds.bottom<=battery.top && bounds.height()>0)
                assertTrue("Stow button outside viewport: $bounds",bounds.left>=0 && bounds.right<=width)
            }
            panel.updateArmStow(ArmStowUiState(available=true,phase="CANCELLED",reason="已收到停止"))
            assertEquals("收纳",panel.armStow.text.toString())
            assertFalse(panel.armStow.isSelected)
            assertEquals("Completion/cancellation must not enqueue another command",1,commands)
            panel.updateControl("DOG",true,false,true,"")
            assertEquals(View.GONE,actions.visibility)
        }
    }

    @Test fun batteryValuesClearWithoutInventingZeroAndDoNotCoverThePip() {
        instrumentation.runOnMainSync {
            val context=ContextThemeWrapper(instrumentation.targetContext,R.style.Theme_M20RemoteProbe)
            val panel=CameraHomePanel(context)
            val bar=panel.findViewWithTag<LinearLayout>("battery-bar")
            val pip=panel.findViewWithTag<View>("camera-tile-wrist")
            for((width,height) in listOf(1920 to 1200,1280 to 720,1920 to 600)) {
                // One pass also checks the first frame, before a ViewRoot can request a later repair.
                panel.measure(View.MeasureSpec.makeMeasureSpec(width,View.MeasureSpec.EXACTLY),
                    View.MeasureSpec.makeMeasureSpec(height,View.MeasureSpec.EXACTLY))
                panel.layout(0,0,width,height)
                val batteryBounds=Rect(bar.left,bar.top,bar.right,bar.bottom)
                val pipBounds=Rect(pip.left,pip.top,pip.right,pip.bottom)
                val rail=(panel.connect.parent as View).parent as View
                val railBounds=Rect(0,0,rail.width,rail.height)
                panel.offsetDescendantRectToMyCoords(rail,railBounds)
                assertFalse("${width}x$height: battery=$batteryBounds preview=$pipBounds",
                    Rect.intersects(batteryBounds,pipBounds))
                assertTrue("Preview exceeds its viewport: $pipBounds",pipBounds.left>=0 && pipBounds.top>=0 &&
                    pipBounds.right<=width && pipBounds.bottom<=height)
                assertTrue("Preview overlaps the right tools: $pipBounds / $railBounds",pipBounds.right<=railBounds.left)
                val railGroup=rail as LinearLayout
                assertEquals("All three tools must be present",3,railGroup.childCount)
                for(i in 0 until railGroup.childCount) {
                    val item=railGroup.getChildAt(i) as LinearLayout
                    val caption=item.getChildAt(1)
                    val bounds=Rect(0,0,caption.width,caption.height)
                    panel.offsetDescendantRectToMyCoords(caption,bounds)
                    assertTrue("Tool caption overlaps the battery/footer: $bounds / $batteryBounds",bounds.bottom<=batteryBounds.top)
                    assertTrue("Tool caption outside viewport: $bounds",bounds.left>=0 && bounds.right<=width && bounds.height()>0)
                }
            }
            panel.updateBattery(BatteryUiState(89,0))
            assertEquals("左电池 89%",bar.getChildAt(0).contentDescription.toString())
            assertEquals("右电池 0%",bar.getChildAt(1).contentDescription.toString())
            panel.updateBattery(BatteryUiState())
            assertTrue(bar.getChildAt(0).contentDescription.toString().contains("--"))
            assertTrue(bar.getChildAt(1).contentDescription.toString().contains("--"))
        }
    }

    @Test fun restartingPreviewDiscardsOldInFlightFrameWithoutParallelFetch() {
        val old=png(Color.RED);val fresh=png(Color.GREEN)
        val entered=CountDownLatch(1);val release=CountDownLatch(1);val displayed=CountDownLatch(2)
        val calls=AtomicInteger();val colors=Collections.synchronizedList(mutableListOf<Int>())
        val client=PreviewFrameClient({ _, _ ->
            if(calls.incrementAndGet()==1) {
                entered.countDown();assertTrue(release.await(5,TimeUnit.SECONDS));old
            } else fresh
        },{0L},{_,bitmap -> colors.add(bitmap.getPixel(0,0));displayed.countDown()},{})
        try {
            client.start()
            assertTrue(entered.await(3,TimeUnit.SECONDS))
            client.stop();client.start()
            assertFalse("New preview ran beside an old in-flight GET",displayed.await(150,TimeUnit.MILLISECONDS))
            release.countDown()
            assertTrue(displayed.await(4,TimeUnit.SECONDS))
            client.stop()
            instrumentation.waitForIdleSync()
            assertTrue(colors.isNotEmpty())
            assertTrue("Old-session frames reached the new page",colors.all { it==Color.GREEN })
        } finally { release.countDown();client.close() }
    }

    @Test fun hiddenPipDoesNotDownloadUntilItBecomesTheMainPicture() {
        val frame=png(Color.GREEN)
        val current=java.util.concurrent.atomic.AtomicReference(PreviewDemand("head",false))
        val head=CountDownLatch(1);val wrist=CountDownLatch(1)
        val client=PreviewFrameClient({ stream, _ ->
            if(stream=="head") head.countDown() else wrist.countDown()
            frame
        },{0L},{_,_->},{},{ current.get() })
        try {
            client.start();assertTrue(head.await(2,TimeUnit.SECONDS))
            assertFalse("Hidden PiP consumed a GET",wrist.await(750,TimeUnit.MILLISECONDS))
            current.set(PreviewDemand("wrist",false))
            assertTrue(wrist.await(2,TimeUnit.SECONDS))
        } finally { client.close() }
    }
}
