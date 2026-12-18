package com.example.m20remoteprobe

import android.content.Context
import android.net.wifi.WifiManager
import android.os.Build
import android.os.SystemClock
import android.util.Log
import org.json.JSONArray
import org.json.JSONObject
import java.net.InetSocketAddress
import java.net.Socket
import java.net.SocketTimeoutException
import java.util.concurrent.Executors

/** Paired touch-mode control. Requests are consumed once and never retried. */
class PostureClient(private val appContext: Context, private val endpoint: TeleopEndpoint, private val host: String,
                    private val token: String) {
    private data class Sample(val channels: IntArray?, val at: Long?)
    private data class Reply(val session: String, val ticket: String, val at: Long,
                             val canStand: Boolean, val canLie: Boolean, val canTrial: Boolean,
                             val canTeleop: Boolean, val canStopTeleop: Boolean, val requestId: Long,
                             val phase: String, val text: String, val envelopeText: String,
                             val mode: String?, val modeEpoch: Long?, val dual: Boolean, val pendingMode: String?,
                             val canWake: Boolean,
                             val canGripperOpen: Boolean, val canGripperClose: Boolean,
                             val gripper: GripperUiState,
                             val canSelectDog: Boolean, val canSelectArm: Boolean,
                             val touchSupported: Boolean, val controlEnabled: Boolean,
                             val activationPending: Boolean, val modeReason: String,
                             val canSetArmOrientation: Boolean, val orientationSupported: Boolean,
                             val orientationEnabled: Boolean, val orientationPendingNeutral: Boolean,
                             val canArmStow: Boolean, val stow: ArmStowUiState,
                             val canArmLimitRecover: Boolean, val limitRecovery: ArmLimitRecoveryUiState,
                             val ticketAgeMs: Double? = null)
    private data class Request(val action: String, val id: Long, val at: Long,
                               val mode: String?, val modeEpoch: Long?, val orientationEnabled: Boolean? = null)
    @Volatile private var sample = Sample(null, null)
    @Volatile private var reply: Reply? = null
    @Volatile private var pending: Request? = null
    @Volatile private var awaiting = 0L
    @Volatile private var running = false
    @Volatile private var socket: Socket? = null
    @Volatile private var notice = "尚未连接实机服务"
    @Volatile var requestFailureNotice: String? = null
        private set
    private var nextId = 0L
    private val worker = Executors.newSingleThreadExecutor()
    private var wifiLock: WifiManager.WifiLock? = null

    @Suppress("DEPRECATION")
    @Synchronized private fun acquireWifiLock() {
        if (!running || wifiLock != null) return
        val mode = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) WifiManager.WIFI_MODE_FULL_LOW_LATENCY
                   else WifiManager.WIFI_MODE_FULL_HIGH_PERF
        try {
            val wifi = appContext.getSystemService(WifiManager::class.java)
            if (wifi == null) {
                Log.w("M20Posture", "Wi-Fi lock unavailable: missing WifiManager")
                return
            }
            val lock = wifi.createWifiLock(mode, "M20RemoteProbe:teleop")
            lock.setReferenceCounted(false)
            lock.acquire()
            if (lock.isHeld) {
                wifiLock = lock
                Log.i("M20Posture", "Wi-Fi lock acquired (mode=$mode)")
            } else Log.w("M20Posture", "Wi-Fi lock not held (mode=$mode)")
        } catch (e: RuntimeException) {
            Log.w("M20Posture", "Wi-Fi lock unavailable: ${e.javaClass.simpleName}")
        }
    }

    @Synchronized private fun releaseWifiLock() {
        val lock = wifiLock ?: return
        try {
            if (lock.isHeld) lock.release()
            wifiLock = null
        } catch (e: RuntimeException) {
            Log.w("M20Posture", "Wi-Fi lock release failed: ${e.javaClass.simpleName}")
        }
    }
    val isRunning: Boolean get() = running
    /** Preview backpressure only; never changes control sends, request gates or leases. */
    val previewPressure: Int get() {
        val now = SystemClock.elapsedRealtime()
        val current = reply
        return PreviewPressure.level(running, current?.let { now-it.at },
            sample.at?.let { now-it }, current?.ticketAgeMs)
    }
    val hasFreshFeedback: Boolean get() = running && reply?.let {
        SystemClock.elapsedRealtime() - it.at in 0L..500L
    } == true
    val continuousEnvelopeText: String get() = reply?.envelopeText ?: "尚未收到服务端保护参数，不能开启遥控。"
    val armMode: Boolean get() = reply?.mode == "ARM"
    val dualControl: Boolean get() = reply?.dual == true
    val pendingMode: String? get() = reply?.pendingMode
    val selectedMode: String? get() = reply?.mode
    val touchSwitchSupported: Boolean get() = hasFreshFeedback && reply?.touchSupported == true
    val teleopActive: Boolean get() = hasFreshFeedback && reply?.controlEnabled == true
    val modeSwitchBusy: Boolean get() = pending?.let { TouchModePolicy.isSelection(it.action) } == true ||
        (hasFreshFeedback && (reply?.activationPending == true || reply?.pendingMode != null))
    val modeSwitchReason: String get() = if (hasFreshFeedback) reply?.modeReason ?: "点按控制对象"
        else "等待控制连接"
    val controlContext: String get() = reply?.let { "${it.session}:${it.mode}:${it.modeEpoch}" } ?: "disconnected"
    val armOrientationSupported: Boolean get() = hasFreshFeedback && reply?.orientationSupported == true
    val armOrientationEnabled: Boolean get() = hasFreshFeedback && reply?.mode == "ARM" &&
        reply?.orientationEnabled == true
    val armOrientationPendingNeutral: Boolean get() = hasFreshFeedback && reply?.mode == "ARM" &&
        reply?.orientationPendingNeutral == true
    val gripperNeedsInitialization: Boolean get() = reply?.gripper?.needsInitialization == true
    val armStowState: ArmStowUiState get() = if (hasFreshFeedback) reply?.stow ?: ArmStowUiState()
        else ArmStowUiState(reason = "等待新鲜服务反馈，不会自动重新执行")
    val armLimitRecoveryState: ArmLimitRecoveryUiState get() = if (hasFreshFeedback)
        reply?.limitRecovery ?: ArmLimitRecoveryUiState()
        else ArmLimitRecoveryUiState(reason = "等待新鲜服务反馈，不会自动执行限位恢复")
    val gripperStatus: String get() {
        val r = reply ?: return "夹爪：等待服务反馈"
        if (!running || SystemClock.elapsedRealtime()-r.at !in 0L..500L)
            return "夹爪：通信未就绪，当前状态未知；不会自动重发开合动作。"
        return r.gripper.text
    }

    fun update(channels: IntArray?, at: Long?) { sample = Sample(channels?.copyOf(), at) }
    private fun freshSampleNow(): Boolean {
        val s = sample
        return TouchModePolicy.freshSample(s.channels?.size ?: 0,
            s.at?.let { SystemClock.elapsedRealtime()-it })
    }
    private fun neutralNow(): Boolean {
        val s = sample
        val ch = s.channels ?: return false
        val age = s.at?.let { SystemClock.elapsedRealtime()-it } ?: return false
        return ch.size >= 16 && age in 0L..200L &&
            G20Channels.axes(ch).all { kotlin.math.abs(it.normalized) <= .12f } &&
            G20Channels.pressed(ch).isEmpty()
    }

    fun canRequest(action: String): Boolean {
        val r = reply ?: return false
        val age = SystemClock.elapsedRealtime()-r.at
        if (action == "teleop-stop") return running && age in 0L..300L &&
            (r.canStopTeleop || r.controlEnabled || r.activationPending || r.stow.active ||
                r.limitRecovery.active || pending != null || awaiting != 0L)
        if (TouchModePolicy.isSelection(action)) return TouchModePolicy.maySelect(
            r.touchSupported, running, awaiting != 0L, pending != null, freshSampleNow(), age,
            if (action == "select-dog") r.canSelectDog else r.canSelectArm)
        // STOP and target selection retain their existing priority during autonomous stow.
        if (r.stow.active || r.limitRecovery.blocksRequestsIn(r.mode)) return false
        if (TouchModePolicy.isOrientation(action)) return TouchModePolicy.maySetOrientation(
            r.orientationSupported, r.mode, r.pendingMode, r.activationPending, r.controlEnabled,
            running, awaiting != 0L, pending != null, freshSampleNow(), age, r.canSetArmOrientation)
        // Direct mode selection replaces both legacy user-confirmation requests.
        if (action == "confirm-stopped" || action == "teleop-start") return false
        return running && awaiting == 0L && pending == null && neutralNow() &&
            SystemClock.elapsedRealtime()-r.at in 0L..300L &&
            when (action) { "stand" -> r.canStand; "lie-down" -> r.canLie; "wake" -> r.canWake;
                "stick-test", "stick-side", "stick-turn" -> r.canTrial;
                "gripper-open" -> r.gripper.permits(r.mode, r.pendingMode, r.canGripperOpen);
                "gripper-close" -> r.gripper.permits(r.mode, r.pendingMode, r.canGripperClose);
                "gripper-initialize" -> r.gripper.permitsInitialization(r.mode, r.pendingMode, r.canGripperOpen);
                ArmStowUiState.ACTION -> r.stow.permits(r.mode, r.pendingMode, r.activationPending, r.canArmStow);
                ArmLimitRecoveryUiState.ACTION -> r.limitRecovery.permits(r.mode, r.pendingMode, r.activationPending, r.canArmLimitRecover);
                else -> false }
    }

    @Synchronized fun request(action: String, expectedContext: String? = null): Boolean =
        enqueueRequest(action, expectedContext, null)

    @Synchronized fun requestArmOrientation(enabled: Boolean, expectedContext: String? = null): Boolean =
        enqueueRequest(TouchModePolicy.ORIENTATION_ACTION, expectedContext, enabled)

    private fun enqueueRequest(action: String, expectedContext: String?, orientationEnabled: Boolean?): Boolean {
        requestFailureNotice = null
        if (!TouchModePolicy.validRequestPayload(action, orientationEnabled)) return false
        val r = reply ?: return false
        if (expectedContext != null && expectedContext != "${r.session}:${r.mode}:${r.modeEpoch}") return false
        if (!canRequest(action)) return false
        val id = ++nextId
        awaiting = id
        pending = Request(action, id, SystemClock.elapsedRealtime(), r.mode, r.modeEpoch, orientationEnabled)
        notice = "请求已提交本机队列；尚未确认服务端接收，禁止重复点击"
        return true
    }

    val status: String get() {
        val r = reply
        val failure = requestFailureNotice?.let { "$it\n" } ?: ""
        if (!running) return failure + notice
        if (r == null) return failure + notice
        if (SystemClock.elapsedRealtime()-r.at > 500)
            return failure + "反馈延迟：连接保持，等待新鲜反馈；动作按钮已禁用。" +
                if (awaiting != 0L) "\n已提交动作结果待确认，禁止重复操作。" else "\n不会补发旧动作。"
        return failure + r.text + if (awaiting != 0L) "\n等待请求 #$awaiting 的执行结果；不自动重发" else ""
    }

    fun start() {
        requestFailureNotice = null
        running = true
        notice = "正在连接控制服务；连接后点按控制对象"
        worker.execute {
            try {
                val transport = endpoint.newTcpSocket()
                socket = transport
                if (!running) return@execute
                transport.connect(InetSocketAddress(host, 5006), 2000)
                acquireWifiLock()
                transport.soTimeout = 50
                transport.tcpNoDelay = true
                val output = transport.getOutputStream()
                fun send(value: JSONObject) {
                    endpoint.requireAvailable()
                    output.write((value.toString()+"\n").toByteArray(Charsets.UTF_8))
                    output.flush()
                }
                send(JSONObject().put("type", "m20_posture_hello_v1").put("token", token)
                    .put("control_protocol", TouchModePolicy.PROTOCOL))
                val input = java.io.BufferedInputStream(transport.getInputStream())
                val lines = StatusLineBuffer()
                val chunk = ByteArray(8192)
                var lastSend = 0L
                while (running) {
                    val now = SystemClock.elapsedRealtime()
                    // Stale feedback is a UI/action gate, not an idle disconnect.
                    // Continue heartbeats; old tickets cannot authorize actions.
                    val r = reply
                    if (r != null && now-lastSend >= 50) {
                        val s = sample
                        val ch = s.channels
                        val age = s.at?.let { now-it }
                        val valid = ch != null && ch.size >= 16 && age != null && age in 0L..200L
                        val packet = JSONObject().put("type", "m20_posture_input_v1")
                            .put("session", r.session).put("ticket", r.ticket)
                            .put("mode", r.mode ?: JSONObject.NULL)
                            .put("mode_epoch", r.modeEpoch ?: JSONObject.NULL)
                            .put("valid", valid).put("sample_age_ms", age ?: JSONObject.NULL)
                            .put("axes", if (valid) JSONArray(G20Channels.axes(ch!!).map { it.normalized.toDouble() }) else JSONArray())
                            .put("pressed", if (valid) JSONArray(G20Channels.pressed(ch!!)) else JSONArray())
                        val request = synchronized(this@PostureClient) {
                            val next = pending
                            pending = null
                            next
                        }
                        if (request != null) {
                            // Consume before write. Never repeat even if write succeeds only partially.
                            val contextMatches = TouchModePolicy.sameContext(request.action,
                                request.mode, request.modeEpoch, r.mode, r.modeEpoch)
                            if (now-request.at !in 0L..300L || now-r.at !in 0L..300L || !contextMatches ||
                                (TouchModePolicy.requiresNeutral(request.action) && !neutralNow()) ||
                                (request.action == ArmStowUiState.ACTION &&
                                    !r.stow.permits(r.mode, r.pendingMode, r.activationPending, r.canArmStow)) ||
                                (request.action == ArmLimitRecoveryUiState.ACTION &&
                                    (r.stow.active || !r.limitRecovery.permits(r.mode, r.pendingMode,
                                        r.activationPending, r.canArmLimitRecover))) ||
                                (TouchModePolicy.requiresFreshSample(request.action) && !freshSampleNow())) {
                                synchronized(this@PostureClient) {
                                    if (awaiting == request.id) awaiting = 0
                                }
                                notice = "请求状态已变化，没有发送"
                                requestFailureNotice = "请求 #${request.id} 未发送：输入过期、控制对象已变化或通信延迟，请查看当前状态后重新操作。"
                            } else {
                                val requestJson = PostureRequestJson.encode(request.action, request.id,
                                    request.mode, request.modeEpoch, request.orientationEnabled)
                                packet.put("request", requestJson)
                            }
                        }
                        send(packet)
                        lastSend = now
                    }
                    try {
                        val count = input.read(chunk)
                        if (count < 0) throw IllegalStateException("服务端断开连接")
                        // Process every reply in order (including action acknowledgements),
                        // without running heartbeat/UI timing logic once per wire byte.
                        lines.accept(chunk, count) { frame ->
                            val message = JSONObject(frame)
                            val trialEnabled = message.getBoolean("walking_enabled")
                            val continuousEnabled = message.optBoolean("continuous_enabled", false)
                            val acceptedProfiles = if (continuousEnabled) setOf("xyz-continuous-v4-human-stop", "xyz-continuous-v5-touch")
                                else setOf("xyz-single-axis-v4-side-turn50")
                            if (message.getString("type") != "m20_posture_status_v1" ||
                                (trialEnabled && message.optString("walking_profile") !in acceptedProfiles))
                                throw IllegalStateException("服务端协议不符")
                            val session = message.getString("session")
                            val dual = message.optJSONObject("dual")
                            if (dual == null || dual.getString("protocol") != TouchModePolicy.PROTOCOL ||
                                dual.optString("mode_switch_policy") != TouchModePolicy.POLICY)
                                throw IllegalStateException("双设备协议不符")
                            val mode = if (dual == null || dual.isNull("mode")) null else dual.getString("mode")
                            if (mode != null && mode !in setOf("DOG", "ARM"))
                                throw IllegalStateException("未知控制对象")
                            val modeEpoch = dual?.getLong("mode_epoch")
                            val pendingMode = if (dual == null || dual.isNull("pending_mode")) null else dual.getString("pending_mode")
                            val gripperJson = dual?.optJSONObject("gripper")
                            fun gripperValue(key: String): String? =
                                if (gripperJson == null || gripperJson.isNull(key)) null
                                else gripperJson.opt(key)?.toString()
                            val gripper = GripperUiState(
                                available = gripperJson?.optBoolean("available", false) == true,
                                ready = gripperJson?.optBoolean("ready", false) == true,
                                busy = gripperJson?.optBoolean("busy", false) == true,
                                state = gripperJson?.optString("state", "OFFLINE") ?: "OFFLINE",
                                reason = gripperValue("reason"), position = gripperValue("position"),
                                currentForce = gripperValue("current_force"), error = gripperValue("error"),
                                canInitialize = gripperJson?.optBoolean("can_initialize", false) == true,
                            )
                            if (reply != null && reply!!.session != session) throw IllegalStateException("服务端会话变化")
                            val phase = message.getString("phase")
                            val action = message.optString("action")
                            val arm = dual?.optJSONObject("arm")
                            val stow = ArmStowStatusJson.parse(dual)
                            val limitRecovery = ArmLimitRecoveryStatusJson.parse(dual)
                            val orientationSupported = arm != null && arm.optString("orientation_policy") == TouchModePolicy.ORIENTATION_POLICY &&
                                arm.opt("orientation_enabled") is Boolean && arm.opt("orientation_pending_neutral") is Boolean
                            val backend = dual?.optJSONObject("backend")
                            val modeUi = PostureUiState(
                                mode = mode, pendingMode = pendingMode, touchSupported = true,
                                controlEnabled = dual.optBoolean("control_enabled", false),
                                activationPending = dual.optBoolean("touch_activation_pending", false),
                                reason = dual.optString("reason").takeIf { it.isNotBlank() },
                                fault = if (backend == null || backend.isNull("fault")) null else backend.optString("fault"),
                            )
                            val rid = message.getLong("request_id")
                            synchronized(this@PostureClient) {
                                if (TouchModePolicy.finishesRequest(awaiting, rid, action, phase)) awaiting = 0
                            }
                            val envelopeText = if (continuousEnabled) {
                                val envelope = message.getJSONObject("continuous_feedback_envelope")
                                val limits = listOf("x_m_s", "y_m_s", "yaw_rad_s").map { envelope.getDouble(it) }
                                if (limits.any { !it.isFinite() || it <= 0.0 } || envelope.getString("source").isBlank())
                                    throw IllegalStateException("Invalid control envelope")
                                val policy = envelope.getString("policy")
                                if (policy !in setOf("warn", "stop")) throw IllegalStateException("Unknown control envelope policy")
                                "X=${limits[0]} m/s  Y=${limits[1]} m/s  Yaw=${limits[2]} rad/s ($policy)"
                            } else "--"
                            val detail = listOfNotNull(
                                modeUi.text,
                                message.optString("reason").takeIf { it.isNotBlank() && it != modeUi.text },
                                arm?.optString("reason")?.takeIf { it.isNotBlank() && !modeUi.controlEnabled && !modeUi.busy },
                                stow.text.takeIf { mode == "ARM" },
                                limitRecovery.text.takeIf { mode == "ARM" && limitRecovery.relevant },
                            ).distinct().joinToString("\n")
                            reply = Reply(
                                session = session, ticket = message.getString("ticket"), at = SystemClock.elapsedRealtime(),
                                ticketAgeMs = message.optJSONObject("input_diagnostics")?.optDouble("ticket_age_ms", Double.NaN)
                                    ?.takeIf { it.isFinite() && it >= 0.0 },
                                canStand = message.getBoolean("can_stand"), canLie = message.getBoolean("can_lie"),
                                canTrial = message.optBoolean("can_trial", false), canTeleop = message.optBoolean("can_teleop", false),
                                canStopTeleop = message.optBoolean("can_stop_teleop", false), requestId = rid,
                                phase = phase, text = detail, envelopeText = envelopeText,
                                mode = mode, modeEpoch = modeEpoch, dual = true, pendingMode = pendingMode,
                                canWake = message.optBoolean("can_wake", false),
                                canGripperOpen = message.optBoolean("can_gripper_open", false),
                                canGripperClose = message.optBoolean("can_gripper_close", false), gripper = gripper,
                                canSelectDog = message.optBoolean("can_select_dog", false),
                                canSelectArm = message.optBoolean("can_select_arm", false),
                                touchSupported = true, controlEnabled = modeUi.controlEnabled,
                                activationPending = modeUi.activationPending, modeReason = modeUi.text,
                                canSetArmOrientation = message.optBoolean("can_set_arm_orientation", false),
                                orientationSupported = orientationSupported,
                                orientationEnabled = orientationSupported && arm?.optBoolean("orientation_enabled", false) == true,
                                orientationPendingNeutral = orientationSupported && arm?.optBoolean("orientation_pending_neutral", false) == true,
                                canArmStow = message.opt("can_arm_stow") == true, stow = stow,
                                canArmLimitRecover = message.opt("can_arm_limit_recover") == true,
                                limitRecovery = limitRecovery,
                            )
                        }
                    } catch (_: SocketTimeoutException) { }
                }
            } catch (e: Exception) {
                notice = "控制连接已断开：${e.message}。重新连接后，点按控制对象继续。"
            } finally {
                running = false
                releaseWifiLock()
                socket?.close()
                worker.shutdown()
            }
        }
    }

    fun stop() {
        running = false
        releaseWifiLock()
        pending = null
        socket?.close()
        worker.shutdownNow()
        notice = "控制连接已断开"
    }
}
