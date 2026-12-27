package com.studyos.android

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlinx.coroutines.test.resetMain
import org.junit.After
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test
import java.io.IOException

@OptIn(ExperimentalCoroutinesApi::class)
class StudyViewModelTest {
    private val dispatcher = StandardTestDispatcher()
    @Before fun setup() { Dispatchers.setMain(dispatcher) }
    @After fun cleanup() { Dispatchers.resetMain() }

    private class FakeRepository : StudyRepository {
        var authorized = true
        var receivedImages = 0
        var receivedText = ""
        var clearAttachments = true
        var summaryFailure = false
        var retryCalls = 0
        var networkFailure = false
        var sendCalls = 0
        override suspend fun status() { if (!authorized) throw ApiException(401, "未授权") }
        override suspend fun context() = StudyContext(1, "电路基础", 2, 38)
        override suspend fun interact(text: String, images: List<StudyImage>, courseId: Int?,
                                      problemId: Int?, history: List<StudyTurn>): StudyResponse {
            sendCalls++
            if (networkFailure) throw IOException("Socket exception: technical detail")
            receivedText = text
            receivedImages = images.size
            return StudyResponse("题目已保存。", listOf(StudyEntity("problem", 9, "叠加定理", null)), null,
                StudyContext(1, "电路基础", 2, 39),
                if (clearAttachments) listOf("CLEAR_ATTACHMENTS") else emptyList(), emptyList())
        }
        override suspend fun confirm(id: String) = if (summaryFailure) StudyResponse(
            "课堂已结束，但总结生成失败。请重试。", emptyList(), null,
            StudyContext(null, null, null, null), emptyList(), emptyList(), 2)
        else StudyResponse("错题已保存。",
            listOf(StudyEntity("mistake", 10, "叠加定理", null)), null,
            StudyContext(1, "电路基础", 2, 40), emptyList(), emptyList())
        override suspend fun retryClassSummary(sessionId: Int): StudyResponse {
            retryCalls++
            return StudyResponse("课堂总结已生成。",
                listOf(StudyEntity("class_summary", sessionId, "电路基础", "课堂总结")), null,
                StudyContext(null, null, null, null), emptyList(), emptyList())
        }
        override suspend fun edit(id: String, fields: Map<String, Any?>) = StudyResponse("保存题目",
            emptyList(), StudyConfirmation("new", ProposalType.PROBLEM, "保存题目", listOf("题目" to "修改后")),
            StudyContext(1, "电路基础", 2, 40), emptyList(), emptyList())
    }

    private class ServerRepository : StudyRepository {
        val receivedIds = mutableListOf<String>()
        var failTurn = false
        var stopped = false
        var current = StudyConversation(7, "电流源置零", 1, "电路基础", 1)
        var page = StudyMessagePage(listOf(
            StudyMessage(1, "user", "电流源置零为什么是开路？",
                listOf(StudyImage("board.png", "image/jpeg", byteArrayOf(1)))),
            StudyMessage(2, "assistant", "因为电流为零。")), true, 1)
        override suspend fun status() {}
        override suspend fun context() = StudyContext(null, null, null, null)
        override suspend fun interact(text: String, images: List<StudyImage>, courseId: Int?,
                                      problemId: Int?, history: List<StudyTurn>) =
            StudyResponse("旧接口", emptyList(), null, StudyContext(null, null, null, null),
                emptyList(), emptyList())
        override suspend fun confirm(id: String) = interact("", emptyList(), null, null, emptyList())
        override suspend fun retryClassSummary(sessionId: Int) = confirm("")
        override suspend fun edit(id: String, fields: Map<String, Any?>) = confirm("")
        override suspend fun conversations(query: String) =
            listOf(current).filter { query.isBlank() || it.title.contains(query) }
        override suspend fun conversation(id: Int) = current.takeIf { it.id == id }
        override suspend fun courses() = listOf(StudyCourse(1, "电路基础"), StudyCourse(2, "概率论"))
        override suspend fun messages(id: Int, beforeId: Int?): StudyMessagePage =
            if (beforeId != null) StudyMessagePage(listOf(StudyMessage(0, "user", "更早的提问")),
                false, null) else page
        override suspend fun updateConversationCourse(id: Int, courseId: Int?): StudyConversation {
            current = current.copy(courseId = courseId,
                courseName = if (courseId == 2) "概率论" else null)
            return current
        }
        override suspend fun stopVisual(id: Int): StudyConversation {
            stopped = true
            current = current.copy(activeVisualMessageId = null)
            return current
        }
        override suspend fun turn(text: String, newImages: List<StudyImage>,
                                  activeImages: List<StudyImage>, conversationId: Int?,
                                  clientMessageId: String, courseId: Int?, problemId: Int?,
                                  history: List<StudyTurn>): StudyResponse {
            receivedIds += clientMessageId
            if (failTurn) throw IOException("temporary failure")
            current = current.copy(id = conversationId ?: 7, activeVisualMessageId =
                if (newImages.isNotEmpty()) 3 else current.activeVisualMessageId)
            page = StudyMessagePage(page.messages + StudyMessage(3, "user", text, newImages) +
                StudyMessage(4, "assistant", "服务端回答"), false, null)
            return StudyResponse("服务端回答", emptyList(), null,
                StudyContext(null, null, null, null), emptyList(), emptyList(),
                conversationId = current.id, userMessageId = 3, assistantMessageId = 4,
                activeVisualMessageId = current.activeVisualMessageId,
                conversationTitle = current.title, conversationCourseId = current.courseId)
        }
    }

