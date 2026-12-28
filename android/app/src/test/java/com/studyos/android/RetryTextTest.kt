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

    @Test fun followRequiresExactHomeHistoryAndReplyLink() {
        val saved = HomeFollow(3, RetryText(UUID.randomUUID().toString(), "test\nquestion", 7))
        assertEquals(saved, HomeFollow.read(saved.encode()))
        assertNull(HomeFollow.read(saved.copy(session = 0).encode()))
        val home = StudyConversation(3, "", null, null, null)
        val anchor = StudyMessage(7, "assistant", "", conversationId = 3)
        val user = StudyMessage(8, "user", saved.retry.question, conversationId = 3,
            clientId = saved.retry.client)
        val reply = StudyMessage(9, "assistant", "", conversationId = 3, replyTo = 8)
        assertEquals(HomeFollow.State.UNSENT, saved.check(home, listOf(anchor)))
        assertEquals(HomeFollow.State.WAITING, saved.check(home, listOf(anchor, user)))
        assertEquals(HomeFollow.State.ANSWERED, saved.check(home, listOf(anchor, user, reply)))
        assertEquals(HomeFollow.State.MISMATCH, saved.check(home.copy(courseId = 1), listOf(anchor)))
        assertEquals(HomeFollow.State.MISMATCH, saved.check(home.copy(id = 4), listOf(anchor)))
        assertEquals(HomeFollow.State.MISMATCH, saved.check(home, listOf(anchor.copy(conversationId = 4))))
        assertEquals(HomeFollow.State.MISMATCH, saved.check(home, listOf(anchor, user.copy(clientId = "other"))))
        assertEquals(HomeFollow.State.MISMATCH, saved.check(home, listOf(anchor, user, reply.copy(replyTo = 2))))
    }

    @Test fun onlyCurrentConnectedPendingFollowCanBeOfferedAndCleared() {
        val saved = HomeFollow(3, RetryText(UUID.randomUUID().toString(), "pending", 7))
        assertFalse(HomeFollow.available(true, false) { HomeFollow.read("") })
        assertFalse(HomeFollow.available(false, false) { error("offline") })
        assertFalse(HomeFollow.available(true, true) { error("busy") })
        assertTrue(HomeFollow.available(true, false) { saved })
        assertFalse(saved.matches(null, saved.retry.client))
        assertFalse(saved.matches(4, saved.retry.client))
        assertFalse(saved.matches(3, "other"))
        assertTrue(saved.matches(3, saved.retry.client))
    }
}
