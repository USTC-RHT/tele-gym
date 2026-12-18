package com.example.m20remoteprobe

import android.content.Context
import android.view.View
import android.widget.AutoCompleteTextView
import android.widget.Button
import androidx.test.core.app.ActivityScenario
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import androidx.test.runner.lifecycle.ActivityLifecycleCallback
import androidx.test.runner.lifecycle.ActivityLifecycleMonitorRegistry
import androidx.test.runner.lifecycle.Stage
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import java.io.Closeable
import java.io.IOException
import java.net.SocketTimeoutException
import java.util.UUID
import java.util.concurrent.ConcurrentLinkedQueue
import java.util.concurrent.CountDownLatch
import java.util.concurrent.ScheduledExecutorService
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicReference

/** UI recovery tests use fake recorder responses; no robot connection or motion. */
@RunWith(AndroidJUnit4::class)
class RecordingRecoveryTest {
    private val instrumentation get() = InstrumentationRegistry.getInstrumentation()

    private fun <T> main(block: () -> T): T {
        val result = AtomicReference<T>()
        val failure = AtomicReference<Throwable>()
        instrumentation.runOnMainSync {
            try { result.set(block()) } catch (error: Throwable) { failure.set(error) }
        }
        failure.get()?.let { throw it }
        return result.get()
    }

    private fun field(name: String) = RecordingPanel::class.java.getDeclaredField(name).apply {
        isAccessible = true
    }

    private fun revisionField() = try {
        field("endpointRevision")
    } catch (_: NoSuchFieldException) {
        field("recoveryRevision") // AP mode has the same stale-response guard.
    }

    private fun button(panel: RecordingPanel, name: String) = field(name).get(panel) as Button

    private fun applyStatus(panel: RecordingPanel, value: JSONObject) {
        RecordingPanel::class.java.getDeclaredMethod("status", JSONObject::class.java).apply {
            isAccessible = true
        }.invoke(panel, value)
    }

    private fun poll(panel: RecordingPanel) {
        RecordingPanel::class.java.getDeclaredMethod("poll").apply { isAccessible = true }.invoke(panel)
    }

    private fun post(panel: RecordingPanel, path: String, body: JSONObject) {
        RecordingPanel::class.java.getDeclaredMethod("post", String::class.java, JSONObject::class.java).apply {
            isAccessible = true
        }.invoke(panel, path, body)
    }

    private fun worker(panel: RecordingPanel) = field("worker").get(panel) as ScheduledExecutorService

    private fun awaitUi(message: String, condition: () -> Boolean) {
        val deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(5)
        while (System.nanoTime() < deadline) {
            if (main(condition)) return
            // Bounded polling of a condition, not a fixed timing assumption.
            CountDownLatch(1).await(15, TimeUnit.MILLISECONDS)
        }
        assertTrue(message, main(condition))
    }

    private fun state(ready: Boolean, activeId: String? = null, interruptedId: String? = null): JSONObject {
        val active = activeId?.let {
            JSONObject().put("id", it).put("task", "recovery regression")
                .put("elapsed_s", 1.0).put("finishing", false)
        }
        val last = interruptedId?.let {
            JSONObject().put("id", it).put("result", "incomplete").put("reason", "等待数据 input")
        }
        return JSONObject().put("ready", ready).put("reason", if (ready) "" else "等待数据 input")
            .put("active", active ?: JSONObject.NULL).put("last", last ?: JSONObject.NULL)
            .put("streams", JSONObject()).put("free_gib", 100.0)
    }

    private class FakeBackend(initial: JSONObject) {
        val current = AtomicReference(initial.toString())
        val calls = ConcurrentLinkedQueue<Pair<String, JSONObject?>>()
        @Volatile var handler: ((String, JSONObject?) -> ByteArray)? = null

        fun request(path: String, body: JSONObject?): ByteArray {
            calls.add(path to body?.let { JSONObject(it.toString()) })
            check((path == "/status" && body == null) ||
                (path in setOf("/start", "/finish") && body != null)) {
                "Fake recorder received an unexpected request: $path"
            }
            handler?.let { return it(path, body) }
            check(path == "/status") { "Unexpected request: $path" }
            return current.get().toByteArray(Charsets.UTF_8)
        }