    @Test fun `send keeps images until response requests clear`() = runTest(dispatcher) {
        val repo = FakeRepository()
        val model = StudyViewModel()
        model.connect(repo)
        advanceUntilIdle()
        assertTrue(model.state.value.connected)
        model.addImage(StudyImage("board.png", "image/png", byteArrayOf(1)))
        model.send("把这道题记下来")
        advanceUntilIdle()
        assertEquals(1, repo.receivedImages)
        assertTrue(model.state.value.images.isEmpty())
        assertEquals(9, model.state.value.activeProblemId)
        model.confirm("one")
        advanceUntilIdle()
        assertEquals("错题已保存。", model.state.value.items.last().text)
    }

    @Test fun `photo alone sends an inferred question`() = runTest(dispatcher) {
        val repo = FakeRepository()
        val model = StudyViewModel()
        model.connect(repo)
        advanceUntilIdle()
        model.addImage(StudyImage("camera.jpg", "image/jpeg", byteArrayOf(1)))
        model.send("")
        advanceUntilIdle()
        assertEquals("请帮我看看这张图片。", repo.receivedText)
        assertEquals(1, repo.receivedImages)
        assertEquals("请帮我看看这张图片。", model.state.value.items.first().text)
        assertEquals(1, model.state.value.items.first().images.size)
        assertTrue(model.state.value.images.isEmpty())
    }

    @Test fun `sent photo remains visible after followup and clear`() = runTest(dispatcher) {
        val repo = FakeRepository().apply { clearAttachments = false }
        val model = StudyViewModel()
        model.connect(repo)
        advanceUntilIdle()
        model.addImage(StudyImage("camera.jpg", "image/jpeg", byteArrayOf(1)))
        model.send("这张图片里有什么？")
        advanceUntilIdle()
        assertTrue(model.state.value.images.isEmpty())
        assertEquals(1, model.state.value.activeImages.size)
        model.send("还是没懂")
        advanceUntilIdle()
        assertEquals(1, repo.receivedImages)
        assertTrue(model.state.value.images.isEmpty())
        assertEquals(1, model.state.value.activeImages.size)
        model.clearImages()
        assertTrue(model.state.value.images.isEmpty())
        assertTrue(model.state.value.activeImages.isEmpty())
        assertEquals(1, model.state.value.items[0].images.size)
        assertTrue(model.state.value.items[2].images.isEmpty())
        model.send("继续解释")
        advanceUntilIdle()
        assertEquals(0, repo.receivedImages)
    }

