package com.example.m20remoteprobe

import android.content.Context
import android.net.ConnectivityManager
import android.net.LinkProperties
import android.net.Network
import android.net.NetworkCapabilities
import android.net.RouteInfo
import android.os.Build
import java.io.IOException
import java.net.DatagramSocket
import java.net.Inet4Address
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.NetworkInterface
import java.net.Socket
import java.util.Collections
import javax.net.SocketFactory

/** Keep this endpoint for the whole connection; never silently re-resolve on loss. */
class TeleopEndpoint internal constructor(
    val network: Network?,
    val host: String,
    val interfaceName: String,
    val description: String,
    private val radio: RadioBinding? = null,
    private val manager: ConnectivityManager? = null,
) {
    init {
        require((network != null) != (radio != null)) { "Endpoint must have exactly one transport" }
    }

    val isRadio: Boolean get() = radio != null
    internal val destinationAddress: Inet4Address = numericIpv4(host)

    private val radioFactory: SocketFactory? by lazy {
        radio?.let { binding ->
            SourceBoundSocketFactory(binding.address, destinationAddress, ::requireAvailable)
        }
    }

    fun requireAvailable() {
        val binding = radio
        if (binding != null) {
            val iface = NetworkInterface.getByName(interfaceName)
                ?: throw IOException("射频网卡已消失，请恢复连接后手动重连")
            if (!binding.isPresentOn(iface)) {
                throw IOException("射频网卡或源地址已变化，请恢复连接后手动重连")
            }
        } else {
            val cm = manager ?: throw IOException("无法确认原连接网络状态")
            val properties = cm.getLinkProperties(requireNotNull(network))
                ?: throw IOException("原连接网络已断开，请手动重连")
            if (properties.interfaceName != interfaceName) {
                throw IOException("原连接网卡已变化，请手动重连")
            }
        }
    }

    /** A read error is not evidence of loss and must not authorize recovery. */
    fun isUnavailableForRecovery(): Boolean = try {
        val binding = radio
        if (binding != null) {
            val iface = NetworkInterface.getByName(interfaceName)
            iface == null || !binding.isPresentOn(iface)
        } else {
            manager?.let { it.getLinkProperties(requireNotNull(network)) == null } == true
        }
    } catch (_: Exception) {
        false
    }

    fun sameTransport(other: TeleopEndpoint): Boolean =
        interfaceName == other.interfaceName && (if (radio != null) {
            other.radio != null && radio == other.radio
        } else {
            other.radio == null && network == other.network
        })

    fun socketFactory(): SocketFactory {
        requireAvailable()
        return radioFactory ?: requireNotNull(network).socketFactory
    }

    fun newTcpSocket(): Socket {
        val socket = socketFactory().createSocket()
        try {
            requireAvailable()
            return socket
        } catch (failure: Exception) {
            runCatching { socket.close() }
            throw failure
        }
    }

    fun newDatagramSocket(): DatagramSocket {
        requireAvailable()
        val binding = radio
        if (binding != null) {
            return SourceBoundSocketFactory.newDatagramSocket(binding.address, ::requireAvailable)
        }
        val socket = DatagramSocket(null)
        try {
            requireNotNull(network).bindSocket(socket)
            socket.bind(InetSocketAddress(0))
            requireAvailable()
            return socket
        } catch (failure: Exception) {
            runCatching { socket.close() }
            throw failure
        }
    }

    internal fun checkSocketSource(socket: Socket) {
        requireAvailable()
        radio?.let {
            if (socket.localAddress != it.address) throw IOException("连接未使用已固定的射频源地址")
        }
    }
}

internal data class RadioBinding(val address: Inet4Address, val prefixLength: Int, val interfaceIndex: Int) {
    fun isPresentOn(iface: NetworkInterface): Boolean =
        iface.index == interfaceIndex && iface.isUp && iface.interfaceAddresses.any {
            it.address == address && it.networkPrefixLength.toInt() == prefixLength
        }
}

private fun numericIpv4(host: String): Inet4Address =
    InetAddress.getByAddress(host.split('.').map { it.toInt().toByte() }.toByteArray()) as Inet4Address

/** Selects a local Android Network without changing the process default network. */
object TeleopNetwork {
    // Confirmed on this G20 by ADB and an application-UID source-bound SSH-banner
    // read. Reserve the RF subnet even when its interface disappears, so a lost
    // radio can never fall through to the Wi-Fi default route.
    private const val RADIO_INTERFACE = "ar_net0"
    private const val RADIO_PREFIX = 24
    private fun isRadioHost(host: String) = host.startsWith("10.21.33.")

    private fun resolveRadio(host: String): TeleopEndpoint {
        val iface = NetworkInterface.getByName(RADIO_INTERFACE)
            ?: throw IOException("未找到射频网卡 ar_net0，不会改用 Wi-Fi")
        if (!iface.isUp || iface.index < 0) throw IOException("射频网卡尚未就绪，不会改用 Wi-Fi")
        val bindings = iface.interfaceAddresses.mapNotNull { entry ->
            val address = entry.address as? Inet4Address
            if (address != null && entry.networkPrefixLength.toInt() == RADIO_PREFIX &&
                isRadioHost(address.hostAddress.orEmpty()) &&
                (address.address.last().toInt() and 255) in 1..254) {
                RadioBinding(address, RADIO_PREFIX, iface.index)
            } else null
        }.distinct()
        if (bindings.size != 1) {
            throw IOException("射频网卡需要唯一的 10.21.33.0/24 源地址，不会改用 Wi-Fi")
        }
        val binding = bindings.single()
        if (binding.address == numericIpv4(host)) throw IOException("目标地址不能是遥控器自己的射频地址")
        return TeleopEndpoint(
            network = null,
            host = host,
            interfaceName = RADIO_INTERFACE,
            description = "射频 · $RADIO_INTERFACE · ${binding.address.hostAddress}/${binding.prefixLength}",
            radio = binding,
        ).also { it.requireAvailable() }
    }

