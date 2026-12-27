package com.studyos.android

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import java.io.IOException
import java.util.UUID

interface StudyRepository {
    suspend fun status()
    suspend fun context(): StudyContext
    suspend fun interact(text: String, images: List<StudyImage>, courseId: Int?, problemId: Int?,
                         history: List<StudyTurn>): StudyResponse
    suspend fun confirm(id: String): StudyResponse
    suspend fun retryClassSummary(sessionId: Int): StudyResponse
    suspend fun confirmInConversation(id: String, conversationId: Int?): StudyResponse = confirm(id)
    suspend fun retryClassSummaryInConversation(sessionId: Int, conversationId: Int?): StudyResponse =
        retryClassSummary(sessionId)
    suspend fun edit(id: String, fields: Map<String, Any?>): StudyResponse
    suspend fun turn(text: String, newImages: List<StudyImage>, activeImages: List<StudyImage>,
                     conversationId: Int?, clientMessageId: String, courseId: Int?, problemId: Int?,
                     history: List<StudyTurn>): StudyResponse =
        interact(text, newImages.ifEmpty { activeImages }, courseId, problemId, history)
    suspend fun conversations(query: String = ""): List<StudyConversation> = emptyList()
    suspend fun conversation(id: Int): StudyConversation? = null
    suspend fun messages(id: Int, beforeId: Int? = null): StudyMessagePage =
        StudyMessagePage(emptyList(), false, null)
    suspend fun courses(): List<StudyCourse> = emptyList()
    suspend fun updateConversationCourse(id: Int, courseId: Int?): StudyConversation? = null
    suspend fun stopVisual(id: Int): StudyConversation? = null
}

class NetworkStudyRepository(private val api: StudyApi) : StudyRepository {
    override suspend fun status() = withContext(Dispatchers.IO) { api.status() }
    override suspend fun context() = withContext(Dispatchers.IO) { api.context() }
    override suspend fun interact(text: String, images: List<StudyImage>, courseId: Int?, problemId: Int?,
                                  history: List<StudyTurn>) = withContext(Dispatchers.IO) {
        api.interact(text, images, courseId, problemId, history)
    }
    override suspend fun confirm(id: String) = withContext(Dispatchers.IO) { api.confirm(id) }
    override suspend fun confirmInConversation(id: String, conversationId: Int?) =
        withContext(Dispatchers.IO) { api.confirm(id, conversationId) }
    override suspend fun retryClassSummary(sessionId: Int) = withContext(Dispatchers.IO) {
        api.retryClassSummary(sessionId)
    }
    override suspend fun retryClassSummaryInConversation(sessionId: Int, conversationId: Int?) =
        withContext(Dispatchers.IO) { api.retryClassSummary(sessionId, conversationId) }
    override suspend fun edit(id: String, fields: Map<String, Any?>) = withContext(Dispatchers.IO) {
        api.edit(id, fields)
    }
    override suspend fun turn(text: String, newImages: List<StudyImage>, activeImages: List<StudyImage>,
                              conversationId: Int?, clientMessageId: String, courseId: Int?,
                              problemId: Int?, history: List<StudyTurn>) = withContext(Dispatchers.IO) {
        api.turn(text, newImages, conversationId, clientMessageId, courseId, problemId)
    }
    override suspend fun conversations(query: String) = withContext(Dispatchers.IO) { api.conversations(query) }
    override suspend fun conversation(id: Int) = withContext(Dispatchers.IO) { api.conversation(id) }
    override suspend fun messages(id: Int, beforeId: Int?) = withContext(Dispatchers.IO) {
        api.messages(id, beforeId)
    }
    override suspend fun courses() = withContext(Dispatchers.IO) { api.courses() }
    override suspend fun updateConversationCourse(id: Int, courseId: Int?) = withContext(Dispatchers.IO) {
        api.updateConversationCourse(id, courseId)
    }
    override suspend fun stopVisual(id: Int) = withContext(Dispatchers.IO) { api.stopVisual(id) }
}

data class ConversationItem(val role: String, val text: String, val response: StudyResponse? = null,
                            val images: List<StudyImage> = emptyList(), val id: Int? = null)
