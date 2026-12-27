package com.studyos.android

import org.junit.Assert.*
import org.junit.Test
import org.json.JSONObject

class ConversationCodecTest {
    @Test fun `history round trip keeps conversation cards and active photo`() {
        val photo = StudyImage("camera.jpg", "image/jpeg", byteArrayOf(1, 2, 3))
        val proposal = StudyResponse("保存题目", emptyList(),
            StudyConfirmation("proposal-1", ProposalType.PROBLEM, "记录这道题",
                listOf("题目" to "叠加定理练习")),
            StudyContext(1, "电路基础", 2, 8), listOf("CONFIRM_PROPOSAL"), emptyList())
        val history = StudyHistory(listOf(
            ConversationItem("user", "请帮我看看这张图片。", images = listOf(photo)),
            ConversationItem("assistant", "保存题目", proposal)),
            emptyList(), listOf(photo), 7, null, 42)

        val restored = ConversationCodec.decode(ConversationCodec.encode(history))
        assertEquals(2, restored.items.size)
        assertEquals("请帮我看看这张图片。", restored.items[0].text)
        assertArrayEquals(photo.bytes, restored.items[0].images.single().bytes)
        assertEquals(ProposalType.PROBLEM, restored.items[1].response!!.confirmation!!.type)
        assertEquals("叠加定理练习", restored.items[1].response!!.confirmation!!.preview.single().second)
        assertEquals(7, restored.activeProblemId)
        assertEquals(42, restored.conversationId)
        assertArrayEquals(photo.bytes, restored.activeImages.single().bytes)
        val legacy = JSONObject(ConversationCodec.encode(history)).apply { remove("conversation_id") }
        assertNull(ConversationCodec.decode(legacy.toString()).conversationId)
    }
}