        fun postCalls() = calls.filter { it.second != null }
    }

    private inner class Harness(backend: FakeBackend, recover: () -> String = { "unused" }) : Closeable {
        private val prefsName = "recording_recovery_test_" + UUID.randomUUID()
        private val selected = AtomicReference<RecordingPanel>()
        private val host = AtomicReference<MainActivity>()
        val panel get() = requireNotNull(selected.get())
        val prefs get() = requireNotNull(host.get()).getSharedPreferences(prefsName, Context.MODE_PRIVATE)
        private val lifecycle = ActivityLifecycleCallback { activity, stage ->
            if (activity is MainActivity && stage == Stage.CREATED) {
                // CREATED is after onCreate but before onStart. Replace the normal
                // panel before it can poll a user's persisted watched recording.
                // PreviewFrameClient captured the original panel's readPreview reference
                // in onCreate. Close that client before any foreground GET can begin.
                val previewSlot = MainActivity::class.java.getDeclaredField("previews").apply { isAccessible = true }
                (previewSlot.get(activity) as PreviewFrameClient).close()
                val slot = MainActivity::class.java.getDeclaredField("recorder").apply { isAccessible = true }
                (slot.get(activity) as RecordingPanel).close()
                val replacement = RecordingPanel(activity, activity.findViewById(R.id.showRecorder),
                    recover, backend::request, prefsName)
                // onStart immediately calls foreground(true), which normally schedules
                // a zero-delay /status poll even before ActivityScenario.onActivity.
                // Suppress that timer at the injection boundary; never erase real calls.
                field("period").setLong(replacement, 1L)
                slot.set(activity, replacement)
                selected.set(replacement)
                host.set(activity)
            }
        }
        private lateinit var scenario: ActivityScenario<MainActivity>

        init {
            main { ActivityLifecycleMonitorRegistry.getInstance().addLifecycleCallback(lifecycle) }
            try {
                scenario = ActivityScenario.launch(MainActivity::class.java)
                scenario.onActivity {
                    // AlertDialog dispatches onShow asynchronously. Stay out of
                    // foreground until that callback has completed, otherwise it
                    // can start the timer after we believe it was suppressed.
                    panel.foreground(false)
                    panel.show()
                }
                awaitUi("recording dialog onShow should complete") {
                    field("open").getBoolean(panel)
                }
                instrumentation.waitForIdleSync()
                main {
                    assertFalse(field("foreground").getBoolean(panel))
                    (field("polling").get(panel) as? java.util.concurrent.Future<*>)?.cancel(false)
                    field("polling").set(panel, null)
                    // The dialog is now open. Explicit poll calls alone drive
                    // these tests, with the normal foreground UI checks intact.
                    field("period").setLong(panel, 1L)
                    panel.foreground(true)
                }
                worker(panel).submit {}.get(5, TimeUnit.SECONDS)
                instrumentation.waitForIdleSync()
                main { assertNull(field("polling").get(panel)) }
                assertTrue("fixture must not issue an unsolicited request: ${backend.calls.map { it.first }}", backend.calls.isEmpty())
            } catch (error: Throwable) {
                main { ActivityLifecycleMonitorRegistry.getInstance().removeLifecycleCallback(lifecycle) }
                runCatching { main { selected.get()?.close() } }
                if (::scenario.isInitialized) runCatching { scenario.close() }
                runCatching { main { host.get()?.getSharedPreferences(prefsName, Context.MODE_PRIVATE)?.edit()?.clear()?.commit() } }
                throw error
            }
        }

        override fun close() {
            try {
                main { panel.close() }
                scenario.close()
                main { prefs.edit().clear().commit() }
            } finally {
                main { ActivityLifecycleMonitorRegistry.getInstance().removeLifecycleCallback(lifecycle) }
            }
        }
    }