data class StudyUiState(
    val connected: Boolean = false, val busy: Boolean = false, val error: String? = null,
    val context: StudyContext = StudyContext(null, null, null, null),
    val items: List<ConversationItem> = emptyList(), val images: List<StudyImage> = emptyList(),
    val activeImages: List<StudyImage> = emptyList(),
    val activeProblemId: Int? = null, val summaryRetrySessionId: Int? = null,
    val canRetrySend: Boolean = false,
    val conversationId: Int? = null, val conversationTitle: String? = null,
    val conversationCourseId: Int? = null, val conversationCourseName: String? = null,
    val activeVisualMessageId: Int? = null,
    val conversations: List<StudyConversation> = emptyList(),
    val courses: List<StudyCourse> = emptyList(),
    val hasOlderMessages: Boolean = false, val nextBeforeId: Int? = null,
    val loadingOlder: Boolean = false, val scrollToBottomToken: Int = 0
)

class StudyViewModel : ViewModel() {
    private val mutableState = MutableStateFlow(StudyUiState())
    val state: StateFlow<StudyUiState> = mutableState
    private var repository: StudyRepository? = null
    private var failedQuestion: String? = null
    private var pendingClientMessageId: String? = null
    private var legacyCachePending = false

    fun restore(history: StudyHistory) {
        legacyCachePending = history.conversationId == null && history.items.isNotEmpty()
        mutableState.update { it.copy(items = history.items, images = history.images,
            activeImages = history.activeImages, activeProblemId = history.activeProblemId,
            summaryRetrySessionId = history.summaryRetrySessionId,
            conversationId = history.conversationId) }
    }

    private fun errorMessage(error: Exception): String = when {
        error is ApiException && error.status == 401 -> "连接信息有误，请检查后重试。"
        error is ApiException && error.status in setOf(400, 503) -> error.message ?: "请求失败，请重试。"
        error is IOException -> "无法连接 StudyOS，请重试。"
        else -> "请求失败，请重试。"
    }

    fun connect(newRepository: StudyRepository, onSuccess: () -> Unit = {}) {
        repository = newRepository
        mutableState.update { it.copy(busy = true, error = null) }
        viewModelScope.launch {
            try {
                newRepository.status()
                val context = newRepository.context()
                val conversations = newRepository.conversations()
                val courses = newRepository.courses()
                val remembered = mutableState.value.conversationId
                val rememberedDetail = remembered?.let { id ->
                    try { newRepository.conversation(id) } catch (_: Exception) { null }
                }
                val selected = rememberedDetail?.id ?: conversations.firstOrNull()?.id
                val detail = rememberedDetail ?: selected?.let { newRepository.conversation(it) }
                val page = selected?.let { newRepository.messages(it) }
                mutableState.update { it.copy(connected = true, busy = false, error = null,
                    context = context, conversations = conversations, courses = courses,
                    conversationId = selected, conversationTitle = detail?.title,
                    conversationCourseId = detail?.courseId,
                    conversationCourseName = detail?.courseName,
                    activeVisualMessageId = detail?.activeVisualMessageId,
                    items = page?.messages?.map { message -> ConversationItem(
                        message.role, message.content, images = message.images, id = message.id) }
                        ?: it.items,
                    hasOlderMessages = page?.hasMore ?: false,
                    nextBeforeId = page?.nextBeforeId,
                    scrollToBottomToken = it.scrollToBottomToken + 1) }
                onSuccess()
            } catch (error: Exception) {
                mutableState.update { it.copy(connected = false, busy = false,
                    error = if (error is ApiException && error.status == 401)
                        "连接信息有误，请检查后重试。" else "无法连接 StudyOS") }
            }
        }
    }

    fun searchHistory(query: String) {
        val repo = repository ?: return
        viewModelScope.launch {
            try {
                val found = repo.conversations(query)
                mutableState.update { it.copy(conversations = found) }
            } catch (error: Exception) {
                mutableState.update { it.copy(error = errorMessage(error)) }
            }
        }
    }

    fun newChat() {
        if (mutableState.value.busy) return
        pendingClientMessageId = null
        legacyCachePending = false
        failedQuestion = null
        mutableState.update { it.copy(conversationId = null, conversationTitle = null,
            conversationCourseId = null, conversationCourseName = null,
            activeVisualMessageId = null, items = emptyList(), images = emptyList(),
            activeImages = emptyList(), canRetrySend = false, error = null,
            hasOlderMessages = false, nextBeforeId = null) }
    }

