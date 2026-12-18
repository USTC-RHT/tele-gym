package com.example.m20remoteprobe

import android.graphics.Bitmap
import android.os.SystemClock
import android.view.inputmethod.EditorInfo
import android.view.inputmethod.InputMethodManager
import android.widget.*
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import org.json.JSONObject
import java.io.File
import java.util.UUID
import java.util.concurrent.Executors
import java.util.concurrent.ScheduledFuture
import java.util.concurrent.TimeUnit

/** A dialog keeps MainActivity's RC sampling lifecycle active. */
class RecordingPanel(
    private val activity: AppCompatActivity,
    private val entry: Button,
    private val recoverConnection: () -> String,
    private val requestOverride: ((String, JSONObject?) -> ByteArray)? = null,
    preferencesName: String = "recorder",
) {
    private val worker = Executors.newSingleThreadScheduledExecutor()
    private val prefs = activity.getSharedPreferences(preferencesName, 0)
    private val token by lazy { File(activity.filesDir, "posture.token").readText().trim().also {
        require(it.matches(Regex("[a-f0-9]{64}"))) { "配对文件无效" }
    } }
    private val info = TextView(activity)
    private val task = AutoCompleteTextView(activity)
    private val debug = CheckBox(activity)
    private val camera = Spinner(activity)
    private val start = Button(activity)
    private val recover = Button(activity)
    private val finishButtons = mutableListOf<Button>()
    private val notice = TextView(activity)
    private val images = listOf(ImageView(activity), ImageView(activity))
    private val previewChoice = CheckBox(activity)
    private val imageRow = LinearLayout(activity)
    @Volatile private var previewEnabled = true
    @Volatile private var previews = false
    @Volatile private var open = false
    @Volatile private var foreground = false
    @Volatile private var destroyed = false
    private var polling: ScheduledFuture<*>? = null
    private var period = 0L
    private var dialog: AlertDialog? = null
    @Volatile private var watched = prefs.getString("watched", null)
    @Volatile private var activeId: String? = null
    @Volatile private var busy = false
    private var recovering = false
    private var latestStatus: JSONObject? = null
    private var online = false
    private var batteryReceivedAtMs: Long? = null
    private var batteryRevision: Long? = null
    private val history get() = prefs.getStringSet("tasks", emptySet()).orEmpty().toList().sorted()

    private val endpointLock = Any()
    @Volatile private var selectedEndpoint: TeleopEndpoint? = null
    @Volatile private var endpointRevision = 0L

    fun selectEndpoint(next: TeleopEndpoint, allowRecovery: Boolean = false) {
        synchronized(endpointLock) {
            val previous = selectedEndpoint
            val storedHost = activity.getSharedPreferences("probe", 0)
                .getString("host", "192.168.11.1") ?: "192.168.11.1"
            val changed = if (previous == null) storedHost != next.host
                else previous.host != next.host || !previous.sameTransport(next)
            // Only the user's recorder-entry/recovery action can recover a lost Network.
            // Keep the host and interface fixed, including unfinished tasks.
            // A missing ConnectivityManager is not evidence that a Network was lost.
            val canRecover = allowRecovery && previous != null &&
                previous.host == next.host && previous.interfaceName == next.interfaceName &&
                !busy &&
                previous.isUnavailableForRecovery()
            check(!changed || canRecover || (!open && !busy && watched == null && activeId == null)) {
                "请先结束并处理当前录制、关闭采集面板，再更改连接网络或服务器地址"
            }
            if (previous != null && changed) endpointRevision++
            selectedEndpoint = next
        }
    }

    private fun request(path: String, json: JSONObject? = null): ByteArray {
        requestOverride?.let { return it(path, json) }
        // A recording session keeps its selected Network, including across failures.
        val endpoint = synchronized(endpointLock) {
            selectedEndpoint ?: TeleopNetwork.resolve(activity,
                activity.getSharedPreferences("probe", 0)
                    .getString("host", "192.168.11.1") ?: "192.168.11.1"
            ).also { selectedEndpoint = it }
        }
        return TeleopHttp.request(endpoint, token, path, json?.toString())
    }

    /** Read-only home-screen snapshots over the same pinned transport as recording. */
    val previewRevision: Long get() = endpointRevision

    /** Freshness uses the source report age plus local monotonic time, never wall-clock time. */
    val batteryState: BatteryUiState
        get() {
            val battery = latestStatus?.optJSONObject("battery")
            val left = battery?.optJSONObject("left")
            val right = battery?.optJSONObject("right")
            return BatteryUiState.fromRaw(
                left?.opt("percent"), left?.optString("status"), right?.opt("percent"), right?.optString("status"),
                battery?.opt("age_s"), battery?.optBoolean("fresh", false) == true,
                batteryReceivedAtMs, SystemClock.elapsedRealtime(),
                online && batteryRevision == previewRevision && !destroyed, foreground,
            )
        }

    private fun checkPreviewAvailable(cancellation: PreviewCancellation) {
        cancellation.throwIfCancelled()
        check(previewEnabled) { "画面总开关已关闭" }
        check(foreground && !destroyed) { "采集界面已暂停" }
    }

    fun readPreview(stream: String, cancellation: PreviewCancellation): ByteArray {
        require(stream == "head" || stream == "wrist") { "未知预览画面" }
        checkPreviewAvailable(cancellation)
        requestOverride?.let {
            val bytes = it("/preview/$stream", null)
            checkPreviewAvailable(cancellation)
            return bytes
        }
        val endpoint = synchronized(endpointLock) {
            selectedEndpoint ?: TeleopNetwork.resolve(activity,
                activity.getSharedPreferences("probe", 0).getString("host", "192.168.11.1") ?: "192.168.11.1"
            ).also { selectedEndpoint = it }
        }
        return PreviewHttp.get(endpoint.host, token, "/preview/$stream", endpoint::newTcpSocket,
            endpoint::checkSocketSource, cancellation = cancellation).also { checkPreviewAvailable(cancellation) }
    }

    /** Reuse the home preview; this panel never starts a second image download. */
    val wantsPreview: Boolean get() = previewEnabled && foreground && open && previews && !destroyed
    fun showPreview(stream: String, bitmap: Bitmap) {
        if (wantsPreview && !destroyed) images[if (stream == "head") 0 else 1].setImageBitmap(bitmap)
    }

    /** Global home switch takes precedence over this dialog's local preview checkbox. */
    fun setPreviewEnabled(enabled: Boolean) {
        previewEnabled = enabled
        images.forEach { it.setImageDrawable(null) }
        refreshPreviewUi()
    }

    private fun refreshPreviewUi() {
        previewChoice.isEnabled = previewEnabled
        previewChoice.text = if (previewEnabled) "预览狗头和腕部画面" else "画面总开关已关闭（采集不受影响）"
        imageRow.visibility = if (previewEnabled && previews) android.view.View.VISIBLE else android.view.View.GONE
        if (!previewEnabled || !previews) images.forEach { it.setImageDrawable(null) }
    }

    private fun ui(action: () -> Unit) = activity.runOnUiThread { if (!destroyed) action() }

    fun foreground(visible: Boolean) {
        foreground = visible
        if (!visible) {
            batteryReceivedAtMs = null
            images.forEach { it.setImageDrawable(null) }
        }
        if (visible) entry.text = when {
            watched != null -> "数据采集 · 正在核对录制状态"
            prefs.getString("interruption", null) != null -> "数据采集 · 上条已中断，打开查看当前状态"
            else -> "数据采集"
        }
        schedulePoll()
    }

    private fun schedulePoll() {
        val seconds = when {
            !foreground || destroyed -> 0L
            else -> 1L // Home battery/status remains live while recording; no polling in background.
        }
        if (seconds == period) return
        polling?.cancel(false)
        polling = null
        period = seconds
        if (seconds > 0) polling = worker.scheduleWithFixedDelay(
            { poll() }, 0, seconds, TimeUnit.SECONDS)
    }

    private fun watch(id: String?) {
        if (watched == id) return
        watched = id
        prefs.edit().putString("watched", id).apply()
        schedulePoll()
    }

    private fun updateEntry(active: JSONObject?, last: JSONObject?) {
        if (active != null) {
            watch(active.getString("id"))
            if (prefs.contains("interruption")) prefs.edit().remove("interruption").apply()
            val state = if (active.optBoolean("finishing")) "正在保存" else "录制中"
            entry.text = "数据采集 · $state　${active.optDouble("elapsed_s", 0.0).toInt()} 秒"
        } else if (!busy) {
            val id = watched
            val invalid = last?.optString("result") == "incomplete" && (id == null || last.optString("id") == id)
            val warning = if (invalid) "数据采集 · 录制中断　${last?.optString("reason").orEmpty()}"
                else null
            watch(null)
            if (prefs.getString("interruption", null) != warning)
                prefs.edit().putString("interruption", warning).apply()
            entry.text = when {
                warning == null -> "数据采集"
                latestStatus?.optBoolean("ready") == true -> "数据采集 · 可开始（上条已中断）"
                else -> "数据采集 · 上条已中断，等待数据恢复"
            }
        }
    }

    fun close() {
        destroyed = true
        foreground(false)
        dialog?.dismiss()
        worker.shutdown()
    }

    private fun buttons() {
        start.isEnabled = online && !busy && !recovering && activeId == null && selectedReadiness().first
        task.isEnabled = activeId == null && !busy && !recovering
        debug.isEnabled = task.isEnabled
        camera.isEnabled = task.isEnabled
        camera.visibility = if (debug.isChecked) android.view.View.VISIBLE else android.view.View.GONE
        finishButtons.forEach { it.isEnabled = online && !busy && !recovering && activeId != null }
        val reason = selectedReadiness().second
        val inputMissing = reason == "等待数据 input" || reason == "等待有效数据 input" ||
            reason == "等待数据 mode" || reason == "等待数据 heartbeat"
        recover.visibility = if (!online || recovering || (activeId == null && inputMissing))
            android.view.View.VISIBLE else android.view.View.GONE
        recover.isEnabled = !busy && !recovering && (!online || activeId == null)
        recover.text = if (recovering) "正在恢复采集连接…" else "恢复采集连接"
    }

    private fun status(s: JSONObject) {
        latestStatus = s
        batteryReceivedAtMs = SystemClock.elapsedRealtime()
        batteryRevision = previewRevision
        val active = s.optJSONObject("active")
        val last = s.optJSONObject("last")
        activeId = active?.getString("id")
        updateEntry(active, last)
        online = true
        recovering = false
        renderStatus()
        if (activeId != null || (last != null && last.optString("id") == prefs.getString("pending", null)))
            prefs.edit().remove("pending").apply()
    }

    private fun selectedSource() = if (camera.selectedItemPosition == 1) "wrist" else "head"

    private fun selectedReadiness(): Pair<Boolean, String> {
        val s = latestStatus ?: return false to "正在读取采集状态…"
        val readiness = if (debug.isChecked) {
            s.optJSONObject("debug_modes")?.optJSONObject(selectedSource())
                ?: return false to "采集服务需更新，暂无法确认所选相机状态"
        } else s
        return readiness.optBoolean("ready") to readiness.optString("reason", "等待数据")
    }

    private fun selectionChanged() {
        if (online) renderStatus() else buttons()
    }

    private fun readinessText(reason: String): String = when (reason) {
        "等待数据 input", "等待有效数据 input" -> "遥控器输入未恢复，请点击“恢复采集连接”"
        "等待数据 mode", "等待数据 heartbeat" -> "控制数据未恢复，请点击“恢复采集连接”"
        else -> reason
    }

    private fun recoverConnectionAndPoll() {
        if (!foreground || destroyed || busy || recovering || (online && activeId != null)) return
        synchronized(endpointLock) { endpointRevision++ }
        recovering = true
        online = false
        latestStatus = null
        notice.text = "正在恢复连接并核对录制状态…"
        buttons()
        try {
            // Explicit user action only. The callback reconnects input; it never starts motion or recording.
            notice.text = recoverConnection()
        } catch (e: Exception) {
            recovering = false
            notice.text = "恢复连接未完成　${e.localizedMessage}"
            buttons()
        }
        worker.execute { poll() }
    }

    private fun renderStatus() {
        val s = latestStatus ?: return
        val active = s.optJSONObject("active")
        val last = s.optJSONObject("last")
        val (ready, reason) = selectedReadiness()
        val streams = s.optJSONObject("streams")
        val rates = listOf("head" to "狗头", "wrist" to "腕部", "depth" to "深度").joinToString("　") { (key, name) ->
            val fps = streams?.optJSONObject(key)?.optDouble("fps", 0.0) ?: 0.0
            "$name %.1f".format(fps)
        }
        val current = if (active == null) {
            if (ready) "可以开始采集" else readinessText(reason)
        } else "录制中　${active.optString("task")}　${active.optDouble("elapsed_s", 0.0).toInt()} 秒"
        val labels = mapOf("success" to "成功", "failure" to "失败", "discard" to "废弃", "incomplete" to "中断")
        val lastText = if (last == null) "" else "\n上一条　${labels[last.optString("result")] ?: ""}　${last.optString("reason")}"
        info.text = "$current\n帧率　$rates fps\n剩余空间　%.1f GiB".format(s.optDouble("free_gib")) + lastText
        buttons()
    }

    private fun poll() {
        if (!foreground) return
        val revision = endpointRevision
        try {
            // Counting request transit time as age is conservative when a reply is delayed.
            val requestedAt = SystemClock.elapsedRealtime()
            val state = JSONObject(request("/status").toString(Charsets.UTF_8))
            ui {
                if (revision == endpointRevision && foreground) {
                    status(state)
                    batteryReceivedAtMs = requestedAt
                }
            }
        } catch (e: Exception) {
            ui {
                if (revision == endpointRevision && foreground) {
                    online = false
                    recovering = false
                    info.text = "采集服务连接失败　${e.localizedMessage}\n连接恢复后点击“恢复采集连接”"
                    if (watched != null) entry.text = "数据采集 · 录制状态未知　${e.localizedMessage}"
                    buttons()
                }
            }
        }
    }

    private fun post(path: String, body: JSONObject) {
        if (busy) return
        busy = true
        if (path == "/start") watch(body.getString("id"))
        notice.text = "正在提交…"
        buttons()
        worker.execute {
            try {
                val s = JSONObject(request(path, body).toString(Charsets.UTF_8))
                ui {
                    busy = false
                    status(s)
                    notice.text = when {
                        path == "/finish" -> "本条结果已保存"
                        activeId == body.optString("id") -> "已开始，可返回遥控"
                        else -> "本次请求已处理，请查看上一条结果"
                    }
                }
            } catch (e: Exception) {
                ui { busy = false; online = false; notice.text = "请核对状态后重试　${e.localizedMessage}"; buttons() }
                // A lost reply or 409 can mean the recording already ended. Reconcile, never replay POST.
                poll()
            }
        }
    }

    fun show() {
        dialog?.let { it.show(); return }
        val layout = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL; setPadding(24, 12, 24, 12) }
        layout.addView(info)
        task.hint = "任务描述"
        task.setSingleLine()
        task.imeOptions = EditorInfo.IME_ACTION_DONE or EditorInfo.IME_FLAG_NO_EXTRACT_UI or
            EditorInfo.IME_FLAG_NO_FULLSCREEN
        task.setText(prefs.getString("draft", prefs.getString("task", "")))
        task.setOnEditorActionListener { _, action, _ ->
            if (action != EditorInfo.IME_ACTION_DONE) return@setOnEditorActionListener false
            activity.getSystemService(InputMethodManager::class.java)?.hideSoftInputFromWindow(task.windowToken, 0)
            task.dismissDropDown()
            notice.text = "任务描述已输入，点击“开始采集”"
            true
        }
        task.setOnClickListener { if (history.isNotEmpty()) task.showDropDown() }
        layout.addView(task)
        debug.text = "单相机调试（从训练集排除）"
        debug.setOnCheckedChangeListener { _, _ -> selectionChanged() }
        layout.addView(debug)
        camera.adapter = ArrayAdapter(activity, android.R.layout.simple_spinner_dropdown_item, listOf("狗头相机", "腕部相机与深度"))
        camera.onItemSelectedListener = object : AdapterView.OnItemSelectedListener {
            override fun onItemSelected(parent: AdapterView<*>?, view: android.view.View?, position: Int, id: Long) = selectionChanged()
            override fun onNothingSelected(parent: AdapterView<*>?) = selectionChanged()
        }
        layout.addView(camera)
        recover.text = "恢复采集连接"
        recover.setOnClickListener { recoverConnectionAndPoll() }
        layout.addView(recover)
        start.text = "开始采集"
        start.setOnClickListener {
            if (!online || busy || activeId != null || !selectedReadiness().first) {
                buttons()
                return@setOnClickListener
            }
            val text = task.text.toString().trim()
            if (text.isEmpty()) { task.error = "请输入任务描述"; return@setOnClickListener }
            val pending = prefs.getString("pending", null)
            val source = selectedSource()
            val same = source == prefs.getString("camera", "head") && text == prefs.getString("task", "") && debug.isChecked == prefs.getBoolean("debug", false)
            val id = if (same && pending != null) pending else UUID.randomUUID().toString()
            prefs.edit().putString("task", text).putString("pending", id).putBoolean("debug", debug.isChecked)
                .putString("camera", source).putStringSet("tasks", (history.takeLast(19) + text).toSet()).apply()
            val request = JSONObject().put("id", id).put("task", text).put("debug", debug.isChecked)
            if (debug.isChecked) request.put("camera", source)
            post("/start", request)
        }
        layout.addView(start)
        val row = LinearLayout(activity)
        for ((label, result) in listOf("成功" to "success", "失败" to "failure", "废弃" to "discard")) {
            val b = Button(activity).apply {
                this.text = label
                setOnClickListener {
                    val id = activeId ?: return@setOnClickListener
                    AlertDialog.Builder(activity).setMessage("结束本条任务并标记为“$label”？")
                        .setNegativeButton("返回", null).setPositiveButton("结束并保存") { _, _ ->
                            post("/finish", JSONObject().put("id", id).put("result", result))
                        }.show()
                }
            }
            finishButtons.add(b)
            row.addView(b, LinearLayout.LayoutParams(0, -2, 1f))
        }
        layout.addView(row)
        layout.addView(notice)
        layout.addView(previewChoice)
        images.forEach { imageRow.addView(it, LinearLayout.LayoutParams(0, (140 * activity.resources.displayMetrics.density).toInt(), 1f)) }
        layout.addView(imageRow)
        imageRow.visibility = android.view.View.GONE
        previewChoice.setOnCheckedChangeListener { _, enabled ->
            previews = enabled
            refreshPreviewUi()
        }
        refreshPreviewUi()
        val scroll = ScrollView(activity).apply { addView(layout) }
        val dialog = AlertDialog.Builder(activity).setTitle("数据采集").setView(scroll)
            .setPositiveButton("返回遥控", null).create()
        this.dialog = dialog
        dialog.setOnShowListener {
            open = true
            online = false
            task.setAdapter(ArrayAdapter(activity, android.R.layout.simple_dropdown_item_1line, history))
            info.text = "正在读取采集状态…"
            buttons()
            schedulePoll()
        }
        dialog.setOnDismissListener {
            prefs.edit().putString("draft", task.text.toString()).apply()
            open = false
            previewChoice.isChecked = false
            schedulePoll()
        }
        dialog.show()
    }
}
