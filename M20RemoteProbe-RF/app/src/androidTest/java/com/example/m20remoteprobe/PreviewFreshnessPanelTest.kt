package com.example.m20remoteprobe

import android.graphics.Bitmap
import android.graphics.Color
import android.graphics.drawable.BitmapDrawable
import android.os.SystemClock
import android.view.ContextThemeWrapper
import android.view.View
import android.widget.ImageView
import android.widget.TextView
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith

/** Standalone view and local bitmaps only: no MainActivity, network or robot connection. */
@RunWith(AndroidJUnit4::class)
class PreviewFreshnessPanelTest {
    private val instrumentation get() = InstrumentationRegistry.getInstrumentation()

    private fun withPanel(check: (CameraHomePanel, Bitmap, Bitmap) -> Unit) {
        instrumentation.runOnMainSync {
            val context = ContextThemeWrapper(instrumentation.targetContext, R.style.Theme_M20RemoteProbe)
            val panel = CameraHomePanel(context)
            val head = Bitmap.createBitmap(4, 4, Bitmap.Config.ARGB_8888).apply { eraseColor(Color.RED) }
            val wrist = Bitmap.createBitmap(4, 4, Bitmap.Config.ARGB_8888).apply { eraseColor(Color.GREEN) }
            try {
                panel.measure(View.MeasureSpec.makeMeasureSpec(1920, View.MeasureSpec.EXACTLY),
                    View.MeasureSpec.makeMeasureSpec(1200, View.MeasureSpec.EXACTLY))
                panel.layout(0, 0, 1920, 1200)
                check(panel, head, wrist)
            } finally {
                panel.setPreviewEnabled(false)
                head.recycle()
                wrist.recycle()
            }
        }
    }

    private fun tile(panel: CameraHomePanel, stream: String): View =
        requireNotNull(panel.findViewWithTag<View>("camera-tile-$stream"))

    private fun image(panel: CameraHomePanel, stream: String): ImageView =
        requireNotNull(tile(panel, stream).findViewWithTag<ImageView>("preview-image"))

    private fun placeholder(panel: CameraHomePanel, stream: String): TextView =
        requireNotNull(tile(panel, stream).findViewWithTag<TextView>("preview-placeholder"))

    private fun assertFresh(panel: CameraHomePanel, stream: String, expected: Bitmap) {
        assertEquals("$stream should remain visible", View.VISIBLE, tile(panel, stream).visibility)
        assertEquals("$stream should not flash its waiting label", View.GONE, placeholder(panel, stream).visibility)
        val current = image(panel, stream)
        assertEquals("$stream should not be dimmed", 1f, current.alpha, 0f)
        assertTrue("$stream should display a bitmap", current.drawable is BitmapDrawable)
        assertSame("Swapping roles must preserve each stream's own image",
            expected, (current.drawable as BitmapDrawable).bitmap)
    }

    private fun assertWaiting(panel: CameraHomePanel, stream: String) {
        assertEquals("$stream outage should display the waiting label",
            View.VISIBLE, placeholder(panel, stream).visibility)
        assertTrue(placeholder(panel, stream).text.toString().contains("等待"))
        assertTrue("An expired image must not look current", image(panel, stream).alpha < 1f)
    }

    @Test fun onePointOneSecondGapKeepsEitherCameraInPipWhilePrimaryExpires() {
        withPanel { panel, head, wrist ->
            for (primary in listOf("head", "wrist", "head")) {
                if (panel.primaryStream != primary) {
                    // Only the standalone PiP tile is clicked; no control callbacks are installed.
                    assertTrue(tile(panel, primary).performClick())
                }
                assertEquals(primary, panel.primaryStream)
                panel.showFrame("head", head)
                panel.showFrame("wrist", wrist)
                val deliveredAt = SystemClock.elapsedRealtime()

                // Drive the expiry clock directly, avoiding device-load-sensitive sleeping.
                panel.expireOldFrames(deliveredAt + 1_100L)
                assertWaiting(panel, primary)
                val pip = if (primary == "head") "wrist" else "head"
                assertFresh(panel, pip, if (pip == "head") head else wrist)
            }
        }
    }

    @Test fun realPipOutageShowsWaitingFreshFramesRecoverAndGlobalOffClearsImmediately() {
        withPanel { panel, head, wrist ->
            panel.showFrame("head", head)
            panel.showFrame("wrist", wrist)
            val deliveredAt = SystemClock.elapsedRealtime()
            panel.expireOldFrames(deliveredAt + 2_600L)
            assertWaiting(panel, "head")
            assertWaiting(panel, "wrist")

            panel.showFrame("head", head)
            panel.showFrame("wrist", wrist)
            panel.expireOldFrames(SystemClock.elapsedRealtime())
            assertFresh(panel, "head", head)
            assertFresh(panel, "wrist", wrist)

            panel.setPreviewEnabled(false)
            for (stream in listOf("head", "wrist")) {
                assertNull("Closing preview must clear $stream immediately", image(panel, stream).drawable)
                assertEquals(View.VISIBLE, placeholder(panel, stream).visibility)
                assertTrue(placeholder(panel, stream).text.toString().contains("画面已关闭"))
            }
            // A queued frame/unavailable callback cannot repaint a disabled panel.
            panel.showFrame("head", head)
            panel.showFrame("wrist", wrist)
            panel.showUnavailable("wrist")
            panel.expireOldFrames(SystemClock.elapsedRealtime() + 10_000L)
            assertNull(image(panel, "head").drawable)
            assertNull(image(panel, "wrist").drawable)

            panel.setPreviewEnabled(true)
            assertNull("Reopening must wait for a new head frame", image(panel, "head").drawable)
            assertNull("Reopening must wait for a new wrist frame", image(panel, "wrist").drawable)
            panel.showFrame("head", head)
            panel.showFrame("wrist", wrist)
            assertFresh(panel, "head", head)
            assertFresh(panel, "wrist", wrist)
        }
    }
}