    @Test fun interruptedInputOffersExplicitRecoveryWithoutStartingAnotherRecording() {
        val old = UUID.randomUUID().toString()
        val backend = FakeBackend(state(false, interruptedId = old))
        val recoveries = AtomicInteger()
        Harness(backend) {
            recoveries.incrementAndGet()
            backend.current.set(state(true, interruptedId = old).toString())
            "连接已恢复"
        }.use { h ->
            main { applyStatus(h.panel, state(true, activeId = old)) }
            main {
                assertFalse(button(h.panel, "start").isEnabled)
                assertEquals(old, field("watched").get(h.panel))
                applyStatus(h.panel, state(false, interruptedId = old))
                assertNull(field("activeId").get(h.panel))
                assertNull(field("watched").get(h.panel))
                assertFalse(button(h.panel, "start").isEnabled)
                assertEquals(View.VISIBLE, button(h.panel, "recover").visibility)
                assertTrue(button(h.panel, "recover").isEnabled)
                assertEquals(0, recoveries.get())
                assertTrue(backend.postCalls().isEmpty())
                assertTrue(button(h.panel, "recover").performClick())
            }
            awaitUi("fresh readiness should enable a new start") { button(h.panel, "start").isEnabled }
            assertEquals(1, recoveries.get())
            assertTrue("recovery must not POST /start or /finish", backend.postCalls().isEmpty())
            main {
                assertNull(field("activeId").get(h.panel))
                assertNull(h.prefs.getString("watched", null))
            }
        }
    }

    @Test fun globalPreviewOffBlocksDialogFetchAndFramesButKeepsRecordingUsable() {
        val backend=FakeBackend(state(true))
        backend.handler={ path, body ->
            when(path) {
                "/start" -> backend.current.set(state(true,activeId=requireNotNull(body).getString("id")).toString())
                "/finish" -> backend.current.set(state(true).toString())
                "/status" -> Unit
                else -> error("Disabled preview issued a request: $path")
            }
            backend.current.get().toByteArray(Charsets.UTF_8)
        }
        Harness(backend).use { h ->
            main {
                applyStatus(h.panel,state(true))
                val choice=field("previewChoice").get(h.panel) as android.widget.CheckBox
                choice.isChecked=true
                assertTrue(h.panel.wantsPreview)
                val bitmap=android.graphics.Bitmap.createBitmap(4,4,android.graphics.Bitmap.Config.ARGB_8888)
                h.panel.showPreview("head",bitmap);h.panel.showPreview("wrist",bitmap)
                @Suppress("UNCHECKED_CAST")
                val images=field("images").get(h.panel) as List<android.widget.ImageView>
                assertTrue(images.all { it.drawable!=null })
                h.panel.setPreviewEnabled(false)
                assertFalse(h.panel.wantsPreview)
                assertFalse(choice.isEnabled)
                assertTrue(images.all { it.drawable==null })
                // A stale/local checkbox choice and late delivery cannot bypass the global switch.
                choice.isChecked=false;choice.isChecked=true
                h.panel.showPreview("head",bitmap)
                assertFalse(h.panel.wantsPreview)
                assertTrue(images.all { it.drawable==null })
                for(stream in listOf("head","wrist")) {
                    try { h.panel.readPreview(stream,PreviewCancellation());fail("Preview GET should be blocked") }
                    catch(expected: IllegalStateException) { assertTrue(expected.message.orEmpty().contains("总开关")) }
                }
                assertTrue(backend.calls.isEmpty())
                // Foreground reentry must not reset the global choice or start a fake poll timer.
                h.panel.foreground(false)
                field("period").setLong(h.panel,1L)
                h.panel.foreground(true)
                assertFalse(h.panel.wantsPreview)
                assertFalse(choice.isEnabled)
                bitmap.recycle()
                assertTrue(button(h.panel,"start").isEnabled)
                (field("task").get(h.panel) as AutoCompleteTextView).setText("preview disabled recording")
                button(h.panel,"start").performClick()
            }
            awaitUi("Recording must start with all previews off") { field("activeId").get(h.panel)!=null }
            main {
                assertFalse(h.panel.wantsPreview)
                val id=field("activeId").get(h.panel) as String
                post(h.panel,"/finish",JSONObject().put("id",id).put("result","success"))
            }
            awaitUi("Recording must finish with all previews off") {
                field("activeId").get(h.panel)==null && button(h.panel,"start").isEnabled
            }
            assertEquals(1,backend.calls.count { it.first=="/start" })
            assertEquals(1,backend.calls.count { it.first=="/finish" })
            assertTrue(backend.calls.none { it.first.startsWith("/preview/") })
        }
    }

