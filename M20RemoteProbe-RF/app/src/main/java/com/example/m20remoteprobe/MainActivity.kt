package com.example.m20remoteprobe

import android.os.Bundle
import android.widget.Toast
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.widget.Button
import android.widget.EditText
import android.widget.TextView
import android.view.WindowManager
import android.view.View
import androidx.appcompat.app.AlertDialog
import androidx.activity.enableEdgeToEdge
import androidx.activity.OnBackPressedCallback
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsControllerCompat
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import com.skydroid.rcsdk.KeyManager
import com.skydroid.rcsdk.RCSDKManager
import com.skydroid.rcsdk.common.DeviceType
import com.skydroid.rcsdk.common.callback.CompletionCallbackWith
import com.skydroid.rcsdk.common.error.SkyException
import com.skydroid.rcsdk.key.RemoteControllerKey
import java.util.Locale

class MainActivity : AppCompatActivity() {
    private var controlEndpoint: TeleopEndpoint? = null
    private val handler = Handler(Looper.getMainLooper())
    private val probe get() = application as ProbeApplication
    private lateinit var statusText: TextView
    private lateinit var axesText: TextView
    private lateinit var keysText: TextView
    private lateinit var rawText: TextView
    private lateinit var udpText: TextView
    private lateinit var targetIp: EditText
    private lateinit var targetPort: EditText
    private lateinit var recorder: RecordingPanel
    private lateinit var home: CameraHomePanel
    private lateinit var previews: PreviewFrameClient
    private var foregroundUi = false
    private val homePoll = object : Runnable {
        override fun run() {
            if (!foregroundUi) return
            renderDashboard()
            handler.postDelayed(this, 250)
        }
    }
    @Volatile private var udp: UdpProbe? = null
    @Volatile private var posture: PostureClient? = null
    private var actionNotice = "先连接控制，再触摸选择机器狗或机械臂"
    private var udpNotice = "未启动；填写接收电脑的局域网 IP，约 10 包/秒，仅测试"
    @Volatile private var active = false
    private var lastReceivedAt: Long? = null
    private var channelData: IntArray? = null
    private var received = 0L
    private var detail = "点击开始读取；本机接口连接不代表机器狗无线链路连接。"
    private val sampler: ChannelPoller by lazy {
        ChannelPoller(SystemClock::elapsedRealtime, { probe.connected }, { callback ->
            check(RCSDKManager.getDeviceType() == DeviceType.G20) { "SDK 尚未识别为 G20" }
            KeyManager.get(RemoteControllerKey.KeyChannels, object : CompletionCallbackWith<IntArray> {
                override fun onSuccess(value: IntArray?) = callback(value, null)
                override fun onFailure(e: SkyException) = callback(null, "读取失败：${e.message}")
            })
        }, { sample ->
            posture?.update(sample.channels, sample.at)
            udp?.update(sample.channels, sample.at)
        }, { reason ->
            handler.post { if (active && !sampler.running) stopReading(reason) }
        })
    }

