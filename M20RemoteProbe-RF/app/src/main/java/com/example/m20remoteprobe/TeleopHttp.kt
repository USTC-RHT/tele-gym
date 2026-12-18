package com.example.m20remoteprobe

import okhttp3.ConnectionPool
import okhttp3.ConnectionSpec
import okhttp3.Dns
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Request
import okhttp3.RequestBody
import okio.BufferedSink
import org.json.JSONObject
import java.io.IOException
import java.net.InetAddress
import java.net.Proxy
import java.net.UnknownHostException
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

/** The recorder's existing HTTP protocol over one explicitly pinned endpoint. */
object TeleopHttp {
    fun request(endpoint: TeleopEndpoint, token: String, path: String, jsonString: String? = null): ByteArray {
        endpoint.requireAvailable()
        require(path.startsWith('/') && !path.startsWith("//")) { "录制接口路径无效" }
        val url = "http://${endpoint.host}:5007$path".toHttpUrl()
        require(url.scheme == "http" && url.host == endpoint.host && url.port == 5007) {
            "录制请求必须使用已固定的服务器地址"
        }
        val readTimeout = if (jsonString == null) 1800L else 6000L
        val client = OkHttpClient.Builder()
            .socketFactory(endpoint.socketFactory())
            .proxy(Proxy.NO_PROXY)
            .dns(object : Dns {
                override fun lookup(hostname: String): List<InetAddress> {
                    if (hostname != endpoint.host) throw UnknownHostException("拒绝解析其他服务器地址")
                    return listOf(endpoint.destinationAddress)
                }
            })
            .followRedirects(false)
            .followSslRedirects(false)
            .retryOnConnectionFailure(false)
            .protocols(listOf(Protocol.HTTP_1_1))
            .connectionSpecs(listOf(ConnectionSpec.CLEARTEXT))
            .connectionPool(ConnectionPool(0, 1, TimeUnit.SECONDS))
            .connectTimeout(1600, TimeUnit.MILLISECONDS)
            .readTimeout(readTimeout, TimeUnit.MILLISECONDS)
            .writeTimeout(readTimeout, TimeUnit.MILLISECONDS)
            .addNetworkInterceptor { chain ->
                endpoint.requireAvailable()
                chain.connection()?.socket()?.let { endpoint.checkSocketSource(it) }
                val response = chain.proceed(chain.request())
                // OkHttp 4.12 can follow 503 + Retry-After: 0 even with connection
                // retries disabled. This helper does not expose response headers;
                // removing that hint preserves the original status/body while
                // preventing an automatic second HTTP exchange, including GETs.
                if (response.code == 503) response.newBuilder().removeHeader("Retry-After").build()
                else response
            }
            .build()
        try {
            val request = Request.Builder().url(url).header("Authorization", "Bearer $token")
            if (jsonString != null) request.post(OneShotJson(jsonString.toByteArray(Charsets.UTF_8)))
            return client.newCall(request.build()).execute().use { response ->
                val bytes = response.body?.bytes() ?: ByteArray(0)
                if (response.code != 200 && response.code != 201) {
                    val message = runCatching {
                        JSONObject(bytes.toString(Charsets.UTF_8)).optString("error")
                    }.getOrNull()?.takeIf { it.isNotBlank() } ?: "HTTP ${response.code}"
                    throw IOException(message)
                }
                bytes
            }
        } finally {
            client.dispatcher.cancelAll()
            client.connectionPool.evictAll()
            client.dispatcher.executorService.shutdown()
        }
    }

    private class OneShotJson(private val bytes: ByteArray) : RequestBody() {
        private val written = AtomicBoolean(false)
        override fun contentType() = "application/json; charset=utf-8".toMediaType()
        override fun contentLength() = bytes.size.toLong()
        override fun isOneShot() = true
        override fun writeTo(sink: BufferedSink) {
            if (!written.compareAndSet(false, true)) throw IOException("拒绝重复发送录制操作")
            sink.write(bytes)
        }
    }
}
