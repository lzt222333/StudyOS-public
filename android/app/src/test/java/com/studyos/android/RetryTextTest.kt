package com.studyos.android

import org.junit.Assert.*
import org.junit.Test
import java.util.UUID

class RetryTextTest {
    @Test fun homeRetryRequiresUnchangedTextAndNoAttachment() {
        val record = RetryText(UUID.randomUUID().toString(), "same", 0)
        val fresh = QuestionDraft()
        assertEquals("", fresh.text)
        fresh.restoreHome(record)
        assertEquals("same", fresh.text)
        assertEquals(record.client, fresh.homeClient())
        fresh.add(StudyImage("sample.png", "image/png", byteArrayOf(1)))
        assertNull(fresh.homeClient())
        fresh.clear()
        assertNull(fresh.homeClient())
        fresh.restoreHome(record)
        fresh.text = "changed"
        assertNull(fresh.homeClient())
    }

    @Test fun preserveIdentityAndMultilineTextOnlyOnUnchangedHistory() {
        val pending = RetryText(UUID.randomUUID().toString(), "line one\nline two", 9)
        assertEquals(pending, RetryText.read(pending.encode(), 9))
        assertNull(RetryText.read(pending.encode(), 10))
        assertNull(RetryText.read(pending.encode(), 0))
        assertNull(RetryText.read("broken", 9))
        val first = pending.copy(lastId = 0)
        assertEquals(first, RetryText.read(first.encode(), 0))
        assertNull(RetryText.read(first.encode(), 1))
    }
}
