package com.example.m20remoteprobe

import android.content.Context
import android.net.Network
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

/** Paired posture, bounded trials and explicitly armed continuous teleop. No request retry. */
class PostureClient(private val appContext: Context, private val network: Network, private val host: String,
                    private val token: String) {
    private data class Sample(val channels: IntArray?, val at: Long?)
    private data class Reply(val session: String, val ticket: String, val at: Long,
                             val canStand: Boolean, val canLie: Boolean, val canTrial: Boolean,
                             val canTeleop: Boolean, val canStopTeleop: Boolean, val canConfirmStopped: Boolean, val requestId: Long,
                             val phase: String, val text: String, val envelopeText: String,
                             val mode: String?, val modeEpoch: Long?, val dual: Boolean, val pendingMode: String?,
                             val canWake: Boolean,
                             val canGripperOpen: Boolean, val canGripperClose: Boolean,
                             val gripper: GripperUiState)
    private data class Request(val action: String, val id: Long, val at: Long,
                               val mode: String?, val modeEpoch: Long?)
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
    val continuousEnvelopeText: String get() = reply?.envelopeText ?: "尚未收到服务端保护参数，不能开启遥控。"
    val armMode: Boolean get() = reply?.mode == "ARM"
    val dualControl: Boolean get() = reply?.dual == true
    val pendingMode: String? get() = reply?.pendingMode
    val selectedMode: String? get() = reply?.mode
    val controlContext: String get() = reply?.let { "${it.session}:${it.mode}:${it.modeEpoch}" } ?: "disconnected"
    val gripperNeedsInitialization: Boolean get() = reply?.gripper?.needsInitialization == true
    val gripperStatus: String get() {
        val r = reply ?: return "夹爪：等待服务反馈"
        if (!running || SystemClock.elapsedRealtime()-r.at !in 0L..500L)
            return "夹爪：通信未就绪，当前状态未知；不会自动重发开合动作。"
        return r.gripper.text
    }

    fun update(channels: IntArray?, at: Long?) { sample = Sample(channels?.copyOf(), at) }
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
        if (action == "teleop-stop") return running && pending == null && r.canStopTeleop &&
            SystemClock.elapsedRealtime()-r.at in 0L..300L
        if (action == "confirm-stopped") return running && pending == null && neutralNow() &&
            r.canConfirmStopped && SystemClock.elapsedRealtime()-r.at in 0L..300L
        return running && awaiting == 0L && pending == null && neutralNow() &&
            SystemClock.elapsedRealtime()-r.at in 0L..300L &&
            when (action) { "stand" -> r.canStand; "lie-down" -> r.canLie; "wake" -> r.canWake;
                "stick-test", "stick-side", "stick-turn" -> r.canTrial;
                "gripper-open" -> r.gripper.permits(r.mode, r.pendingMode, r.canGripperOpen);
                "gripper-close" -> r.gripper.permits(r.mode, r.pendingMode, r.canGripperClose);
                "gripper-initialize" -> r.gripper.permitsInitialization(r.mode, r.pendingMode, r.canGripperOpen);
                "teleop-start" -> r.canTeleop; else -> false }
    }

    @Synchronized fun request(action: String, expectedContext: String? = null): Boolean {
        requestFailureNotice = null
        val r = reply ?: return false
        if (expectedContext != null && expectedContext != "${r.session}:${r.mode}:${r.modeEpoch}") return false
        if (!canRequest(action)) return false
        val id = ++nextId
        awaiting = id
        pending = Request(action, id, SystemClock.elapsedRealtime(), r.mode, r.modeEpoch)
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
        notice = "连接 mini PC $host:5006；不会自动开启遥控或重发动作"
        worker.execute {
            try {
                val transport = Socket()
                socket = transport
                if (!running) return@execute
                network.bindSocket(transport)
                transport.connect(InetSocketAddress(host, 5006), 2000)
                acquireWifiLock()
                transport.soTimeout = 50
                transport.tcpNoDelay = true
                val output = transport.getOutputStream()
                fun send(value: JSONObject) {
                    output.write((value.toString()+"\n").toByteArray(Charsets.UTF_8))
                    output.flush()
                }
                send(JSONObject().put("type", "m20_posture_hello_v1").put("token", token)
                    .put("control_protocol", "m20-realman-dual-v1"))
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
                            .put("valid", valid).put("sample_age_ms", age ?: JSONObject.NULL)
                            .put("axes", if (valid) JSONArray(G20Channels.axes(ch!!).map { it.normalized.toDouble() }) else JSONArray())
                            .put("pressed", if (valid) JSONArray(G20Channels.pressed(ch!!)) else JSONArray())
                        val request = pending
                        if (request != null) {
                            // Consume before write. Never repeat even if write succeeds only partially.
                            pending = null
                            if (now-request.at > 300 || (request.action != "teleop-stop" && !neutralNow()) || now-r.at > 300) {
                                awaiting = 0
                                notice = "请求在发送前过期/未回中，没有发送"
                                requestFailureNotice = "请求 #${request.id} 未发送：发送前已过期、未回中或反馈延迟。此前的“已提交”仅表示进入本机队列；请查看当前状态后重新操作。"
                            } else {
                                packet.put("request", JSONObject().put("id", request.id).put("action", request.action)
                                    .put("mode", request.mode ?: JSONObject.NULL)
                                    .put("mode_epoch", request.modeEpoch ?: JSONObject.NULL))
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
                            val expectedProfile = if (continuousEnabled) "xyz-continuous-v4-human-stop" else "xyz-single-axis-v4-side-turn50"
                            if (message.getString("type") != "m20_posture_status_v1" ||
                                (trialEnabled && message.optString("walking_profile") != expectedProfile))
                                throw IllegalStateException("服务端协议不符")
                            val session = message.getString("session")
                            val dual = message.optJSONObject("dual")
                            if (dual != null && dual.getString("protocol") != "m20-realman-dual-v1")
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
                            val trial = message.optJSONObject("trial")
                            val arm = dual?.optJSONObject("arm")
                            val backend = dual?.optJSONObject("backend")
                            val postureConfirmationPending = message.optBoolean("posture_timeout_pending") ||
                                !message.isNull("posture_confirmation_blocker") ||
                                (phase == "STABLE" && action in setOf("stand", "lie-down") &&
                                    message.optBoolean("can_confirm_stopped"))
                            val uiState = PostureUiState(pendingMode, arm?.optString("phase"),
                                backend?.optBoolean("can_confirm_fault") == true,
                                trial?.optBoolean("needs_stop_confirmation") == true,
                                postureConfirmationPending)
                            val activeTeleopText = if (phase != "TRIAL") null else when {
                                pendingMode != null -> null
                                mode == "ARM" && arm?.optString("phase") == "ACTIVE" ->
                                    if (arm.optBoolean("input_paused")) "机械臂输入短暂延迟：已暂停输出；待反馈恢复后回中再推杆。"
                                    else "机械臂连续遥控已开启；松杆停止输出，保持遥控开启。"
                                mode != "ARM" && trial?.optBoolean("continuous") == true &&
                                    trial.optString("phase") in setOf("ARMED", "ACTIVE") ->
                                    if (trial.optBoolean("input_paused")) "机器狗输入短暂延迟：已暂停输出；待反馈恢复后回中再推杆。"
                                    else "机器狗连续遥控已开启；松杆停止输出，保持遥控开启。"
                                else -> null
                            }
                            val rid = message.getLong("request_id")
                            if (rid == awaiting && (phase in setOf("STABLE", "REJECTED") ||
                                (phase == "TRIAL" && message.optString("action") == "teleop-start"))) awaiting = 0
                            val phaseText = if (message.optString("action") in setOf("gripper-open", "gripper-close", "gripper-initialize"))
                                "夹爪请求：以夹爪面板的执行状态为准"
                            else if (activeTeleopText != null) activeTeleopText
                            else if (!message.getBoolean("enabled")) "机器狗姿态动作：禁用" else when (phase) {
                                "CHECKING" -> "检查中（未发送）"
                                "EXECUTING" -> "动作执行中"
                                "TRIAL" -> if (message.optJSONObject("trial")?.optBoolean("needs_stop_confirmation") == true)
                                    "零指令保持中：等待现场确认停稳"
                                    else if (message.optJSONObject("trial")?.optBoolean("continuous") == true) "连续遥控（先关闭并停稳才能起趴）" else "单次推杆试验"
                                "STABLE" -> if (message.optString("action") == "confirm-stopped") "现场确认已接受：待命，未开启运动" else "姿态反馈稳定，请现场确认"
                                "UNKNOWN" -> "结果未知：禁止重试，需现场检查"
                                "REJECTED" -> "请求未执行"
                                else -> "实机姿态服务已连接"
                            }
                            val lastReply = SystemClock.elapsedRealtime()
                            val height = if (message.isNull("height")) "未知" else
                                String.format(java.util.Locale.US, "%.3f m", message.getDouble("height"))
                            val health = if (message.isNull("health")) "正常" else message.getString("health")
                            val confirmationText = if (trial?.optBoolean("needs_stop_confirmation") == true)
                                "\n请观察实体是否已停稳，再点击“现场已确认停稳”。速度估计仅供参考：${message.opt("velocity_reference")}" +
                                    if (message.optBoolean("can_confirm_stopped")) "" else "\n确认暂不可用：${message.opt("confirmation_blocker")}"
                                else if (message.optBoolean("manual_still_valid")) "\n现场确认有效：15秒内单独开启遥控或趴下；偏杆/断联取消确认。" else ""
                            val envelopeText = if (continuousEnabled) {
                                val envelope = message.getJSONObject("continuous_feedback_envelope")
                                val limits = listOf("x_m_s", "y_m_s", "yaw_rad_s").map { envelope.getDouble(it) }
                                if (limits.any { !it.isFinite() || it <= 0.0 } || envelope.getString("source").isBlank())
                                    throw IllegalStateException("连续模式保护参数无效")
                                val policy = envelope.getString("policy")
                                if (policy !in setOf("warn", "stop")) throw IllegalStateException("反馈阈值策略未知")
                                val label = if (policy == "warn") "低速参考值（超出仅提示，不停车）" else "已配置的反馈停车阈值"
                                "$label：前后 ${limits[0]} m/s、侧移 ${limits[1]} m/s、转向 ${limits[2]} rad/s。\n来源：${envelope.getString("source")}\n无厂家物理速度上限保证；仍检查反馈有效性、姿态、故障及断联。"
                            } else "连续模式未开放"
                            val diagnostic = trial?.optJSONObject("stop_input_diagnostics")
                            val speedWarnings = trial?.optJSONArray("speed_warnings")
                            val speedText = if (speedWarnings == null || speedWarnings.length() == 0) "" else
                                "\n速度参考提示：" + (0 until speedWarnings.length()).joinToString("；") { speedWarnings.getString(it) }
                            val diagnosticText = if (diagnostic == null) "" else
                                "\n停止时输入：SDK年龄=${diagnostic.opt("sample_age_ms")} ms，票据年龄=${diagnostic.opt("ticket_age_ms")} ms，收包间隔=${diagnostic.opt("receive_gap_ms")} ms，距末次收包=${diagnostic.opt("last_receive_age_ms")} ms"
                            val trialText = if (trial == null) "" else
                                "\n推杆=${trial.optString("phase")} 轴=${trial.optString("axis")}：${trial.optString("reason")}" +
                                (if (trial.isNull("stop_cause")) "" else "\n停止原因：${trial.optString("stop_cause")}") +
                                "\n输出比例 X=${trial.opt("x")} Y=${trial.opt("y")} Yaw=${trial.opt("yaw")}" +
                                "\n实测峰值 X=${trial.opt("peak_x")} Y=${trial.opt("peak_y")} m/s；转向=${trial.opt("peak_yaw")} rad/s"
                            val dualText = if (dual == null) "" else {
                                val arm = dual.getJSONObject("arm")
                                val backend = dual.getJSONObject("backend")
                                val target = if (dual.isNull("pending_mode")) "" else " → 待切换 ${dual.getString("pending_mode")}"
                                "控制对象：${mode ?: "未选择"}$target\n${dual.getString("reason")}\n" +
                                    (if (pendingMode == null) "" else "下一步：点击下方“确认切换”按钮；确认后才会显示对应遥控开启按钮。\n") +
                                    (if (dual.isNull("switch_cancel_reason")) "" else
                                        "上次切换取消：${dual.getString("switch_cancel_reason")}\n输入诊断：${dual.opt("cancel_diagnostics")}\n") +
                                    "回中，组合键按住0.6秒后松开：L1+R1 机器狗；L2+R2 机械臂。\n" +
                                    "机械臂：左杆X/Y，右杆Z/偏航；按住L1后左杆滚转/俯仰，右杆偏航。L1按放后先回中。\n" +
                                    "臂后端：${backend.getString("name")}\n" +
                                    uiState.confirmationBlockerText(if (dual.isNull("confirmation_blocker")) null else
                                        dual.getString("confirmation_blocker")) +
                                    (if (backend.isNull("fault")) "" else "臂状态异常：${backend.getString("fault")}\n") +
                                    (if (backend.isNull("joint_enabled")) "" else
                                        "关节使能：${backend.getJSONArray("joint_enabled")}；错误码：${backend.getJSONArray("joint_errors")}\n") +
                                    "臂遥控：${arm.getString("phase")} / ${arm.getString("reason")}\n" +
                                    "臂速度档：${if (arm.optString("speed_profile") == "device") "设备配置" else "低速"}；平移上限 ${arm.optDouble("linear_speed_m_s", 0.03)} m/s，旋转上限 ${arm.optDouble("angular_speed_rad_s", 0.12)} rad/s\n" +
                                    (if (dual.isNull("arm_stop_diagnostics")) "" else
                                        "停止时输入：${dual.getJSONObject("arm_stop_diagnostics")}\n") +
                                    "末端速度 [X,Y,Z,滚转,俯仰,偏航]：${arm.getJSONArray("twist")}\n" +
                                    (if (backend.getBoolean("simulation") && backend.has("command_count"))
                                        "影子输出累计：${backend.getLong("command_count")}（未发送给实体）\n" else "") +
                                    "${if (backend.getBoolean("simulation")) "机械臂仅预览，不会运动；狗侧是否实控见下方。\n" else "机械臂已配置实体输出：选择ARM并单独开启后才会运动。\n"}"
                            }
                            reply = Reply(session, message.getString("ticket"), lastReply,
                                message.getBoolean("can_stand"), message.getBoolean("can_lie"), message.optBoolean("can_trial", false),
                                message.optBoolean("can_teleop", false), message.optBoolean("can_stop_teleop", false), message.optBoolean("can_confirm_stopped", false), rid, phase,
                                dualText + (if (!message.optBoolean("input_fresh", true)) "上行心跳中断/延迟：动作禁用，等待恢复\n" else "") +
                                "$phaseText\n${message.getString("reason")}\n状态=${message.opt("state")} 高度=$height\n机器狗动作检查=$health" +
                                (if (message.optInt("sleep", -1) == 1) "\n机器狗已休眠：选择DOG后点击唤醒，再单独起立。" else "") + confirmationText + trialText + speedText + diagnosticText +
                                (if (continuousEnabled) "\n连续模式可用：无单次时长限制；每轴上限100%，平移合成幅值≤100%，缓升50个百分点/秒。STOP/断联后需重新开启。\n$envelopeText"
                                else if (trialEnabled) "\n单轴、单次1秒；前后缓升10个百分点/秒，最多约10%；侧移/转向缓升50个百分点/秒、上限50%；保留速度保护"
                                else "\n机器狗推杆输出关闭；软件 STOP 不是硬件急停"), envelopeText, mode, modeEpoch, dual != null, pendingMode,
                                message.optBoolean("can_wake", false),
                                message.optBoolean("can_gripper_open", false),
                                message.optBoolean("can_gripper_close", false), gripper)
                        }
                    } catch (_: SocketTimeoutException) { }
                }
            } catch (e: Exception) {
                notice = "实机连接已断开：${e.message}。可点击重新连接；只恢复通信，不重发动作。已下发动作不会撤销，请现场确认。"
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
        notice = "实机连接已断开；已下发动作不会因此撤销，请现场确认。"
    }
}
