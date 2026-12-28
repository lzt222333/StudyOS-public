package com.studyos.android

import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class StudyApiTest {
    private val response = """{"message":"题目已保存。","entities":[{"type":"problem","id":7,"title":"叠加定理","detail":null}],"confirmation":null,"active_context":{"course_id":1,"course_name":"电路基础","classroom_id":3,"classroom_minutes":38},"ui_actions":[{"type":"OPEN_PROBLEM","entity_id":7},{"type":"CLEAR_ATTACHMENTS","entity_id":null}],"limitations":[]}"""

    @Test fun `API sends auth and image then parses structured response`() {
        MockWebServer().use { server ->
            server.enqueue(MockResponse().setBody(response))
            val api = StudyApi(server.url("/").toString(), "secret-token")
            val answer = api.interact("这里为什么？", listOf(StudyImage("board.png", "image/png", byteArrayOf(1, 2, 3))),
                1, null, listOf(StudyTurn("user", "请看黑板")))
            val request = server.takeRequest()
            assertEquals("Bearer secret-token", request.getHeader("Authorization"))
            assertEquals("/api/v1/ai/interact", request.path)
            val body = JSONObject(request.body.readUtf8())
            assertEquals("AQID", body.getJSONArray("images").getJSONObject(0).getString("data_base64"))
            assertEquals("请看黑板", body.getJSONArray("conversation_context").getJSONObject(0).getString("content"))
            assertEquals(7, answer.entities.first().id)
            assertNull(answer.entities.first().detail)
            assertNull(StudyApi.parseResponse(JSONObject(response.replace(
                "\"detail\":null", "\"detail\":\"null\""))).entities.first().detail)
            assertEquals(3, answer.context.classroomId)
            assertTrue("CLEAR_ATTACHMENTS" in answer.actions)
        }
    }

    @Test fun `confirmation and auth failures are surfaced`() {
        MockWebServer().use { server ->
            server.enqueue(MockResponse().setBody("""{"detail":"未授权。"}""").setResponseCode(401))
            val api = StudyApi(server.url("/").toString(), "bad")
            try { api.status(); fail("应拒绝无效 token") }
            catch (error: ApiException) { assertEquals(401, error.status) }
            server.takeRequest()
            server.enqueue(MockResponse().setBody(response))
            api.confirm("proposal-1")
            assertEquals("proposal-1", JSONObject(server.takeRequest().body.readUtf8()).getString("proposal_id"))
        }
    }

    @Test fun `rendering contract distinguishes cards and confirmation`() {
        val parsed = StudyApi.parseResponse(JSONObject("""{"message":"保存题目","entities":[{"type":"problem","id":1,"title":"题目"}],"confirmation":{"proposal_id":"one","type":"problem","title":"任意显示文案","preview":{"课程":"电路基础"}},"active_context":{},"ui_actions":[],"limitations":[]}"""))
        assertEquals("题目", parsed.entities.single().title)
        assertEquals("电路基础", parsed.confirmation!!.preview.single().second)
        assertEquals(ProposalType.PROBLEM, parsed.confirmation.type)
        assertEquals("保存", confirmationButtonText(parsed.confirmation))
        assertEquals("结束并总结", confirmationButtonText(StudyConfirmation("two", ProposalType.END_CLASSROOM,
            "任意显示文案", emptyList())))
        assertEquals(ProposalType.MISTAKE, ProposalType.fromWire("mistake"))
    }

    @Test fun `public http is rejected`() {
        assertFalse(validServerUrl("http://example.com", false))
        assertFalse(validServerUrl("http://example.com", true))
        assertTrue(validServerUrl("https://example.com", false))
        assertTrue(validServerUrl("http://10.0.2.2:8765", true))
    }

    @Test fun `conversation turn sends stable id and parses server identity`() {
        MockWebServer().use { server ->
            server.enqueue(MockResponse().setBody("""{"message":"回答","entities":[],"confirmation":null,"active_context":{},"ui_actions":[],"limitations":[],"conversation_id":8,"user_message_id":21,"assistant_message_id":22,"active_visual_message_id":21,"title":"黑板问题","course_id":3}"""))
            val api = StudyApi(server.url("/").toString(), "token")
            val reply = api.turn("这里为什么？", listOf(StudyImage("board.png", "image/png", byteArrayOf(1))),
                null, "fixed-uuid", 3, null)
            val request = server.takeRequest()
            assertEquals("/api/v1/conversations/turns", request.path)
            val body = JSONObject(request.body.readUtf8())
            assertEquals("fixed-uuid", body.getString("client_message_id"))
            assertEquals(1, body.getJSONArray("images").length())
            assertEquals(8, reply.conversationId)
            assertEquals(21, reply.activeVisualMessageId)
            assertEquals("黑板问题", reply.conversationTitle)
        }
    }

    @Test fun `history page loads thumbnail through authenticated endpoint`() {
        MockWebServer().use { server ->
            server.enqueue(MockResponse().setBody("""{"messages":[{"id":1,"role":"user","content":"看图","attachments":[{"id":9,"filename":"board.png","mime_type":"image/png","url":"/api/v1/conversation-attachments/9","thumbnail_url":"/api/v1/conversation-attachments/9/thumbnail"}]}],"has_more":true,"next_before_id":1}"""))
            server.enqueue(MockResponse().setBody("preview"))
            val api = StudyApi(server.url("/").toString(), "token")
            val page = api.messages(7)
            assertEquals(1, page.messages.size)
            assertTrue(page.hasMore)
            assertEquals(1, page.nextBeforeId)
            assertEquals("preview", page.messages.first().images.first().bytes.toString(Charsets.UTF_8))
            assertEquals("/api/v1/conversations/7/messages", server.takeRequest().path)
            val imageRequest = server.takeRequest()
            assertEquals("/api/v1/conversation-attachments/9/thumbnail", imageRequest.path)
            assertEquals("Bearer token", imageRequest.getHeader("Authorization"))
        }
    }

    @Test fun `course correction uses compatible post request`() {
        MockWebServer().use { server ->
            server.enqueue(MockResponse().setBody("""{"id":7,"title":"问题","course_id":2,"course_name":"概率论","active_visual_message_id":null}"""))
            val api = StudyApi(server.url("/").toString(), "token")
            val updated = api.updateConversationCourse(7, 2)
            val request = server.takeRequest()
            assertEquals("POST", request.method)
            assertEquals("/api/v1/conversations/7/course", request.path)
            assertEquals(2, JSONObject(request.body.readUtf8()).getInt("course_id"))
            assertEquals("概率论", updated.courseName)
        }
    }

    @Test fun homeInspectionRequiresExplicitStableOwnershipAndNeverPosts() {
        val saved = HomeFollow(3, RetryText(java.util.UUID.randomUUID().toString(), "pending", 7))
        val home = """{"id":3,"title":"demo","course_id":null}"""
        val history = """{"messages":[{"id":7,"conversation_id":3,"role":"assistant","content":"ok","attachments":[]}],"has_more":false}"""
        MockWebServer().use { server ->
            val api = StudyApi(server.url("/").toString(), "synthetic")
            for (status in listOf(401, 503)) {
                server.enqueue(MockResponse().setResponseCode(status))
                try {
                    api.inspectHomeFollow(saved)
                    fail("Expected failed inspection")
                } catch (error: ApiException) {
                    assertEquals(status, error.status)
                }
                assertEquals("GET", server.takeRequest().method)
            }
            for (changed in listOf("""{"id":3,"title":"demo"}""",
                """{"id":4,"title":"demo","course_id":null}""",
                """{"id":3,"title":"demo","course_id":1}""", home)) {
                for (body in listOf(home, history, changed)) server.enqueue(MockResponse().setBody(body))
                val (state, rows) = api.inspectHomeFollow(saved)
                if (changed == home) {
                    assertEquals(HomeFollow.State.UNSENT, state)
                    assertEquals(7, rows.single().id)
                } else {
                    assertEquals(HomeFollow.State.MISMATCH, state)
                    assertTrue(rows.isEmpty())
                }
                for (suffix in listOf("", "/messages", "")) {
                    val request = server.takeRequest()
                    assertEquals("GET", request.method)
                    assertEquals("/api/v1/conversations/3$suffix", request.path)
                }
            }
            assertEquals(14, server.requestCount)
        }
    }
}
