package com.studyos.android

import org.json.JSONArray
import org.json.JSONObject
import java.util.Base64
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder

data class StudyImage(val filename: String, val mime: String, val bytes: ByteArray)
data class StudyTurn(val role: String, val content: String)
data class StudyEntity(val type: String, val id: Int, val title: String, val detail: String?)
data class StudyConversation(val id: Int, val title: String, val courseId: Int?,
                             val courseName: String?, val activeVisualMessageId: Int?)
data class StudyCourse(val id: Int, val name: String)
data class StudyMessage(val id: Int, val role: String, val content: String,
                        val images: List<StudyImage> = emptyList(),
                        val conversationId: Int? = null, val clientId: String? = null,
                        val replyTo: Int? = null)
data class StudyMessagePage(val messages: List<StudyMessage>, val hasMore: Boolean,
                            val nextBeforeId: Int?)
enum class ProposalType(val wire: String) {
    PROBLEM("problem"), MISTAKE("mistake"), END_CLASSROOM("end_classroom"), UNKNOWN("");

    companion object {
        fun fromWire(value: String) = entries.firstOrNull { it.wire == value } ?: UNKNOWN
    }
}

data class StudyConfirmation(val id: String, val type: ProposalType, val title: String,
                             val preview: List<Pair<String, String>>)
data class StudyContext(val courseId: Int?, val courseName: String?, val classroomId: Int?, val minutes: Int?)
data class StudyResponse(
    val message: String, val entities: List<StudyEntity>, val confirmation: StudyConfirmation?,
    val context: StudyContext, val actions: List<String>, val limitations: List<String>,
    val summaryRetrySessionId: Int? = null,
    val conversationId: Int? = null, val userMessageId: Int? = null,
    val assistantMessageId: Int? = null, val activeVisualMessageId: Int? = null,
    val conversationTitle: String? = null, val conversationCourseId: Int? = null
)

fun validServerUrl(input: String, debug: Boolean): Boolean {
    val url = try { URL(input.trim()) } catch (_: Exception) { return false }
    if (url.userInfo != null || url.query != null || url.ref != null) return false
    if (url.path.trimEnd('/').isNotEmpty()) return false
    return url.protocol == "https" || (debug && url.protocol == "http" &&
        url.host in setOf("localhost", "127.0.0.1", "10.0.2.2"))
}

class StudyApi(private val server: String, private val token: String) {
    private fun requestText(path: String, body: JSONObject? = null,
                            method: String = if (body == null) "GET" else "POST"): String {
        val connection = (URL(server.trimEnd('/') + path).openConnection() as HttpURLConnection)
        connection.connectTimeout = 10_000
        connection.readTimeout = 100_000
        connection.setRequestProperty("Authorization", "Bearer $token")
        connection.setRequestProperty("Accept", "application/json")
        try {
            connection.requestMethod = method
            if (body != null) {
                connection.doOutput = true
                connection.setRequestProperty("Content-Type", "application/json; charset=utf-8")
                connection.outputStream.use { it.write(body.toString().toByteArray(Charsets.UTF_8)) }
            }
            val code = connection.responseCode
            val raw = (if (code in 200..299) connection.inputStream else connection.errorStream)
                ?.bufferedReader(Charsets.UTF_8)?.use { it.readText() }.orEmpty()
            if (code !in 200..299) {
                val detail = try { JSONObject(raw).optString("detail") } catch (_: Exception) { "" }
                throw ApiException(code, detail.ifBlank { "StudyOS 请求失败。" })
            }
            return raw
        } finally {
            connection.disconnect()
        }
    }

    private fun request(path: String, body: JSONObject? = null,
                        method: String = if (body == null) "GET" else "POST"): JSONObject =
        JSONObject(requestText(path, body, method))

    private fun imageBytes(path: String): ByteArray {
        val connection = (URL(server.trimEnd('/') + path).openConnection() as HttpURLConnection)
        connection.connectTimeout = 10_000
        connection.readTimeout = 100_000
        connection.setRequestProperty("Authorization", "Bearer $token")
        try {
            if (connection.responseCode !in 200..299) throw ApiException(connection.responseCode, "图片读取失败。")
            return connection.inputStream.use { it.readBytes() }
        } finally { connection.disconnect() }
    }

