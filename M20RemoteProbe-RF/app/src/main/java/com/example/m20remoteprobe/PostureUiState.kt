package com.example.m20remoteprobe

/** Presentation only; mode, activation and failures are reported by the server. */
data class PostureUiState(
    val mode: String? = null,
    val pendingMode: String? = null,
    val touchSupported: Boolean = false,
    val controlEnabled: Boolean = false,
    val activationPending: Boolean = false,
    val reason: String? = null,
    val fault: String? = null,
) {
    val busy: Boolean get() = activationPending || pendingMode != null

    val text: String get() {
        if (!touchSupported) return "控制服务版本不匹配，请重新连接"
        if (!fault.isNullOrBlank()) return "控制暂停：$fault"
        val target = when (pendingMode ?: mode) { "DOG" -> "机器狗"; "ARM" -> "机械臂"; else -> null }
        if (busy) return reason?.takeIf { it.isNotBlank() } ?: "正在切换到${target ?: "目标设备"}，请将摇杆回中"
        if (controlEnabled && target != null) return "$target 控制中"
        return reason?.takeIf { it.isNotBlank() } ?: "点按机器狗或机械臂开启控制"
    }
}

/** Shared request rules so UI and send-time checks agree without Android clocks in tests. */
internal object TouchModePolicy {
    const val PROTOCOL = "m20-realman-dual-v2-touch"
    const val POLICY = "touch-v1"
    const val ORIENTATION_ACTION = "set-arm-orientation"
    const val ORIENTATION_POLICY = "touch-v1"
    fun isSelection(action: String): Boolean = action == "select-dog" || action == "select-arm"
    fun isOrientation(action: String): Boolean = action == ORIENTATION_ACTION
    fun requiresNeutral(action: String): Boolean = action != "teleop-stop" && !isSelection(action) && !isOrientation(action)
    fun requiresFreshSample(action: String): Boolean = isSelection(action) || isOrientation(action)
    fun freshSample(channelCount: Int, ageMs: Long?): Boolean = channelCount >= 16 && ageMs != null && ageMs in 0L..200L
    fun maySelect(supported: Boolean, running: Boolean, waiting: Boolean, queued: Boolean,
                  inputFresh: Boolean, feedbackAgeMs: Long, serverPermitted: Boolean): Boolean =
        supported && running && !waiting && !queued && inputFresh && feedbackAgeMs in 0L..300L && serverPermitted
    fun maySetOrientation(supported: Boolean, mode: String?, pendingMode: String?, activationPending: Boolean,
                          controlEnabled: Boolean, running: Boolean, waiting: Boolean, queued: Boolean,
                          inputFresh: Boolean, feedbackAgeMs: Long, serverPermitted: Boolean): Boolean =
        mode == "ARM" && pendingMode == null && !activationPending && controlEnabled &&
            maySelect(supported, running, waiting, queued, inputFresh, feedbackAgeMs, serverPermitted)
    fun validRequestPayload(action: String, orientationEnabled: Boolean?): Boolean =
        isOrientation(action) == (orientationEnabled != null)
    fun sameContext(action: String, requestedMode: String?, requestedEpoch: Long?, mode: String?, epoch: Long?): Boolean =
        action == "teleop-stop" || (requestedMode == mode && requestedEpoch == epoch)
    // UNKNOWN is a terminal result for this request, not permission to retry it.
    // Subsequent actions still need current server permissions and a new tap.
    fun finishesRequest(awaitingId: Long, replyId: Long, action: String, phase: String): Boolean =
        awaitingId != 0L && replyId == awaitingId &&
            (phase in setOf("STABLE", "REJECTED", "UNKNOWN") || (phase == "TRIAL" && isSelection(action)))
}
