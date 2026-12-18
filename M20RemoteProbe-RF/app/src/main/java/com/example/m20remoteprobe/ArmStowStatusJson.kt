package com.example.m20remoteprobe

import org.json.JSONObject

/** Optional extension: old servers remain usable, with their stow button disabled. */
internal object ArmStowStatusJson {
    fun parse(dual: JSONObject?): ArmStowUiState {
        val value = dual?.optJSONObject("stow") ?: return ArmStowUiState()
        val target = value.optJSONArray("target_deg")
        return ArmStowUiState.fromRaw(value.opt("available"), value.opt("active"),
            value.opt("phase"), value.opt("reason"), value.opt("progress"),
            target?.let { array -> (0 until array.length()).map { array.opt(it) } })
    }
}