    fun status() { request("/api/v1/status") }

    fun context(): StudyContext = parseContext(request("/api/v1/context"))

    fun interact(text: String, images: List<StudyImage>, courseId: Int?, problemId: Int?,
                 history: List<StudyTurn>): StudyResponse {
        val body = JSONObject().put("text", text)
        if (courseId != null) body.put("active_course_id", courseId)
        if (problemId != null) body.put("active_entity", JSONObject().put("problem_id", problemId))
        val imageArray = JSONArray()
        images.take(4).forEach { image -> imageArray.put(JSONObject()
            .put("filename", image.filename).put("content_type", image.mime)
            .put("data_base64", Base64.getEncoder().encodeToString(image.bytes))) }
        body.put("images", imageArray)
        val turns = JSONArray()
        history.takeLast(20).forEach { turns.put(JSONObject().put("role", it.role).put("content", it.content)) }
        body.put("conversation_context", turns)
        return parseResponse(request("/api/v1/ai/interact", body))
    }

    fun turn(text: String, images: List<StudyImage>, conversationId: Int?,
             clientMessageId: String, courseId: Int?, problemId: Int?): StudyResponse {
        val body = JSONObject().put("text", text).put("client_message_id", clientMessageId)
            .put("conversation_id", conversationId).put("course_id", courseId)
        if (problemId != null) body.put("active_entity", JSONObject().put("problem_id", problemId))
        body.put("images", JSONArray().apply { images.take(4).forEach { image ->
            put(JSONObject().put("filename", image.filename).put("content_type", image.mime)
                .put("data_base64", Base64.getEncoder().encodeToString(image.bytes)))
        } })
        return parseResponse(request("/api/v1/conversations/turns", body))
    }

    fun conversations(query: String = ""): List<StudyConversation> {
        val path = "/api/v1/conversations" + if (query.isBlank()) "" else
            "?query=" + URLEncoder.encode(query, "UTF-8")
        val values = JSONArray(requestText(path))
        return (0 until values.length()).map { parseConversation(values.getJSONObject(it)) }
    }

    fun conversation(id: Int): StudyConversation =
        parseConversation(request("/api/v1/conversations/$id"))

    // Message rows identify a conversation but do not include its current course.
    internal fun inspectHomeFollow(saved: HomeFollow): Pair<HomeFollow.State, List<StudyMessage>> {
        fun home(): StudyConversation? {
            val data = request("/api/v1/conversations/${saved.session}")
            if (!data.has("course_id") || !data.isNull("course_id")) return null
            return parseConversation(data).takeIf { it.id == saved.session }
        }
        val mismatch = HomeFollow.State.MISMATCH to emptyList<StudyMessage>()
        home() ?: return mismatch
        val history = messages(saved.session).messages
        val current = home() ?: return mismatch
        val state = saved.check(current, history)
        return if (state == HomeFollow.State.MISMATCH) mismatch else state to history
    }

    fun courses(): List<StudyCourse> {
        val values = JSONArray(requestText("/api/v1/courses"))
        return (0 until values.length()).map { value ->
            values.getJSONObject(value).let { StudyCourse(it.getInt("id"), it.getString("name")) }
        }
    }

    fun messages(id: Int, beforeId: Int? = null): StudyMessagePage {
        val path = "/api/v1/conversations/$id/messages" +
            (beforeId?.let { "?before_id=$it" } ?: "")
        val response = request(path)
        val values = response.getJSONArray("messages")
        val messages = (0 until values.length()).map { index ->
            val item = values.getJSONObject(index)
            val attachments = item.getJSONArray("attachments")
            val images = (0 until attachments.length()).map { imageIndex ->
                val attachment = attachments.getJSONObject(imageIndex)
                StudyImage(attachment.getString("filename"), attachment.getString("mime_type"),
                    imageBytes(attachment.optString("thumbnail_url", attachment.getString("url"))))
            }
            StudyMessage(item.getInt("id"), item.getString("role"), item.getString("content"), images,
                item.optNullableInt("conversation_id"), item.optString("client_message_id").takeUnless {
                    item.isNull("client_message_id")
                }, item.optNullableInt("reply_to_message_id"))
        }
        return StudyMessagePage(messages, response.getBoolean("has_more"),
            response.optNullableInt("next_before_id"))
    }

