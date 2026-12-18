package com.example.m20remoteprobe

import org.json.JSONObject

/** Serialize one consumed UI request inside the existing session/ticket input packet. */
internal object PostureRequestJson {
    fun encode(action: String, id: Long, mode: String?, epoch: Long?, orientationEnabled: Boolean?): JSONObject {
        require(TouchModePolicy.validRequestPayload(action, orientationEnabled))
        return JSONObject().put("id", id).put("action", action)
            .put("mode", mode ?: JSONObject.NULL).put("mode_epoch", epoch ?: JSONObject.NULL)
            .also { json -> orientationEnabled?.let { json.put("enabled", it) } }
    }
}
