package com.studyos.android

import java.io.File

internal class DraftError(message: String) : Exception(message)

internal class QuestionDraft {
    var text = ""
    private var homeRetry: RetryText? = null

    fun restoreHome(record: RetryText) {
        homeRetry = record
        text = record.question
    }

    fun homeClient() = homeRetry?.takeIf { it.question == text && images.isEmpty() }?.client
    fun detachHomeRetry(): Boolean {
        val hadRetry = homeRetry != null
        homeRetry = null
        return hadRetry
    }

    private val pictures = mutableListOf<StudyImage>()
    val images: List<StudyImage> get() = pictures

    fun add(image: StudyImage) {
        if (pictures.size >= MAX_IMAGES) throw DraftError("一次最多附加四张图片")
        if (image.bytes.size > MAX_BYTES) throw DraftError("提问图片每张最多 5 MiB")
        if (pictures.any { it.bytes.contentEquals(image.bytes) }) throw DraftError("这张图片已经附在问题里了")
        pictures.add(image)
    }

    fun remove(index: Int) { pictures.removeAt(index) }
    fun clear() { text = ""; pictures.clear(); detachHomeRetry() }

    companion object {
        const val MAX_IMAGES = 4
        const val MAX_BYTES = 5 * 1024 * 1024

        fun mime(file: File): String? = when (file.extension.lowercase()) {
            "jpg", "jpeg" -> "image/jpeg"
            "png" -> "image/png"
            "webp" -> "image/webp"
            else -> null
        }

        fun readPicture(file: File, detect: (ByteArray) -> String?): StudyImage {
            val type = mime(file) ?: throw DraftError("请选择 JPG、PNG 或 WebP 图片")
            if (file.length() > MAX_BYTES) throw DraftError("提问图片每张最多 5 MiB，请先压缩图片")
            val bytes = file.readBytes()
            if (bytes.isEmpty() || detect(bytes) != type) throw DraftError("图片格式与文件名不符或文件已损坏")
            return StudyImage(file.name.substringAfter("__"), type, bytes)
        }
    }
}

// The connection generation is random, never derived from a credential.
internal fun draftSlot(server: String, epoch: String, course: StudyCourse?, session: Int?): String? {
    if (server.isBlank() || epoch.isBlank() || (course == null && session != null)) return null
    val scope = listOf(server, epoch, course?.id.toString(), course?.name.orEmpty(), session.toString())
        .joinToString("") { "${it.length}:$it" }
    val hash = java.security.MessageDigest.getInstance("SHA-256").digest(scope.toByteArray())
    return "draft_" + hash.joinToString("") { "%02x".format(it) }
}

// Kept separately from editable text. Never issue a new ID for an uncertain turn.
internal data class RetryText(val client: String, val question: String, val lastId: Int) {
    fun encode() = "$lastId\n$client\n$question"

    companion object {
        fun read(value: String, currentId: Int): RetryText? {
            val fields = value.split('\n', limit = 3)
            if (fields.size != 3 || fields[0].toIntOrNull() != currentId || fields[2].isBlank()) return null
            val id = runCatching { java.util.UUID.fromString(fields[1]) }.getOrNull() ?: return null
            return RetryText(id.toString(), fields[2], currentId)
        }
    }
}

// Stored under the encrypted home slot for this connection generation.
internal data class HomeFollow(val session: Int, val retry: RetryText) {
    fun encode() = "$session\n" + retry.encode()

    fun matches(id: Int?, client: String?) = session == id && retry.client == client

    enum class State { UNSENT, WAITING, ANSWERED, MISMATCH }

    fun check(chat: StudyConversation, history: List<StudyMessage>): State {
        if (chat.id != session || chat.courseId != null ||
            history.any { it.conversationId != session }) return State.MISMATCH
        val anchor = history.indexOfLast { it.id == retry.lastId && it.role == "assistant" }
        if (anchor < 0) return State.MISMATCH
        val user = history.singleOrNull { it.clientId == retry.client }
        if (user == null) return if (anchor == history.lastIndex) State.UNSENT else State.MISMATCH
        if (user.role != "user" || user.id <= retry.lastId) return State.MISMATCH
        if (history.any { it.role == "assistant" && it.replyTo == user.id }) return State.ANSWERED
        return if (history.last() == user) State.WAITING else State.MISMATCH
    }

    companion object {
        fun available(connected: Boolean, busy: Boolean, load: () -> HomeFollow?) =
            connected && !busy && load() != null

        fun read(value: String): HomeFollow? {
            val id = value.substringBefore('\n').toIntOrNull() ?: return null
            val record = value.substringAfter('\n', "")
            val anchor = record.substringBefore('\n').toIntOrNull() ?: return null
            if (id <= 0 || anchor <= 0) return null
            return HomeFollow(id, RetryText.read(record, anchor) ?: return null)
        }
    }
}
