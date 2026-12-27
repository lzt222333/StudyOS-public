package com.studyos.android

import org.junit.Assert.*
import org.junit.Test
import java.util.UUID

class RetryTextTest {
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
