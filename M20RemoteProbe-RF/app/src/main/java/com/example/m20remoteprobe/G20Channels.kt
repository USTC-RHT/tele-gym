package com.example.m20remoteprobe

/** Display-only default mapping, verified against DeepRoboticsLab/m20-android-sdk
 * ControllerSDK/src/main/java/com/robotcontroller/impl/YzG20ConnectUtils.kt.
 * No channel settings are applied. Check physical controls against the raw display.
 */
object G20Channels {
    data class Axis(val name: String, val channel: Int, val raw: Int) {
        val normalized: Float get() = ((raw - 1500f) / 450f).coerceIn(-1f, 1f)
    }
    private val buttons = listOf(
        10 to "L1", 6 to "L2", 14 to "R1", 15 to "R2",
        5 to "HOME", 12 to "STOP", 7 to "CAMERA", 11 to "PUMP"
    )

    fun axes(channels: IntArray): List<Axis> {
        require(channels.size >= 16) { "需要至少 16 个通道" }
        return listOf(
            Axis("左摇杆 X", 4, channels[3]), Axis("左摇杆 Y", 3, channels[2]),
            Axis("右摇杆 X", 1, channels[0]), Axis("右摇杆 Y", 2, channels[1])
        )
    }

    fun pressed(channels: IntArray): List<String> {
        require(channels.size >= 16) { "需要至少 16 个通道" }
        return buttons.filter { channels[it.first] == 1950 }.map { it.second }
    }
}