    private data class Snapshot(
        val network: Network,
        val properties: LinkProperties,
        val capabilities: NetworkCapabilities?,
    ) {
        val ipv4 get() = properties.linkAddresses.filter {
            it.address is Inet4Address && !it.address.isAnyLocalAddress &&
                !it.address.isLoopbackAddress && !it.address.isMulticastAddress
        }
        val excludedReason: String? get() = when {
            capabilities == null -> "网络状态尚未就绪"
            capabilities.hasTransport(NetworkCapabilities.TRANSPORT_VPN) -> "VPN 不用于遥操作"
            capabilities.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) -> "蜂窝网络不用于遥操作"
            properties.interfaceName.isNullOrBlank() -> "网卡信息尚未就绪"
            ipv4.isEmpty() -> "尚无可用 IPv4 地址"
            else -> null
        }
        val label: String get() {
            val transport = when {
                capabilities?.hasTransport(NetworkCapabilities.TRANSPORT_VPN) == true -> "VPN"
                capabilities?.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) == true -> "蜂窝"
                capabilities?.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET) == true -> "以太网"
                capabilities?.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) == true -> "Wi-Fi"
                else -> "本地网络"
            }
            val addresses = ipv4.joinToString(", ") { "${it.address.hostAddress}/${it.prefixLength}" }
            return "$transport · ${properties.interfaceName ?: "未知网卡"} · ${addresses.ifEmpty { "无 IPv4" }}"
        }
    }

    @Suppress("DEPRECATION")
    private fun snapshots(context: Context): List<Snapshot> {
        val manager = context.getSystemService(ConnectivityManager::class.java)
            ?: error("无法读取系统网络状态")
        return manager.allNetworks.mapNotNull { network ->
            val properties = manager.getLinkProperties(network) ?: return@mapNotNull null
            Snapshot(network, properties, manager.getNetworkCapabilities(network))
        }
    }

    private fun isUnicast(route: RouteInfo): Boolean =
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            route.type == RouteInfo.RTN_UNICAST
        } else {
            // Route types are not exposed by the public API before Android 13.
            true
        }

    fun resolve(context: Context, numericHost: String): TeleopEndpoint {
        val host = ProbeDestination.parse(numericHost, "5006").host
        if (isRadioHost(host)) return resolveRadio(host)
        // getByAddress performs no DNS lookup on a possibly different network.
        val address = numericIpv4(host)
        val available = snapshots(context).filter { it.excludedReason == null }
        val candidates = available.map { snapshot ->
            val matches = snapshot.properties.routes.filter {
                it.destination.address is Inet4Address && it.matches(address)
            }.map { TeleopRouteSelector.Match(it.destination.prefixLength, isUnicast(it)) }
            TeleopRouteSelector.Candidate(
                snapshot.network.networkHandle,
                requireNotNull(snapshot.properties.interfaceName),
                matches,
            )
        }
        val selectedId = TeleopRouteSelector.selectId(candidates)
        val selected = available.first { it.network.networkHandle == selectedId }
        return TeleopEndpoint(
            selected.network,
            host,
            requireNotNull(selected.properties.interfaceName),
            selected.label,
            manager = context.getSystemService(ConnectivityManager::class.java),
        )
    }

    /** Local state only: no probing, socket creation, DNS lookup or robot command. */
    fun describe(context: Context): String {
        val networks = snapshots(context).distinctBy { it.network.networkHandle }
        val androidNetworks = networks.joinToString("\n\n") { snapshot ->
            val routes = snapshot.properties.routes.filter { it.destination.address is Inet4Address }
            buildString {
                append(snapshot.label)
                snapshot.excludedReason?.let { append("\n$it") }
                if (routes.isEmpty()) append("\n没有 IPv4 路由")
                routes.forEach { route ->
                    val gateway = route.gateway?.takeUnless { it.isAnyLocalAddress }?.hostAddress
                    append("\n${route.destination} → ${gateway ?: "直连"}")
                    if (!isUnicast(route)) append("（非单播路由）")
                }
            }
        }
        // Some controller vendors expose kernel interfaces without registering
        // an Android Network. Only the confirmed ar_net0 RF policy above turns
        // such an interface into a source-bound transport; others stay diagnostic.
        val kernelInterfaces = describeKernelInterfaces()
        return "Android 可绑定网络\n" + androidNetworks.ifEmpty { "系统暂未报告可用网络" } +
            "\n\n系统网卡（ar_net0 支持专用射频连接；其他接口仅诊断）\n" + kernelInterfaces
    }

    private fun describeKernelInterfaces(): String = try {
        val interfaces = NetworkInterface.getNetworkInterfaces()?.let { Collections.list(it) }.orEmpty()
        interfaces.mapNotNull { iface ->
            val addresses = iface.interfaceAddresses.mapNotNull { entry ->
                val address = entry.address
                if (address is Inet4Address && !address.isAnyLocalAddress &&
                    !address.isLoopbackAddress && !address.isMulticastAddress) {
                    "${address.hostAddress}/${entry.networkPrefixLength}"
                } else {
                    null
                }
            }
            if (addresses.isEmpty()) null else "${iface.name} · ${addresses.joinToString(", ")}"
        }.joinToString("\n").ifEmpty { "没有可读取的非回环 IPv4 网卡" }
    } catch (exception: Exception) {
        "系统网卡信息不可读（${exception.javaClass.simpleName}）"
    }
}