    private fun finishFailureRecoversAndUsesNewUuid(failure: IOException) {
        val old = UUID.randomUUID().toString()
        val backend = FakeBackend(state(true, activeId = old))
        backend.handler = { path, body ->
            when (path) {
                "/finish" -> {
                    check(body?.getString("id") == old)
                    backend.current.set(state(true, interruptedId = old).toString())
                    throw failure
                }
                "/start" -> {
                    val id = requireNotNull(body).getString("id")
                    backend.current.set(state(true, activeId = id, interruptedId = old).toString())
                }
                "/status" -> Unit
                else -> error("Unexpected request: $path")
            }
            backend.current.get().toByteArray(Charsets.UTF_8)
        }
        Harness(backend).use { h ->
            main {
                applyStatus(h.panel, state(true, activeId = old))
                // A lost response may leave an old pending UUID in preferences.
                h.prefs.edit().putString("pending", old).putString("task", "recovery regression")
                    .putString("camera", "head").putBoolean("debug", false).commit()
                post(h.panel, "/finish", JSONObject().put("id", old).put("result", "success"))
            }
            awaitUi("failed finish should reconcile idle state immediately") {
                button(h.panel, "start").isEnabled && field("activeId").get(h.panel) == null
            }
            assertEquals(1, backend.calls.count { it.first == "/finish" })
            assertTrue("finish failure must trigger GET /status", backend.calls.any { it.first == "/status" })
            main {
                assertFalse(field("busy").getBoolean(h.panel))
                assertNull(h.prefs.getString("pending", null))
                (field("task").get(h.panel) as AutoCompleteTextView).setText("recovery regression")
                assertTrue(button(h.panel, "start").performClick())
            }
            awaitUi("explicit start should create a fresh recording") {
                field("activeId").get(h.panel)?.let { it != old } == true
            }
            val starts = backend.calls.filter { it.first == "/start" }
            assertEquals(1, starts.size)
            val newId = requireNotNull(starts.single().second).getString("id")
            assertNotEquals(old, newId)
            assertEquals(newId, UUID.fromString(newId).toString())
            assertEquals("finish must not be retried", 1, backend.calls.count { it.first == "/finish" })
        }
    }

    @Test fun finishTimeoutReconcilesIdleAndNextStartUsesFreshUuid() =
        finishFailureRecoversAndUsesNewUuid(SocketTimeoutException("lost finish response"))

    @Test fun finishConflictReconcilesIdleAndNextStartUsesFreshUuid() =
        finishFailureRecoversAndUsesNewUuid(IOException("HTTP 409: recording already incomplete"))

    @Test fun responseFromPreviousEndpointRevisionCannotOverwriteRecoveredState() {
        val old = UUID.randomUUID().toString()
        val backend = FakeBackend(state(true))
        val entered = CountDownLatch(1)
        val release = CountDownLatch(1)
        backend.handler = { path, body ->
            check(path == "/status" && body == null)
            entered.countDown()
            check(release.await(5, TimeUnit.SECONDS)) { "test response was not released" }
            state(true, activeId = old).toString().toByteArray(Charsets.UTF_8)
        }
        Harness(backend).use { h ->
            try {
                val request = worker(h.panel).submit { poll(h.panel) }
                assertTrue("old request should be in flight", entered.await(5, TimeUnit.SECONDS))
                main {
                    val revision = revisionField()
                    revision.setLong(h.panel, revision.getLong(h.panel) + 1)
                    applyStatus(h.panel, state(true, interruptedId = old))
                    assertTrue(button(h.panel, "start").isEnabled)
                }
                release.countDown()
                request.get(5, TimeUnit.SECONDS)
                instrumentation.waitForIdleSync()
                main {
                    assertNull(field("activeId").get(h.panel))
                    assertNull(field("watched").get(h.panel))
                    assertTrue(button(h.panel, "start").isEnabled)
                    assertTrue(field("online").getBoolean(h.panel))
                }
                assertTrue(backend.postCalls().isEmpty())
            } finally {
                release.countDown()
            }
        }
    }
}
