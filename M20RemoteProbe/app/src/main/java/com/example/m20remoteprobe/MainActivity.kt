package com.example.m20remoteprobe

import android.os.Bundle
import android.widget.Toast
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.widget.Button
import android.widget.EditText
import android.widget.TextView
import android.view.WindowManager
import android.view.View
import androidx.appcompat.app.AlertDialog
import androidx.activity.enableEdgeToEdge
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
    @Volatile private var udp: UdpProbe? = null
    @Volatile private var posture: PostureClient? = null
    private var actionNotice = "先开始读取并连接实机服务。起趴与单次推杆分别确认；默认不因推杆而运动。"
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
            render()
            if (active) handler.postDelayed(this, 100)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        setContentView(R.layout.activity_probe)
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
        targetIp.setText(prefs.getString("host", "192.168.50.1"))
        targetPort.setText(prefs.getInt("port", 5005).toString())
        val recordingButton = findViewById<Button>(R.id.showRecorder)
        recorder = RecordingPanel(this, recordingButton)
        recordingButton.setOnClickListener { recorder.show() }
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
            val arm = posture?.armMode == true
            val context = posture?.controlContext
            AlertDialog.Builder(this)
                .setTitle(if (arm) "开启机械臂连续遥控？" else "开启机器狗连续三轴遥控？")
                .setMessage(if (arm) "请先确认机器狗保持静止、机械臂周围空间和线缆允许移动。左杆前后/左右控制X/Y，右杆前后/左右控制Z/偏航；按住L1时左杆改为俯仰/滚转。L1按放后先回中。\n机械臂使用独立的物理速度上限，不套用机器狗100%比例。状态显示“预览”时不会发送机械臂命令。松杆停止，STOP、断联或切换模式结束遥控，不自动恢复。"
                else "这是持续运动模式，不再有单次1秒限制。站稳并回中后开启：左杆前后/左右控制平移，右杆左右控制转向，可组合；无需R1。每轴上限100%，平移合成幅值限制为100%，每秒50个百分点缓升，满杆约2秒升至上限。100%不是物理速度。\n松杆发零但保持遥控开启；STOP、关闭遥控、退出App、断联、输入过期或反馈异常会结束遥控，需回中并明确重新开启。起立/趴下前先关闭遥控并等停稳。\n${posture?.continuousEnvelopeText ?: "尚未连接服务"}\n确认机械臂已收纳到适合行走的姿态，清空行走与转弯范围及线缆，首次组合运动仅小杆量测试。")
                .setNegativeButton("取消", null)
                .setPositiveButton("现场安全，开启连续遥控") { _, _ ->
                    actionNotice = if (posture?.request("teleop-start", context) == true)
                        "开启请求已提交；保持回中，等待连续遥控已开启后再推杆。"
                    else "未提交：需站稳、回中、通信新鲜且服务允许连续遥控。"
                    render()
                }.show()
        }
        findViewById<Button>(R.id.stopTeleop).setOnClickListener {
            actionNotice = if (posture?.request("teleop-stop") == true)
                "关闭遥控请求已提交，等待停稳反馈；危险时使用硬件急停。"
            else "关闭请求未提交；请回中，通信异常时依赖失联保护，危险时使用硬件急停。"
            render()
        }
        findViewById<Button>(R.id.openGripper).setOnClickListener {
            requestGripper(if (posture?.gripperNeedsInitialization == true) "gripper-initialize" else "gripper-open")
        }
        findViewById<Button>(R.id.closeGripper).setOnClickListener { requestGripper("gripper-close") }
        findViewById<Button>(R.id.confirmStopped).setOnClickListener {
            val dual = posture?.dualControl == true
            val context = posture?.controlContext
            AlertDialog.Builder(this)
                .setTitle(if (dual) "确认机器狗和机械臂均已停稳？" else "你已现场确认机器狗完全停稳？")
                .setMessage(if (dual) "请现场确认狗和臂均已停止，全部摇杆回中并松开按键。切换到机器狗前，还需确认机械臂已处于适合行走、起立及趴下的收纳姿态。\n确认只完成停止或模式切换，不会自动开始运动。随后需单独开启遥控。"
                else "必须由现场人员观察确认，无滑动或转动，全部摇杆回中且松开按键。速度估计只作参考，零指令发送成功不代表实体已停稳。\n确认只回到待命，15秒内需另行开启连续遥控或请求趴下；不自动恢复旧动作。通信、反馈、故障或硬件急停检查未通过时不能确认。")
                .setNegativeButton("尚未确认", null)
                .setPositiveButton("现场已停稳，回到待命") { _, _ ->
                    actionNotice = if (posture?.request("confirm-stopped", context) == true)
                        "现场确认已提交；等待服务端接受，不会自动恢复运动。"
                    else "未提交：请回中并检查通信、机器人状态和待确认提示。"
                    render()
                }.show()
        }
        findViewById<Button>(R.id.connectPosture).setOnClickListener { connectPosture() }
        findViewById<Button>(R.id.disconnectPosture).setOnClickListener { disconnectPosture(); render() }
        render()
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
        if (action == "gripper-open" || initialize) {
            AlertDialog.Builder(this)
                .setTitle(if (initialize) "初始化并打开夹爪（空载）？" else "打开夹爪？")
                .setMessage(if (initialize)
                    "首次初始化将把夹爪打开到约50毫米。请确认夹爪空载、开合区域无遮挡；这会实际运动。"
                else "这会释放夹持物。请确认物体已放稳或有人承接，再执行一次打开。")
                .setNegativeButton("取消", null)
                .setPositiveButton(if (initialize) "确认空载，初始化并打开" else "确认打开") { _, _ -> submit() }
                .show()
        } else submit()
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

    private fun connectPosture() {
        if (!active || posture?.isRunning == true) return
        posture?.stop()
        posture = null
        try {
            val host = ProbeDestination.parse(targetIp.text.toString(), "5006").host
            val token = java.io.File(filesDir, "posture.token").readText().trim()
            require(token.matches(Regex("[0-9a-f]{64}"))) { "实机配对文件无效" }
            val cm = getSystemService(ConnectivityManager::class.java)
            @Suppress("DEPRECATION")
            val networks = cm.allNetworks.filter { network ->
                cm.getNetworkCapabilities(network)?.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) == true &&
                    cm.getLinkProperties(network)?.linkAddresses?.any { it.address is java.net.Inet4Address } == true
            }
            require(networks.size == 1) { "需要一个已获取 IPv4 的 Wi-Fi 连接" }
            getSharedPreferences("probe", MODE_PRIVATE).edit().putString("host", host).apply()
            posture = PostureClient(applicationContext, networks.single(), host, token).also {
                val sample = sampler.state
                it.update(sample.channels, sample.at)
                it.start()
            }
            actionNotice = "真实起立/趴下使用 TCP 5006；无需启动 UDP 预览。请只点击一次并等待反馈。"
        } catch (e: Exception) {
            actionNotice = "无法连接实机姿态服务：${e.message}"
        }
        render()
    }

    private fun disconnectPosture() {
        if (posture != null) actionNotice = "已断开实机服务。已下发的姿态动作不会被撤销，请现场确认。"
        posture?.stop()
        posture = null
    }

    override fun onStart() {
        super.onStart()
        recorder.foreground(true)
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
            val connectivity = getSystemService(ConnectivityManager::class.java)
            // A local-only hotspot need not be the Android default network.
            @Suppress("DEPRECATION")
            val networks = connectivity.allNetworks.filter { network ->
                connectivity.getNetworkCapabilities(network)
                    ?.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) == true &&
                    connectivity.getLinkProperties(network)?.linkAddresses?.any {
                        it.address is java.net.Inet4Address
                    } == true
            }
            if (networks.size != 1) {
                udpNotice = "需要一个已获取 IPv4 的 Wi-Fi 连接；请让遥控器与接收电脑接入可互通的局域网"
            } else {
                getSharedPreferences("probe", MODE_PRIVATE).edit()
                    .putString("host", destination.host).putInt("port", destination.port).apply()
                udp = UdpProbe(networks.single(), destination).also { it.start() }
            }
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
            pendingTarget != null -> "请先确认切换到$pendingTarget"
            posture?.armMode == true -> "开启机械臂连续遥控"
            posture?.dualControl == true && posture?.selectedMode == null -> "请先用组合键选择机器狗或机械臂"
            else -> "开启机器狗连续遥控"
        }
        listOf(R.id.stickTrial, R.id.stickSideTrial, R.id.stickTurnTrial).forEach {
            findViewById<Button>(it).visibility = if (posture?.dualControl == true) View.GONE else View.VISIBLE
        }
        findViewById<Button>(R.id.confirmStopped).text = if (pendingTarget != null)
            "现场已停稳，确认切换到$pendingTarget" else "现场已确认停稳（仅回到待命）"
        findViewById<Button>(R.id.stopTeleop).isEnabled = posture?.canRequest("teleop-stop") == true
        findViewById<Button>(R.id.confirmStopped).isEnabled = valid && posture?.canRequest("confirm-stopped") == true
        findViewById<Button>(R.id.connectPosture).apply {
            isEnabled = active && posture?.isRunning != true
            text = if (posture != null && posture?.isRunning != true) "重新连接实机服务（不重发动作）"
                   else "连接实机姿态服务（TCP 5006）"
        }
        findViewById<Button>(R.id.disconnectPosture).isEnabled = posture != null
        if (udp?.isRunning == true || posture != null) window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        else window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        targetIp.isEnabled = udp == null && posture == null
        targetPort.isEnabled = udp == null
        findViewById<Button>(R.id.startUdp).isEnabled = active && udp == null
        findViewById<Button>(R.id.stopUdp).isEnabled = udp != null
        statusText.text = "RCSDK 1.9.2 | 类型：$device\n${probe.status}\n$detail\n" +
            "有效回包：$received | 最近回包：${age?.let { "${it}ms 前" } ?: "无"}" +
            if (valid) "" else " | 数据未就绪/已失效"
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
        recorder.foreground(false)
        probe.onStatusChanged = null
        stopReading("App 已暂停；返回后需点击开始读取")
        super.onStop()
    }

    override fun onDestroy() {
        recorder.close()
        sampler.close()
        super.onDestroy()
    }
}
