package com.example.m20remoteprobe

import android.app.Application
import android.os.Handler
import android.os.Looper
import com.skydroid.rcsdk.RCSDKManager
import com.skydroid.rcsdk.SDKManagerCallBack
import com.skydroid.rcsdk.common.error.SkyException

class ProbeApplication : Application() {
    private val handler = Handler(Looper.getMainLooper())
    var initialized = false
        private set
    @Volatile var connected = false
        private set
    var status = "SDK 尚未初始化"
        private set
    var onStatusChanged: (() -> Unit)? = null

    override fun onCreate() {
        super.onCreate()
        try {
            RCSDKManager.initSDK(this, object : SDKManagerCallBack {
                override fun onRcConnected() = publish(true, "本机手柄接口已连接")
                override fun onRcConnectFail(e: SkyException?) =
                    publish(false, "连接失败：${e?.message ?: e.toString()}")
                override fun onRcDisconnect() = publish(false, "本机手柄接口已断开")
            })
            initialized = true
            status = "SDK 已初始化，点击开始读取"
        } catch (e: Exception) {
            status = "SDK 初始化失败：${e.javaClass.simpleName}: ${e.message}"
        } catch (e: LinkageError) {
            status = "SDK 库加载失败：${e.javaClass.simpleName}: ${e.message}"
        }
    }

    private fun publish(isConnected: Boolean, message: String) {
        handler.post {
            connected = isConnected
            status = message
            onStatusChanged?.invoke()
        }
    }
}
