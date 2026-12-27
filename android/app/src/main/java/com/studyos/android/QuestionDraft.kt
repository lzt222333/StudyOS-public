package com.studyos.android

import java.io.File

internal class DraftError(message: String) : Exception(message)

internal class QuestionDraft {
    var text = ""
    private val pictures = mutableListOf<StudyImage>()
    val images: List<StudyImage> get() = pictures

    fun add(image: StudyImage) {
        if (pictures.size >= MAX_IMAGES) throw DraftError("一次最多附加四张图片")
        if (image.bytes.size > MAX_BYTES) throw DraftError("提问图片每张最多 5 MiB")
        if (pictures.any { it.bytes.contentEquals(image.bytes) }) throw DraftError("这张图片已经附在问题里了")
        pictures.add(image)
    }

    fun remove(index: Int) { pictures.removeAt(index) }
    fun clear() { text = ""; pictures.clear() }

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
