package com.example.m20remoteprobe

import android.graphics.BitmapFactory
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.view.inputmethod.EditorInfo
import android.view.inputmethod.InputMethodManager
import android.widget.*
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.util.UUID
import java.util.concurrent.Executors
import java.util.concurrent.ScheduledFuture
import java.util.concurrent.TimeUnit

/** A dialog keeps MainActivity's RC sampling lifecycle active. */
class RecordingPanel(private val activity: AppCompatActivity, private val entry: Button) {
    private val worker = Executors.newSingleThreadScheduledExecutor()
    private val prefs = activity.getSharedPreferences("recorder", 0)
    private val token by lazy { File(activity.filesDir, "posture.token").readText().trim().also {
        require(it.matches(Regex("[a-f0-9]{64}"))) { "配对文件无效" }
    } }
    private val info = TextView(activity)
    private val task = AutoCompleteTextView(activity)
    private val debug = CheckBox(activity)
    private val camera = Spinner(activity)
    private val start = Button(activity)
    private val finishButtons = mutableListOf<Button>()
    private val notice = TextView(activity)
    private val images = listOf(ImageView(activity), ImageView(activity))
    @Volatile private var previews = false
    @Volatile private var open = false
    @Volatile private var foreground = false
    private var destroyed = false
    private var polling: ScheduledFuture<*>? = null
    private var period = 0L
    private var dialog: AlertDialog? = null
    private var watched = prefs.getString("watched", null)
    private var activeId: String? = null
    private var busy = false
    private var latestStatus: JSONObject? = null
    private var online = false
    private val history get() = prefs.getStringSet("tasks", emptySet()).orEmpty().toList().sorted()

    private fun request(path: String, json: JSONObject? = null): ByteArray {
        val cm = activity.getSystemService(ConnectivityManager::class.java)
        @Suppress("DEPRECATION")
        val network = cm.allNetworks.singleOrNull {
            cm.getNetworkCapabilities(it)?.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) == true &&
                cm.getLinkProperties(it)?.linkAddresses?.any { a -> a.address.hostAddress == "192.168.11.2" } == true
        } ?: error("请连接 M20-AP 并检查 G20 地址 192.168.11.2")
        val url = URL("http://192.168.11.1:5007$path")
        val c = network.openConnection(url) as HttpURLConnection
        try {
            c.instanceFollowRedirects = false
            c.useCaches = false
            c.connectTimeout = 1600
            c.readTimeout = if (json == null) 1800 else 6000
            c.setRequestProperty("Authorization", "Bearer $token")
            if (json != null) {
                val bytes = json.toString().toByteArray(Charsets.UTF_8)
                c.requestMethod = "POST"
                c.doOutput = true
                c.setFixedLengthStreamingMode(bytes.size)
                c.setRequestProperty("Content-Type", "application/json")
                c.outputStream.use { it.write(bytes) }
            }
            if (c.responseCode != 200 && c.responseCode != 201) {
                val detail = c.errorStream?.bufferedReader()?.use { it.readText() }.orEmpty()
                error(runCatching { JSONObject(detail).getString("error") }.getOrDefault("HTTP ${c.responseCode}"))
            }
            return c.inputStream.use { it.readBytes() }
        } finally { c.disconnect() }
    }

    private fun ui(action: () -> Unit) = activity.runOnUiThread { if (!destroyed) action() }

    fun foreground(visible: Boolean) {
        foreground = visible
        if (visible) entry.text = if (watched != null) "数据采集 · 正在核对录制状态"
            else prefs.getString("interruption", null) ?: "数据采集"
        schedulePoll()
    }

    private fun schedulePoll() {
        val seconds = when {
            !foreground || destroyed -> 0L
            open -> 1L
            watched != null -> 3L
            else -> 0L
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
            entry.text = warning ?: "数据采集"
        }
    }

    fun close() {
        destroyed = true
        foreground(false)
        dialog?.dismiss()
        worker.shutdown()
    }

    private fun buttons() {
        start.isEnabled = online && !busy && activeId == null && selectedReadiness().first
        task.isEnabled = activeId == null && !busy
        debug.isEnabled = task.isEnabled
        camera.isEnabled = task.isEnabled
        camera.visibility = if (debug.isChecked) android.view.View.VISIBLE else android.view.View.GONE
        finishButtons.forEach { it.isEnabled = online && !busy && activeId != null }
    }

    private fun status(s: JSONObject) {
        latestStatus = s
        val active = s.optJSONObject("active")
        val last = s.optJSONObject("last")
        activeId = active?.getString("id")
        updateEntry(active, last)
        online = true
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
            if (ready) "可以开始采集" else reason
        } else "录制中　${active.optString("task")}　${active.optDouble("elapsed_s", 0.0).toInt()} 秒"
        val labels = mapOf("success" to "成功", "failure" to "失败", "discard" to "废弃", "incomplete" to "中断")
        val lastText = if (last == null) "" else "\n上一条　${labels[last.optString("result")] ?: ""}　${last.optString("reason")}"
        info.text = "$current\n帧率　$rates fps\n剩余空间　%.1f GiB".format(s.optDouble("free_gib")) + lastText
        buttons()
    }

    private fun poll() {
        if (!foreground) return
        try {
            val state = JSONObject(request("/status").toString(Charsets.UTF_8))
            ui { status(state) }
            if (open && previews) listOf("head", "wrist").forEachIndexed { i, name ->
                if (open && foreground && previews) {
                    val bitmap = runCatching {
                        val bytes = request("/preview/$name")
                        BitmapFactory.decodeByteArray(bytes, 0, bytes.size)
                    }.getOrNull()
                    ui { if (open && foreground && previews) images[i].setImageBitmap(bitmap) }
                }
            }
        } catch (e: Exception) {
            ui {
                online = false
                info.text = "采集服务连接失败　${e.localizedMessage}"
                if (watched != null) entry.text = "数据采集 · 录制状态未知　${e.localizedMessage}"
                buttons()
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
        val preview = CheckBox(activity).apply { text = "预览狗头和腕部画面" }
        layout.addView(preview)
        val imageRow = LinearLayout(activity)
        images.forEach { imageRow.addView(it, LinearLayout.LayoutParams(0, (140 * activity.resources.displayMetrics.density).toInt(), 1f)) }
        layout.addView(imageRow)
        imageRow.visibility = android.view.View.GONE
        preview.setOnCheckedChangeListener { _, enabled ->
            previews = enabled
            imageRow.visibility = if (enabled) android.view.View.VISIBLE else android.view.View.GONE
            if (!enabled) images.forEach { it.setImageDrawable(null) }
        }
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
            preview.isChecked = false
            schedulePoll()
        }
        dialog.show()
    }
}