    fun openConversation(id: Int) {
        val repo = repository ?: return
        if (mutableState.value.busy) return
        mutableState.update { it.copy(busy = true, error = null) }
        viewModelScope.launch {
            try {
                val detail = repo.conversation(id)
                    ?: throw IOException("对话不存在。")
                val page = repo.messages(id)
                mutableState.update { it.copy(busy = false, conversationId = id,
                    conversationTitle = detail.title, conversationCourseId = detail.courseId,
                    conversationCourseName = detail.courseName,
                    activeVisualMessageId = detail.activeVisualMessageId,
                    items = page.messages.map { message -> ConversationItem(
                        message.role, message.content, images = message.images, id = message.id) },
                    hasOlderMessages = page.hasMore, nextBeforeId = page.nextBeforeId,
                    images = emptyList(), activeImages = emptyList(),
                    scrollToBottomToken = it.scrollToBottomToken + 1) }
            } catch (error: Exception) {
                mutableState.update { it.copy(busy = false, error = errorMessage(error)) }
            }
        }
    }

    fun loadOlder() {
        val repo = repository ?: return
        val state = mutableState.value
        val id = state.conversationId ?: return
        val cursor = state.nextBeforeId ?: return
        if (!state.hasOlderMessages || state.loadingOlder) return
        mutableState.update { it.copy(loadingOlder = true) }
        viewModelScope.launch {
            try {
                val page = repo.messages(id, cursor)
                mutableState.update { current -> current.copy(loadingOlder = false,
                    items = page.messages.map { message -> ConversationItem(
                        message.role, message.content, images = message.images, id = message.id) } +
                        current.items,
                    hasOlderMessages = page.hasMore, nextBeforeId = page.nextBeforeId) }
            } catch (error: Exception) {
                mutableState.update { it.copy(loadingOlder = false, error = errorMessage(error)) }
            }
        }
    }

    fun changeCourse(courseId: Int?) {
        val repo = repository ?: return
        val id = mutableState.value.conversationId ?: return
        viewModelScope.launch {
            try {
                val updated = repo.updateConversationCourse(id, courseId) ?: return@launch
                mutableState.update { it.copy(conversationCourseId = updated.courseId,
                    conversationCourseName = updated.courseName,
                    conversations = it.conversations.map { item ->
                        if (item.id == id) updated else item }) }
            } catch (error: Exception) {
                mutableState.update { it.copy(error = errorMessage(error)) }
            }
        }
    }

    fun addImage(image: StudyImage): Boolean {
        val current = mutableState.value.images
        if (current.size >= 4) {
            mutableState.update { it.copy(error = "一次最多选择 4 张图片。") }
            return false
        }
        mutableState.update { it.copy(images = current + image, error = null) }
        return true
    }

    fun discardImages() { mutableState.update { it.copy(images = emptyList()) } }

    fun clearImages() {
        val id = mutableState.value.conversationId
        val repo = repository
        mutableState.update { it.copy(images = emptyList()) }
        if (id != null && repo != null) viewModelScope.launch {
            try {
                repo.stopVisual(id)
                mutableState.update { it.copy(activeImages = emptyList(), activeVisualMessageId = null) }
            }
            catch (error: Exception) {
                mutableState.update { it.copy(error = errorMessage(error)) }
            }
        } else mutableState.update { it.copy(activeImages = emptyList(), activeVisualMessageId = null) }
    }

    fun send(text: String) {
        val question = if (text.isBlank() && mutableState.value.images.isNotEmpty())
            "请帮我看看这张图片。" else text
        sendQuestion(question, false)
    }

    fun retrySend() {
        failedQuestion?.let { sendQuestion(it, true) }
    }

