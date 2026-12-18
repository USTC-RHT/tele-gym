package com.example.m20remoteprobe

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class PostureUiStateTest {
    private fun canSetOrientation(supported: Boolean = true, mode: String? = "ARM",
                                  pending: String? = null, activating: Boolean = false,
                                  controlling: Boolean = true, running: Boolean = true,
                                  waiting: Boolean = false, queued: Boolean = false,
                                  freshInput: Boolean = true, age: Long = 0,
                                  permitted: Boolean = true): Boolean =
        TouchModePolicy.maySetOrientation(supported, mode, pending, activating, controlling,
            running, waiting, queued, freshInput, age, permitted)

    @Test fun orientationPayloadMustSetAnExplicitBooleanInsteadOfTogglingOnReplay() {
        val action = TouchModePolicy.ORIENTATION_ACTION
        assertTrue(TouchModePolicy.validRequestPayload(action, true))
        assertTrue(TouchModePolicy.validRequestPayload(action, false))
        assertFalse(TouchModePolicy.validRequestPayload(action, null))
        assertFalse(TouchModePolicy.validRequestPayload("select-arm", true))
        assertTrue(TouchModePolicy.validRequestPayload("select-arm", null))
    }

    @Test fun orientationNeedsFreshInputButCanBeSelectedBeforeStickRecentering() {
        val action = TouchModePolicy.ORIENTATION_ACTION
        assertFalse(TouchModePolicy.requiresNeutral(action))
        assertTrue(TouchModePolicy.requiresFreshSample(action))
        assertFalse(TouchModePolicy.requiresFreshSample("teleop-stop"))
        assertTrue(canSetOrientation())
        assertFalse(canSetOrientation(freshInput = false))
    }

    @Test fun orientationIsOnlyAvailableForAnActiveArmWithoutModeHandoff() {
        assertFalse(canSetOrientation(mode = null))
        assertFalse(canSetOrientation(mode = "DOG"))
        assertFalse(canSetOrientation(pending = "ARM"))
        assertFalse(canSetOrientation(activating = true))
        assertFalse(canSetOrientation(controlling = false))
    }

    @Test fun orientationCannotBypassServerCapabilityPermissionOrFreshness() {
        assertFalse(canSetOrientation(supported = false))
        assertFalse(canSetOrientation(permitted = false))
        assertFalse(canSetOrientation(running = false))
        assertFalse(canSetOrientation(waiting = true))
        assertFalse(canSetOrientation(queued = true))
        assertFalse(canSetOrientation(age = -1))
        assertTrue(canSetOrientation(age = 300))
        assertFalse(canSetOrientation(age = 301))
    }

    @Test fun orientationRequestCannotCrossStopOrMappingEpoch() {
        val action = TouchModePolicy.ORIENTATION_ACTION
        assertTrue(TouchModePolicy.sameContext(action, "ARM", 6, "ARM", 6))
        assertFalse(TouchModePolicy.sameContext(action, "ARM", 6, "ARM", 7))
        assertFalse(TouchModePolicy.sameContext(action, "ARM", 6, "DOG", 7))
        assertTrue(TouchModePolicy.sameContext("teleop-stop", "ARM", 6, "DOG", 7))
    }

    @Test fun orientationCompletesOnItsStableAckWithoutRevivingAnotherRequest() {
        val action = TouchModePolicy.ORIENTATION_ACTION
        assertTrue(TouchModePolicy.finishesRequest(8, 8, action, "STABLE"))
        assertTrue(TouchModePolicy.finishesRequest(8, 8, action, "REJECTED"))
        assertTrue(TouchModePolicy.finishesRequest(8, 8, action, "UNKNOWN"))
        assertFalse(TouchModePolicy.finishesRequest(8, 8, action, "TRIAL"))
        assertFalse(TouchModePolicy.finishesRequest(9, 8, action, "STABLE"))
    }

    @Test fun terminalResultsReleaseOnlyTheirOwnOutstandingRequest() {
        for (phase in listOf("STABLE", "REJECTED", "UNKNOWN")) {
            assertTrue(TouchModePolicy.finishesRequest(12, 12, "stand", phase))
            assertFalse(TouchModePolicy.finishesRequest(13, 12, "stand", phase))
            assertFalse(TouchModePolicy.finishesRequest(0, 0, "stand", phase))
        }
        assertFalse(TouchModePolicy.finishesRequest(12, 12, "stand", "CHECKING"))
        assertFalse(TouchModePolicy.finishesRequest(12, 12, "stand", "EXECUTING"))
    }

    @Test fun trialAcknowledgementCompletesSelectionButNotAnUnfinishedPostureRequest() {
        assertTrue(TouchModePolicy.finishesRequest(12, 12, "select-dog", "TRIAL"))
        assertTrue(TouchModePolicy.finishesRequest(12, 12, "select-arm", "TRIAL"))
        assertFalse(TouchModePolicy.finishesRequest(12, 12, "stand", "TRIAL"))
        assertFalse(TouchModePolicy.finishesRequest(12, 12, "lie-down", "TRIAL"))
    }

    @Test fun unknownResultReleasesWaitingButCannotBypassServerFaultPermissions() {
        var awaiting = 12L
        if (TouchModePolicy.finishesRequest(awaiting, 12, "stand", "UNKNOWN")) awaiting = 0L
        assertEquals(0L, awaiting)
        assertFalse(TouchModePolicy.maySelect(true, true, awaiting != 0L, false, true, 0, false))
        val stopped = PostureUiState(mode = "DOG", touchSupported = true,
            controlEnabled = false, fault = "姿态反馈异常")
        assertFalse(stopped.controlEnabled)
        assertFalse(stopped.busy)
        assertTrue(stopped.text.contains("姿态反馈异常"))
    }

    @Test fun recoveryStillNeedsCurrentPermissionAndExplicitNewSelectionContext() {
        assertTrue(TouchModePolicy.finishesRequest(12, 12, "stand", "UNKNOWN"))
        assertTrue(TouchModePolicy.maySelect(true, true, false, false, true, 0, true))
        // Clearing an ACK does not arm a target. Only a new explicit request
        // carries the current context, and becomes stale after its handoff.
        assertFalse(PostureUiState(mode = "DOG", touchSupported = true).controlEnabled)
        assertTrue(TouchModePolicy.sameContext("select-dog", "DOG", 5, "DOG", 5))
        assertFalse(TouchModePolicy.sameContext("stand", "DOG", 4, "DOG", 5))
        assertFalse(TouchModePolicy.sameContext("select-dog", "DOG", 5, "DOG", 6))
    }

    @Test fun selectionCanBeRequestedWithDeflectedSticksButOtherActionsKeepTheirGate() {
        for (action in listOf("select-dog", "select-arm")) {
            assertTrue(TouchModePolicy.isSelection(action))
            assertFalse(TouchModePolicy.requiresNeutral(action))
        }
        assertFalse(TouchModePolicy.requiresNeutral("teleop-stop"))
        assertTrue(TouchModePolicy.requiresNeutral("gripper-open"))
        assertTrue(TouchModePolicy.requiresNeutral("stand"))
        assertFalse(TouchModePolicy.isSelection("toggle"))
    }

    @Test fun selectionStillRequiresCurrentInputAndServerPermission() {
        assertTrue(TouchModePolicy.maySelect(true, true, false, false, true, 300, true))
        assertFalse(TouchModePolicy.maySelect(false, true, false, false, true, 0, true))
        assertFalse(TouchModePolicy.maySelect(true, false, false, false, true, 0, true))
        assertFalse(TouchModePolicy.maySelect(true, true, false, false, false, 0, true))
        assertFalse(TouchModePolicy.maySelect(true, true, false, false, true, 0, false))
        assertFalse(TouchModePolicy.maySelect(true, true, false, false, true, -1, true))
        assertFalse(TouchModePolicy.maySelect(true, true, false, false, true, 301, true))
    }

    @Test fun repeatedTapCannotQueueWhilePreviousRequestIsOutstanding() {
        assertFalse(TouchModePolicy.maySelect(true, true, true, false, true, 0, true))
        assertFalse(TouchModePolicy.maySelect(true, true, false, true, true, 0, true))
    }

    @Test fun sampleFreshnessRejectsMissingBackwardOrStaleSamples() {
        assertTrue(TouchModePolicy.freshSample(16, 0))
        assertTrue(TouchModePolicy.freshSample(16, 200))
        assertFalse(TouchModePolicy.freshSample(15, 0))
        assertFalse(TouchModePolicy.freshSample(16, null))
        assertFalse(TouchModePolicy.freshSample(16, -1))
        assertFalse(TouchModePolicy.freshSample(16, 201))
    }

    @Test fun staleModeRequestCannotCrossHandoffButStopCan() {
        assertTrue(TouchModePolicy.sameContext("select-arm", "DOG", 4, "DOG", 4))
        assertTrue(TouchModePolicy.sameContext("select-dog", null, 1, null, 1))
        assertFalse(TouchModePolicy.sameContext("select-arm", "DOG", 4, "ARM", 5))
        assertFalse(TouchModePolicy.sameContext("select-arm", "DOG", 4, "DOG", 5))
        assertTrue(TouchModePolicy.sameContext("teleop-stop", "DOG", 4, "ARM", 5))
    }

    @Test fun serverPendingStateDoesNotPresentControlAsAlreadyActive() {
        val state = PostureUiState(mode = "ARM", pendingMode = "ARM", touchSupported = true,
            activationPending = true, controlEnabled = true, reason = "请将摇杆回中")
        assertTrue(state.busy)
        assertEquals("请将摇杆回中", state.text)
        assertEquals("机械臂 控制中", PostureUiState(mode = "ARM", touchSupported = true, controlEnabled = true).text)
    }

    @Test fun faultsRemainVisibleDuringHandoff() {
        val state = PostureUiState(pendingMode = "DOG", touchSupported = true,
            activationPending = true, fault = "机械臂反馈离线")
        assertTrue(state.text.contains("机械臂反馈离线"))
        assertFalse(state.text.contains("确认停稳"))
    }

    @Test fun unsupportedServiceAndStoppedModeDoNotPretendControlIsEnabled() {
        assertEquals("控制服务版本不匹配，请重新连接", PostureUiState(controlEnabled = true).text)
        val stopped = PostureUiState(mode = "DOG", touchSupported = true)
        assertFalse(stopped.busy)
        assertEquals("点按机器狗或机械臂开启控制", stopped.text)
    }
}
