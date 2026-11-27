package com.example.m20remoteprobe

/** Presentation context only; server action permissions remain authoritative. */
data class PostureUiState(
    val pendingMode: String? = null,
    val armPhase: String? = null,
    val canConfirmFault: Boolean = false,
    val trialNeedsStopConfirmation: Boolean = false,
    val postureConfirmationPending: Boolean = false,
) {
    val needsConfirmation: Boolean get() = pendingMode != null || armPhase == "STOPPING" ||
        canConfirmFault || trialNeedsStopConfirmation || postureConfirmationPending

    fun confirmationBlockerText(blocker: String?): String =
        if (needsConfirmation && blocker != null) "切换/停稳确认暂不可用：$blocker\n" else ""
}
