package com.example.m20remoteprobe

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class PostureUiStateTest {
    private val offCenter = "请将摇杆回中、松开按键并等待新鲜输入"

    @Test fun movingSticksDuringTeleopDoesNotAskForStopConfirmation() {
        // A normal DOG run has no arm stop or pending switch; ARM stays ACTIVE.
        for (armPhase in listOf("READY", "ACTIVE")) {
            val state = PostureUiState(armPhase = armPhase)
            assertFalse(state.needsConfirmation)
            assertEquals("", state.confirmationBlockerText(offCenter))
        }
    }

    @Test fun actualStopSwitchAndRecoveryKeepTheirConfirmationInstructions() {
        val contexts = listOf(
            PostureUiState(pendingMode = "DOG"),
            PostureUiState(pendingMode = "ARM"),
            PostureUiState(armPhase = "STOPPING"),
            PostureUiState(canConfirmFault = true),
            PostureUiState(trialNeedsStopConfirmation = true),
            PostureUiState(postureConfirmationPending = true),
        )
        for (state in contexts) {
            assertTrue(state.needsConfirmation)
            assertTrue(state.confirmationBlockerText(offCenter).contains(offCenter))
            assertEquals("", state.confirmationBlockerText(null))
        }
    }

    @Test fun completedStopDoesNotInventAnotherConfirmationRequirement() {
        assertEquals("", PostureUiState(armPhase = "READY").confirmationBlockerText(offCenter))
    }
}