    private val poll = object : Runnable {
        override fun run() {
            if (!active) return
            if (findViewById<View>(R.id.diagnosticsOverlay).visibility == View.VISIBLE) render()
            if (active) handler.postDelayed(this, 100)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        setContentView(R.layout.activity_probe)
        home = findViewById(R.id.cameraHome)
        WindowCompat.getInsetsController(window, window.decorView).apply {
            systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
            hide(WindowInsetsCompat.Type.systemBars())
        }
        ViewCompat.setOnApplyWindowInsetsListener(findViewById(R.id.main)) { v, insets ->
            val systemBars = insets.getInsets(WindowInsetsCompat.Type.systemBars())
            v.setPadding(systemBars.left, systemBars.top, systemBars.right, systemBars.bottom)
            insets
        }
        statusText = findViewById(R.id.statusText)
        axesText = findViewById(R.id.axesText)
        keysText = findViewById(R.id.keysText)
        rawText = findViewById(R.id.rawText)
        udpText = findViewById(R.id.udpText)
        targetIp = findViewById(R.id.targetIp)
        targetPort = findViewById(R.id.targetPort)
        val prefs = getSharedPreferences("probe", MODE_PRIVATE)
        targetIp.setText(prefs.getString("host", "192.168.11.1"))
        targetPort.setText(prefs.getInt("port", 5005).toString())
        val recordingButton = findViewById<Button>(R.id.showRecorder)
        recorder = RecordingPanel(this, recordingButton, ::recoverRecordingConnection)
        home.setPreviewEnabled(prefs.getBoolean("preview_enabled", true))
        recorder.setPreviewEnabled(home.previewEnabled)
        recordingButton.setOnClickListener {
            try {
                prepareEndpoint(
                    ProbeDestination.parse(targetIp.text.toString(), "5006").host,
                    allowRecordingRecovery = true,
                )
                recorder.show()
            } catch (e: Exception) {
                AlertDialog.Builder(this).setTitle("无法打开数据采集")
                    .setMessage(e.message).setPositiveButton("关闭", null).show()
            }
        }
        findViewById<Button>(R.id.showNetworkInfo).setOnClickListener {
            val details = try { TeleopNetwork.describe(this) }
                catch (e: Exception) { "无法读取网络信息：${e.message}" }
            val selected = controlEndpoint?.let { "已选连接：${it.description}\n目标：${it.host}\n\n" }.orEmpty()
            AlertDialog.Builder(this).setTitle("连接网络信息")
                .setMessage(selected + details)
                .setPositiveButton("关闭", null).show()
        }
        findViewById<Button>(R.id.addToHome).setOnClickListener { addToHome() }
        findViewById<Button>(R.id.startReading).setOnClickListener { startReading() }
        findViewById<Button>(R.id.stopReading).setOnClickListener { stopReading("已手动停止读取") }
        findViewById<Button>(R.id.startUdp).setOnClickListener { startUdp() }
        findViewById<Button>(R.id.stopUdp).setOnClickListener {
            stopUdp()
            render()
        }
        findViewById<Button>(R.id.standPreview).setOnClickListener {
            requestPosture("stand", "起立")
        }
        findViewById<Button>(R.id.lieDownPreview).setOnClickListener {
            requestPosture("lie-down", "趴下")
        }
        findViewById<Button>(R.id.wakeDog).setOnClickListener {
            requestPosture("wake", "退出休眠")
        }
        findViewById<Button>(R.id.stickTrial).setOnClickListener {
            requestStickTrial("stick-test", "前后", "左杆前后")
        }
        findViewById<Button>(R.id.stickSideTrial).setOnClickListener {
            requestStickTrial("stick-side", "侧移", "左杆左右")
        }
        findViewById<Button>(R.id.stickTurnTrial).setOnClickListener {
            requestStickTrial("stick-turn", "转向", "右杆左右")
        }
        findViewById<Button>(R.id.startTeleop).setOnClickListener {
            requestControlTarget(if (posture?.armMode == true) "ARM" else "DOG")
        }
        findViewById<Button>(R.id.stopTeleop).setOnClickListener {
            actionNotice = if (posture?.request("teleop-stop") == true)
                "停止请求已提交；重新控制时触摸目标模式"
            else "关闭请求未提交；请回中，通信异常时依赖失联保护，危险时使用硬件急停。"
            render()
        }
        findViewById<Button>(R.id.openGripper).setOnClickListener {
            requestGripper(if (posture?.gripperNeedsInitialization == true) "gripper-initialize" else "gripper-open")
        }
        findViewById<Button>(R.id.closeGripper).setOnClickListener { requestGripper("gripper-close") }
        findViewById<Button>(R.id.connectPosture).setOnClickListener { connectPosture() }
        findViewById<Button>(R.id.disconnectPosture).setOnClickListener { disconnectPosture(); render() }
        previews = PreviewFrameClient(recorder::readPreview, { recorder.previewRevision },
            { stream, bitmap ->
                if (foregroundUi && home.previewEnabled) {
                    home.showFrame(stream, bitmap)
                    recorder.showPreview(stream, bitmap)
                }
            },
            home::showUnavailable,
            { PreviewDemand(home.primaryStream, home.isPipVisible || recorder.wantsPreview, posture?.previewPressure ?: 0) })
        home.modeDog.setOnClickListener { requestControlTarget("DOG") }
        home.modeArm.setOnClickListener { requestControlTarget("ARM") }
        home.armOrientation.setOnClickListener { requestArmOrientation() }
        home.armStow.setOnClickListener { requestArmStow() }
        home.armLimitRecovery.setOnClickListener { requestArmLimitRecovery() }
        home.stop.setOnClickListener { findViewById<Button>(R.id.stopTeleop).performClick() }
        home.connect.setOnClickListener {
            if (posture?.isRunning == true) {
                stopReading("已断开控制连接")
            } else {
                if (!active) startReading()
                connectPosture(allowRecordingRecovery = true)
                previews.stop()
                if (foregroundUi && home.previewEnabled) previews.start()
            }
            render()
        }
        home.record.setOnClickListener { recordingButton.performClick() }
        home.previewToggle.setOnClickListener { setPreviewEnabled(!home.previewEnabled) }
        home.stand.setOnClickListener { findViewById<Button>(R.id.standPreview).performClick() }
        home.lieDown.setOnClickListener { findViewById<Button>(R.id.lieDownPreview).performClick() }
        home.wake.setOnClickListener { findViewById<Button>(R.id.wakeDog).performClick() }
        home.openGripper.setOnClickListener { findViewById<Button>(R.id.openGripper).performClick() }
        home.closeGripper.setOnClickListener { findViewById<Button>(R.id.closeGripper).performClick() }
        home.settings.setOnClickListener { findViewById<View>(R.id.diagnosticsOverlay).visibility = View.VISIBLE; render() }
        findViewById<Button>(R.id.closeSettings).setOnClickListener {
            findViewById<View>(R.id.diagnosticsOverlay).visibility = View.GONE
        }
        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                val panel = findViewById<View>(R.id.diagnosticsOverlay)
                if (panel.visibility == View.VISIBLE) panel.visibility = View.GONE
                else {
                    isEnabled = false
                    onBackPressedDispatcher.onBackPressed()
                    isEnabled = true
                }
            }
        })
        render()
    }

    private fun setPreviewEnabled(enabled: Boolean) {
        // Global preview preference never changes recording or robot-control state.
        home.setPreviewEnabled(enabled)
        recorder.setPreviewEnabled(enabled)
        getSharedPreferences("probe", MODE_PRIVATE).edit().putBoolean("preview_enabled", enabled).apply()
        previews.stop()
        if (enabled && foregroundUi) previews.start()
    }

    private fun requestControlTarget(mode: String) {
        val client = posture
        val action = if (mode == "ARM") "select-arm" else "select-dog"
        actionNotice = if (client != null && client.request(action, client.controlContext))
            "正在切换到${if (mode == "ARM") "机械臂" else "机器狗"}，等待服务反馈"
        else "暂不能切换，请检查连接、摇杆回中状态和服务反馈"
        render()
    }

    private fun requestArmStow() {
        val client = posture ?: return
        actionNotice = if (client.request(ArmStowUiState.ACTION, client.controlContext))
            "收纳请求已提交，等待服务端执行状态"
        else "收纳请求未提交：${client.armStowState.text}"
        render()
    }

    private fun requestArmOrientation() {
        val client = posture ?: return
        val enabled = !client.armOrientationEnabled
        actionNotice = if (client.requestArmOrientation(enabled, client.controlContext))
            "正在切换机械臂${if (enabled) "姿态" else "平移"}控制，等待服务反馈"
        else "暂不能切换机械臂映射，请检查 ARM 控制和连接状态"
        render()
    }

    private fun requestArmLimitRecovery() {
        val client = posture ?: return
        actionNotice = if (client.request(ArmLimitRecoveryUiState.ACTION, client.controlContext))
            "超限恢复请求已提交，等待服务端执行状态"
        else "超限恢复未提交：${client.armLimitRecoveryState.text}"
        render()
    }

    private fun renderDashboard() {
        if (!::home.isInitialized || !::recorder.isInitialized) return
        val client = posture
        val connected = client?.hasFreshFeedback == true
        val inputReady = active && probe.connected
        val stow = client?.armStowState ?: ArmStowUiState()
        val limitRecovery = client?.armLimitRecoveryState ?: ArmLimitRecoveryUiState()
        home.updateControl(client?.selectedMode, connected, client?.modeSwitchBusy == true,
            client?.teleopActive == true,
            client?.requestFailureNotice ?: if (client?.modeSwitchBusy == true)
                client?.modeSwitchReason.orEmpty()
            else if (client?.armOrientationPendingNeutral == true)
                "已选择${if (client.armOrientationEnabled) "姿态" else "平移"}控制，请将两个摇杆回中"
            else if (client?.armMode == true && (limitRecovery.blocksArmActions ||
                (!stow.active && ((client.teleopActive != true && limitRecovery.relevant) ||
                    actionNotice.startsWith("超限恢复")))))
                limitRecovery.noticeText
            else if (client?.armMode == true && (stow.active ||
                (actionNotice.startsWith("收纳") && (!stow.available || stow.phase in setOf("COMPLETED", "CANCELLED", "FAILED")))))
                stow.text
            else if (connected && (actionNotice.startsWith("正在连接") || actionNotice.startsWith("正在切换到") ||
                actionNotice.startsWith("正在切换机械臂") && client?.canRequest(TouchModePolicy.ORIENTATION_ACTION) == true))
                client?.modeSwitchReason.orEmpty() else actionNotice, transportRunning = client?.isRunning == true)
        home.modeDog.isEnabled = inputReady && client?.canRequest("select-dog") == true
        home.modeArm.isEnabled = inputReady && client?.canRequest("select-arm") == true
        home.stop.isEnabled = client?.canRequest("teleop-stop") == true
        home.connect.isEnabled = probe.initialized
        home.stand.isEnabled = inputReady && client?.canRequest("stand") == true
        home.lieDown.isEnabled = inputReady && client?.canRequest("lie-down") == true
        home.wake.isEnabled = inputReady && client?.canRequest("wake") == true
        val initialize = client?.gripperNeedsInitialization == true
        home.openGripper.text = if (initialize) "初始化并打开" else "打开夹爪"
        home.openGripper.isEnabled = inputReady && client?.canRequest(if (initialize) "gripper-initialize" else "gripper-open") == true
        home.closeGripper.isEnabled = inputReady && client?.canRequest("gripper-close") == true
        home.armOrientation.isEnabled = inputReady && client?.canRequest(TouchModePolicy.ORIENTATION_ACTION) == true
        home.armStow.isEnabled = inputReady && client?.canRequest(ArmStowUiState.ACTION) == true
        home.armLimitRecovery.isEnabled = inputReady && client?.canRequest(ArmLimitRecoveryUiState.ACTION) == true
        home.updateArmStow(stow)
        home.updateArmLimitRecovery(limitRecovery)
        home.updateArmOrientation(
            if (connected && client?.armMode == true && client.armOrientationSupported) client.armOrientationEnabled else null,
            client?.armOrientationPendingNeutral == true)
        home.updateRecording(findViewById<Button>(R.id.showRecorder).text.toString())
        home.updateBattery(recorder.batteryState)
        home.refreshEnabledStates()
        home.expireOldFrames()
    }

    private fun requestGripper(action: String) {
        val client = posture ?: return
        val context = client.controlContext
        val initialize = action == "gripper-initialize"
        val label = if (initialize) "初始化并打开" else if (action == "gripper-open") "打开" else "闭合"
        fun submit() {
            actionNotice = if (posture?.request(action, context) == true)
                "夹爪${label}请求已提交；等待完成反馈，不自动重复。"
            else "夹爪请求未提交：请将摇杆回中、松开按键，并检查 ARM 模式和夹爪状态。"
            render()
        }
        // A deliberate tap submits once; current mode/epoch and readiness are
        // rechecked by PostureClient and the backend before any command executes.
        submit()
    }

    private fun addToHome() {
        if (active || posture != null || udp != null) {
            Toast.makeText(this, "请先停止读取并断开连接，再设置桌面图标。", Toast.LENGTH_LONG).show()
            return
        }
        AlertDialog.Builder(this)
            .setTitle("添加桌面图标")
            .setMessage("返回主屏幕，向上滑动打开应用列表，长按“M20 遥控”并拖到桌面。这样显示的是单个应用图标。已有图标时可直接使用，无需重复添加。")
            .setPositiveButton("知道了", null).show()
    }

    private fun requestStickTrial(action: String, label: String, stick: String) {
            val rampDescription = if (action == "stick-test")
                "前后参数不变：比例上限40%，每秒10个百分点缓升，单次1秒实际最多约10%。"
            else
                "侧移/转向：比例上限50%，每秒50个百分点缓升，持续满推杆时1秒内逐步达到约50%；轻推时按杆量输出。"
            AlertDialog.Builder(this)
                .setTitle("开启一次${label}实测？")
                .setMessage("先站稳、全部摇杆回中、松开按键。确认地面平整、四周及转动扫过范围和线缆已清空、硬件急停在手。\n检查通过后20秒内，只推${stick}，其余轴不动，不斜推。无需R1。${rampDescription}比例不是速度单位，单次最多1秒，到时立即发零指令。\n反馈保护不变：前后0.20 m/s、侧移0.08 m/s、转向0.15 rad/s；超限取消，可能在达到目标比例前停止，这不是物理速度保证。松杆、换向、STOP、断连均结束本次试验，不自动恢复。新方向首次只短推一次，核对实际方向并等待停稳。")
                .setNegativeButton("取消", null)
                .setPositiveButton("现场安全，开启一次试验") { _, _ ->
                    actionNotice = if (posture?.request(action) == true)
                        "${label}试验申请已提交；等待 ARMED 后只推${stick}。结束后先观察反馈，不重复试验。"
                    else "未提交：需站稳、回中、通信新鲜且服务允许试验。"
                    render()
                }.show()
    }

    private fun requestPosture(name: String, label: String) {
            val context = posture?.controlContext
            AlertDialog.Builder(this)
                .setTitle("确认真实${label}？")
                .setMessage(if (name == "wake") "仅请求机器狗退出休眠，不发送起立或行走指令，不改变自动休眠设置。请确认机器狗趴稳、机械臂已停止，原控制 App 已退出；摇杆回中并松开按键。唤醒成功后，另行点击起立。"
                    else "将通过 mini PC 让机器狗实际${label}。请确认机械臂已收纳，起落范围无人、线缆无牵拉、原控制 App 已退出，硬件急停可用。松开所有按键、摇杆回中；动作过程中禁止重复操作。断开 App 或按软件 STOP 无法撤销已下发的姿态动作。")
                .setNegativeButton("取消", null)
                .setPositiveButton("确认现场安全，执行${label}") { _, _ ->
                    actionNotice = if (posture?.request(name, context) == true)
                        "已提交真实${label}请求，请观察下方执行反馈和机器狗。不要重复点击。"
                    else "未提交：实机未就绪、数据过期或未松键回中。"
                    render()
                }.show()
    }

    private fun prepareEndpoint(
        host: String,
        allowRecordingRecovery: Boolean = false,
    ): TeleopEndpoint {
        val next = if (posture?.isRunning == true || udp != null) {
            val existing = requireNotNull(controlEndpoint) { "现有连接信息缺失，请先断开连接" }
            require(existing.host == host) { "请先断开控制连接并停止 UDP 预览，再更改服务器地址" }
            existing
        } else {
            TeleopNetwork.resolve(this, host)
        }
        next.requireAvailable()
        // Validate the recorder first; a refused switch must not change shared settings.
        recorder.selectEndpoint(
            next,
            allowRecovery = allowRecordingRecovery && posture?.isRunning != true && udp == null,
        )
        getSharedPreferences("probe", MODE_PRIVATE).edit().putString("host", host).apply()
        controlEndpoint = next
        return next
    }

    private fun connectPosture(allowRecordingRecovery: Boolean = false) {
        if (!active || posture?.isRunning == true) return
        posture?.stop()
        posture = null
        try {
            val host = ProbeDestination.parse(targetIp.text.toString(), "5006").host
            val token = java.io.File(filesDir, "posture.token").readText().trim()
            require(token.matches(Regex("[0-9a-f]{64}"))) { "实机配对文件无效" }
            val endpoint = prepareEndpoint(host, allowRecordingRecovery)
            posture = PostureClient(applicationContext, endpoint, endpoint.host, token).also {
                val sample = sampler.state
                it.update(sample.channels, sample.at)
                it.start()
            }
            actionNotice = "正在连接，收到反馈后可触摸选择控制对象"
        } catch (e: Exception) {
            actionNotice = "无法连接实机姿态服务：${e.message}"
        }
        render()
    }

    private fun recoverRecordingConnection(): String {
        check(!isFinishing && !isDestroyed) { "采集界面已关闭，请重新打开" }
        val transportAvailable = controlEndpoint?.let { runCatching { it.requireAvailable() }.isSuccess } == true
        val sample = sampler.state
        val freshInput = (sample.channels?.size ?: 0) >= 16 &&
            sample.at?.let { SystemClock.elapsedRealtime() - it in 0L..200L } == true
        if (active && sampler.running && probe.connected && freshInput &&
            posture?.hasFreshFeedback == true && transportAvailable) {
            return "输入连接仍在运行，正在重新核对采集状态"
        }
        // Drop the old session before restoring input. Never feed fresh sticks into a stale armed session.
        stopReading("正在恢复采集输入")
        check(probe.initialized) { "遥控器接口尚未初始化，请稍后重试" }
        startReading()
        check(active) { "遥控器输入恢复失败，请检查遥控器连接" }
        connectPosture(allowRecordingRecovery = true)
        check(posture?.isRunning == true) { actionNotice }
        return "已请求恢复连接，等待实时数据；触摸模式按钮启用遥控"
    }

    private fun disconnectPosture() {
        if (posture != null) actionNotice = "已断开实机服务。已下发的姿态动作不会被撤销，请现场确认。"
        posture?.stop()
        posture = null
    }

    override fun onStart() {
        super.onStart()
        foregroundUi = true
        recorder.foreground(true)
        if (home.previewEnabled) previews.start()
        handler.post(homePoll)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        probe.onStatusChanged = {
            if (!probe.connected) {
                channelData = null
                lastReceivedAt = null
                posture?.update(null, null)
                udp?.update(null, null)
                if (active) detail = probe.status
            }
            render()
        }
        render()
    }

    private fun startReading() {
        if (active || !probe.initialized) return
        channelData = null
        lastReceivedAt = null
        received = 0
        active = true
        detail = "连接中；如出现 USB 访问弹窗，请允许此 App 访问。"
        try {
            RCSDKManager.connectToRC()
            sampler.start()
            handler.post(poll)
        } catch (e: Exception) {
            stopReading("连接异常：${e.message}")
        } catch (e: LinkageError) {
            stopReading("库加载异常：${e.message}")
        }
        render()
    }

    private fun stopReading(reason: String) {
        disconnectPosture()
        stopUdp()
        val wasActive = active
        active = false
        sampler.stop()
        handler.removeCallbacks(poll)
        channelData = null
        lastReceivedAt = null
        detail = reason
        if (wasActive) {
            try {
                RCSDKManager.disconnectRC()
            } catch (e: Exception) {
                detail += "；断开异常：${e.message}"
            } catch (e: LinkageError) {
                detail += "；断开库异常：${e.message}"
            }
        }
        render()
    }

    private fun startUdp() {
        if (!active || udp != null) return
        try {
            val destination = ProbeDestination.parse(
                targetIp.text.toString(), targetPort.text.toString())
            val endpoint = prepareEndpoint(destination.host)
            getSharedPreferences("probe", MODE_PRIVATE).edit()
                .putInt("port", destination.port).apply()
            udp = UdpProbe(endpoint, destination).also { it.start() }
        } catch (e: Exception) {
            stopUdp()
            udpNotice = "无法启动：${e.message}"
        }
        render()
    }

    private fun stopUdp() {
        udp?.stop()
        udp = null
        udpNotice = "UDP 已停止；可以修改接收地址"
        window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
    }

    private fun render() {
        if (active) {
            val sample = sampler.state
            channelData = sample.channels
            lastReceivedAt = sample.at
            received = sample.count
            detail = sample.detail
        }
        renderDashboard()
        if (foregroundUi || udp?.isRunning == true || posture != null) window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        else window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        if (findViewById<View>(R.id.diagnosticsOverlay).visibility != View.VISIBLE) return
        val device = if (probe.initialized) {
            try { RCSDKManager.getDeviceType().toString() } catch (_: Exception) { "未知" }
        } else "未知"
        val age = lastReceivedAt?.let { SystemClock.elapsedRealtime() - it }
        val valid = active && probe.connected && age != null && age < 1000 && channelData != null
        val destination = udp?.destination
        udpText.text = "UDP 仅诊断遥测；实机姿态使用独立 TCP 5006\n" +
            (destination?.let { "目标 ${it.host}:${it.port}\n" } ?: "") +
            (udp?.status ?: udpNotice)
        findViewById<TextView>(R.id.actionText).text = (if (posture?.requestFailureNotice == null) "$actionNotice\n" else "") +
            (posture?.status ?: "实机姿态服务未连接")
        findViewById<Button>(R.id.standPreview).isEnabled = valid && posture?.canRequest("stand") == true
        findViewById<Button>(R.id.lieDownPreview).isEnabled = valid && posture?.canRequest("lie-down") == true
        findViewById<Button>(R.id.wakeDog).isEnabled = valid && posture?.canRequest("wake") == true
        findViewById<Button>(R.id.stickTrial).isEnabled = valid && posture?.canRequest("stick-test") == true
        findViewById<Button>(R.id.stickSideTrial).isEnabled = valid && posture?.canRequest("stick-side") == true
        findViewById<Button>(R.id.stickTurnTrial).isEnabled = valid && posture?.canRequest("stick-turn") == true
        findViewById<Button>(R.id.startTeleop).isEnabled = valid && posture?.canRequest("teleop-start") == true
        findViewById<View>(R.id.gripperPanel).visibility = if (posture?.armMode == true) View.VISIBLE else View.GONE
        val initializeGripper = posture?.gripperNeedsInitialization == true
        findViewById<Button>(R.id.openGripper).apply {
            text = if (initializeGripper) "初始化并打开夹爪（空载）" else "打开夹爪"
            isEnabled = valid && posture?.canRequest(if (initializeGripper) "gripper-initialize" else "gripper-open") == true
        }
        findViewById<Button>(R.id.closeGripper).isEnabled = valid && posture?.canRequest("gripper-close") == true
        findViewById<TextView>(R.id.gripperStatus).text = posture?.gripperStatus ?: "夹爪：等待服务反馈"
        val pendingTarget = when (posture?.pendingMode) { "ARM" -> "机械臂"; "DOG" -> "机器狗"; else -> null }
        findViewById<Button>(R.id.startTeleop).text = when {
            pendingTarget != null -> "正在切换到$pendingTarget"
            posture?.armMode == true -> "开启机械臂连续遥控"
            posture?.dualControl == true && posture?.selectedMode == null -> "请在主页触摸选择控制对象"
            else -> "开启机器狗连续遥控"
        }
        listOf(R.id.stickTrial, R.id.stickSideTrial, R.id.stickTurnTrial).forEach {
            findViewById<Button>(it).visibility = if (posture?.dualControl == true) View.GONE else View.VISIBLE
        }
        findViewById<Button>(R.id.confirmStopped).text = if (pendingTarget != null)
            "正在切换到$pendingTarget" else "已改为主页触摸切换"
        findViewById<Button>(R.id.stopTeleop).isEnabled = posture?.canRequest("teleop-stop") == true
        findViewById<Button>(R.id.confirmStopped).isEnabled = valid && posture?.canRequest("confirm-stopped") == true
        findViewById<Button>(R.id.connectPosture).apply {
            isEnabled = active && posture?.isRunning != true
            text = if (posture != null && posture?.isRunning != true) "重新连接实机服务（不重发动作）"
                   else "连接实机姿态服务（TCP 5006）"
        }
        findViewById<Button>(R.id.disconnectPosture).isEnabled = posture != null
        targetIp.isEnabled = udp == null && posture == null
        targetPort.isEnabled = udp == null
        findViewById<Button>(R.id.startUdp).isEnabled = active && udp == null
        findViewById<Button>(R.id.stopUdp).isEnabled = udp != null
        statusText.text = "RCSDK 1.9.2 | 类型：$device\n${probe.status}\n$detail\n" +
            "有效回包：$received | 最近回包：${age?.let { "${it}ms 前" } ?: "无"}" +
            if (valid) "" else " | 数据未就绪/已失效"
        if (::previews.isInitialized) {
            val metrics = previews.metrics
            statusText.append("\n预览：${metrics.frames}帧 / ${metrics.bytes/1024} KiB；最近${metrics.lastDownloadMs}ms；压力${metrics.pressure}；失败${metrics.failures}")
        }
        findViewById<Button>(R.id.startReading).isEnabled = !active && probe.initialized
        findViewById<Button>(R.id.stopReading).isEnabled = active
        val data = channelData
        if (!valid || data == null) {
            axesText.text = "四轴：无有效数据"
            keysText.text = "按键：未知（不代表全部松开）"
            rawText.text = "原始通道：无有效数据"
            return
        }
        axesText.text = G20Channels.axes(data).joinToString("\n") {
            String.format(Locale.US, "%s  CH%02d  %4d  %+.3f", it.name, it.channel, it.raw, it.normalized)
        }
        keysText.text = "默认映射按键：" + G20Channels.pressed(data).joinToString(" / ").ifEmpty { "无" }
        rawText.text = "全部原始通道（用于核对实际映射）\n" +
            data.indices.chunked(4).joinToString("\n") { group ->
                group.joinToString("   ") { String.format(Locale.US, "CH%02d=%4d", it + 1, data[it]) }
            }
    }

    override fun onStop() {
        foregroundUi = false
        previews.stop()
        home.clearFrames()
        handler.removeCallbacks(homePoll)
        recorder.foreground(false)
        probe.onStatusChanged = null
        stopReading("App 已暂停；返回后需点击开始读取")
        super.onStop()
    }

    override fun onDestroy() {
        previews.close()
        recorder.close()
        sampler.close()
        super.onDestroy()
    }
}