    fun updateConversationCourse(id: Int, courseId: Int?): StudyConversation =
        parseConversation(request("/api/v1/conversations/$id/course",
            JSONObject().put("course_id", courseId)))

    fun stopVisual(id: Int): StudyConversation =
        parseConversation(request("/api/v1/conversations/$id/visual/stop", JSONObject()))

    fun confirm(id: String, conversationId: Int? = null): StudyResponse {
        val body = JSONObject().put("proposal_id", id)
        if (conversationId != null) body.put("conversation_id", conversationId)
        return parseResponse(request("/api/v1/ai/confirm", body))
    }

    fun retryClassSummary(sessionId: Int, conversationId: Int? = null): StudyResponse = parseResponse(
        request("/api/v1/classroom/summaries/$sessionId/retry" +
            (conversationId?.let { "?conversation_id=$it" } ?: ""), JSONObject()))

    fun edit(id: String, fields: Map<String, Any?>): StudyResponse {
        val body = JSONObject().put("proposal_id", id)
        fields.forEach { (key, value) -> body.put(key, value) }
        return parseResponse(request("/api/v1/ai/edit", body))
    }

    companion object {
        fun parseConversation(value: JSONObject): StudyConversation = StudyConversation(
            value.getInt("id"), value.getString("title"), value.optNullableInt("course_id"),
            value.optString("course_name").takeUnless { it.isBlank() || it == "null" },
            value.optNullableInt("active_visual_message_id"))

        fun parseContext(value: JSONObject): StudyContext = StudyContext(
            value.optNullableInt("course_id"), value.optString("course_name").ifBlank { null },
            value.optNullableInt("classroom_id"), value.optNullableInt("classroom_minutes"))

        fun parseResponse(value: JSONObject): StudyResponse {
            val entities = value.optJSONArray("entities") ?: JSONArray()
            val actions = value.optJSONArray("ui_actions") ?: JSONArray()
            val limits = value.optJSONArray("limitations") ?: JSONArray()
            val rawConfirmation = value.optJSONObject("confirmation")
            val confirmation = rawConfirmation?.let { raw ->
                val preview = raw.optJSONObject("preview") ?: JSONObject()
                StudyConfirmation(raw.getString("proposal_id"), ProposalType.fromWire(raw.optString("type")),
                    raw.getString("title"),
                    preview.keys().asSequence().map { key -> key to preview.optString(key) }.toList())
            }
            return StudyResponse(value.getString("message"),
                (0 until entities.length()).map { i -> val item = entities.getJSONObject(i)
                    StudyEntity(item.getString("type"), item.getInt("id"), item.getString("title"),
                        if (item.isNull("detail")) null else item.optString("detail")
                            .takeUnless { it.isBlank() || it == "null" }) },
                confirmation, parseContext(value.getJSONObject("active_context")),
                (0 until actions.length()).map { actions.getJSONObject(it).getString("type") },
                (0 until limits.length()).map { limits.getString(it) },
                value.optNullableInt("summary_retry_session_id"),
                value.optNullableInt("conversation_id"), value.optNullableInt("user_message_id"),
                value.optNullableInt("assistant_message_id"),
                value.optNullableInt("active_visual_message_id"),
                value.optString("title").takeUnless { it.isBlank() || it == "null" },
                value.optNullableInt("course_id"))
        }
    }
}

class ApiException(val status: Int, message: String) : IOException(message)

private fun JSONObject.optNullableInt(key: String): Int? = if (isNull(key) || !has(key)) null else getInt(key)