    private fun sendQuestion(text: String, retry: Boolean) {
        val repo = repository ?: return
        val question = text.trim()
        if (question.isBlank() || mutableState.value.busy) return
        val before = mutableState.value
        val imagesToSend = before.images.ifEmpty { before.activeImages }
        val previousItems = if (retry) before.items.dropLast(1) else before.items
        val history = previousItems.filter { it.role == "user" || it.role == "assistant" }
            .map { StudyTurn(it.role, it.text) }.takeLast(20)
        val clientMessageId = if (retry) pendingClientMessageId ?: UUID.randomUUID().toString()
            else UUID.randomUUID().toString()
        val clearLegacyItems = legacyCachePending && !retry
        legacyCachePending = false
        pendingClientMessageId = clientMessageId
        failedQuestion = null
        mutableState.update { it.copy(busy = true, error = null, canRetrySend = false,
            items = if (retry) it.items else (if (clearLegacyItems) emptyList() else it.items) + ConversationItem("user", question,
                images = before.images)) }
        viewModelScope.launch {
            try {
                val result = repo.turn(question, before.images, before.activeImages,
                    before.conversationId, clientMessageId,
                    before.conversationCourseId ?: before.context.courseId,
                    before.activeProblemId, history)
                applyResult(result, imagesToSend)
                pendingClientMessageId = null
                result.conversationId?.let { id ->
                    try {
                        val page = repo.messages(id)
                        if (page.messages.isNotEmpty()) {
                            mutableState.update { current -> current.copy(
                                items = page.messages.map { message -> ConversationItem(
                                    message.role, message.content, images = message.images, id = message.id) },
                                hasOlderMessages = page.hasMore,
                                nextBeforeId = page.nextBeforeId,
                                scrollToBottomToken = current.scrollToBottomToken + 1) }
                        }
                        val found = repo.conversations()
                        mutableState.update { it.copy(conversations = found) }
                    } catch (_: Exception) {
                        // 回答已经持久化；历史刷新失败不应把本轮误报为发送失败。
                    }
                }
            } catch (error: Exception) {
                failedQuestion = question
                mutableState.update { it.copy(busy = false, error = errorMessage(error), canRetrySend = true) }
            }
        }
    }

    fun confirm(id: String) {
        val repo = repository ?: return
        if (mutableState.value.busy) return
        mutableState.update { it.copy(busy = true, error = null) }
        viewModelScope.launch {
            try { applyResult(repo.confirmInConversation(id, mutableState.value.conversationId)) }
            catch (error: Exception) {
                mutableState.update { it.copy(busy = false, error = errorMessage(error)) }
            }
        }
    }

    fun edit(id: String, fields: Map<String, Any?>) {
        val repo = repository ?: return
        if (mutableState.value.busy) return
        mutableState.update { it.copy(busy = true, error = null) }
        viewModelScope.launch {
            try { applyResult(repo.edit(id, fields)) }
            catch (error: Exception) {
                mutableState.update { it.copy(busy = false, error = errorMessage(error)) }
            }
        }
    }

    fun retryClassSummary() {
        val repo = repository ?: return
        val sessionId = mutableState.value.summaryRetrySessionId ?: return
        if (mutableState.value.busy) return
        mutableState.update { it.copy(busy = true, error = null) }
        viewModelScope.launch {
            try { applyResult(repo.retryClassSummaryInConversation(
                sessionId, mutableState.value.conversationId)) }
            catch (error: Exception) {
                mutableState.update { it.copy(busy = false, error = "总结仍未生成，请重试。") }
            }
        }
    }

    private fun applyResult(result: StudyResponse, sentImages: List<StudyImage>? = null) {
        val problem = result.entities.firstOrNull { it.type == "problem" }?.id
        mutableState.update { current -> current.copy(busy = false, error = null,
            context = result.context, items = current.items + ConversationItem("assistant", result.message,
                result, id = result.assistantMessageId),
            images = if (sentImages != null || "CLEAR_ATTACHMENTS" in result.actions)
                emptyList() else current.images,
            activeImages = if ("CLEAR_ATTACHMENTS" in result.actions) emptyList()
                else sentImages ?: current.activeImages,
            activeProblemId = problem ?: current.activeProblemId,
            summaryRetrySessionId = result.summaryRetrySessionId ?: if (result.entities.any {
                it.type == "class_summary" }) null else current.summaryRetrySessionId,
            canRetrySend = false,
            conversationId = result.conversationId ?: current.conversationId,
            conversationTitle = result.conversationTitle ?: current.conversationTitle,
            conversationCourseId = result.conversationCourseId ?: current.conversationCourseId,
            conversationCourseName = current.courses.firstOrNull {
                it.id == result.conversationCourseId }?.name ?: current.conversationCourseName,
            activeVisualMessageId = result.activeVisualMessageId ?: current.activeVisualMessageId,
            scrollToBottomToken = current.scrollToBottomToken + 1) }
    }
}
