package com.example.m20remoteprobe

import java.util.Locale

data class ArmJointLimitViolation(
    val index: Int,
    val currentDeg: Double?,
    val limitDeg: Double?,
    val excessDeg: Double?,
    val direction: Int?,
    val targetDeg: Double?,
)

/** Server-owned recovery of every offending joint; the UI never computes a target. */
data class ArmLimitRecoveryUiState(
    val available: Boolean = false,
    val canStart: Boolean = false,
    val active: Boolean = false,
    val phase: String = "UNAVAILABLE",
    val reason: String? = null,
    val currentDeg: List<Double>? = null,
    val targetDeg: List<Double>? = null,
    val jointIndex: Int? = null,
    val excessDeg: Double? = null,
    val progress: Double? = null,
    val requiresRecenter: Boolean = false,
    val jointIndices: List<Int> = emptyList(),
    val violations: List<ArmJointLimitViolation> = emptyList(),
) {
    // ARM READY is intentional: normal continuous control may be blocked by a limit.
    fun permits(mode: String?, pendingMode: String?, activating: Boolean, serverAllowed: Boolean): Boolean =
        mode == "ARM" && pendingMode == null && !activating && serverAllowed &&
            available && canStart && !active && !requiresRecenter && jointIndices.isNotEmpty() &&
            currentDeg != null && targetDeg != null && violations.all { it.excessDeg != null }

    val blocksArmActions: Boolean get() = active || requiresRecenter
    fun blocksRequestsIn(mode: String?): Boolean = active || mode == "ARM" && requiresRecenter
    val relevant: Boolean get() = active || requiresRecenter || jointIndices.isNotEmpty() ||
        phase in setOf("COMPLETED", "CANCELLED", "FAILED")
    val noticeText: String get() = if (requiresRecenter)
        "请将摇杆回中，等待服务端恢复遥控" + (reason?.let { " · $it" } ?: "")
        else reason ?: text
    private fun angle(value: Double) = String.format(Locale.ROOT, "%.2f°", value)

    // A stable four-character label; per-joint feedback has its own multiline panel.
    val buttonText: String get() = "超限恢复"

    private val phaseText: String get() = when (phase) {
        "IDLE" -> if (jointIndices.isNotEmpty()) "超限待恢复" else "超限恢复待命"
        "WAITING_STOP" -> "恢复前等待停止确认"
        "PLANNING" -> "正在检查超限恢复路径"
        "MOVING" -> "超限恢复中"
        "COMPLETED" -> "已回到可控范围"
        "CANCELLED" -> "超限恢复已取消"
        "FAILED" -> "超限恢复失败"
        else -> if (active) "超限恢复状态待确认" else "超限恢复暂不可用"
    }

    /** One row per joint. Never drop all but the first offending joint. */
    val jointNoticeText: String get() {
        val header = phaseText + (if (active) progress?.let { " ${(it*100).toInt()}%" } ?: "" else "")
        val rows = jointIndices.map { index ->
            val violation = violations.firstOrNull { it.index == index }
            val current = currentDeg?.getOrNull(index) ?: violation?.currentDeg
            val target = targetDeg?.getOrNull(index) ?: violation?.targetDeg
            listOfNotNull("J${index+1}", current?.let { "当前 ${angle(it)}" },
                target?.let { "目标 ${angle(it)}" }, violation?.excessDeg?.let { "超限 ${angle(it)}" })
                .joinToString("  ")
        }
        return (listOf(header) + rows + listOfNotNull("请将摇杆回中".takeIf { requiresRecenter }))
            .joinToString("\n")
    }

    val text: String get() = listOfNotNull(jointNoticeText, reason?.takeIf { it.isNotBlank() })
        .joinToString(" · ")

    companion object {
        const val ACTION = "arm-limit-recover"
        private val phases = setOf("IDLE", "WAITING_STOP", "PLANNING", "MOVING", "COMPLETED", "CANCELLED", "FAILED")
        private fun number(value: Any?): Double? = (value as? Number)?.toDouble()?.takeIf { it.isFinite() }
        private fun index(value: Any?): Int? = when (value) {
            is Int -> value.takeIf { it in 0..5 }
            is Long -> value.takeIf { it in 0L..5L }?.toInt()
            else -> null
        }
        private fun sixAngles(values: List<Any?>?): List<Double>? = values?.takeIf { it.size == 6 }
            ?.map { number(it) }?.takeIf { it.all { value -> value != null } }?.map { requireNotNull(it) }

        fun fromRaw(available: Any?, canStart: Any?, active: Any?, phase: Any?, reason: Any?,
                    current: List<Any?>?, target: List<Any?>?, jointIndex: Any?, excess: Any?,
                    progress: Any?, requiresRecenter: Any?, indices: List<Any?>? = null,
                    violationRows: List<Map<String, Any?>>? = null,
                    hasMultiJointFields: Boolean = false): ArmLimitRecoveryUiState {
            val state = (phase as? String)?.takeIf { it in phases } ?: "UNAVAILABLE"
            val oldIndex = index(jointIndex)
            val now = sixAngles(current)
            val goal = sixAngles(target)
            val oldExcess = number(excess)?.takeIf { it >= 0.0 }
            val parsedIndices = indices?.map { index(it) }
                ?.takeIf { it.all { item -> item != null } }?.map { requireNotNull(it) }
                ?.takeIf { it.size <= 6 && it.distinct().size == it.size }
            val parsedViolations = violationRows?.map { row ->
                val i = index(row["index"])
                if (i == null) null else ArmJointLimitViolation(i,number(row["current_deg"]),
                    number(row["limit_deg"]),number(row["excess_deg"])?.takeIf { it >= 0.0 },
                    when (row["direction"]) { 1, 1L -> 1; -1, -1L -> -1; else -> null },
                    number(row["target_deg"]))
            }?.takeIf { it.all { row -> row != null } }?.map { requireNotNull(it) }
            val multiValid = !hasMultiJointFields || (parsedIndices != null && parsedViolations != null &&
                parsedViolations.map { it.index } == parsedIndices && parsedViolations.all {
                    it.currentDeg != null && it.limitDeg != null && it.excessDeg != null && it.direction != null
                })
            val joints = if (hasMultiJointFields) parsedIndices ?: emptyList() else listOfNotNull(oldIndex)
            val rows = if (hasMultiJointFields) parsedViolations ?: emptyList() else oldIndex?.let {
                listOf(ArmJointLimitViolation(it,now?.get(it),null,oldExcess,null,goal?.get(it)))
            } ?: emptyList()
            return ArmLimitRecoveryUiState(
                available = available == true && canStart is Boolean && active is Boolean &&
                    requiresRecenter is Boolean && state != "UNAVAILABLE" && multiValid,
                canStart = canStart == true, active = active == true, phase = state,
                reason = (reason as? String)?.trim()?.takeIf { it.isNotEmpty() },
                currentDeg = now, targetDeg = goal, jointIndex = joints.firstOrNull(),
                excessDeg = rows.firstOrNull()?.excessDeg,
                progress = number(progress)?.takeIf { it in 0.0..1.0 },
                requiresRecenter = requiresRecenter == true, jointIndices = joints, violations = rows,
            )
        }
    }
}
