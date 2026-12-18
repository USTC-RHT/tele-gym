package com.example.m20remoteprobe

import org.junit.Assert.*
import org.junit.Test

class ArmMultiLimitRecoveryUiStateTest {
    private val current = listOf(-178.2,121.2,-178.2,178.2,-121.2,178.2)
    private val target = listOf(-177.0,120.0,-177.0,177.0,-120.0,177.0)
    private fun rows(indices: List<Int>) = indices.map { i -> mapOf<String,Any?>(
        "index" to i,"joint" to "J${i+1}","current_deg" to current[i],
        "limit_deg" to (current[i] + if (current[i] < 0) .2 else -.2),
        "excess_deg" to .2,"direction" to (if(current[i] < 0) 1 else -1),"target_deg" to target[i]) }
    private fun state(indices: List<Any?>?=(0..5).toList(),
                      violations: List<Map<String,Any?>>?=rows((0..5).toList()),
                      canStart: Boolean=true, active: Boolean=false, phase: String="IDLE",
                      recenter: Boolean=false, goal: List<Any?>?=target) =
        ArmLimitRecoveryUiState.fromRaw(true,canStart,active,phase,"所有超限关节",current,goal,
            0,.2,if(active) .5 else null,recenter,indices,violations,true)

    @Test fun everyJointCanIndependentlyUseTheSameRecoveryAction() {
        for(i in 0..5) {
            val item=state(listOf(i),rows(listOf(i)))
            assertTrue("J${i+1}",item.permits("ARM",null,false,true))
            assertEquals(listOf(i),item.jointIndices)
            assertTrue(item.jointNoticeText.contains("J${i+1}  当前"))
            assertEquals("超限恢复",item.buttonText)
        }
    }

    @Test fun allSixViolationsHaveTheirOwnRowsAndTargets() {
        val item=state()
        assertTrue(item.permits("ARM",null,false,true))
        assertEquals((0..5).toList(),item.jointIndices)
        assertEquals(7,item.jointNoticeText.lines().size)
        for(i in 0..5) {
            val row=item.jointNoticeText.lines()[i+1]
            assertTrue(row.startsWith("J${i+1}  "))
            assertTrue(row.contains("当前"));assertTrue(row.contains("目标"));assertTrue(row.contains("超限"))
        }
        assertEquals(target,item.targetDeg)
    }

    @Test fun malformedMultiJointMetadataCannotFallBackToFirstJointPermission() {
        val validRows=rows((0..5).toList())
        val invalid=listOf(
            state(indices=null),state(violations=null),state(indices=listOf(0,0)),
            state(indices=listOf(0,6)),state(indices=listOf(0,"1")),state(indices=listOf(0,1.0)),
            state(violations=validRows.reversed()),state(violations=validRows.dropLast(1)),
            state(violations=validRows.mapIndexed { i,row -> if(i==5) row+mapOf("direction" to 0) else row }),
            state(violations=validRows.mapIndexed { i,row -> if(i==5) row+mapOf("excess_deg" to Double.NaN) else row }),
            state(violations=validRows.mapIndexed { i,row -> if(i==5) row+mapOf("current_deg" to "1") else row }))
        for(item in invalid) assertFalse(item.permits("ARM",null,false,true))
    }

    @Test fun ineligibleLargeViolationsStillRemainVisibleWithoutATarget() {
        val all=rows((0..5).toList()).map { it+mapOf("target_deg" to null,"excess_deg" to 2.5) }
        val item=state(canStart=false,violations=all,goal=null)
        assertFalse(item.permits("ARM",null,false,true))
        for(i in 1..6) assertTrue(item.jointNoticeText.contains("J$i  当前"))
        assertTrue(item.jointNoticeText.contains("超限 2.50°"))
        assertFalse(item.jointNoticeText.contains("目标"))
    }

    @Test fun emptyLatestDiagnosticClearsAllJointRowsAndAvailabilityToStart() {
        val item=state(indices=emptyList(),violations=emptyList(),canStart=false,goal=null)
        assertTrue(item.available)
        assertFalse(item.relevant)
        assertFalse(item.permits("ARM",null,false,true))
        assertEquals(1,item.jointNoticeText.lines().size)
        assertNull(item.jointIndex)
    }

    @Test fun buttonStaysFourCharactersWhileProgressAndRecenterRemainVisibleSeparately() {
        for(phase in listOf("IDLE","WAITING_STOP","PLANNING","MOVING","COMPLETED","FAILED","CANCELLED")) {
            val item=state(active=phase=="MOVING",phase=phase,recenter=phase=="COMPLETED")
            assertEquals("超限恢复",item.buttonText)
            if(phase=="MOVING") {
                assertTrue(item.jointNoticeText.contains("50%"))
                assertFalse(item.permits("ARM",null,false,true))
            }
            if(phase=="COMPLETED") {
                assertTrue(item.jointNoticeText.contains("摇杆回中"))
                assertEquals(8,item.jointNoticeText.lines().size)
            }
        }
    }
}
