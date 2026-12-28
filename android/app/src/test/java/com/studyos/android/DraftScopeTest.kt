package com.studyos.android

import org.junit.Assert.*
import org.junit.Test

class DraftScopeTest {
    @Test fun memoryOnlyDraftsDoNotSurviveProcessReplacement() {
        val slots = listOf(null, StudyCourse(1, "A"), StudyCourse(2, "B"))
        fun fresh() = slots.map { QuestionDraft() }
        val original = fresh()
        original.forEachIndexed { index, draft -> draft.text = "Question$index" }
        assertTrue(original.all { it.text.isNotEmpty() })
        assertTrue(fresh().all { it.text.isEmpty() })
    }

    @Test fun onlyTheExactOriginalSlotCanReadText() {
        val a = StudyCourse(1, "A")
        fun slot(server: String = "local", epoch: String = "one",
                 course: StudyCourse? = a, session: Int? = 7) =
            draftSlot(server, epoch, course, session)
        assertNull(slot(server = ""))
        assertNull(slot(epoch = ""))
        assertNull(slot(course = null))
        assertEquals(slot(), slot(course = a.copy()))
        val keys = listOf(slot(), slot("other"), slot(epoch = "two"),
            slot(course = a.copy(id = 2)), slot(course = a.copy(name = "B")),
            slot(session = 8), slot(session = null), slot(course = null, session = null))
        assertFalse(keys.contains(null))
        assertEquals(keys.size, keys.distinct().size)
    }
}
