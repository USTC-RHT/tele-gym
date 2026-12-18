package com.example.m20remoteprobe

/** Display saved-pose execution feedback; targets are supplied only by the server. */
data class ArmStowUiState(
    val available: Boolean = false,
    val active: Boolean = false,
    val phase: String = "UNAVAILABLE",
    val reason: String? = null,
    val progress: Double? = null,
    val targetDeg: List<Double>? = null,
) {
    fun permits(mode: String?, pendingMode: String?, activating: Boolean, serverAllowed: Boolean): Boolean =
        mode == "ARM" && pendingMode == null && !activating && serverAllowed && available && !active

    val text: String get() {
        val label = when (phase) {
            "IDLE" -> "收纳待命"
            "PLANNING" -> "正在准备收纳"
            "MOVING" -> "收纳中"
            "COMPLETED" -> "收纳完成"
            "CANCELLED" -> "收纳已取消"
            "FAILED" -> "收纳失败"
            else -> if (active) "收纳中" else "收纳暂不可用"
        }
        val amount = if (active && progress != null) " ${(progress * 100).toInt()}%" else ""
        return label + amount + (reason?.takeIf { it.isNotBlank() }?.let { " · $it" } ?: "")
    }

    companion object {
        const val ACTION = "arm-stow"
        private val phases = setOf("IDLE", "PLANNING", "MOVING", "COMPLETED", "CANCELLED", "FAILED")

        /** Strict primitive parsing avoids treating missing or malformed capability as permission. */
        fun fromRaw(available: Any?, active: Any?, phase: Any?, reason: Any?, progress: Any?, target: List<Any?>?): ArmStowUiState {
            val state = (phase as? String)?.takeIf { it in phases } ?: "UNAVAILABLE"
            val targetDeg = target?.takeIf { it.size == 6 }?.map { (it as? Number)?.toDouble() }
                ?.takeIf { it.all { value -> value != null && value.isFinite() } }?.map { requireNotNull(it) }
            return ArmStowUiState(
                available = available == true && active is Boolean && state != "UNAVAILABLE" && targetDeg != null,
                active = active == true,
                phase = state,
                reason = (reason as? String)?.trim()?.takeIf { it.isNotEmpty() },
                progress = (progress as? Number)?.toDouble()?.takeIf { it.isFinite() && it in 0.0..1.0 },
                targetDeg = targetDeg,
            )
        }
    }
}
