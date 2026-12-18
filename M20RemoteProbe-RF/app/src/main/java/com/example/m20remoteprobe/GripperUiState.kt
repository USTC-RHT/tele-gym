package com.example.m20remoteprobe

/** Server feedback for one-shot gripper actions, separate from arm teleoperation. */
data class GripperUiState(
    val available: Boolean = false,
    val ready: Boolean = false,
    val busy: Boolean = false,
    val state: String = "OFFLINE",
    val reason: String? = null,
    val position: String? = null,
    val currentForce: String? = null,
    val error: String? = null,
    val canInitialize: Boolean = false,
) {
    val needsInitialization: Boolean get() = state == "UNINITIALIZED" && canInitialize

    fun permits(mode: String?, pendingMode: String?, serverAllowed: Boolean): Boolean =
        mode == "ARM" && pendingMode == null && serverAllowed && available && ready && !busy &&
            state in setOf("IDLE", "SUCCEEDED", "REJECTED")

    fun permitsInitialization(mode: String?, pendingMode: String?, serverAllowed: Boolean): Boolean =
        mode == "ARM" && pendingMode == null && serverAllowed && available && !ready && !busy &&
            needsInitialization

    val text: String get() {
        val phase = when (state) {
            "IDLE" -> if (ready) "待命" else "尚未就绪"
            "QUEUED" -> "请求已排队，尚未完成"
            "EXECUTING" -> "开合执行中，等待完成反馈"
            "SUCCEEDED" -> "已收到动作完成反馈"
            "REJECTED" -> "请求未执行"
            "UNKNOWN" -> "执行结果未知，请现场查看"
            "OFFLINE" -> "离线或未接入"
            "UNINITIALIZED" -> "尚未初始化，需空载初始化并打开"
            "OUT_OF_MODEL" -> "开度超出碰撞模型范围"
            else -> "未识别状态：$state"
        }
        val fields = listOfNotNull(
            reason?.takeIf { it.isNotBlank() },
            position?.let { "位置读数：$it" },
            currentForce?.let { "力读数：$it" },
            error?.let { "错误码：$it" },
        )
        return "夹爪：$phase" +
            (if (!available && state != "OFFLINE") "（当前不可用）" else "") +
            (if (fields.isEmpty()) "" else "\n" + fields.joinToString("；"))
    }
}