    @Test fun `connection error and image limit are visible`() = runTest(dispatcher) {
        val repo = FakeRepository().apply { authorized = false }
        val model = StudyViewModel()
        model.connect(repo)
        advanceUntilIdle()
        assertFalse(model.state.value.connected)
        assertEquals("连接信息有误，请检查后重试。", model.state.value.error)
        repeat(4) { assertTrue(model.addImage(StudyImage("a.png", "image/png", byteArrayOf(1)))) }
        assertFalse(model.addImage(StudyImage("fifth.png", "image/png", byteArrayOf(1))))
        assertEquals(4, model.state.value.images.size)
        model.clearImages()
        assertTrue(model.state.value.images.isEmpty())
    }

    @Test fun `failed summary can be retried after classroom ends`() = runTest(dispatcher) {
        val repo = FakeRepository().apply { summaryFailure = true }
        val model = StudyViewModel()
        model.connect(repo)
        advanceUntilIdle()
        model.confirm("end-proposal")
        advanceUntilIdle()
        assertNull(model.state.value.context.classroomId)
        assertEquals(2, model.state.value.summaryRetrySessionId)
        model.retryClassSummary()
        advanceUntilIdle()
        assertEquals(1, repo.retryCalls)
        assertNull(model.state.value.summaryRetrySessionId)
    }

    @Test fun `network failure shows friendly retry without duplicate user turn`() = runTest(dispatcher) {
        val repo = FakeRepository().apply { networkFailure = true }
        val model = StudyViewModel()
        model.connect(repo)
        advanceUntilIdle()
        model.send("叠加定理是什么意思？")
        advanceUntilIdle()
        assertEquals("无法连接 StudyOS，请重试。", model.state.value.error)
        assertTrue(model.state.value.canRetrySend)
        repo.networkFailure = false
        model.retrySend()
        advanceUntilIdle()
        assertEquals(2, repo.sendCalls)
        assertEquals(1, model.state.value.items.count { it.role == "user" })
        assertFalse(model.state.value.canRetrySend)
    }

    @Test fun `server history replaces cache and loads older page`() = runTest(dispatcher) {
        val repo = ServerRepository()
        val model = StudyViewModel()
        model.restore(StudyHistory(listOf(ConversationItem("user", "旧本地缓存")), emptyList(),
            emptyList(), null, null, 7))
        model.connect(repo)
        advanceUntilIdle()
        assertEquals(7, model.state.value.conversationId)
        assertEquals("电流源置零为什么是开路？", model.state.value.items.first().text)
        assertEquals(1, model.state.value.activeVisualMessageId)
        model.loadOlder()
        advanceUntilIdle()
        assertEquals("更早的提问", model.state.value.items.first().text)
        assertFalse(model.state.value.hasOlderMessages)
        model.searchHistory("电流源")
        advanceUntilIdle()
        assertEquals(1, model.state.value.conversations.size)
        model.searchHistory("不匹配")
        advanceUntilIdle()
        assertTrue(model.state.value.conversations.isEmpty())
    }

    @Test fun `new chat and retry reuse id while course and visual state stay explicit`() = runTest(dispatcher) {
        val repo = ServerRepository()
        val model = StudyViewModel()
        model.connect(repo)
        advanceUntilIdle()
        model.changeCourse(2)
        advanceUntilIdle()
        assertEquals("概率论", model.state.value.conversationCourseName)
        model.clearImages()
        advanceUntilIdle()
        assertTrue(repo.stopped)
        assertNull(model.state.value.activeVisualMessageId)
        model.newChat()
        assertNull(model.state.value.conversationId)
        assertTrue(model.state.value.items.isEmpty())
        repo.failTurn = true
        model.send("新问题")
        advanceUntilIdle()
        assertTrue(model.state.value.canRetrySend)
        repo.failTurn = false
        model.retrySend()
        advanceUntilIdle()
        assertEquals(repo.receivedIds[0], repo.receivedIds[1])
        assertEquals(7, model.state.value.conversationId)
        assertEquals(1, model.state.value.items.count { it.text == "新问题" })
    }
}
