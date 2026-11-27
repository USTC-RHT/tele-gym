package com.example.m20remoteprobe

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class GripperUiStateTest {
    private val ready = GripperUiState(available = true, ready = true, state = "IDLE")

    @Test fun onlyConfirmedArmModeWithServerPermissionCanRequest() {
        assertTrue(ready.permits("ARM", null, true))
        assertFalse(ready.permits("DOG", null, true))
        assertFalse(ready.permits(null, null, true))
        assertFalse(ready.permits("ARM", "DOG", true))
        assertFalse(ready.permits("ARM", null, false))
    }

    @Test fun MissingBusyUnavailableAndUnknownFeedbackNeverEnableActions() {
        assertFalse(GripperUiState().permits("ARM", null, true))
        assertFalse(ready.copy(busy = true).permits("ARM", null, true))
        assertFalse(ready.copy(available = false).permits("ARM", null, true))
        assertFalse(ready.copy(ready = false).permits("ARM", null, true))
        for (state in listOf("QUEUED", "EXECUTING", "UNKNOWN", "OFFLINE", "NEW_STATE")) {
            assertFalse(ready.copy(state = state).permits("ARM", null, true))
        }
    }

    @Test fun QueuedAndExecutingAreNotReportedAsCompleted() {
        assertTrue(ready.copy(state = "QUEUED").text.contains("尚未完成"))
        assertTrue(ready.copy(state = "EXECUTING").text.contains("等待完成反馈"))
        assertTrue(ready.copy(state = "SUCCEEDED").text.contains("已收到动作完成反馈"))
        assertTrue(ready.copy(state = "UNKNOWN").text.contains("执行结果未知"))
        assertTrue(ready.copy(state = "NEW_STATE").text.contains("未识别状态：NEW_STATE"))
        assertTrue(ready.copy(state = "REJECTED").permits("ARM", null, true))
    }

    @Test fun OptionalFeedbackDoesNotInventPositionOrForce() {
        assertFalse(ready.text.contains("位置"))
        assertFalse(ready.text.contains("力读数"))
        assertFalse(ready.text.contains("错误码"))
        val text = ready.copy(position = "500", currentForce = "0", error = "0").text
        assertTrue(text.contains("位置读数：500"))
        assertTrue(text.contains("力读数：0"))
        assertTrue(text.contains("错误码：0"))
    }

    @Test fun InitializationRequiresExplicitCapabilityAndUninitializedState() {
        val initial = GripperUiState(available = true, state = "UNINITIALIZED", canInitialize = true)
        assertTrue(initial.permitsInitialization("ARM", null, true))
        assertFalse(initial.permits("ARM", null, true))
        assertFalse(initial.copy(canInitialize = false).permitsInitialization("ARM", null, true))
        assertFalse(initial.copy(state = "IDLE").permitsInitialization("ARM", null, true))
        assertFalse(initial.copy(available = false).permitsInitialization("ARM", null, true))
        assertFalse(initial.copy(busy = true).permitsInitialization("ARM", null, true))
        assertFalse(initial.copy(ready = true).permitsInitialization("ARM", null, true))
        assertFalse(initial.permitsInitialization("DOG", null, true))
        assertFalse(initial.permitsInitialization("ARM", "DOG", true))
        assertFalse(initial.permitsInitialization("ARM", null, false))
        assertTrue(initial.text.contains("尚未初始化"))
    }
}
