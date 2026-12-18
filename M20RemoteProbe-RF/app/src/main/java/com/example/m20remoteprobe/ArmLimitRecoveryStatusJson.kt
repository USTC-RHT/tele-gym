package com.example.m20remoteprobe

import org.json.JSONObject

internal object ArmLimitRecoveryStatusJson {
    fun parse(dual: JSONObject?): ArmLimitRecoveryUiState {
        val value = dual?.optJSONObject("limit_recovery") ?: return ArmLimitRecoveryUiState()
        fun angles(key: String): List<Any?>? = value.optJSONArray(key)?.let { array ->
            (0 until array.length()).map { array.opt(it) }
        }
        val violations = value.optJSONArray("violations")?.let { array ->
            (0 until array.length()).map { i ->
                array.optJSONObject(i)?.let { row -> row.keys().asSequence().associateWith { row.opt(it) } }
                    ?: emptyMap()
            }
        }
        return ArmLimitRecoveryUiState.fromRaw(value.opt("available"), value.opt("can_start"),
            value.opt("active"), value.opt("phase"), value.opt("reason"),
            angles("current_deg"), angles("target_deg"), value.opt("joint_index"),
            value.opt("excess_deg"), value.opt("progress"), value.opt("requires_recenter"),
            angles("joint_indices"), violations, value.has("joint_indices") || value.has("violations"))
    }
}
